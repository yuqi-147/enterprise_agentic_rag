from fastapi import APIRouter

from app.api.routes.documents import router as documents_router
from app.api.routes.knowledge import router as knowledge_router
from app.api.routes.chat import router as chat_router
from app.api.routes.auth import router as auth_router
from app.api.routes.users import router as users_router
from app.api.routes.conversations import router as conversations_router

api_router = APIRouter()

api_router.include_router(documents_router)
api_router.include_router(knowledge_router)
api_router.include_router(chat_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(conversations_router)
