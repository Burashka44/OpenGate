import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, InlineKeyboardButton
from bot.utils.text import safe_edit_or_send

logger = logging.getLogger(__name__)

router = Router()


@router.callback_query(F.data == 'buy_key')
async def buy_key_handler(callback: CallbackQuery):
    """Страница «Купить ключ» с условиями и способами оплаты."""
    from database.requests import (
        is_crypto_configured, is_stars_enabled, is_cards_enabled,
        is_yookassa_qr_configured, is_wata_configured, is_platega_configured,
        is_cardlink_configured, is_cryptobot_configured, is_heleket_configured,
        is_demo_payment_enabled, is_maintenance_mode,
        get_user_internal_id, get_user_balance, release_user_pending_holds,
    )
    from bot.utils.page_renderer import render_page
    from bot.keyboards.admin import home_only_kb

    telegram_id = callback.from_user.id

    # Режим обслуживания: продажи на паузе
    if is_maintenance_mode():
        await safe_edit_or_send(
            callback.message,
            '🚧 <b>Технические работы</b>\n\nПродажи временно приостановлены.\nПопробуйте позже.',
            reply_markup=home_only_kb()
        )
        await callback.answer()
        return

    crypto_configured = is_crypto_configured()
    stars_enabled = is_stars_enabled()
    cards_enabled = is_cards_enabled()
    yookassa_qr = is_yookassa_qr_configured()
    wata_enabled = is_wata_configured()
    platega_enabled = is_platega_configured()
    cardlink_enabled = is_cardlink_configured()
    cryptobot_enabled = is_cryptobot_configured()
    heleket_enabled = is_heleket_configured()
    demo_enabled = is_demo_payment_enabled()

    user_id = get_user_internal_id(telegram_id)
    if user_id:
        release_user_pending_holds(user_id)
    has_balance = bool(user_id and get_user_balance(user_id) > 0)

    # Проверка: хотя бы один способ оплаты настроен (или есть баланс)
    if not any([
        crypto_configured, stars_enabled, cards_enabled, yookassa_qr,
        wata_enabled, platega_enabled, cardlink_enabled, cryptobot_enabled,
        heleket_enabled, demo_enabled, has_balance,
    ]):
        await safe_edit_or_send(
            callback.message,
            '💳 <b>Купить ключ</b>\n\n😔 К сожалению, сейчас оплата недоступна.\n\nПопробуйте позже или обратитесь в поддержку.',
            reply_markup=home_only_kb()
        )
        await callback.answer()
        return

    # Контекст для system-кнопок оплаты (ордер создаётся в момент выбора тарифа, без пустых сирот)
    context = {
        'order_id': None,
        'telegram_id': telegram_id,
    }
    extra_buttons = None
    if cryptobot_enabled or heleket_enabled:
        extra_buttons = [[InlineKeyboardButton(text='💎 Пополнить баланс', callback_data='topup_menu')]]

    await render_page(
        callback,
        page_key='prepayment',
        context=context,
        append_buttons=extra_buttons,
    )
    await callback.answer()