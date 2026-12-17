"""Har bir xabar va tugma bosilishida ishlaydi (handler'lardan OLDIN):
1) bloklangan foydalanuvchini to'xtatadi — barcha buyruq va tugmalar uchun bir xil;
2) oxirgi faollik vaqti, username va ismni yangilaydi (statistika uchun)."""
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from database import admin_repo
from services.admin_service import is_blocked
from utils.logger import get_logger

logger = get_logger(__name__)

BLOCKED_TEXT = "⛔ Sizning botdan foydalanishingiz administrator tomonidan cheklangan."


class AccessMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)

        if await is_blocked(user.id):
            if isinstance(event, CallbackQuery):
                await event.answer(BLOCKED_TEXT, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(BLOCKED_TEXT)
            return None  # handler chaqirilmaydi

        try:
            await admin_repo.touch_user(user.id, user.username or "", user.full_name or "")
        except Exception as e:  # statistika xatosi botni to'xtatmasin
            logger.warning(f"Faollikni yozib bo'lmadi ({user.id}): {e}")
        return await handler(event, data)
