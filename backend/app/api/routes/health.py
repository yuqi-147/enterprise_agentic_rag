from fastapi import APIRouter

router = APIRouter(tags=["系统状态"])


@router.get("/health")
async def health():
    return {"status": "ok"}