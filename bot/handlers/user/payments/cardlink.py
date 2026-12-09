import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery
from aiogram.fsm.context import FSMContext

from bot.utils.text import escape_html, safe_edit_or_send
from bot.handlers.user.payments.base import finalize_payment_ui

logger = logging.getLogger(__name__)

router = Router()


@router.callback_query(F.data == 'pay_cardlink')
async def pay_cardlink_select_tariff(callback: CallbackQuery):
    """Выбор тарифа для оплаты через Cardlink (новый ключ)."""
    from database.requests import get_all_tariffs
    from bot.keyboards.user import tariff_select_kb
    from bot.keyboards.admin import home_only_kb

    tariffs = get_all_tariffs(include_hidden=False)
    rub_tariffs = [t for t in tariffs if t.get('price_rub') and t['price_rub'] >= 10]
    if not rub_tariffs:
        await safe_edit_or_send(
            callback.message,
            '🔗 <b>Оплата Cardlink</b>\n\n😔 Нет тарифов с ценой в рублях (от 10 ₽).\nОбратитесь к администратору.',
            reply_markup=home_only_kb()
        )
        await callback.answer()
        return
    await safe_edit_or_send(
        callback.message,
        '🔗 <b>Оплата Cardlink (Карта/СБП)</b>\n\nВыберите тариф:\n\n'
        '<i>Оплата банковской картой или СБП через сервис Cardlink.</i>',
        reply_markup=tariff_select_kb(rub_tariffs, is_cardlink=True)
    )
    await callback.answer()


@router.callback_query(F.data.startswith('cardlink_pay:'))
async def cardlink_pay_create(callback: CallbackQuery):
    """Создаёт счёт Cardlink для нового ключа и отправляет QR-фото."""
    from database.requests import (
        get_tariff_by_id, get_user_internal_id, create_pending_order_from_tariff,
        save_cardlink_bill_id, is_maintenance_mode, cancel_pending_order,
    )
    from bot.services.billing import create_cardlink_payment
    from bot.keyboards.user import cardlink_qr_kb
    from bot.keyboards.admin import home_only_kb

    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Оплата временно приостановлена.', show_alert=True)
        return

    tariff_id = int(callback.data.split(':')[1])
    tariff = get_tariff_by_id(tariff_id)
    if not tariff:
        await callback.answer('❌ Тариф не найден', show_alert=True)
        return
    user_id = get_user_internal_id(callback.from_user.id)
    if not user_id:
        await callback.answer('❌ Пользователь не найден', show_alert=True)
        return
    from bot.services.billing import get_discounted_tariff
    tariff = get_discounted_tariff(user_id, tariff)
    price_rub = float(tariff.get('price_rub') or 0)
    if price_rub < 10:
        await callback.answer('❌ Минимальная сумма для Cardlink — 10 ₽', show_alert=True)
        return
    (_, order_id) = create_pending_order_from_tariff(
        user_id=user_id, tariff=tariff, payment_type='cardlink', vpn_key_id=None
    )
    await safe_edit_or_send(callback.message, '⏳ Создаём ссылку на оплату...')
    try:
        bot_info = await callback.bot.get_me()
        bot_name = bot_info.username
        description = f"Покупка «{tariff['name']}» — {tariff['duration_days']} дней"
        result = await create_cardlink_payment(
            amount_rub=price_rub, order_id=order_id, description=description, bot_name=bot_name
        )
        save_cardlink_bill_id(order_id, result['cardlink_bill_id'])
        qr_image_data = result.get('qr_image_data')
        qr_url = result.get('qr_url', '')
        if not qr_image_data or not qr_url:
            await safe_edit_or_send(
                callback.message,
                '❌ Cardlink не вернул данные для оплаты. Попробуйте позже.',
                reply_markup=home_only_kb()
            )
            return
        text = (
            f"🔗 <b>Оплата Cardlink</b>\n\n"
            f"💳 <b>Тариф:</b> {escape_html(tariff['name'])}\n"
            f"💰 <b>Сумма:</b> {int(price_rub)} ₽\n"
            f"⏳ <b>Срок:</b> {tariff['duration_days']} дней\n\n"
            f"Отсканируйте QR-код банковским приложением или перейдите по "
            f"<a href=\"{qr_url}\">ссылке на оплату</a>.\n\n"
            f"<i>После оплаты нажмите «✅ Я оплатил» — или просто вернитесь "
            f"в бот по ссылке после оплаты, проверка запустится автоматически.</i>"
        )
        from aiogram.types import BufferedInputFile
        photo = BufferedInputFile(qr_image_data, filename='cardlink.png')
        await safe_edit_or_send(
            callback.message,
            text,
            photo=photo,
            reply_markup=cardlink_qr_kb(order_id, back_callback='pay_cardlink', qr_url=qr_url),
            force_new=True
        )
    except (ValueError, RuntimeError) as e:
        cancel_pending_order(order_id)
        logger.error(f'Ошибка создания Cardlink-счёта: {e}')
        await safe_edit_or_send(
            callback.message,
            f'❌ <b>Ошибка создания платежа</b>\n\n<i>{escape_html(str(e))}</i>\n\nПопробуйте другой способ оплаты.',
            reply_markup=home_only_kb()
        )
    await callback.answer()


@router.callback_query(F.data.startswith('renew_cardlink_tariff:'))
async def renew_cardlink_select_tariff(callback: CallbackQuery):
    """Выбор тарифа для оплаты Cardlink при продлении ключа."""
    from database.requests import get_key_details_for_user
    from bot.keyboards.user import renew_tariff_select_kb
    from bot.utils.groups import get_tariffs_for_renewal

    key_id = int(callback.data.split(':')[1])
    key = get_key_details_for_user(key_id, callback.from_user.id)
    if not key:
        await callback.answer('❌ Ключ не найден', show_alert=True)
        return
    tariffs = get_tariffs_for_renewal(key.get('tariff_id', 0))
    rub_tariffs = [t for t in tariffs if t.get('price_rub') and t['price_rub'] >= 10]
    if not rub_tariffs:
        await callback.answer('😔 Нет тарифов с ценой в рублях (от 10 ₽)', show_alert=True)
        return
    await safe_edit_or_send(
        callback.message,
        f"🔗 <b>Оплата Cardlink (Карта/СБП)</b>\n\n🔑 Ключ: <b>{escape_html(key['display_name'])}</b>\n\nВыберите тариф для продления:",
        reply_markup=renew_tariff_select_kb(rub_tariffs, key_id, is_cardlink=True)
    )
    await callback.answer()


@router.callback_query(F.data.startswith('renew_pay_cardlink:'))
async def renew_cardlink_create(callback: CallbackQuery):
    """Создаёт счёт Cardlink для продления ключа."""
    from database.requests import (
        get_tariff_by_id, get_user_internal_id, create_pending_order_from_tariff,
        save_cardlink_bill_id, get_key_details_for_user, is_maintenance_mode, cancel_pending_order,
    )
    from bot.services.billing import create_cardlink_payment
    from bot.keyboards.user import cardlink_qr_kb
    from bot.keyboards.admin import home_only_kb

    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Продление временно приостановлено.', show_alert=True)
        return

    parts = callback.data.split(':')
    key_id = int(parts[1])
    tariff_id = int(parts[2])
    tariff = get_tariff_by_id(tariff_id)
    key = get_key_details_for_user(key_id, callback.from_user.id)
    if not tariff or not key:
        await callback.answer('❌ Ошибка тарифа или ключа', show_alert=True)
        return
    user_id = get_user_internal_id(callback.from_user.id)
    if not user_id:
        await callback.answer('❌ Пользователь не найден', show_alert=True)
        return
    from bot.services.billing import get_discounted_tariff
    tariff = get_discounted_tariff(user_id, tariff)
    price_rub = float(tariff.get('price_rub') or 0)
    if price_rub < 10:
        await callback.answer('❌ Минимальная сумма для Cardlink — 10 ₽', show_alert=True)
        return
    (_, order_id) = create_pending_order_from_tariff(
        user_id=user_id, tariff=tariff, payment_type='cardlink', vpn_key_id=key_id
    )
    await safe_edit_or_send(callback.message, '⏳ Создаём ссылку на оплату...')
    try:
        bot_info = await callback.bot.get_me()
        bot_name = bot_info.username
        description = f"Продление Ключа «{key['display_name']}»: «{tariff['name']}» ({tariff['duration_days']} дн.)"
        result = await create_cardlink_payment(
            amount_rub=price_rub, order_id=order_id, description=description, bot_name=bot_name
        )
        save_cardlink_bill_id(order_id, result['cardlink_bill_id'])
        qr_image_data = result.get('qr_image_data')
        qr_url = result.get('qr_url', '')
        if not qr_image_data or not qr_url:
            await safe_edit_or_send(
                callback.message,
                '❌ Cardlink не вернул данные для оплаты. Попробуйте позже.',
                reply_markup=home_only_kb()
            )
            return
        text = (
            f"🔗 <b>Оплата Cardlink</b>\n\n"
            f"🔑 <b>Ключ:</b> {escape_html(key['display_name'])}\n"
            f"💳 <b>Тариф:</b> {escape_html(tariff['name'])}\n"
            f"💰 <b>Сумма:</b> {int(price_rub)} ₽\n"
            f"⏳ <b>Продление:</b> +{tariff['duration_days']} дней\n\n"
            f"Отсканируйте QR-код банковским приложением или перейдите по "
            f"<a href=\"{qr_url}\">ссылке на оплату</a>.\n\n"
            f"<i>После оплаты нажмите «✅ Я оплатил» — или просто вернитесь "
            f"в бот по ссылке после оплаты, проверка запустится автоматически.</i>"
        )
        from aiogram.types import BufferedInputFile
        photo = BufferedInputFile(qr_image_data, filename='cardlink.png')
        await safe_edit_or_send(
            callback.message,
            text,
            photo=photo,
            reply_markup=cardlink_qr_kb(order_id, back_callback=f'renew_cardlink_tariff:{key_id}', qr_url=qr_url),
            force_new=True
        )
    except (ValueError, RuntimeError) as e:
        cancel_pending_order(order_id)
        logger.error(f'Ошибка Cardlink (продление): {e}')
        await safe_edit_or_send(
            callback.message,
            f'❌ <b>Ошибка создания платежа</b>\n\n<i>{escape_html(str(e))}</i>',
            reply_markup=home_only_kb()
        )
    await callback.answer()


@router.callback_query(F.data.startswith('check_cardlink:'))
async def check_cardlink_payment(callback: CallbackQuery, state: FSMContext):
    """
    Проверяет статус Cardlink-платежа по нажатию «✅ Я оплатил».

    При успехе — делегирует обработку в complete_payment_flow().
    """
    await _run_cardlink_check(
        callback.message, state,
        order_id=callback.data.split(':', 1)[1],
        telegram_id=callback.from_user.id,
        callback=callback,
    )


async def _run_cardlink_check(message, state: FSMContext, order_id: str,
                              telegram_id: int, callback: CallbackQuery = None) -> None:
    """
    Общая логика проверки Cardlink-платежа.

    Используется как хендлером «✅ Я оплатил» (с callback), так и deep-link
    переходом по cl_Success / cl_Fail / cl_Result (без callback).
    """
    import time
    from database.requests import (
        find_order_by_order_id, is_order_fulfilled, update_payment_type,
        get_user_internal_id, cancel_pending_order,
    )
    from bot.services.billing import check_cardlink_payment_status, complete_payment_flow
    from bot.keyboards.admin import home_only_kb

    order = find_order_by_order_id(order_id)
    current_uid = get_user_internal_id(telegram_id)
    if not order or not current_uid or order.get('user_id') != current_uid:
        if callback:
            await callback.answer('❌ Ордер не найден', show_alert=True)
        else:
            await safe_edit_or_send(message, '❌ Ордер не найден', reply_markup=home_only_kb())
        return

    if is_order_fulfilled(order_id):
        await finalize_payment_ui(
            message, state,
            '✅ Оплата уже была обработана ранее.',
            order, user_id=telegram_id
        )
        if callback:
            await callback.answer()
        return

    bill_id = order.get('cardlink_bill_id')
    if not bill_id:
        if callback:
            await callback.answer('⚠️ Нет данных о платеже. Попробуйте чуть позже.', show_alert=True)
        else:
            await safe_edit_or_send(
                message,
                '⚠️ Нет данных о платеже. Попробуйте чуть позже.',
                reply_markup=home_only_kb()
            )
        return

    # Защита от частых запросов (не чаще 1 раза в 10 секунд)
    state_data = await state.get_data()
    last_check_key = f'cardlink_last_check_{order_id}'
    last_check = state_data.get(last_check_key, 0)
    now = time.time()
    elapsed = now - last_check
    if last_check and elapsed < 10:
        wait = int(10 - elapsed)
        if callback:
            await callback.answer(
                f'⏳ Подождите {wait} сек. перед повторной проверкой.',
                show_alert=True
            )
        return
    await state.update_data({last_check_key: now})

    if callback:
        await callback.answer('🔍 Проверяем платёж...')
    try:
        status = await check_cardlink_payment_status(bill_id)
    except Exception as e:
        logger.error(f'Ошибка проверки статуса Cardlink {order_id}: {e}')
        await safe_edit_or_send(
            message,
            '❌ Не удалось проверить статус платежа. Попробуйте позже.',
            reply_markup=home_only_kb(), force_new=True
        )
        return

    if status == 'succeeded':
        update_payment_type(order_id, 'cardlink')
        try:
            await message.delete()
        except Exception:
            pass
        await complete_payment_flow(
            order_id=order_id,
            message=message,
            state=state,
            telegram_id=telegram_id,
            payment_type='cardlink',
            referral_amount=0
        )
    elif status == 'canceled':
        cancel_pending_order(order_id)
        await safe_edit_or_send(
            message,
            '❌ <b>Платёж отменён</b>\n\nПохоже, платёж был отменён.\nПопробуйте снова выбрать тариф.',
            reply_markup=home_only_kb(), force_new=True
        )
    else:
        await safe_edit_or_send(
            message,
            '⏳ <b>Платёж ещё не поступил</b>\n\nОплатите по ссылке и нажмите «✅ Я оплатил» снова.',
            reply_markup=message.reply_markup,
        )
