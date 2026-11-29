"""Глобальная блокировка забаненных пользователей (кнопки старых сообщений, оплаты)."""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update

_ALLOWED_COMMANDS = ('/start', '/help')


class BanMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = data.get('event_from_user')
        if not isinstance(event, Update) or user is None:
            return await handler(event, data)

        from config import ADMIN_IDS
        if user.id in ADMIN_IDS:
            return await handler(event, data)

        from database.requests import is_user_banned
        if not is_user_banned(user.id):
            return await handler(event, data)

        if event.message:
            text = (event.message.text or '').strip()
            command = text.split(maxsplit=1)[0].split('@')[0] if text else ''
            # /start и /help показывают сообщение о блокировке; уже списанный платёж обрабатываем
            if event.message.successful_payment or command in _ALLOWED_COMMANDS:
                return await handler(event, data)
            return None
        if event.callback_query:
            try:
                await event.callback_query.answer('⛔ Доступ ограничен', show_alert=True)
            except Exception:
                pass
            return None
        if event.pre_checkout_query:
            await event.pre_checkout_query.answer(ok=False, error_message='Доступ ограничен')
            return None
        return await handler(event, data)
