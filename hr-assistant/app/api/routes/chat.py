from fastapi import APIRouter, Depends

from app.core.security import require_assistant_secret
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.intent_service import detect_intent
from app.services.reply_service import build_reply

router = APIRouter(prefix="/v1", tags=["chat"], dependencies=[Depends(require_assistant_secret)])


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest) -> ChatResponse:
    intent = detect_intent(body.message)
    return ChatResponse(reply=build_reply(intent), intent=intent)
