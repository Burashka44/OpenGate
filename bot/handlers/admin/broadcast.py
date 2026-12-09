"""
Обработчики раздела «Рассылка» в админ-панели.

Функционал:
- Рассылка сообщений всем пользователям с фильтрами
- Настройка автоуведомлений об истечении ключей
"""
import json
import asyncio
import logging
from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramRetryAfter, TelegramForbiddenError, TelegramBadRequest

from config import ADMIN_IDS
from database.requests import (
    get_setting, set_setting,
    get_users_for_broadcast, count_users_for_broadcast
)
from bot.states.admin_states import AdminStates
from bot.utils.admin import is_admin
from bot.keyboards.admin import (
    broadcast_main_kb, broadcast_confirm_kb,
    broadcast_notifications_kb, broadcast_back_kb,
    broadcast_notify_back_kb, home_only_kb,
    BROADCAST_FILTERS
)

logger = logging.getLogger(__name__)

from bot.utils.text import safe_edit_or_send

router = Router()


# ============================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================================




def get_broadcast_message() -> dict | None:
    """
    Получает сохранённое сообщение для рассылки.
    
    Returns:
        Словарь с ключами 'text' и 'photo_file_id' или None
    """
    msg_json = get_setting('broadcast_message')
    if msg_json:
        try:
            return json.loads(msg_json)
        except json.JSONDecodeError:
            return None
    return None


def save_broadcast_message(text: str, photo_file_id: str | None = None) -> None:
    """Сохраняет сообщение для рассылки."""
    data = {'text': text, 'photo_file_id': photo_file_id}
    set_setting('broadcast_message', json.dumps(data, ensure_ascii=False))


def is_broadcast_in_progress() -> bool:
    """Проверяет, идёт ли рассылка сейчас."""
    return get_setting('broadcast_in_progress', '0') == '1'


def set_broadcast_in_progress(value: bool) -> None:
    """Устанавливает флаг рассылки."""
    set_setting('broadcast_in_progress', '1' if value else '0')


# ============================================================================
# ГЛАВНЫЙ ЭКРАН РАССЫЛКИ
# ============================================================================

@router.callback_query(F.data == "admin_broadcast")
async def show_broadcast_menu(callback: CallbackQuery, state: FSMContext):
    """Показывает главный экран раздела рассылки."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    await state.set_state(AdminStates.broadcast_menu)
    
    # Получаем данные для отображения
    msg_data = get_broadcast_message()
    has_message = msg_data is not None and msg_data.get('text')
    
    current_filter = get_setting('broadcast_filter', 'all')
    in_progress = is_broadcast_in_progress()
    user_count = count_users_for_broadcast(current_filter)
    
    text = (
        "📢 <b>Рассылка</b>\n\n"
        "Отправьте сообщение всем пользователям бота.\n\n"
        "1️⃣ Отредактируйте сообщение\n"
        "2️⃣ Выберите фильтр получателей\n"
        "3️⃣ Нажмите «Начать рассылку»"
    )
    
    await safe_edit_or_send(callback.message, 
        text,
        reply_markup=broadcast_main_kb(has_message, current_filter, in_progress, user_count)
    )
    await callback.answer()


@router.callback_query(F.data == "noop")
async def noop_callback(callback: CallbackQuery):
    """Пустой обработчик для разделителя."""
    if not is_admin(callback.from_user.id):
        await callback.answer()
        return
    await callback.answer()


# ============================================================================
# РЕДАКТИРОВАНИЕ СООБЩЕНИЯ
# ============================================================================

@router.callback_query(F.data == "broadcast_edit_message")
async def broadcast_edit_message(callback: CallbackQuery, state: FSMContext):
    """Начинает редактирование сообщения для рассылки."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    await state.set_state(AdminStates.broadcast_waiting_message)
    
    text = (
        "✉️ <b>Редактирование сообщения</b>\n\n"
        "Отправьте мне сообщение, которое хотите разослать.\n\n"
        "Можно отправить:\n"
        "• Текст (с форматированием)\n"
        "• Фото с подписью\n\n"
        "💡 Сообщение будет отправлено пользователям в точности как вы его прислали."
    )
    
    await safe_edit_or_send(callback.message, 
        text,
        reply_markup=broadcast_back_kb()
    )
    await callback.answer()


@router.message(AdminStates.broadcast_waiting_message)
async def broadcast_save_message(message: Message, state: FSMContext):
    """Сохраняет сообщение для рассылки."""
    if not is_admin(message.from_user.id):
        return
    
    from bot.utils.text import get_message_text_for_storage, safe_edit_or_send
    
    text = None
    photo_file_id = None
    
    if message.photo:
        photo_file_id = message.photo[-1].file_id
        text = get_message_text_for_storage(message, 'html')
    elif message.text:
        text = get_message_text_for_storage(message, 'html')
    else:
        await safe_edit_or_send(message,
            "❌ Поддерживаются только текст или фото с подписью.",
            reply_markup=broadcast_back_kb()
        )
        return
    
    save_broadcast_message(text, photo_file_id)
    
    await safe_edit_or_send(message,
        "✅ <b>Сообщение сохранено!</b>\n\n"
        "Теперь можете посмотреть превью или начать рассылку."
    )
    
    # Возвращаемся в меню рассылки
    await state.set_state(AdminStates.broadcast_menu)
    
    msg_data = get_broadcast_message()
    has_message = msg_data is not None
    current_filter = get_setting('broadcast_filter', 'all')
    in_progress = is_broadcast_in_progress()
    user_count = count_users_for_broadcast(current_filter)
    
    text = (
        "📢 <b>Рассылка</b>\n\n"
        "Отправьте сообщение всем пользователям бота.\n\n"
        "1️⃣ Отредактируйте сообщение\n"
        "2️⃣ Выберите фильтр получателей\n"
        "3️⃣ Нажмите «Начать рассылку»"
    )
    
    await safe_edit_or_send(message,
        text,
        reply_markup=broadcast_main_kb(has_message, current_filter, in_progress, user_count),
        force_new=True
    )


# ============================================================================
# ПРЕВЬЮ СООБЩЕНИЯ
# ============================================================================

@router.callback_query(F.data == "broadcast_preview")
async def broadcast_preview(callback: CallbackQuery):
    """Показывает превью сообщения для рассылки."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    msg_data = get_broadcast_message()
    
    if not msg_data or not msg_data.get('text'):
        await callback.answer("❌ Сообщение не задано", show_alert=True)
        return
    
    await callback.answer("📤 Отправляю превью...")
    
    # Отправляем превью как отдельное сообщение
    if msg_data.get('photo_file_id'):
        await safe_edit_or_send(callback.message,
            photo=msg_data['photo_file_id'],
            text=msg_data.get('text', ''),
            force_new=True
        )
    else:
        await safe_edit_or_send(callback.message,
            text=msg_data['text'],
            force_new=True
        )


# ============================================================================
# ФИЛЬТРЫ
# ============================================================================

@router.callback_query(F.data.startswith("broadcast_filter:"))
async def broadcast_set_filter(callback: CallbackQuery):
    """Устанавливает фильтр получателей."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    filter_key = callback.data.split(":")[1]
    
    if filter_key not in BROADCAST_FILTERS:
        await callback.answer("❌ Неизвестный фильтр", show_alert=True)
        return
    
    set_setting('broadcast_filter', filter_key)
    
    # Обновляем экран
    msg_data = get_broadcast_message()
    has_message = msg_data is not None and msg_data.get('text')
    in_progress = is_broadcast_in_progress()
    user_count = count_users_for_broadcast(filter_key)
    
    text = (
        "📢 <b>Рассылка</b>\n\n"
        "Отправьте сообщение всем пользователям бота.\n\n"
        "1️⃣ Отредактируйте сообщение\n"
        "2️⃣ Выберите фильтр получателей\n"
        "3️⃣ Нажмите «Начать рассылку»"
    )
    
    await safe_edit_or_send(callback.message, 
        text,
        reply_markup=broadcast_main_kb(has_message, filter_key, in_progress, user_count)
    )
    await callback.answer(f"Фильтр: {BROADCAST_FILTERS[filter_key]}")


# ============================================================================
# ЗАПУСК РАССЫЛКИ
# ============================================================================

@router.callback_query(F.data == "broadcast_start")
async def broadcast_start(callback: CallbackQuery):
    """Показывает подтверждение рассылки."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    # Проверяем, не идёт ли уже рассылка
    if is_broadcast_in_progress():
        await callback.answer("⏳ Рассылка уже идёт!", show_alert=True)
        return
    
    # Проверяем наличие сообщения
    msg_data = get_broadcast_message()
    if not msg_data or not msg_data.get('text'):
        await callback.answer("❌ Сначала задайте сообщение!", show_alert=True)
        return
    
    current_filter = get_setting('broadcast_filter', 'all')
    user_count = count_users_for_broadcast(current_filter)
    
    if user_count == 0:
        await callback.answer("❌ Нет пользователей для рассылки!", show_alert=True)
        return
    
    filter_name = BROADCAST_FILTERS.get(current_filter, 'Все')
    
    text = (
        "🚀 <b>Подтверждение рассылки</b>\n\n"
        f"<b>Фильтр:</b> {filter_name}\n"
        f"<b>Получателей:</b> {user_count} чел.\n\n"
        "Начать рассылку?"
    )
    
    await safe_edit_or_send(callback.message, 
        text,
        reply_markup=broadcast_confirm_kb(user_count)
    )
    await callback.answer()


_active_broadcast_task: asyncio.Task | None = None


def _broadcast_cancel_kb():
    from aiogram.types import InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🛑 Остановить рассылку", callback_data="broadcast_cancel"))
    return b.as_markup()


@router.callback_query(F.data == "broadcast_in_progress")
async def broadcast_in_progress_callback(callback: CallbackQuery):
    """Уведомление о том, что рассылка уже идёт."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    await callback.answer("⏳ Рассылка уже идёт, дождитесь завершения или остановите её", show_alert=True)


@router.callback_query(F.data == "broadcast_cancel")
async def broadcast_cancel_callback(callback: CallbackQuery):
    """Отменяет активную фоновую рассылку."""
    global _active_broadcast_task
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    if _active_broadcast_task and not _active_broadcast_task.done():
        _active_broadcast_task.cancel()
        await callback.answer("🛑 Остановка рассылки...", show_alert=True)
    else:
        set_broadcast_in_progress(False)
        await callback.answer("ℹ️ Активной рассылки нет", show_alert=True)


@router.callback_query(F.data == "broadcast_confirm")
async def broadcast_confirm(callback: CallbackQuery, bot: Bot):
    """Запускает рассылку в фоновой задаче без блокировки других апдейтов администратора."""
    global _active_broadcast_task
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return

    if is_broadcast_in_progress() or (_active_broadcast_task and not _active_broadcast_task.done()):
        await callback.answer("⏳ Рассылка уже идёт!", show_alert=True)
        return

    msg_data = get_broadcast_message()
    if not msg_data:
        await callback.answer("❌ Сообщение не задано!", show_alert=True)
        return

    current_filter = get_setting('broadcast_filter', 'all')
    user_ids = get_users_for_broadcast(current_filter)

    if not user_ids:
        await callback.answer("❌ Нет получателей!", show_alert=True)
        return

    set_broadcast_in_progress(True)
    total = len(user_ids)

    status_msg = await safe_edit_or_send(
        callback.message,
        f"📤 <b>Рассылка запущена</b>\n\n"
        f"Отправлено: 0/{total}\n"
        f"🚫 Заблокировали бота: 0\n"
        f"⚠️ Ошибки: 0",
        reply_markup=_broadcast_cancel_kb(),
    ) or callback.message
    await callback.answer("📤 Рассылка запущена в фоне")

    text = msg_data.get('text', '')
    photo_file_id = msg_data.get('photo_file_id')

    async def _send(chat_id: int) -> None:
        if photo_file_id:
            await bot.send_photo(chat_id=chat_id, photo=photo_file_id, caption=text, parse_mode='HTML')
        else:
            await bot.send_message(chat_id=chat_id, text=text, parse_mode='HTML')

    async def _runner() -> None:
        global _active_broadcast_task
        sent = 0
        blocked = 0
        errors = 0
        cancelled = False
        try:
            for i, user_id in enumerate(user_ids):
                for attempt in range(3):
                    try:
                        await _send(user_id)
                        sent += 1
                    except TelegramRetryAfter as e:
                        if attempt < 2:
                            await asyncio.sleep(float(e.retry_after or 5) + 1)
                            continue
                        errors += 1
                    except TelegramForbiddenError:
                        blocked += 1
                    except TelegramBadRequest as e:
                        logger.warning(f"Ошибка отправки {user_id}: {e}")
                        errors += 1
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        logger.error(f"Неожиданная ошибка отправки {user_id}: {e}")
                        errors += 1
                    break

                if (i + 1) % 10 == 0 or (i + 1) == total:
                    try:
                        await safe_edit_or_send(
                            status_msg,
                            f"📤 <b>Рассылка в процессе...</b>\n\n"
                            f"Отправлено: {sent}/{total}\n"
                            f"🚫 Заблокировали бота: {blocked}\n"
                            f"⚠️ Ошибки: {errors}",
                            reply_markup=_broadcast_cancel_kb(),
                        )
                    except Exception:
                        pass

                await asyncio.sleep(0.08)
        except asyncio.CancelledError:
            cancelled = True
            logger.info(f"Рассылка остановлена администратором ({sent}/{total})")
        finally:
            set_broadcast_in_progress(False)
            _active_broadcast_task = None

        header = "🛑 <b>Рассылка остановлена</b>" if cancelled else "✅ <b>Рассылка завершена!</b>"
        try:
            await safe_edit_or_send(
                status_msg,
                f"{header}\n\n"
                f"📤 Отправлено: {sent}/{total}\n"
                f"🚫 Заблокировали бота: {blocked}\n"
                f"⚠️ Ошибки: {errors}",
                reply_markup=home_only_kb(),
            )
        except Exception:
            pass

    _active_broadcast_task = asyncio.create_task(_runner())


# ============================================================================
# НАСТРОЙКИ АВТОУВЕДОМЛЕНИЙ
# ============================================================================

@router.callback_query(F.data == "broadcast_notifications")
async def broadcast_notifications(callback: CallbackQuery, state: FSMContext):
    """Показывает настройки автоуведомлений."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    await state.clear()
    
    days = int(get_setting('notification_days', '3'))
    
    text = (
        "⏰ <b>Автоуведомления</b>\n\n"
        "Бот автоматически напоминает пользователям об истечении VPN-ключей.\n\n"
        f"📅 Уведомлять за <b>{days}</b> дней до истечения\n"
        "📝 Текст уведомления настраивается отдельно"
    )
    
    await safe_edit_or_send(callback.message, 
        text,
        reply_markup=broadcast_notifications_kb(days)
    )
    await callback.answer()


@router.callback_query(F.data == "broadcast_notify_days")
async def broadcast_notify_days(callback: CallbackQuery, state: FSMContext):
    """Начинает ввод количества дней."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    await state.set_state(AdminStates.broadcast_waiting_notify_days)
    
    current_days = get_setting('notification_days', '3')
    
    text = (
        "📅 <b>За сколько дней уведомлять?</b>\n\n"
        f"Текущее значение: <b>{current_days}</b> дней\n\n"
        "Введите число от 1 до 30:"
    )
    
    await safe_edit_or_send(callback.message, 
        text,
        reply_markup=broadcast_notify_back_kb()
    )
    await callback.answer()


@router.message(AdminStates.broadcast_waiting_notify_days)
async def broadcast_save_notify_days(message: Message, state: FSMContext):
    """Сохраняет количество дней для уведомления."""
    if not is_admin(message.from_user.id):
        return
    
    if not message.text or not message.text.isdigit():
        await safe_edit_or_send(message,
            "❌ Введите число!",
            reply_markup=broadcast_notify_back_kb()
        )
        return
    
    days = int(message.text)
    if not 1 <= days <= 30:
        await safe_edit_or_send(message,
            "❌ Число должно быть от 1 до 30!",
            reply_markup=broadcast_notify_back_kb()
        )
        return
    
    set_setting('notification_days', str(days))
    
    await safe_edit_or_send(message,
        f"✅ Теперь уведомления будут отправляться за <b>{days}</b> дней до истечения."
    )
    
    # Возвращаемся в настройки уведомлений
    await state.set_state(AdminStates.broadcast_menu)
    
    text = (
        "⏰ <b>Автоуведомления</b>\n\n"
        "Бот автоматически напоминает пользователям об истечении VPN-ключей.\n\n"
        f"📅 Уведомлять за <b>{days}</b> дней до истечения\n"
        "📝 Текст уведомления настраивается отдельно"
    )
    
    await safe_edit_or_send(message,
        text,
        reply_markup=broadcast_notifications_kb(days),
        force_new=True
    )


@router.callback_query(F.data == "broadcast_notify_text")
async def broadcast_notify_text(callback: CallbackQuery, state: FSMContext):
    """Показывает/редактирует текст уведомления через универсальный редактор."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ запрещён", show_alert=True)
        return
    
    from bot.handlers.admin.message_editor import show_message_editor
    
    await show_message_editor(
        callback.message, state,
        key='notification_text',
        back_callback='broadcast_notifications',
        help_text=(
            "📝 <b>Справка: Текст уведомления об истечении</b>\n\n"
            "Переменные:\n"
            "• <code>%дней%</code> — количество дней до истечения\n"
            "• <code>%имяключа%</code> — имя ключа"
        ),
        allowed_types=['text', 'photo'],
    )
    await callback.answer()

