"""Сброс протухших FSM-состояний (залипание сценариев)."""
from __future__ import annotations

import time
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.fsm.context import FSMContext
from aiogram.types import TelegramObject, Update

try:
    from config import FSM_STATE_TTL_SECONDS
except Exception:
    FSM_STATE_TTL_SECONDS = 1800


def _registered_commands(router) -> set:
    """Имена команд из Command-фильтров всего дерева роутеров."""
    from aiogram.filters import Command

    names: set = set()
    for handler in router.message.handlers:
        for flt in handler.filters or ():
            if isinstance(flt.callback, Command):
                names.update(c.lower() for c in flt.callback.commands if isinstance(c, str))
    for sub in router.sub_routers:
        names |= _registered_commands(sub)
    return names


def _command_name(text: str) -> str:
    if not text.startswith("/"):
        return ""
    return text[1:].split(maxsplit=1)[0].split("@", 1)[0].lower() if len(text) > 1 else ""


class FsmTtlMiddleware(BaseMiddleware):
    _commands: set | None = None

    """
    - протухшее состояние сбрасывается;
    - любая /команда выводит из текущего сценария (иначе текстовые хендлеры
      состояний сохраняют её как ввод);
    - callback, который никто не обработал (кнопка из сброшенного сценария
      или после рестарта), получает ответ вместо вечного спиннера.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        state: FSMContext | None = data.get("state")
        expired = False
        if state is not None and await state.get_state():
            message = event.message if isinstance(event, Update) else None
            command = _command_name((message.text or "") if message else "")
            if command and self._commands is None and data.get("dispatcher") is not None:
                self._commands = _registered_commands(data["dispatcher"])
            is_command = bool(command) and command in (self._commands or ())
            raw = await state.get_data()
            started = raw.get("_fsm_started_at")
            now = time.time()
            ttl = max(60, int(FSM_STATE_TTL_SECONDS or 1800))
            if is_command or (started is not None and now - float(started) > ttl):
                expired = started is not None and now - float(started) > ttl
                await state.clear()
                # StateFilter читает raw_state, вычисленный до middleware
                data["raw_state"] = None
            elif started is None:
                await state.update_data(_fsm_started_at=now)

        result = await handler(event, data)

        cb = event.callback_query if isinstance(event, Update) else None
        if result is UNHANDLED and cb is not None:
            try:
                await cb.answer(
                    "⏱ Сессия истекла. Начните заново." if expired
                    else "Кнопка устарела. Откройте меню заново.",
                    show_alert=expired,
                )
            except Exception:
                pass
        return result
