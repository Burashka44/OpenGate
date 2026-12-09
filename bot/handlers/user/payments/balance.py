import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, LabeledPrice, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.context import FSMContext
from bot.utils.text import escape_html, safe_edit_or_send
from bot.handlers.user.payments.base import _format_price_compact, _is_cards_via_yookassa_direct

logger = logging.getLogger(__name__)

router = Router()

async def _show_balance_payment_screen(callback: CallbackQuery, state: FSMContext, tariff_id: int, user_internal_id: int, key_id: int=None):
    """
    Показать экран оплаты с учётом баланса по ТЗ.
    
    Вызывается по кнопке «💎 Использовать баланс».
    
    Расчёт:
        balance_to_deduct = min(balance, price)
        remaining_cents = price - balance_to_deduct
    
    Сохраняет в FSM state: balance_to_deduct, tariff_price_cents, tariff_id, key_id
    """
    from database.requests import get_tariff_by_id, get_user_balance, is_cards_enabled, is_yookassa_qr_configured
    from bot.keyboards.user import balance_payment_kb
    tariff = get_tariff_by_id(tariff_id)
    if not tariff:
        await callback.answer('❌ Тариф не найден', show_alert=True)
        return
    from bot.services.billing import get_discounted_tariff
    tariff = get_discounted_tariff(user_internal_id, tariff)
    tariff_price_cents = int(tariff.get('price_rub', 0) * 100)
    if tariff_price_cents <= 0:
        await callback.answer('❌ Ошибка: цена тарифа не задана', show_alert=True)
        return
    balance_cents = get_user_balance(user_internal_id)
    balance_to_deduct = min(balance_cents, tariff_price_cents)
    remaining_cents = max(0, tariff_price_cents - balance_to_deduct)
    await state.update_data(balance_to_deduct=balance_to_deduct, tariff_price_cents=tariff_price_cents, tariff_id=tariff_id, key_id=key_id)
    price_str = _format_price_compact(tariff_price_cents)
    balance_str = _format_price_compact(balance_cents)
    deduct_str = _format_price_compact(balance_to_deduct)
    remaining_str = _format_price_compact(remaining_cents)
    text = f"💳 <b>Оплата тарифа «{escape_html(tariff['name'])}»</b>\n\n💰 Сумма: {price_str}\n💎 Ваш баланс: {balance_str}\n\n✅ С баланса будет списано: {deduct_str}\n💳 К оплате: {remaining_str}"
    cards_enabled = is_cards_enabled()
    yookassa_qr_enabled = is_yookassa_qr_configured()
    cards_via_yookassa_direct = _is_cards_via_yookassa_direct()
    available_methods = []
    if yookassa_qr_enabled:
        available_methods.append('qr')
    if cards_enabled:
        if cards_via_yookassa_direct:
            available_methods.append('card')
        elif remaining_cents >= 10000:
            available_methods.append('card')
    if remaining_cents > 0 and (not available_methods):
        text += '\n\n💡 <b>Для доплаты этой суммы нет подходящего способа оплаты.</b>\nПоднакопите ещё немного на реферальном балансе\nили оплатите тариф без использования баланса.'
    await safe_edit_or_send(callback.message, text, reply_markup=balance_payment_kb(tariff_id=tariff_id, key_id=key_id, balance_cents=balance_cents, tariff_price_cents=tariff_price_cents, balance_to_deduct=balance_to_deduct, remaining_cents=remaining_cents, cards_enabled=cards_enabled, yookassa_qr_enabled=yookassa_qr_enabled, cards_via_yookassa_direct=cards_via_yookassa_direct))
    await callback.answer()

@router.callback_query(F.data == 'pay_use_balance')
async def pay_use_balance_buy_handler(callback: CallbackQuery, state: FSMContext):
    """Выбор тарифа для оплаты с баланса (новый ключ)."""
    from database.requests import (
        get_all_tariffs, get_user_internal_id, get_user_balance,
        is_maintenance_mode, release_user_pending_holds,
    )
    from bot.keyboards.user import tariff_select_kb
    from bot.keyboards.admin import home_only_kb
    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Оплата временно приостановлена.', show_alert=True)
        return
    telegram_id = callback.from_user.id
    user_id = get_user_internal_id(telegram_id)
    if user_id:
        release_user_pending_holds(user_id)
    balance_cents = get_user_balance(user_id) if user_id else 0
    if balance_cents <= 0:
        await callback.answer('❌ Недостаточно средств на балансе', show_alert=True)
        return
    tariffs = get_all_tariffs(include_hidden=False)
    rub_tariffs = [t for t in tariffs if t.get('price_rub') and t['price_rub'] > 0]
    if not rub_tariffs:
        await safe_edit_or_send(callback.message, '💎 <b>Оплата с баланса</b>\n\n😔 Нет доступных тарифов с ценой в рублях.', reply_markup=home_only_kb())
        await callback.answer()
        return
    await safe_edit_or_send(callback.message, f'💎 <b>Оплата с баланса</b>\n\nВаш баланс: <b>{_format_price_compact(balance_cents)}</b>\n\nВыберите тариф:', reply_markup=tariff_select_kb(rub_tariffs, back_callback='buy_key', is_balance=True))
    await callback.answer()

@router.callback_query(F.data.startswith('pay_use_balance:'))
async def pay_use_balance_renew_handler(callback: CallbackQuery, state: FSMContext):
    """
    Обработка кнопки «Использовать баланс» для продления.
    Callback: pay_use_balance:{key_id}
    """
    from database.requests import (
        get_user_internal_id, get_key_details_for_user, get_user_balance,
        is_maintenance_mode, release_user_pending_holds,
    )
    from bot.keyboards.user import renew_tariff_select_kb
    from bot.keyboards.admin import home_only_kb
    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Продление временно приостановлено.', show_alert=True)
        return
    key_id = int(callback.data.split(':')[1])
    telegram_id = callback.from_user.id
    user_id = get_user_internal_id(telegram_id)
    key = get_key_details_for_user(key_id, telegram_id)
    if not key:
        await callback.answer('❌ Ключ не найден', show_alert=True)
        return
    if user_id:
        release_user_pending_holds(user_id)
    balance_cents = get_user_balance(user_id) if user_id else 0
    if balance_cents <= 0:
        await callback.answer('❌ Недостаточно средств на балансе', show_alert=True)
        return
    from bot.utils.groups import get_tariffs_for_renewal
    tariffs = get_tariffs_for_renewal(key.get('tariff_id', 0))
    rub_tariffs = [t for t in tariffs if t.get('price_rub') and t['price_rub'] > 0]
    if not rub_tariffs:
        await safe_edit_or_send(callback.message, '💎 <b>Оплата с баланса</b>\n\n😔 Нет доступных тарифов с ценой в рублях.', reply_markup=home_only_kb())
        await callback.answer()
        return
    await safe_edit_or_send(callback.message, f"💎 <b>Оплата с баланса</b>\n\n🔑 Ключ: <b>{escape_html(key['display_name'])}</b>\nВаш баланс: <b>{_format_price_compact(balance_cents)}</b>\n\nВыберите тариф:", reply_markup=renew_tariff_select_kb(rub_tariffs, key_id, is_balance=True))
    await callback.answer()

def _resolve_owned_key_id(key_id, telegram_id):
    """Проверяет ownership; возвращает int key_id или None. False = чужой/несуществующий."""
    from database.requests import get_key_details_for_user
    if not key_id:
        return None
    try:
        key_id = int(key_id)
    except (TypeError, ValueError):
        return False
    owned = get_key_details_for_user(key_id, telegram_id)
    if not owned:
        return False
    return int(owned['id'])


def _tariff_allowed_for_renew(key: dict, tariff_id: int) -> bool:
    from bot.utils.groups import get_tariffs_for_renewal
    allowed = {int(t['id']) for t in get_tariffs_for_renewal(key.get('tariff_id', 0) or 0)}
    return int(tariff_id) in allowed


@router.callback_query(F.data.startswith('balance_pay:'))
async def balance_pay_handler(callback: CallbackQuery, state: FSMContext):
    """
    Показ экрана оплаты с балансом после выбора тарифа.
    Callback: balance_pay:{tariff_id} или balance_pay:{tariff_id}:{key_id}
    """
    from database.requests import get_user_internal_id, get_tariff_by_id, get_key_details_for_user
    parts = callback.data.split(':')
    tariff_id = int(parts[1])
    raw_key_id = int(parts[2]) if len(parts) > 2 and parts[2] != '0' else None
    user_id = get_user_internal_id(callback.from_user.id)
    if not user_id:
        await callback.answer('❌ Ошибка пользователя', show_alert=True)
        return
    tariff = get_tariff_by_id(tariff_id)
    if not tariff:
        await callback.answer('❌ Тариф не найден', show_alert=True)
        return
    key_id = None
    if raw_key_id:
        key = get_key_details_for_user(raw_key_id, callback.from_user.id)
        if not key:
            await callback.answer('❌ Ключ не найден', show_alert=True)
            return
        if not _tariff_allowed_for_renew(key, tariff_id):
            await callback.answer('❌ Тариф недоступен для этого ключа', show_alert=True)
            return
        key_id = int(key['id'])
    await _show_balance_payment_screen(callback, state, tariff_id, user_id, key_id=key_id)

@router.callback_query(F.data.startswith('pay_with_balance:'))
async def pay_with_balance_handler(callback: CallbackQuery, state: FSMContext):
    """
    Полная оплата с баланса (когда remaining_cents == 0).
    Порядок: pending → deduct → complete → grant → fulfilled.
    """
    from database.requests import (
        get_user_balance, deduct_from_balance, get_tariff_by_id,
        get_or_create_user, create_initial_vpn_key, extend_vpn_key,
        create_pending_order_from_tariff, complete_order, update_payment_key_id,
        add_to_balance, mark_order_fulfilled, consume_user_discount,
        get_key_details_for_user, get_vpn_key_by_id, delete_vpn_key, set_key_tariff,
        is_maintenance_mode, set_key_panel_sync_pending, find_order_by_order_id,
    )
    from database.connection import get_db
    from bot.services.billing import get_discounted_tariff
    from bot.services.user_locks import user_locks
    from bot.services.vpn_api import push_key_to_panel, restore_traffic_limit_in_db
    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Оплата временно приостановлена.', show_alert=True)
        return
    data = await state.get_data()
    parts = callback.data.split(':')
    # На кнопке тариф и ключ. Данные из старого сообщения не подменяют эту кнопку.
    tariff_id = int(parts[1]) if len(parts) > 1 and parts[1] else data.get('tariff_id')
    key_id = int(parts[2]) if len(parts) > 2 and parts[2] else data.get('key_id')
    if not tariff_id:
        await callback.answer('❌ Ошибка: тариф не определён', show_alert=True)
        return
    telegram_id = callback.from_user.id
    owned = _resolve_owned_key_id(key_id, telegram_id)
    if owned is False:
        await callback.answer('❌ Ключ не найден', show_alert=True)
        return
    key_id = owned
    (user, _) = get_or_create_user(telegram_id, callback.from_user.username)
    user_internal_id = user['id']
    tariff = get_tariff_by_id(tariff_id)
    if not tariff:
        await callback.answer('❌ Тариф не найден', show_alert=True)
        return
    if key_id:
        key = get_key_details_for_user(key_id, telegram_id)
        if not key or not _tariff_allowed_for_renew(key, tariff_id):
            await callback.answer('❌ Тариф недоступен для этого ключа', show_alert=True)
            return
    tariff = get_discounted_tariff(user_internal_id, tariff)
    tariff_price_cents = int(tariff.get('price_rub', 0) * 100)
    days = tariff['duration_days']
    new_key_id = None
    order_id = None
    actual_deduct = 0
    from database.db_payments import has_recent_balance_payment
    async with user_locks[user_internal_id]:
        if has_recent_balance_payment(user_internal_id, tariff_id, key_id):
            await callback.answer('✅ Эта оплата уже прошла', show_alert=True)
            return
        current_balance = get_user_balance(user_internal_id)
        if current_balance < tariff_price_cents:
            await callback.answer('❌ Недостаточно средств на балансе', show_alert=True)
            return
        actual_deduct = min(current_balance, tariff_price_cents)
        (_, order_id) = create_pending_order_from_tariff(
            user_id=user_internal_id, tariff=tariff,
            payment_type='balance', vpn_key_id=key_id,
        )
        deducted = False
        prev_expires = None
        granted = False
        try:
            if not deduct_from_balance(user_internal_id, actual_deduct):
                await callback.answer('❌ Не удалось списать средства с баланса', show_alert=True)
                return
            deducted = True
            if not complete_order(order_id):
                add_to_balance(user_internal_id, actual_deduct)
                logger.warning('complete_order не обновил статус для balance order %s', order_id)
                await callback.answer('❌ Ошибка завершения оплаты. Средства возвращены на баланс.', show_alert=True)
                return
            if key_id:
                prev = get_vpn_key_by_id(key_id)
                prev_expires = prev.get('expires_at') if prev else None
                if not extend_vpn_key(key_id, days):
                    raise RuntimeError(f'extend_vpn_key({key_id}) failed')
                set_key_tariff(key_id, tariff_id)
                restore_traffic_limit_in_db(key_id)
                granted = True
                logger.info(f'Ключ {key_id} продлён на {days} дней за баланс {actual_deduct} коп')
            else:
                traffic_limit_bytes = (tariff.get('traffic_limit_gb', 0) or 0) * 1024 ** 3
                new_key_id = create_initial_vpn_key(
                    user_internal_id, tariff_id, days, traffic_limit=traffic_limit_bytes,
                )
                update_payment_key_id(order_id, new_key_id)
                granted = True
                logger.info(
                    f'Создан черновик ключа {new_key_id} для user {user_internal_id} '
                    f'за баланс {actual_deduct} коп'
                )
            consume_user_discount(user_internal_id)
            mark_order_fulfilled(order_id)
        except Exception:
            logger.exception('Ошибка выдачи ключа при оплате балансом, order=%s', order_id)
            if deducted:
                add_to_balance(user_internal_id, actual_deduct)
            if key_id and prev_expires:
                with get_db() as conn:
                    conn.execute(
                        "UPDATE vpn_keys SET expires_at = ? WHERE id = ?",
                        (prev_expires, key_id)
                    )
            if new_key_id and not key_id:
                try:
                    delete_vpn_key(new_key_id)
                except Exception:
                    logger.exception('Не удалось удалить draft key %s после rollback', new_key_id)
            # Ордер уже paid — помечаем fulfilled, иначе retry выдаст дни после refund.
            try:
                mark_order_fulfilled(order_id)
            except Exception:
                pass
            await callback.answer('❌ Ошибка выдачи ключа. Средства возвращены на баланс.', show_alert=True)
            return

    # Панель — вне lock (не блокируем баланс при таймауте панели)
    if key_id and granted:
        try:
            pushed = await push_key_to_panel(key_id, reset_traffic=True)
            if not pushed:
                set_key_panel_sync_pending(key_id, True, reset_traffic=True)
        except Exception as e:
            set_key_panel_sync_pending(key_id, True, reset_traffic=True)
            logger.warning(f'balance renew panel sync key={key_id}: {e}')

    if granted and order_id:
        try:
            from bot.services.alerts import send_payment_alert
            full_order = find_order_by_order_id(order_id)
            if full_order:
                await send_payment_alert(callback.bot, full_order)
        except Exception as alert_err:
            logger.debug(f'balance payment alert {order_id}: {alert_err}')

    await state.update_data(balance_to_deduct=0)

    def format_price_compact(cents: int) -> str:
        if cents >= 10000:
            return f'{cents // 100} ₽'
        else:
            return f'{cents / 100:.2f} ₽'.replace('.', ',')
    price_str = format_price_compact(actual_deduct)

    if key_id:
        await safe_edit_or_send(callback.message, f'✅ <b>Оплата успешно завершена!</b>\n\nС вашего баланса списано {price_str}\nКлюч продлён на {days} дн.', reply_markup=InlineKeyboardBuilder().row(InlineKeyboardButton(text='🈴 На главную', callback_data='start')).as_markup())
    else:
        from bot.handlers.user.payments.base import finalize_payment_ui
        order = {'order_id': order_id, 'vpn_key_id': new_key_id, 'tariff_id': tariff_id}
        await finalize_payment_ui(callback.message, state, f'✅ <b>Оплата успешно завершена!</b>\n\nС вашего баланса списано {price_str}', order, user_id=telegram_id)
    await callback.answer()

@router.callback_query(F.data.startswith('pay_card_balance:'))
async def pay_card_balance_handler(callback: CallbackQuery, state: FSMContext):
    """
    Частичная оплата: баланс + карта.
    
    Берёт данные из FSM state: balance_to_deduct, remaining_cents, tariff_id, key_id
    Создаёт инвойс на remaining_cents (не на полную цену тарифа!)
    """
    from aiogram.types import LabeledPrice
    from database.requests import (
        get_tariff_by_id, get_user_internal_id, get_user_balance,
        create_pending_order_from_tariff, get_setting, get_key_details_for_user,
        is_maintenance_mode, find_order_by_order_id,
    )
    from bot.services.billing import get_discounted_tariff
    from aiogram.exceptions import TelegramBadRequest
    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Оплата временно приостановлена.', show_alert=True)
        return
    data = await state.get_data()
    balance_to_deduct = data.get('balance_to_deduct', 0)
    tariff_price_cents = data.get('tariff_price_cents', 0)
    tariff_id = data.get('tariff_id')
    key_id = data.get('key_id')
    parts = callback.data.split(':')
    if not tariff_id:
        tariff_id = int(parts[1]) if len(parts) > 1 else None
    if not key_id:
        key_id = int(parts[2]) if len(parts) > 2 and parts[2] != '0' else None
    if not tariff_id:
        await callback.answer('❌ Ошибка: тариф не определён', show_alert=True)
        return
    telegram_id = callback.from_user.id
    owned = _resolve_owned_key_id(key_id, telegram_id)
    if owned is False:
        await callback.answer('❌ Ключ не найден', show_alert=True)
        return
    key_id = owned
    tariff = get_tariff_by_id(tariff_id)
    if not tariff:
        await callback.answer('❌ Тариф не найден', show_alert=True)
        return
    provider_token = get_setting('cards_provider_token', '')
    if not provider_token:
        await callback.answer('❌ Провайдер платежей не настроен', show_alert=True)
        return
    user_id = get_user_internal_id(telegram_id)
    if not user_id:
        await callback.answer('❌ Ошибка пользователя', show_alert=True)
        return
    if key_id:
        key = get_key_details_for_user(key_id, telegram_id)
        if not key or not _tariff_allowed_for_renew(key, tariff_id):
            await callback.answer('❌ Тариф недоступен для этого ключа', show_alert=True)
            return
    tariff = get_discounted_tariff(user_id, tariff)
    tariff_price_cents = int(round(float(tariff.get('price_rub', 0) or 0) * 100))
    balance_cents = get_user_balance(user_id)
    balance_to_deduct = min(balance_cents, tariff_price_cents)
    (_, order_id) = create_pending_order_from_tariff(
        user_id=user_id, tariff=tariff, payment_type='cards', vpn_key_id=key_id,
        balance_to_deduct=balance_to_deduct,
    )
    order_row = find_order_by_order_id(order_id) or {}
    remaining_cents = int(order_row.get('amount_cents') or max(0, tariff_price_cents - balance_to_deduct))
    actual_reserved = int(order_row.get('balance_to_deduct') or 0)
    await state.update_data(balance_to_deduct=actual_reserved, tariff_price_cents=tariff_price_cents, tariff_id=tariff_id, key_id=key_id, remaining_cents=remaining_cents)
    price_rub = remaining_cents / 100
    price_kopecks = remaining_cents
    
    import json
    provider_data = {
        "receipt": {
            "customer": {
                "email": f"user_{order_id}@t.me"
            },
            "items": [
                {
                    "description": f"Доплата за «{tariff['name']}»",
                    "quantity": "1.00",
                    "amount": {
                        "value": f"{price_rub:.2f}",
                        "currency": "RUB"
                    },
                    "vat_code": int(get_setting('yookassa_vat_code', '1') or 1),
                    "payment_mode": "full_prepayment",
                    "payment_subject": "service"
                }
            ]
        }
    }

    try:
        bot_info = await callback.bot.get_me()
        bot_name = bot_info.first_name
        back_cb = f'key_renew:{key_id}' if key_id else 'buy_key'
        await callback.message.answer_invoice(title=bot_name, description=f"Оплата тарифа «{tariff['name']}» ({tariff['duration_days']} дн.).", payload=f'vpn_key:{order_id}', provider_token=provider_token, currency='RUB', prices=[LabeledPrice(label=f"Тариф {tariff['name']}", amount=price_kopecks)], provider_data=json.dumps(provider_data), reply_markup=InlineKeyboardBuilder().row(InlineKeyboardButton(text=f'💳 Оплатить {price_rub:.2f} ₽', pay=True)).row(InlineKeyboardButton(text='❌ Отмена', callback_data=back_cb)).as_markup())
    except TelegramBadRequest as e:
        if 'CURRENCY_TOTAL_AMOUNT_INVALID' in str(e):
            logger.warning(f"Ошибка платежа (CARDS): Неправильная сумма. Тариф: ID {tariff['id']}")
            await callback.answer('❌ Ошибка платежной системы. Сумма тарифа меньше допустимого лимита.', show_alert=True)
            return
        logger.exception('Ошибка при отправке инвойса картой.')
        await callback.answer('❌ Ошибка при создании счёта. Попробуйте позже.', show_alert=True)
        return
    await callback.message.delete()
    await callback.answer()

@router.callback_query(F.data.startswith('pay_qr_balance:'))
async def pay_qr_balance_handler(callback: CallbackQuery, state: FSMContext):
    """
    Частичная оплата: баланс + QR (СБП).
    
    Берёт данные из FSM state: balance_to_deduct, remaining_cents, tariff_id, key_id
    Создаёт инвойс на remaining_cents / 100 рублей (ЮKassa принимает рубли)
    """
    from database.requests import (
        get_tariff_by_id, get_user_internal_id, get_user_balance,
        create_pending_order_from_tariff, save_yookassa_payment_id, get_key_details_for_user,
        is_maintenance_mode, find_order_by_order_id, cancel_pending_order,
    )
    from bot.services.billing import create_yookassa_qr_payment, get_discounted_tariff
    from bot.keyboards.user import yookassa_qr_kb
    from bot.keyboards.admin import home_only_kb
    from aiogram.types import BufferedInputFile
    if is_maintenance_mode():
        await callback.answer('🚧 Технические работы. Оплата временно приостановлена.', show_alert=True)
        return
    data = await state.get_data()
    balance_to_deduct = data.get('balance_to_deduct', 0)
    tariff_price_cents = data.get('tariff_price_cents', 0)
    tariff_id = data.get('tariff_id')
    key_id = data.get('key_id')
    parts = callback.data.split(':')
    if not tariff_id:
        tariff_id = int(parts[1]) if len(parts) > 1 else None
    if not key_id:
        key_id = int(parts[2]) if len(parts) > 2 and parts[2] != '0' else None
    if not tariff_id:
        await callback.answer('❌ Ошибка: тариф не определён', show_alert=True)
        return
    telegram_id = callback.from_user.id
    owned = _resolve_owned_key_id(key_id, telegram_id)
    if owned is False:
        await callback.answer('❌ Ключ не найден', show_alert=True)
        return
    key_id = owned
    tariff = get_tariff_by_id(tariff_id)
    if not tariff:
        await callback.answer('❌ Тариф не найден', show_alert=True)
        return
    user_id = get_user_internal_id(telegram_id)
    if not user_id:
        await callback.answer('❌ Пользователь не найден', show_alert=True)
        return
    if key_id:
        key = get_key_details_for_user(key_id, telegram_id)
        if not key or not _tariff_allowed_for_renew(key, tariff_id):
            await callback.answer('❌ Тариф недоступен для этого ключа', show_alert=True)
            return
    tariff = get_discounted_tariff(user_id, tariff)
    tariff_price_cents = int(round(float(tariff.get('price_rub', 0) or 0) * 100))
    balance_cents = get_user_balance(user_id)
    balance_to_deduct = min(balance_cents, tariff_price_cents)
    (_, order_id) = create_pending_order_from_tariff(
        user_id=user_id, tariff=tariff, payment_type='yookassa_qr', vpn_key_id=key_id,
        balance_to_deduct=balance_to_deduct,
    )
    order_row = find_order_by_order_id(order_id) or {}
    remaining_cents = int(order_row.get('amount_cents') or max(0, tariff_price_cents - balance_to_deduct))
    actual_reserved = int(order_row.get('balance_to_deduct') or 0)
    remaining_rub = remaining_cents / 100
    await state.update_data(balance_to_deduct=actual_reserved, tariff_price_cents=tariff_price_cents, tariff_id=tariff_id, key_id=key_id, remaining_cents=remaining_cents)
    await safe_edit_or_send(callback.message, '⏳ Создаём QR-код для оплаты...')
    try:
        bot_info = await callback.bot.get_me()
        bot_name = bot_info.username
        description = f"Покупка «{tariff['name']}» — {tariff['duration_days']} дней"
        result = await create_yookassa_qr_payment(amount_rub=remaining_rub, order_id=order_id, description=description, bot_name=bot_name)
        save_yookassa_payment_id(order_id, result['yookassa_payment_id'])
        qr_image_data = result.get('qr_image_data')
        qr_url = result.get('qr_url', '')
        if not qr_image_data or not qr_url:
            await safe_edit_or_send(callback.message, '❌ ЮКасса не вернула данные для оплаты. Попробуйте позже.', reply_markup=home_only_kb())
            return
        text = f"📱 <b>QR-код для оплаты</b>\n\n💳 <b>Тариф:</b> {escape_html(tariff['name'])}\n💰 <b>Сумма:</b> {remaining_rub:.2f} ₽\n⏳ <b>Срок:</b> {tariff['duration_days']} дней\n\nОтсканируйте QR-код банковским приложением (СБП) или перейдите по <a href=\"{qr_url}\">ссылке на оплату</a>.\n\n<i>После оплаты нажмите «✅ Я оплатил».</i>"
        photo = BufferedInputFile(qr_image_data, filename='qr.png')
        back_cb = f'key_renew:{key_id}' if key_id else 'buy_key'
        await safe_edit_or_send(callback.message, text, photo=photo, reply_markup=yookassa_qr_kb(order_id, back_callback=back_cb, qr_url=qr_url), force_new=True)
    except (ValueError, RuntimeError) as e:
        cancel_pending_order(order_id)
        logger.error(f'Ошибка создания QR ЮКасса: {e}')
        await safe_edit_or_send(callback.message, f'❌ <b>Ошибка создания QR</b>\n\n<i>{escape_html(str(e))}</i>\n\nПопробуйте другой способ оплаты.', reply_markup=home_only_kb())
    await callback.answer()