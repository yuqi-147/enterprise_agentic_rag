from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from uuid import UUID
from fastapi import Query
from app.core.config import get_settings
from fastapi import Depends
from sqlalchemy.orm import Session
from app.db.session import get_db_session

from app.schemas.document import (
    DocumentUploadResponse,
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentVersionListResponse,
)                     
from app.schemas.index_job import DocumentIndexJobResponse
from app.services.document_service import (
    DocumentTooLargeError,
    InvalidDocumentPermissionError,
    UnsupportedDocumentTypeError,
    DuplicateDocumentError,
    DuplicateDocumentVersionError,
    DocumentVersionUploadNotAllowedError,
    create_document_index_request,
    create_document_version_index_request,
)
from app.services.document_index_service import (
    cancel_document_index_job,
    DocumentIndexJobNotFoundError,
    DocumentIndexRetryNotAllowedError,
    InvalidIndexJobStateError,
    create_document_index_retry,
    create_document_version_index_retry,
    get_latest_document_index_job_status,
)
from app.tasks.outbox_tasks import dispatch_pending_document_index_outbox_events_task
from app.workers.celery_app import celery_app
from app.services.document_management_service import (
    DocumentNotFoundError,
    get_document_list,
    get_document_version_history,
    remove_document,
)

from typing import Annotated, Literal

from app.api.dependencies.auth import require_roles
from app.models.user import UserRecord

router = APIRouter(
    prefix="/documents",
    tags=["文档管理"],
)

settings = get_settings()


def _wake_document_index_outbox_dispatcher() -> None:
    """尽快唤醒 Dispatcher；失败不影响已持久化的上传请求。"""

    try:
        dispatch_pending_document_index_outbox_events_task.apply_async(
            kwargs={"limit": settings.outbox_dispatch_batch_size},
            queue=settings.celery_maintenance_queue,
        )
    except Exception:
        # 可靠性由 PostgreSQL Outbox + Beat 周期扫描保证；此处只是降低延迟。
        return


@router.get(
    "",
    response_model=DocumentListResponse,
)
def list_documents_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    scope: Literal["managed", "accessible"] = Query(
        default="accessible",
        description="managed=当前用户可管理；accessible=当前用户可访问",
    ),
    session: Session = Depends(get_db_session),
    
) -> DocumentListResponse:
    """分页查询当前租户的文档。"""

    return get_document_list(
        session,
        tenant_id=current_user.tenant_id,
        department_id=(
            current_user.department_id
            if current_user.role == "department_admin"
            else None
        ),
        scope=scope,
        offset=offset,
        limit=limit,
    )

@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    file: UploadFile = File(...),
    visibility: Literal[
        "department",
        "restricted",
        "internal",
    ] = Form("department"),
    allowed_department_ids: str = Form(
        "",
        description="指定部门可见时填写，多个部门使用英文逗号分隔，例如 Sales,HR",
    ),
    session: Session = Depends(get_db_session),
):
    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="文件名不能为空",
        )

    content = await file.read()
    await file.close()

    try:
        request = create_document_index_request(
            filename=file.filename,
            content_type=file.content_type,
            content=content,
            upload_dir=settings.upload_dir,
            max_size_mb=settings.max_upload_size_mb,
            tenant_id=current_user.tenant_id,
            department_id=current_user.department_id,
            owner_id=current_user.user_id,
            uploader_role=current_user.role,
            visibility=visibility,
            allowed_department_ids=[
                item.strip()
                for item in allowed_department_ids.split(",")
                if item.strip()
            ],
            session=session,
        )
    except DuplicateDocumentError as error:
        raise HTTPException(
            status_code=409,
            detail={
            "message": str(error),
            "document_id": error.document_id,
        },
        ) from error
    except UnsupportedDocumentTypeError as error:
        raise HTTPException(
            status_code=415,
            detail=str(error),
        ) from error
    except DocumentTooLargeError as error:
        raise HTTPException(
            status_code=413,
            detail=str(error),
        ) from error
    except InvalidDocumentPermissionError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error

    _wake_document_index_outbox_dispatcher()

    return DocumentUploadResponse(
        document_id=request.document.document_id,
        version_id=getattr(getattr(request, "version", None), "version_id", None),
        version_number=getattr(
            getattr(request, "version", None), "version_number", None
        ),
        job_id=request.job.job_id,
        filename=request.document.filename,
        content_type=request.document.content_type,
        size=request.document.size,
        status="processing",
        chunk_count=0,
        department_id=request.document.department_id,
        visibility=request.document.visibility,
        allowed_department_ids=request.allowed_department_ids,
    )


@router.post(
    "/{document_id}/versions",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document_version(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    file: UploadFile = File(...),
    session: Session = Depends(get_db_session),
):
    """上传既有逻辑文档的新版本；ACL 继承，旧 current 继续在线服务。"""

    if not file.filename:
        raise HTTPException(status_code=400, detail="文件名不能为空")
    content = await file.read()
    await file.close()

    try:
        request = create_document_version_index_request(
            document_id=str(document_id),
            filename=file.filename,
            content_type=file.content_type,
            content=content,
            upload_dir=settings.upload_dir,
            max_size_mb=settings.max_upload_size_mb,
            tenant_id=current_user.tenant_id,
            manager_department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
            session=session,
        )
    except DocumentVersionUploadNotAllowedError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DuplicateDocumentVersionError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "version_id": error.version_id},
        ) from error
    except UnsupportedDocumentTypeError as error:
        raise HTTPException(status_code=415, detail=str(error)) from error
    except DocumentTooLargeError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error

    _wake_document_index_outbox_dispatcher()

    return DocumentUploadResponse(
        document_id=request.document.document_id,
        version_id=request.version.version_id,
        version_number=request.version.version_number,
        job_id=request.job.job_id,
        filename=request.version.filename,
        content_type=request.version.content_type,
        size=request.version.size,
        status="processing",
        chunk_count=0,
        department_id=request.document.department_id,
        visibility=request.document.visibility,
        allowed_department_ids=request.allowed_department_ids,
    )


@router.get(
    "/{document_id}/versions",
    response_model=DocumentVersionListResponse,
)
def list_document_versions_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    session: Session = Depends(get_db_session),
) -> DocumentVersionListResponse:
    try:
        return get_document_version_history(
            session,
            document_id=str(document_id),
            tenant_id=current_user.tenant_id,
            department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
        )
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get(
    "/{document_id}/index-status",
    response_model=DocumentIndexJobResponse,
)
def get_document_index_status_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    session: Session = Depends(get_db_session),
) -> DocumentIndexJobResponse:
    """查询一份可管理文档最新索引任务的阶段、进度和失败原因。"""

    try:
        job = get_latest_document_index_job_status(
            session,
            document_id=str(document_id),
            tenant_id=current_user.tenant_id,
            department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
        )
    except DocumentIndexJobNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error

    return DocumentIndexJobResponse.model_validate(job)


@router.post(
    "/{document_id}/versions/{version_id}/retry-index",
    response_model=DocumentIndexJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_document_version_index_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    version_id: UUID,
    session: Session = Depends(get_db_session),
) -> DocumentIndexJobResponse:
    """重新投递一个失败的新版本，保留当前 active 版本在线。"""

    try:
        job = create_document_version_index_retry(
            session,
            document_id=str(document_id),
            version_id=str(version_id),
            tenant_id=current_user.tenant_id,
            department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
        )
    except DocumentIndexJobNotFoundError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DocumentIndexRetryNotAllowedError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error

    session.commit()
    _wake_document_index_outbox_dispatcher()

    return DocumentIndexJobResponse.model_validate(job)


@router.post(
    "/{document_id}/retry-index",
    response_model=DocumentIndexJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_document_index_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    session: Session = Depends(get_db_session),
) -> DocumentIndexJobResponse:
    """为失败文档重新创建并投递一次完整索引任务。"""

    try:
        job = create_document_index_retry(
            session,
            document_id=str(document_id),
            tenant_id=current_user.tenant_id,
            department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
        )
    except DocumentIndexJobNotFoundError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DocumentIndexRetryNotAllowedError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error

    session.commit()
    _wake_document_index_outbox_dispatcher()

    return DocumentIndexJobResponse.model_validate(job)


@router.post(
    "/{document_id}/cancel-index",
    response_model=DocumentIndexJobResponse,
)
def cancel_document_index_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    session: Session = Depends(get_db_session),
) -> DocumentIndexJobResponse:
    """取消当前索引任务；Worker 会在下一个安全检查点停止。"""

    try:
        job = cancel_document_index_job(
            session,
            document_id=str(document_id),
            tenant_id=current_user.tenant_id,
            department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
        )
        session.commit()
    except DocumentIndexJobNotFoundError as error:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    except InvalidIndexJobStateError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error

    if job.celery_task_id:
        try:
            # 运行中任务不强杀进程，改由 Worker 的协作式检查安全退出。
            celery_app.control.revoke(
                job.celery_task_id,
                terminate=False,
            )
        except Exception:
            # 即使 Broker 广播失败，已提交的数据库取消标记仍可阻止任务完成。
            pass

    return DocumentIndexJobResponse.model_validate(job)

@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
)
def delete_document_endpoint(
    current_user: Annotated[
        UserRecord,
        Depends(
            require_roles(
                "tenant_admin",
                "knowledge_admin",
                "department_admin",
            )
        ),
    ],
    document_id: UUID,
    session: Session = Depends(get_db_session),
) -> DocumentDeleteResponse:
    """删除当前租户的文档及其全部向量。"""

    try:
        return remove_document(
            session,
            document_id=str(document_id),
            tenant_id=current_user.tenant_id,
            department_id=(
                current_user.department_id
                if current_user.role == "department_admin"
                else None
            ),
            upload_dir=settings.upload_dir,
        )
    except DocumentNotFoundError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error),
        ) from error
