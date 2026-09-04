"""为本地目录和 MinIO 提供同一份文档对象存储接口。"""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator
from urllib.parse import quote, unquote, urlparse

from minio import Minio

from app.core.config import Settings, get_settings


class ObjectStorageError(RuntimeError):
    """对象存储不可用或对象 URI 不合法。"""


def build_document_object_key(
    *,
    tenant_id: str,
    document_id: str,
    version_id: str,
    suffix: str,
) -> str:
    """生成不含用户文件名的稳定对象 Key，避免路径穿越与重名。"""

    safe_tenant = quote(tenant_id, safe="-_.")
    return (
        f"tenants/{safe_tenant}/documents/{document_id}/"
        f"versions/{version_id}/original{suffix.lower()}"
    )


def build_document_asset_object_key(
    *,
    tenant_id: str,
    document_id: str,
    version_id: str,
    asset_id: str,
    suffix: str,
) -> str:
    safe_tenant = quote(tenant_id, safe="-_.")
    return (
        f"tenants/{safe_tenant}/documents/{document_id}/versions/{version_id}/"
        f"assets/{asset_id}{suffix.lower()}"
    )


class ObjectStorage:
    """所有实现返回可持久化到数据库的 storage_uri。"""

    def put_bytes(
        self,
        *,
        object_key: str,
        content: bytes,
        content_type: str | None,
    ) -> str:
        raise NotImplementedError

    def read_bytes(self, storage_uri: str) -> bytes:
        raise NotImplementedError

    def delete(self, storage_uri: str) -> None:
        raise NotImplementedError


class LocalObjectStorage(ObjectStorage):
    """本地开发兼容实现；对象 Key 始终限制在 upload_dir 中。"""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def _path_for_key(self, object_key: str) -> Path:
        path = (self._root / object_key).resolve()
        if self._root not in path.parents:
            raise ObjectStorageError("对象 Key 不安全")
        return path

    def _path_for_uri(self, storage_uri: str) -> Path:
        parsed = urlparse(storage_uri)
        if parsed.scheme != "local":
            raise ObjectStorageError("本地存储不支持该 URI")
        key = unquote(parsed.netloc + parsed.path).lstrip("/")
        return self._path_for_key(key)

    def put_bytes(
        self,
        *,
        object_key: str,
        content: bytes,
        content_type: str | None,
    ) -> str:
        path = self._path_for_key(object_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return f"local://{quote(object_key, safe='/')}"

    def read_bytes(self, storage_uri: str) -> bytes:
        return self._path_for_uri(storage_uri).read_bytes()

    def delete(self, storage_uri: str) -> None:
        path = self._path_for_uri(storage_uri)
        if path.exists():
            path.unlink()


class MinioObjectStorage(ObjectStorage):
    """S3 兼容 MinIO 存储实现。"""

    def __init__(self, settings: Settings) -> None:
        if not (
            settings.object_storage_access_key
            and settings.object_storage_secret_key
        ):
            raise ObjectStorageError("MinIO 访问凭据未配置")
        self._bucket = settings.object_storage_bucket
        self._client = Minio(
            settings.object_storage_endpoint,
            access_key=settings.object_storage_access_key,
            secret_key=settings.object_storage_secret_key,
            secure=settings.object_storage_secure,
        )

    def _ensure_bucket(self) -> None:
        if not self._client.bucket_exists(self._bucket):
            self._client.make_bucket(self._bucket)

    def _key_for_uri(self, storage_uri: str) -> str:
        parsed = urlparse(storage_uri)
        if parsed.scheme != "s3" or parsed.netloc != self._bucket:
            raise ObjectStorageError("MinIO URI 的 bucket 不匹配")
        key = unquote(parsed.path.lstrip("/"))
        if not key:
            raise ObjectStorageError("MinIO URI 缺少对象 Key")
        return key

    def put_bytes(
        self,
        *,
        object_key: str,
        content: bytes,
        content_type: str | None,
    ) -> str:
        self._ensure_bucket()
        self._client.put_object(
            self._bucket,
            object_key,
            BytesIO(content),
            length=len(content),
            content_type=content_type or "application/octet-stream",
        )
        return f"s3://{self._bucket}/{quote(object_key, safe='/')}"

    def read_bytes(self, storage_uri: str) -> bytes:
        response = self._client.get_object(
            self._bucket,
            self._key_for_uri(storage_uri),
        )
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def delete(self, storage_uri: str) -> None:
        self._client.remove_object(
            self._bucket,
            self._key_for_uri(storage_uri),
        )


@lru_cache
def get_object_storage() -> ObjectStorage:
    settings = get_settings()
    if settings.object_storage_backend == "minio":
        return MinioObjectStorage(settings)
    return LocalObjectStorage(settings.upload_dir)


def get_object_storage_for_upload_dir(upload_dir: Path) -> ObjectStorage:
    """测试和本地运行可指定上传根目录；MinIO 始终使用全局配置。"""

    if get_settings().object_storage_backend == "minio":
        return get_object_storage()
    return LocalObjectStorage(upload_dir)


@contextmanager
def materialize_object(
    *,
    storage_uri: str | None,
    legacy_filename: str,
    upload_dir: Path,
    storage: ObjectStorage | None = None,
) -> Iterator[Path]:
    """将对象转为解析器可消费的临时本地文件，并兼容历史本地文件。"""

    if storage_uri is None:
        root = upload_dir.resolve()
        legacy_path = (root / legacy_filename).resolve()
        if legacy_path.parent != root:
            raise ObjectStorageError("历史文档存储路径不安全")
        yield legacy_path
        return

    suffix = Path(urlparse(storage_uri).path).suffix
    with TemporaryDirectory(prefix="enterprise-rag-") as directory:
        path = Path(directory) / f"source{suffix}"
        object_storage = storage or get_object_storage_for_upload_dir(upload_dir)
        path.write_bytes(object_storage.read_bytes(storage_uri))
        yield path
