"""
Ссылка на сообщение для хранения в FSM.

Message-объект не сериализуется в JSON (RedisStorage), поэтому в state.update_data
кладём message_ref(msg), а перед редактированием восстанавливаем message_from_ref(bot, ref).
"""
from datetime import datetime
from typing import Any, Dict, Optional

from aiogram import Bot
from aiogram.types import Animation, Chat, Document, Message, PhotoSize, Video

_MEDIA = ('photo', 'video', 'animation', 'document')


def message_ref(msg: Optional[Message]) -> Optional[Dict[str, Any]]:
    if msg is None:
        return None
    media = next((m for m in _MEDIA if getattr(msg, m, None)), None)
    return {'chat_id': msg.chat.id, 'message_id': msg.message_id, 'media': media}


def message_from_ref(bot: Bot, ref: Any) -> Optional[Message]:
    """Минимальный Message (chat_id + message_id + тип медиа) для edit/answer/delete."""
    if ref is None or isinstance(ref, Message):
        return ref
    media = ref.get('media')
    stub = dict(file_id='-', file_unique_id='-')
    extra: Dict[str, Any] = {}
    if media == 'photo':
        extra['photo'] = [PhotoSize(width=1, height=1, **stub)]
    elif media == 'video':
        extra['video'] = Video(width=1, height=1, duration=0, **stub)
    elif media == 'animation':
        extra['animation'] = Animation(width=1, height=1, duration=0, **stub)
    elif media == 'document':
        extra['document'] = Document(**stub)
    return Message(
        message_id=int(ref['message_id']),
        date=datetime.now(),
        chat=Chat(id=int(ref['chat_id']), type='private'),
        **extra,
    ).as_(bot)
