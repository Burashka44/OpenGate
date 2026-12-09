"""
Операционные фоновые задачи:

- healthcheck_loop — проверка доступности панелей каждые 5 минут;
  при падении всех серверов может автоматически включать maintenance_mode
  (healthcheck_auto_maintenance=1) и алертить админов.
- auto_renew_loop — автопродление ключей с баланса (раз в час).
"""
import asyncio
import logging
import time
from typing import Dict

from aiogram import Bot

from database.requests import (
    get_setting, set_setting, get_active_servers, is_maintenance_mode, set_maintenance_mode,
    get_auto_renewable_keys, get_user_balance, deduct_from_balance,
    extend_vpn_key, is_auto_renew_enabled, is_notification_sent_today, log_notification_sent,
)

logger = logging.getLogger(__name__)

# Состояние последней проверки: server_id -> online
_last_health: Dict[int, bool] = {}
# Антиспам опроса WATA (не чаще 1 раза в 35 секунд на order_id)
_wata_poll_ts: Dict[str, float] = {}


def _key_has_panel_fields(key: dict) -> bool:
    """Ключ готов к push: есть сервер и идентификатор клиента на панели."""
    if not key.get('server_id'):
        return False
    if key.get('client_uuid') or key.get('panel_email'):
        return True
    return False


async def check_servers_health(bot: Bot) -> None:
    """
    Один проход healthcheck: логин на каждую активную панель.

    - Алертит при смене состояния сервера (up→down, down→up)
    - Если упали ВСЕ панели — включает maintenance_mode (при auto=1) с флагом auto
    - Если хотя бы одна поднялась — выключает только auto-включённый maintenance
    """
    from bot.services.vpn_api import get_client_from_server_data
    from bot.services.alerts import send_admin_alert

    servers = get_active_servers()
    if not servers:
        return

    online_count = 0
    for server in servers:
        server_id = server['id']
        try:
            client = get_client_from_server_data(server)
            stats = await client.get_stats()
            is_online = bool(stats.get('online'))
        except Exception:
            is_online = False

        if is_online:
            online_count += 1
            from bot.services.circuit_breaker import record_success
            record_success(server_id)
        else:
            from bot.services.circuit_breaker import record_failure
            record_failure(server_id)

        prev = _last_health.get(server_id)
        if prev is not None and prev != is_online:
            emoji = "🟢" if is_online else "🔴"
            state = "снова доступен" if is_online else "НЕДОСТУПЕН"
            await send_admin_alert(
                bot, f"{emoji} Сервер <b>{server['name']}</b> {state}"
            )
        _last_health[server_id] = is_online

    auto = get_setting('healthcheck_auto_maintenance', '1') == '1'
    if not auto:
        return

    if online_count == 0 and not is_maintenance_mode():
        set_maintenance_mode(True)
        set_setting('maintenance_auto_set', 'auto')
        await send_admin_alert(
            bot,
            "🚧 Все серверы недоступны — <b>режим обслуживания включён автоматически</b>. "
            "Продажи приостановлены."
        )
    elif online_count > 0 and is_maintenance_mode() \
            and get_setting('maintenance_auto_set', '0') == 'auto':
        set_maintenance_mode(False)
        set_setting('maintenance_auto_set', '0')
        await send_admin_alert(
            bot,
            "✅ Серверы снова доступны — режим обслуживания выключен."
        )


async def healthcheck_loop(bot: Bot) -> None:
    """Фоновая задача healthcheck (каждые 5 минут, если включён)."""
    logger.info("❤️ Healthcheck-планировщик запущен")
    await asyncio.sleep(60)
    while True:
        try:
            if get_setting('healthcheck_enabled', '0') == '1':
                await check_servers_health(bot)
            await asyncio.sleep(300)
        except asyncio.CancelledError:
            logger.info("Healthcheck-планировщик остановлен")
            break
        except Exception as e:
            logger.error(f"Ошибка healthcheck: {e}")
            await asyncio.sleep(300)


async def process_auto_renewals(bot: Bot) -> None:
    """
    Один проход автопродления: ключи с auto_renew=1, истекающие в течение суток.

    Порядок: push OK → deduct + extend уже в БД; при ошибке push — откат expires, баланс не трогаем.
    Insufficient funds: дедуп через notification_log (раз в сутки).
    """
    from bot.services.user_locks import user_locks
    from bot.services.vpn_api import (
        push_key_to_panel, restore_traffic_limit_in_db,
        ensure_subscription_keys_on_server,
    )
    from bot.utils.text import escape_html
    from database.requests import get_vpn_key_by_id, create_paid_auto_renew_order
    from database.connection import get_db

    if is_maintenance_mode():
        logger.info("auto-renew: пропуск в режиме технических работ")
        return

    keys = get_auto_renewable_keys(days_before=1)
    for key in keys:
        user_id = key['user_id']
        days = key.get('duration_days') or 30
        price_cents = int(round(float(key.get('price_rub') or 0) * 100))
        if price_cents <= 0:
            price_cents = int(key.get('price_cents') or 0)
        if price_cents <= 0:
            continue

        if not _key_has_panel_fields(key):
            logger.warning(f"auto-renew: ключ {key['id']} без panel-полей — пропуск")
            continue

        key_label = escape_html(str(key.get('custom_name') or f"#{key['id']}"))

        async with user_locks[user_id]:
            balance = get_user_balance(user_id)
            if balance < price_cents:
                if not is_notification_sent_today(key['id'], notification_type='auto_renew'):
                    try:
                        await bot.send_message(
                            chat_id=key['telegram_id'],
                            text=(
                                f"⚠️ <b>Автопродление не выполнено</b>\n\n"
                                f"Ключ <b>{key_label}</b> "
                                f"истекает, но на балансе недостаточно средств "
                                f"({balance / 100:g} ₽ из {price_cents / 100:g} ₽).\n\n"
                                f"Пополните баланс или продлите вручную."
                            ),
                            parse_mode='HTML'
                        )
                        log_notification_sent(key['id'], notification_type='auto_renew')
                    except Exception:
                        pass
                continue

            # Snapshot expires и traffic_limit для отката
            prev_expires = key.get('expires_at')
            prev_traffic_limit = key.get('traffic_limit', 0)
            extend_vpn_key(key['id'], days)
            restore_traffic_limit_in_db(key['id'])
            try:
                pushed = await push_key_to_panel(key['id'], reset_traffic=True)
                if not pushed:
                    raise RuntimeError("push_key_to_panel returned False")
            except Exception as e:
                logger.error(f"Автопродление ключа {key['id']}: push failed: {e}")
                if prev_expires:
                    with get_db() as conn:
                        conn.execute(
                            "UPDATE vpn_keys SET expires_at = ?, traffic_limit = ? WHERE id = ?",
                            (prev_expires, prev_traffic_limit, key['id'])
                        )
                continue

            if not deduct_from_balance(user_id, price_cents):
                logger.error(f"Автопродление ключа {key['id']}: не удалось списать баланс после push")
                if prev_expires:
                    with get_db() as conn:
                        conn.execute(
                            "UPDATE vpn_keys SET expires_at = ?, traffic_limit = ? WHERE id = ?",
                            (prev_expires, prev_traffic_limit, key['id'])
                        )
                try:
                    await push_key_to_panel(key['id'], reset_traffic=False)
                except Exception:
                    pass
                continue

            try:
                create_paid_auto_renew_order(
                    user_id=user_id,
                    tariff_id=key.get('tariff_id'),
                    vpn_key_id=key['id'],
                    amount_cents=price_cents,
                    period_days=days,
                )
            except Exception as log_err:
                logger.error(f"auto-renew: не удалось записать платёж в историю (key={key['id']}): {log_err}")

        try:
            fresh = get_vpn_key_by_id(key['id'])
            if fresh and fresh.get('sub_id'):
                try:
                    await ensure_subscription_keys_on_server(key['id'])
                except Exception as e:
                    logger.warning(f"auto-renew: ensure_subscription({key['id']}) не удался: {e}")

            logger.info(
                f"Автопродление: ключ {key['id']} продлён на {days} дн., "
                f"списано {price_cents} коп"
            )
            try:
                await bot.send_message(
                    chat_id=key['telegram_id'],
                    text=(
                        f"🔄 <b>Автопродление выполнено</b>\n\n"
                        f"Ключ продлён на {days} дн.\n"
                        f"С баланса списано {price_cents / 100:g} ₽."
                    ),
                    parse_mode='HTML'
                )
            except Exception:
                pass
        except Exception as e:
            logger.error(f"Автопродление ключа {key['id']} post-notify: {e}")


async def retry_unfulfilled_orders(bot: Bot) -> None:
    """
    Дожимает paid-ордера без fulfilled_at (сбой после complete_order, в т.ч. topup).
    """
    from database.db_payments import (
        get_unfulfilled_paid_orders, claim_order_fulfillment, release_order_fulfillment,
        update_payment_key_id, claim_balance_to_deduct, find_order_by_order_id,
    )
    from database.requests import (
        extend_vpn_key, create_initial_vpn_key, get_tariff_by_id, consume_user_discount,
        get_vpn_key_by_id, set_key_tariff, add_to_balance, set_key_panel_sync_pending,
    )
    from bot.services.alerts import send_admin_alert, send_payment_alert
    from bot.services.billing import pay_referral_once, notify_payment_once
    from bot.services.user_locks import user_locks
    from bot.services.vpn_api import (
        push_key_to_panel, restore_traffic_limit_in_db, ensure_subscription_keys_on_server,
    )

    orders = get_unfulfilled_paid_orders(20)
    for order in orders:
        order_id = order.get('order_id')
        if not claim_order_fulfillment(order_id):
            continue
        granted = False
        notify_text = "✅ Оплата прошла успешно!"
        try:
            if order.get('purpose') == 'topup':
                amount = int(order.get('amount_cents') or 0)
                if amount > 0:
                    async with user_locks[order['user_id']]:
                        add_to_balance(order['user_id'], amount)
                granted = True
                key_id = None
                notify_text = (
                    f"✅ Оплата прошла успешно!\n\n"
                    f"💎 Баланс пополнен на <b>{amount / 100:g} ₽</b>."
                )
            else:
                days = order.get('period_days') or order.get('duration_days') or 30
                key_id = order.get('vpn_key_id')
                if key_id:
                    key = get_vpn_key_by_id(key_id) or {}
                    is_new_draft = (
                        not key.get('server_id')
                        and not key.get('client_uuid')
                        and not key.get('panel_email')
                    )
                    if not is_new_draft:
                        if not extend_vpn_key(key_id, days):
                            raise RuntimeError(f"extend_vpn_key({key_id}) failed")
                        notify_text = f"✅ Оплата прошла успешно!\n\nВаш ключ продлён на {days} дней."
                    granted = True
                    consume_user_discount(order['user_id'])
                    if not is_new_draft:
                        try:
                            if order.get('tariff_id'):
                                set_key_tariff(key_id, order['tariff_id'])
                            restore_traffic_limit_in_db(key_id)
                            if not await push_key_to_panel(key_id, reset_traffic=True):
                                set_key_panel_sync_pending(key_id, True, reset_traffic=True)
                            await ensure_subscription_keys_on_server(key_id)
                        except Exception as e:
                            set_key_panel_sync_pending(key_id, True, reset_traffic=True)
                            logger.warning(f"retry panel sync {key_id}: {e}")
                else:
                    if not order.get('tariff_id'):
                        raise RuntimeError("no tariff_id")
                    tariff = get_tariff_by_id(order['tariff_id'])
                    traffic_limit_bytes = (
                        (tariff.get('traffic_limit_gb', 0) or 0) * (1024 ** 3) if tariff else 0
                    )
                    key_id = create_initial_vpn_key(
                        order['user_id'], order['tariff_id'], days, traffic_limit=traffic_limit_bytes
                    )
                    update_payment_key_id(order_id, key_id)
                    granted = True
                    consume_user_discount(order['user_id'])

            if granted:
                claim_balance_to_deduct(order_id)
                fresh = find_order_by_order_id(order_id) or order
                if fresh.get('purpose') != 'topup':
                    await pay_referral_once(fresh)
                first_notify = await notify_payment_once(bot, fresh, notify_text)
                if first_notify:
                    try:
                        await send_payment_alert(bot, fresh)
                    except Exception:
                        pass

            logger.info(f"retry_unfulfilled: order {order_id} fulfilled key={key_id}")
            await send_admin_alert(
                bot,
                f"✅ Довыдача ордера <code>{order_id}</code> (key={key_id})",
            )
        except Exception as e:
            if not granted:
                release_order_fulfillment(order_id)
            logger.error(f"retry_unfulfilled order={order_id}: {e}")
            try:
                await send_admin_alert(
                    bot,
                    f"🚨 Не удалось довыдать ордер <code>{order_id}</code>\n{e}",
                )
            except Exception:
                pass


async def poll_pending_external_payments(bot: Bot) -> int:
    """
    Фоновый опрос активных pending-инвойсов внешних платёжных провайдеров.
    Если пользователь оплатил СБП/QR/Cardlink/WATA/Platega/CryptoBot/Heleket
    и закрыл Telegram без нажатия «Я оплатил» (или не настроен webhook),
    автоматически завершает оплату и присылает уведомление в ЛС.
    """
    from database.db_payments import (
        get_pending_orders_for_polling, cancel_pending_order,
    )
    from bot.services.billing import (
        check_yookassa_payment_status, check_wata_payment_status,
        check_platega_payment_status, check_cardlink_payment_status,
        check_cryptobot_invoice_status, check_heleket_payment_status,
        complete_webhook_payment,
    )

    orders = get_pending_orders_for_polling(max_age_hours=3, limit=25)
    completed = 0
    now_ts = time.monotonic()

    if len(_wata_poll_ts) > 500:
        cutoff = now_ts - 600
        for k in [k for k, ts in _wata_poll_ts.items() if ts < cutoff]:
            _wata_poll_ts.pop(k, None)

    for order in orders:
        order_id = order.get('order_id')
        ptype = order.get('payment_type')
        if not order_id or not ptype:
            continue
        try:
            status = 'pending'
            if ptype == 'yookassa_qr' and order.get('yookassa_payment_id'):
                status = await check_yookassa_payment_status(order['yookassa_payment_id'])
            elif ptype == 'wata' and order.get('wata_link_id'):
                last_ts = _wata_poll_ts.get(order_id, 0.0)
                if now_ts - last_ts < 35.0:
                    continue
                _wata_poll_ts[order_id] = now_ts
                status = await check_wata_payment_status(order_id)
            elif ptype == 'platega' and order.get('platega_transaction_id'):
                status = await check_platega_payment_status(order['platega_transaction_id'])
            elif ptype == 'cardlink' and order.get('cardlink_bill_id'):
                status = await check_cardlink_payment_status(order['cardlink_bill_id'])
            elif ptype == 'cryptobot' and order.get('provider_invoice_id'):
                status = await check_cryptobot_invoice_status(order['provider_invoice_id'])
            elif ptype == 'heleket' and order.get('provider_invoice_id'):
                status = await check_heleket_payment_status(order['provider_invoice_id'])

            if status == 'succeeded':
                ok_pay, _, _ = await complete_webhook_payment(bot, order_id)
                if ok_pay:
                    completed += 1
                    logger.info(f"poller: автозавершён платёж {order_id} ({ptype})")
            elif status == 'canceled':
                cancel_pending_order(order_id)
        except Exception as e:
            logger.debug(f"poller: ошибка проверки {order_id} ({ptype}): {e}")
        await asyncio.sleep(0.15)
    return completed


async def pending_payments_poll_loop(bot: Bot) -> None:
    """Фоновый цикл опроса незавершённых внешних инвойсов и очистки протухших резервов."""
    from database.db_payments import cleanup_stale_pending_orders

    logger.info("🔎 Фоновый опрос внешних платежей запущен")
    await asyncio.sleep(30)
    tick = 0
    while True:
        try:
            await poll_pending_external_payments(bot)
            tick += 1
            if tick % 5 == 0:
                cleanup_stale_pending_orders(hold_ttl_minutes=120, delete_age_hours=24)
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            logger.info("Фоновый опрос внешних платежей остановлен")
            break
        except Exception as e:
            logger.error(f"Ошибка фонового опроса платежей: {e}")
            await asyncio.sleep(60)


async def auto_renew_loop(bot: Bot) -> None:
    """Фоновая задача автопродления + retry unfulfilled (раз в час)."""
    logger.info("🔄 Планировщик автопродления запущен")
    await asyncio.sleep(120)
    while True:
        try:
            try:
                await retry_unfulfilled_orders(bot)
            except Exception as e:
                logger.error(f"Ошибка retry_unfulfilled: {e}")
            if is_auto_renew_enabled():
                await process_auto_renewals(bot)
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            logger.info("Планировщик автопродления остановлен")
            break
        except Exception as e:
            logger.error(f"Ошибка автопродления: {e}")
            await asyncio.sleep(3600)
