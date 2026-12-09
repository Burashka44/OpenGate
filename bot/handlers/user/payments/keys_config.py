import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, PreCheckoutQuery, LabeledPrice, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from bot.utils.text import escape_html, safe_edit_or_send
from config import ADMIN_IDS

logger = logging.getLogger(__name__)

router = Router()

async def start_new_key_config(message: Message, state: FSMContext, order_id: str, key_id: int=None):
    """
    Запускает процесс настройки нового ключа (выбор сервера).
    Используется как для Stars, так и для Crypto.
    """
    from database.requests import get_active_servers, find_order_by_order_id
    from bot.keyboards.user import new_key_server_list_kb
    from bot.keyboards.admin import home_only_kb
    from bot.states.user_states import NewKeyConfig
    from bot.utils.groups import get_servers_for_key
    order = find_order_by_order_id(order_id)
    tariff_id = order.get('tariff_id') if order else None
    if tariff_id:
        servers = get_servers_for_key(tariff_id)
    else:
        servers = get_active_servers()
    if not servers:
        logger.error(f'Нет активных серверов для создания ключа (Order: {order_id})')
        await safe_edit_or_send(message, '🎉 <b>Оплата прошла успешно!</b>\n\n⚠️ К сожалению, сейчас нет доступных серверов.\nПожалуйста, свяжитесь с поддержкой.', reply_markup=home_only_kb(), force_new=True)
        return
    await state.set_state(NewKeyConfig.waiting_for_server)
    await state.update_data(new_key_order_id=order_id, new_key_id=key_id)
    await safe_edit_or_send(message, '🎉 <b>Оплата прошла успешно!</b>\n\n🔑 Теперь выберите сервер для вашего нового ключа.', reply_markup=new_key_server_list_kb(servers), force_new=True)


@router.callback_query(F.data.startswith('key_configure:'))
async def key_configure_handler(callback: CallbackQuery, state: FSMContext):
    """Конфиг draft-ключа из ЛС (webhook notify) — только из user handler, не из webhook."""
    from database.requests import get_key_details_for_user, find_order_by_order_id
    key_id = int(callback.data.split(':')[1])
    key = get_key_details_for_user(key_id, callback.from_user.id)
    if not key:
        await callback.answer('❌ Ключ не найден', show_alert=True)
        return
    if key.get('server_id'):
        await callback.answer('Ключ уже настроен', show_alert=True)
        return
    # Ищем ордер по ключу
    order_id = None
    from database.connection import get_db
    with get_db() as conn:
        row = conn.execute(
            "SELECT order_id FROM payments WHERE vpn_key_id = ? ORDER BY id DESC LIMIT 1",
            (key_id,),
        ).fetchone()
        if row:
            order_id = row['order_id']
    if not order_id:
        await callback.answer('❌ Ордер не найден', show_alert=True)
        return
    await start_new_key_config(callback.message, state, order_id, key_id)
    await callback.answer()

@router.callback_query(F.data.startswith('new_key_server:'))
async def process_new_key_server_selection(callback: CallbackQuery, state: FSMContext):
    """Выбор сервера для нового ключа."""
    from database.requests import get_server_by_id
    from bot.services.vpn_api import get_client, VPNAPIError, is_subscription_mode
    from bot.keyboards.user import new_key_inbound_list_kb
    from bot.states.user_states import NewKeyConfig
    from database.requests import find_order_by_order_id, get_active_servers
    from bot.utils.groups import get_servers_for_key
    server_id = int(callback.data.split(':')[1])
    server = get_server_by_id(server_id)
    if not server:
        await callback.answer('Сервер не найден', show_alert=True)
        return
    data = await state.get_data()
    order = find_order_by_order_id(data.get('new_key_order_id')) if data.get('new_key_order_id') else None
    tariff_id = order.get('tariff_id') if order else None
    allowed = get_servers_for_key(tariff_id) if tariff_id else get_active_servers()
    if server_id not in {s['id'] for s in allowed}:
        await callback.answer('❌ Сервер недоступен для этого тарифа', show_alert=True)
        return
    await state.update_data(new_key_server_id=server_id)

    try:
        client = await get_client(server_id)
        # Панели без inbound UX (и в subscription mode)
        if not getattr(client, 'supports_inbound_select', True):
            await process_new_key_final(callback, state, server_id, 0)
            return
    except VPNAPIError as e:
        await callback.answer(f'❌ Ошибка подключения: {e}', show_alert=True)
        return

    # Subscription mode: выбор inbound не нужен — создаём ключ во всех inbound сразу
    if is_subscription_mode():
        await process_new_key_subscription_final(callback, state, server_id)
        return

    try:
        from bot.services.vpn_api import filter_client_inbounds
        client = await get_client(server_id)
        inbounds = filter_client_inbounds(await client.get_inbounds())
        if not inbounds:
            await callback.answer('❌ На сервере нет доступных протоколов', show_alert=True)
            return
        if len(inbounds) == 1:
            await process_new_key_final(callback, state, server_id, inbounds[0]['id'])
            return
        await state.set_state(NewKeyConfig.waiting_for_inbound)
        await safe_edit_or_send(callback.message, f"🖥️ <b>Сервер:</b> {escape_html(server['name'])}\n\nВыберите протокол:", reply_markup=new_key_inbound_list_kb(inbounds))
    except VPNAPIError as e:
        await callback.answer(f'❌ Ошибка подключения: {e}', show_alert=True)
    await callback.answer()


_configuring_orders: set = set()


def _panel_days_left(key_id, fallback: int) -> int:
    """Дни до expires_at ключа в БД в UTC (срок идёт с момента оплаты, а не настройки)."""
    from datetime import datetime, timezone
    from database.requests import get_vpn_key_by_id
    key = get_vpn_key_by_id(key_id) if key_id else None
    try:
        raw_exp = str(key['expires_at']).strip()
        if raw_exp.endswith('Z'):
            raw_exp = raw_exp[:-1] + '+00:00'
        exp_dt = datetime.fromisoformat(raw_exp)
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        delta = exp_dt - datetime.now(timezone.utc)
    except Exception:
        return fallback
    if delta.total_seconds() <= 0:
        return 1
    days = delta.days + (1 if delta.seconds > 0 else 0)
    return max(1, days)


async def _guarded_final(callback: CallbackQuery, state: FSMContext, impl, *args):
    """Один ключ на ордер: защита от двойного нажатия и повторной настройки."""
    from database.requests import find_order_by_order_id, get_vpn_key_by_id
    data = await state.get_data()
    order_id = data.get('new_key_order_id')
    if order_id and order_id in _configuring_orders:
        await callback.answer('⏳ Ключ уже создаётся', show_alert=True)
        return
    key_id = data.get('new_key_id')
    if not key_id and order_id:
        order = find_order_by_order_id(order_id)
        key_id = order.get('vpn_key_id') if order else None
    key = get_vpn_key_by_id(key_id) if key_id else None
    if key and key.get('panel_email'):
        await state.clear()
        await callback.answer('Ключ уже настроен — он в разделе «Мои ключи»', show_alert=True)
        return
    if order_id:
        _configuring_orders.add(order_id)
    try:
        await impl(callback, state, *args)
    finally:
        _configuring_orders.discard(order_id)


async def process_new_key_subscription_final(callback: CallbackQuery, state: FSMContext, server_id: int):
    await _guarded_final(callback, state, _process_new_key_subscription_final, server_id)


async def _process_new_key_subscription_final(callback: CallbackQuery, state: FSMContext, server_id: int):
    """
    Финальный этап создания ключа в режиме Subscription.

    Создаёт клиента во ВСЕХ inbound сервера с одним subId и одним email.
    В БД сохраняется только одна запись vpn_keys с panel_inbound_id=min_id
    и sub_id, который объединяет всех клиентов на панели в одну подписку.
    """
    import uuid as _uuid
    from database.requests import (
        find_order_by_order_id, update_payment_key_id,
        get_key_details_for_user, create_initial_vpn_key,
        get_tariff_by_id, update_vpn_key_config,
    )
    from bot.services.vpn_api import get_client
    from bot.handlers.admin.users_keys import generate_unique_email
    from bot.utils.key_sender import send_key_with_qr
    from bot.keyboards.user import key_issued_kb

    data = await state.get_data()
    order_id = data.get('new_key_order_id')
    key_id = data.get('new_key_id')
    if not order_id:
        await safe_edit_or_send(callback.message, '❌ Ошибка: потерян номер заказа.')
        await state.clear()
        return
    order = find_order_by_order_id(order_id)
    if not order:
        await safe_edit_or_send(callback.message, '❌ Ошибка: заказ не найден.')
        await state.clear()
        return
    if not key_id:
        if order['vpn_key_id']:
            key_id = order['vpn_key_id']
        else:
            days = order.get('period_days') or order.get('duration_days') or 30
            _tariff = get_tariff_by_id(order['tariff_id'])
            traffic_limit_bytes = (_tariff.get('traffic_limit_gb', 0) or 0) * 1024 ** 3 if _tariff else 0
            key_id = create_initial_vpn_key(order['user_id'], order['tariff_id'], days, traffic_limit=traffic_limit_bytes)
            update_payment_key_id(order_id, key_id)

    await safe_edit_or_send(callback.message, '⏳ Настраиваем вашу подписку...')

    try:
        telegram_id = callback.from_user.id
        username = callback.from_user.username
        user_fake_dict = {'telegram_id': telegram_id, 'username': username}
        panel_email = generate_unique_email(user_fake_dict)
        sub_id = _uuid.uuid4().hex

        from datetime import datetime, timezone
        from database.requests import get_server_by_id, get_vpn_key_by_id
        from bot.services.vpn_api import filter_client_inbounds

        server_row = get_server_by_id(server_id) or {}
        panel_type = (server_row.get('panel_type') or 'xui').strip().lower() or 'xui'

        client = await get_client(server_id)
        inbounds = filter_client_inbounds(await client.get_inbounds())
        if not inbounds:
            raise RuntimeError('На сервере нет доступных клиентских inbound')

        days = _panel_days_left(key_id, order.get('period_days') or order.get('duration_days') or 30)
        _tariff_data = get_tariff_by_id(order['tariff_id'])
        limit_gb = (_tariff_data.get('traffic_limit_gb', 0) or 0) if _tariff_data else 0
        total_bytes = int(limit_gb * (1024 ** 3)) if limit_gb > 0 else 0

        key_row = get_vpn_key_by_id(key_id) or {}
        expiry_ms = 0
        if key_row.get('expires_at'):
            try:
                raw_exp = str(key_row['expires_at']).strip().replace('Z', '+00:00')
                exp_dt = datetime.fromisoformat(raw_exp)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                expiry_ms = int(exp_dt.timestamp() * 1000)
            except Exception:
                expiry_ms = 0
        if expiry_ms <= 0:
            import time as _time
            expiry_ms = int((_time.time() + days * 86400) * 1000)

        min_inbound_id = min(inb['id'] for inb in inbounds)
        first_uuid = None
        created_count = 0

        client_centric = panel_type == 'lucx' or (hasattr(client, 'uses_client_api') and await client.uses_client_api())
        if client_centric and hasattr(client, 'ensure_lucx_client'):
            inbound_ids = [inb['id'] for inb in inbounds if inb.get('id') is not None]
            res = await client.ensure_lucx_client(
                email=panel_email,
                inbound_ids=inbound_ids,
                sub_id=sub_id,
                expiry_time_ms=expiry_ms,
                total_gb_bytes=total_bytes,
                enable=True,
                tg_id=str(telegram_id),
                limit_ip=1,
            )
            first_uuid = res.get('uuid') or sub_id
            sub_id = res.get('sub_id') or sub_id
            created_count = len(inbound_ids)
        else:
            for inb in inbounds:
                try:
                    flow = await client.get_inbound_flow(inb['id'])
                    res = await client.add_client(
                        inbound_id=inb['id'],
                        email=panel_email,
                        total_gb=limit_gb,
                        expire_days=days,
                        limit_ip=1,
                        enable=True,
                        tg_id=str(telegram_id),
                        flow=flow,
                        sub_id=sub_id,
                    )
                    if inb['id'] == min_inbound_id or not first_uuid:
                        if res.get('uuid'):
                            first_uuid = res['uuid']
                    created_count += 1
                except Exception as e:
                    logger.warning(
                        f"subscription_final: не удалось создать клиента в inbound {inb['id']} "
                        f"(key_id={key_id}): {e}. Допустимо — синхронизатор доберёт позже."
                    )

        if created_count == 0 or not first_uuid:
            if created_count > 0:
                try:
                    await client.delete_clients_by_email_on_server(panel_email)
                except Exception:
                    pass
            raise RuntimeError('Не удалось создать ни одного клиента на сервере')

        update_vpn_key_config(
            key_id=key_id,
            server_id=server_id,
            panel_inbound_id=min_inbound_id,
            panel_email=panel_email,
            client_uuid=first_uuid,
            sub_id=sub_id,
        )
        update_payment_key_id(order_id, key_id)

        await state.clear()
        new_key = get_key_details_for_user(key_id, telegram_id)
        await send_key_with_qr(callback, new_key, key_issued_kb(), is_new=True)
    except Exception as e:
        logger.error(f'Ошибка настройки subscription-ключа (id={key_id}): {e}')
        await safe_edit_or_send(callback.message,
            f'❌ Ошибка настройки ключа: {escape_html(str(e))}\n'
            f'Обратитесь в поддержку, указав Order ID: {order_id}')

@router.callback_query(F.data.startswith('new_key_inbound:'))
async def process_new_key_inbound_selection(callback: CallbackQuery, state: FSMContext):
    """Выбор протокола (inbound) для нового ключа."""
    inbound_id = int(callback.data.split(':')[1])
    data = await state.get_data()
    server_id = data.get('new_key_server_id')
    await process_new_key_final(callback, state, server_id, inbound_id)

async def process_new_key_final(callback: CallbackQuery, state: FSMContext, server_id: int, inbound_id: int):
    await _guarded_final(callback, state, _process_new_key_final, server_id, inbound_id)


async def _process_new_key_final(callback: CallbackQuery, state: FSMContext, server_id: int, inbound_id: int):
    """Финальный этап создания ключа."""
    from database.requests import get_server_by_id, update_vpn_key_config, update_payment_key_id, find_order_by_order_id, get_user_internal_id, get_key_details_for_user, create_initial_vpn_key
    from bot.services.vpn_api import get_client
    from bot.handlers.admin.users_keys import generate_unique_email
    from bot.utils.key_sender import send_key_with_qr
    from bot.keyboards.user import key_issued_kb
    data = await state.get_data()
    order_id = data.get('new_key_order_id')
    key_id = data.get('new_key_id')
    if not order_id:
        await safe_edit_or_send(callback.message, '❌ Ошибка: потерян номер заказа.')
        await state.clear()
        return
    order = find_order_by_order_id(order_id)
    if not order:
        await safe_edit_or_send(callback.message, '❌ Ошибка: заказ не найден.')
        await state.clear()
        return
    if not key_id:
        if order['vpn_key_id']:
            key_id = order['vpn_key_id']
        else:
            days = order.get('period_days') or order.get('duration_days') or 30
            from database.requests import get_tariff_by_id as _get_tariff
            _tariff = _get_tariff(order['tariff_id'])
            traffic_limit_bytes = (_tariff.get('traffic_limit_gb', 0) or 0) * 1024 ** 3 if _tariff else 0
            key_id = create_initial_vpn_key(order['user_id'], order['tariff_id'], days, traffic_limit=traffic_limit_bytes)
            update_payment_key_id(order_id, key_id)
    await safe_edit_or_send(callback.message, '⏳ Настраиваем ваш ключ...')
    try:
        user_id = order['user_id']
        telegram_id = callback.from_user.id
        username = callback.from_user.username
        user_fake_dict = {'telegram_id': telegram_id, 'username': username}
        panel_email = generate_unique_email(user_fake_dict)
        client = await get_client(server_id)
        days = _panel_days_left(key_id, order.get('period_days') or order.get('duration_days') or 30)
        # Лимит трафика из тарифа (0 = безлимит на панели)
        from database.requests import get_tariff_by_id as _get_tariff_for_limit
        _tariff_data = _get_tariff_for_limit(order['tariff_id'])
        limit_gb = (_tariff_data.get('traffic_limit_gb', 0) or 0) if _tariff_data else 0
        flow = await client.get_inbound_flow(inbound_id)
        res = await client.add_client(inbound_id=inbound_id, email=panel_email, total_gb=limit_gb, expire_days=days, limit_ip=1, enable=True, tg_id=str(telegram_id), flow=flow)
        client_uuid = res['uuid']
        update_vpn_key_config(key_id=key_id, server_id=server_id, panel_inbound_id=inbound_id, panel_email=panel_email, client_uuid=client_uuid)
        update_payment_key_id(order_id, key_id)
        await state.clear()
        new_key = get_key_details_for_user(key_id, telegram_id)
        await send_key_with_qr(callback, new_key, key_issued_kb(), is_new=True)
    except Exception as e:
        logger.error(f'Ошибка настройки ключа (id={key_id}): {e}')
        await safe_edit_or_send(callback.message, f'❌ Ошибка настройки ключа: {escape_html(str(e))}\nОбратитесь в поддержку, указав Order ID: ' + str(order_id))

@router.callback_query(F.data == 'back_to_server_select')
async def back_to_server_select(callback: CallbackQuery, state: FSMContext):
    """Возврат к выбору сервера."""
    from database.requests import get_active_servers, find_order_by_order_id
    from bot.keyboards.user import new_key_server_list_kb
    from bot.states.user_states import NewKeyConfig
    from bot.utils.groups import get_servers_for_key
    data = await state.get_data()
    order_id = data.get('new_key_order_id')
    tariff_id = None
    if order_id:
        order = find_order_by_order_id(order_id)
        tariff_id = order.get('tariff_id') if order else None
    servers = get_servers_for_key(tariff_id) if tariff_id else get_active_servers()
    await state.set_state(NewKeyConfig.waiting_for_server)
    await safe_edit_or_send(callback.message, '🔑 Выберите сервер для вашего нового ключа.', reply_markup=new_key_server_list_kb(servers))