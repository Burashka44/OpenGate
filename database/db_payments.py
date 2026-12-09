import sqlite3
import logging
import secrets
import string
import datetime
from typing import Optional, List, Dict, Any, Tuple
from .connection import get_db, get_connection

logger = logging.getLogger(__name__)
BASE62_ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'

from .db_tariffs import get_tariff_by_id
from .db_settings import get_setting, set_setting


__all__ = [
    'TariffNotPurchasableError',
    'RUB_AMOUNT_PAYMENT_TYPES',
    'save_yookassa_payment_id',
    'find_order_by_yookassa_id',
    'save_wata_link_id',
    'find_order_by_wata_link_id',
    'save_platega_transaction_id',
    'find_order_by_platega_transaction_id',
    'save_cardlink_bill_id',
    'find_order_by_cardlink_bill_id',
    'find_latest_pending_cardlink_order_for_user',
    'get_user_payments_stats',
    'get_daily_payments_stats',
    'get_key_payments_history',
    '_int_to_base62',
    'create_pending_order',
    'create_pending_order_from_tariff',
    'charged_amounts_from_tariff',
    'create_paid_order_external',
    'create_paid_auto_renew_order',
    'find_order_by_order_id',
    'complete_order',
    'cancel_pending_order',
    'release_user_pending_holds',
    'cleanup_stale_pending_orders',
    'get_pending_orders_for_polling',
    'update_order_tariff',
    'update_payment_type',
    'update_payment_key_id',
    'is_order_already_paid',
    'is_order_fulfilled',
    'mark_order_fulfilled',
    'claim_order_fulfillment',
    'release_order_fulfillment',
    'get_unfulfilled_paid_orders',
    'mark_referral_paid',
    'mark_user_notified',
    'claim_balance_to_deduct',
    'has_recent_balance_payment',
    'save_provider_invoice_id',
    'find_order_by_provider_invoice_id',
    'create_pending_topup_order',
    'get_referral_levels',
    'get_active_referral_levels',
    'update_referral_level',
    'get_referral_stats',
    'update_referral_stat',
    'is_referral_enabled',
    'get_referral_reward_type',
    'get_referral_conditions_text',
    'update_referral_setting',
]

def save_yookassa_payment_id(order_id: str, yookassa_payment_id: str) -> bool:
    """
    Сохраняет ID платежа ЮКасса в запись ордера.

    Args:
        order_id: Наш внутренний order_id
        yookassa_payment_id: ID платежа в системе ЮКассы

    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE payments SET yookassa_payment_id = ? WHERE order_id = ?",
            (yookassa_payment_id, order_id)
        )
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Сохранён yookassa_payment_id={yookassa_payment_id} для order_id={order_id}")
        return success

def find_order_by_yookassa_id(yookassa_payment_id: str) -> Optional[Dict[str, Any]]:
    """
    Находит ордер по ID платежа ЮКасса.

    Args:
        yookassa_payment_id: ID платежа в системе ЮКассы

    Returns:
        Словарь с данными ордера или None
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT * FROM payments WHERE yookassa_payment_id = ?",
            (yookassa_payment_id,)
        )
        row = cursor.fetchone()
        return dict(row) if row else None

def save_wata_link_id(order_id: str, wata_link_id: str) -> bool:
    """
    Сохраняет ID платёжной ссылки WATA в запись ордера.

    Args:
        order_id: Наш внутренний order_id
        wata_link_id: ID ссылки в системе WATA

    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE payments SET wata_link_id = ? WHERE order_id = ?",
            (wata_link_id, order_id)
        )
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Сохранён wata_link_id={wata_link_id} для order_id={order_id}")
        return success

def find_order_by_wata_link_id(wata_link_id: str) -> Optional[Dict[str, Any]]:
    """
    Находит ордер по ID платёжной ссылки WATA.

    Args:
        wata_link_id: ID ссылки в системе WATA

    Returns:
        Словарь с данными ордера или None
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT * FROM payments WHERE wata_link_id = ?",
            (wata_link_id,)
        )
        row = cursor.fetchone()
        return dict(row) if row else None

def save_platega_transaction_id(order_id: str, transaction_id: str) -> bool:
    """
    Сохраняет ID транзакции Platega в запись ордера.

    Args:
        order_id: Наш внутренний order_id
        transaction_id: ID транзакции в системе Platega

    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE payments SET platega_transaction_id = ? WHERE order_id = ?",
            (transaction_id, order_id)
        )
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Сохранён platega_transaction_id={transaction_id} для order_id={order_id}")
        return success

def find_order_by_platega_transaction_id(transaction_id: str) -> Optional[Dict[str, Any]]:
    """
    Находит ордер по ID транзакции Platega.

    Args:
        transaction_id: ID транзакции в системе Platega

    Returns:
        Словарь с данными ордера или None
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT * FROM payments WHERE platega_transaction_id = ?",
            (transaction_id,)
        )
        row = cursor.fetchone()
        return dict(row) if row else None

def save_cardlink_bill_id(order_id: str, bill_id: str) -> bool:
    """
    Сохраняет bill_id Cardlink в запись ордера.

    Args:
        order_id: Наш внутренний order_id
        bill_id: ID счёта в системе Cardlink

    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE payments SET cardlink_bill_id = ? WHERE order_id = ?",
            (bill_id, order_id)
        )
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Сохранён cardlink_bill_id={bill_id} для order_id={order_id}")
        return success

def find_order_by_cardlink_bill_id(bill_id: str) -> Optional[Dict[str, Any]]:
    """
    Находит ордер по bill_id Cardlink.

    Args:
        bill_id: ID счёта в системе Cardlink

    Returns:
        Словарь с данными ордера или None
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT * FROM payments WHERE cardlink_bill_id = ?",
            (bill_id,)
        )
        row = cursor.fetchone()
        return dict(row) if row else None

def find_latest_pending_cardlink_order_for_user(user_id: int) -> Optional[Dict[str, Any]]:
    """
    Находит последний pending-ордер типа 'cardlink' для пользователя.

    Используется при возврате пользователя по deep-link cl_Success/cl_Fail/cl_Result,
    чтобы понять, какой именно платёж проверять.

    Args:
        user_id: Внутренний ID пользователя

    Returns:
        Словарь с данными ордера или None
    """
    with get_db() as conn:
        cursor = conn.execute("""
            SELECT * FROM payments
            WHERE user_id = ?
              AND payment_type = 'cardlink'
              AND status = 'pending'
              AND cardlink_bill_id IS NOT NULL
            ORDER BY id DESC
            LIMIT 1
        """, (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None

def get_user_payments_stats(user_id: int) -> Dict[str, Any]:
    """
    Получает статистику оплат пользователя по всем поддерживаемым провайдерам.
    Для рублёвых методов считается фактически уплаченная внешняя сумма (в рублях).
    """
    with get_db() as conn:
        cursor = conn.execute("""
            SELECT 
                COUNT(*) as total_payments,
                COALESCE(SUM(CASE WHEN p.payment_type = 'crypto' THEN p.amount_cents ELSE 0 END), 0) as total_amount_cents,
                COALESCE(SUM(CASE WHEN p.payment_type = 'stars' THEN p.amount_stars ELSE 0 END), 0) as total_amount_stars,
                COALESCE(SUM(CASE
                    WHEN p.payment_type IN ('cards', 'yookassa_qr', 'wata', 'platega', 'cardlink', 'cryptobot', 'heleket')
                    THEN COALESCE(p.amount_cents, 0)
                    ELSE 0
                END), 0) / 100.0 as total_amount_rub,
                MAX(p.paid_at) as last_payment_at
            FROM payments p
            WHERE p.user_id = ? AND p.status = 'paid' AND COALESCE(p.payment_type, '') != 'trial'
        """, (user_id,))
        stats = dict(cursor.fetchone())
        
        cursor = conn.execute("""
            SELECT DISTINCT t.name 
            FROM payments p
            JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.user_id = ? AND p.status = 'paid'
        """, (user_id,))
        stats['tariffs'] = [row['name'] for row in cursor.fetchall()]
        
        return stats

def get_daily_payments_stats() -> Dict[str, Any]:
    """
    Получает точную статистику платежей за последние 24 часа по всем провайдерам.
    Внешняя выручка в рублях считается по фактическому amount_cents (без двойного учёта balance).
    """
    with get_db() as conn:
        row = conn.execute("""
            SELECT
                COUNT(CASE WHEN payment_type != 'trial' AND payment_type != 'balance' THEN 1 END) as paid_count,
                COALESCE(SUM(CASE WHEN payment_type = 'crypto' THEN amount_cents ELSE 0 END), 0) as paid_cents,
                COALESCE(SUM(CASE WHEN payment_type = 'stars' THEN amount_stars ELSE 0 END), 0) as paid_stars,
                COALESCE(SUM(CASE
                    WHEN payment_type IN ('cards', 'yookassa_qr', 'wata', 'platega', 'cardlink', 'cryptobot', 'heleket')
                    THEN COALESCE(amount_cents, 0)
                    ELSE 0
                END), 0) / 100.0 as paid_rub
            FROM payments
            WHERE status = 'paid'
              AND paid_at >= datetime('now', '-1 day')
        """).fetchone()

        pending_row = conn.execute("""
            SELECT COUNT(*) as cnt
            FROM payments
            WHERE status = 'pending'
              AND COALESCE(created_at, CURRENT_TIMESTAMP) >= datetime('now', '-1 day')
              AND (
                  yookassa_payment_id IS NOT NULL
                  OR wata_link_id IS NOT NULL
                  OR platega_transaction_id IS NOT NULL
                  OR cardlink_bill_id IS NOT NULL
                  OR (provider_invoice_id IS NOT NULL AND provider_invoice_id != '')
                  OR payment_type IN ('crypto', 'stars', 'cards')
              )
        """).fetchone()

        return {
            'paid_count': int(row['paid_count'] or 0) if row else 0,
            'paid_cents': int(row['paid_cents'] or 0) if row else 0,
            'paid_stars': int(row['paid_stars'] or 0) if row else 0,
            'paid_rub': round(float(row['paid_rub'] or 0), 2) if row else 0,
            'pending_count': int(pending_row['cnt'] or 0) if pending_row else 0,
        }

def _int_to_base62(num: int) -> str:
    """
    Конвертирует число в base62 строку.
    
    Args:
        num: Положительное целое число
        
    Returns:
        Base62 строка (0-9, A-Z, a-z)
    """
    if num == 0:
        return BASE62_ALPHABET[0]
    
    result = []
    while num > 0:
        result.append(BASE62_ALPHABET[num % 62])
        num //= 62
    
    return ''.join(reversed(result))

# Типы оплаты, где amount_cents хранит копейки RUB (не USD cents).
RUB_AMOUNT_PAYMENT_TYPES = frozenset({
    'cards', 'yookassa_qr', 'wata', 'platega', 'cardlink',
    'cryptobot', 'heleket', 'balance',
})


def charged_amounts_from_tariff(
    tariff: Optional[Dict[str, Any]],
    payment_type: Optional[str],
) -> Tuple[int, int, Optional[int]]:
    """
    Фактические суммы ордера из (возможно скидочного) тарифа.

    Returns:
        (amount_cents, amount_stars, period_days)
        amount_cents: USD cents для crypto/stars; копейки RUB для rub-провайдеров.
    """
    if not tariff:
        return 0, 0, None
    period = tariff.get('duration_days')
    if payment_type == 'trial':
        return 0, 0, period
    stars = int(tariff.get('price_stars') or 0)
    if payment_type in RUB_AMOUNT_PAYMENT_TYPES:
        cents = int(round(float(tariff.get('price_rub') or 0) * 100))
    else:
        cents = int(tariff.get('price_cents') or 0)
    return cents, stars, period


class TariffNotPurchasableError(ValueError):
    """Тариф скрыт или не относится к группе продлеваемого ключа."""


def _check_tariff_purchasable(tariff: Dict[str, Any], payment_type: Optional[str],
                              vpn_key_id: Optional[int]) -> None:
    if payment_type == 'trial' or not tariff.get('id'):
        return
    with get_db() as conn:
        row = conn.execute(
            "SELECT is_active, group_id FROM tariffs WHERE id = ?", (tariff['id'],)
        ).fetchone()
        if not row or not row['is_active']:
            raise TariffNotPurchasableError(f"тариф {tariff['id']} неактивен")
        if not vpn_key_id:
            return
        if conn.execute("SELECT COUNT(*) FROM tariff_groups").fetchone()[0] <= 1:
            return
        key_row = conn.execute(
            "SELECT t.group_id FROM vpn_keys k LEFT JOIN tariffs t ON t.id = k.tariff_id WHERE k.id = ?",
            (vpn_key_id,),
        ).fetchone()
        key_group = key_row['group_id'] if key_row and key_row['group_id'] is not None else 1
        if (row['group_id'] or 1) != key_group:
            raise TariffNotPurchasableError(
                f"тариф {tariff['id']} не из группы ключа {vpn_key_id}"
            )


def _release_user_pending_holds_in_tx(
    conn: sqlite3.Connection,
    user_id: int,
    exclude_order_id: Optional[str] = None,
) -> int:
    """
    Внутри активной транзакции отменяет предыдущие неоплаченные pending-ордера
    пользователя (кроме topup и exclude_order_id), по которым удерживался баланс
    или скидка, возвращая резервы пользователю.
    """
    params: list = [user_id]
    excl_sql = ""
    if exclude_order_id:
        excl_sql = " AND order_id != ?"
        params.append(exclude_order_id)

    rows = conn.execute(
        f"""
        SELECT id, order_id, COALESCE(balance_reserved, 0) AS balance_reserved,
               COALESCE(discount_reserved, 0) AS discount_reserved
        FROM payments
        WHERE user_id = ?
          AND status = 'pending'
          AND (purpose IS NULL OR purpose != 'topup')
          AND (COALESCE(balance_reserved, 0) > 0 OR COALESCE(discount_reserved, 0) > 0)
          {excl_sql}
        """,
        params,
    ).fetchall()

    released = 0
    for r in rows:
        bal_res = int(r['balance_reserved'] or 0)
        disc_res = int(r['discount_reserved'] or 0)
        cur = conn.execute(
            """
            UPDATE payments
            SET status = 'canceled',
                balance_to_deduct = 0,
                balance_reserved = 0,
                discount_reserved = 0
            WHERE id = ? AND status = 'pending'
            """,
            (r['id'],),
        )
        if cur.rowcount > 0:
            if bal_res > 0:
                conn.execute(
                    "UPDATE users SET personal_balance = COALESCE(personal_balance, 0) + ? WHERE id = ?",
                    (bal_res, user_id),
                )
            if disc_res > 0:
                conn.execute(
                    "UPDATE users SET next_discount_percent = MAX(COALESCE(next_discount_percent, 0), ?) WHERE id = ?",
                    (disc_res, user_id),
                )
            released += 1
            logger.info(
                f"Освобождён резерв pending-ордера {r['order_id']} (user={user_id}, "
                f"bal={bal_res}, disc={disc_res}%)"
            )
    return released


def release_user_pending_holds(user_id: int) -> int:
    """Отменяет незавершённые pending-покупки пользователя с возвратом резервов баланса и скидки."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        released = _release_user_pending_holds_in_tx(conn, user_id)
        conn.commit()
        return released
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def cancel_pending_order(order_id: str) -> bool:
    """Атомарно отменяет pending-ордер и возвращает удержанные баланс/скидку пользователю."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT id, user_id, status,
                   COALESCE(balance_reserved, 0) AS balance_reserved,
                   COALESCE(discount_reserved, 0) AS discount_reserved
            FROM payments
            WHERE order_id = ?
            """,
            (order_id,),
        ).fetchone()
        if not row or row['status'] != 'pending':
            conn.rollback()
            return False
        cur = conn.execute(
            """
            UPDATE payments
            SET status = 'canceled',
                balance_to_deduct = 0,
                balance_reserved = 0,
                discount_reserved = 0
            WHERE id = ? AND status = 'pending'
            """,
            (row['id'],),
        )
        if cur.rowcount == 0:
            conn.rollback()
            return False
        bal_res = int(row['balance_reserved'] or 0)
        disc_res = int(row['discount_reserved'] or 0)
        if bal_res > 0:
            conn.execute(
                "UPDATE users SET personal_balance = COALESCE(personal_balance, 0) + ? WHERE id = ?",
                (bal_res, row['user_id']),
            )
        if disc_res > 0:
            conn.execute(
                "UPDATE users SET next_discount_percent = MAX(COALESCE(next_discount_percent, 0), ?) WHERE id = ?",
                (disc_res, row['user_id']),
            )
        conn.commit()
        logger.info(f"Pending order {order_id} отменён (bal_refund={bal_res}, disc_refund={disc_res}%)")
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _reserve_balance_in_tx(
    conn: sqlite3.Connection,
    user_id: int,
    requested_bal: int,
    amount_cents: int,
    payment_type: Optional[str],
) -> int:
    """Атомарно резервирует доступный баланс пользователя под RUB-доплату."""
    req = int(requested_bal or 0)
    if req <= 0 or payment_type not in RUB_AMOUNT_PAYMENT_TYPES:
        return 0
    urow = conn.execute(
        "SELECT COALESCE(personal_balance, 0) AS bal FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    avail = max(0, int(urow['bal'] or 0)) if urow else 0
    actual = min(avail, req, max(0, int(amount_cents)))
    if actual <= 0:
        return 0
    cur = conn.execute(
        "UPDATE users SET personal_balance = personal_balance - ? WHERE id = ? AND personal_balance >= ?",
        (actual, user_id, actual),
    )
    return actual if cur.rowcount > 0 else 0


def create_pending_order_from_tariff(
    user_id: int,
    tariff: Dict[str, Any],
    payment_type: Optional[str],
    vpn_key_id: Optional[int] = None,
    balance_to_deduct: int = 0,
) -> tuple[int, str]:
    """
    Создаёт pending order с суммами из уже рассчитанного тарифа (в т.ч. со скидкой).
    Атомарно освобождает старые резервы пользователя и удерживает новый резерв баланса/скидки.
    """
    _check_tariff_purchasable(tariff, payment_type, vpn_key_id)
    tariff_id = tariff.get('id')

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _release_user_pending_holds_in_tx(conn, user_id)
        priced, disc_reserved = _apply_order_discount(conn, user_id, tariff)
        amount_cents, amount_stars, period_days = charged_amounts_from_tariff(priced, payment_type)
        actual_bal = _reserve_balance_in_tx(
            conn, user_id, int(balance_to_deduct or 0), amount_cents, payment_type
        )
        remaining_cents = max(0, amount_cents - actual_bal) if actual_bal else amount_cents
        cursor = conn.execute("""
            INSERT INTO payments
            (user_id, tariff_id, order_id, payment_type, vpn_key_id,
             amount_cents, amount_stars, period_days, status, paid_at,
             balance_to_deduct, balance_reserved, discount_reserved, created_at)
            VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, 'pending', NULL, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (
            user_id, tariff_id, payment_type, vpn_key_id,
            remaining_cents,
            amount_stars,
            period_days,
            actual_bal,
            actual_bal,
            disc_reserved,
        ))
        payment_id = cursor.lastrowid
        order_id = "00" + _int_to_base62(payment_id)
        conn.execute("UPDATE payments SET order_id = ? WHERE id = ?", (order_id, payment_id))
        conn.commit()
        logger.info(
            f"Создан pending order: {order_id} (id={payment_id}, user={user_id}, "
            f"type={payment_type}, amount_cents={remaining_cents}, "
            f"balance_reserved={actual_bal}, discount_reserved={disc_reserved}%)"
        )
        return payment_id, order_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_pending_order(
    user_id: int,
    tariff_id: Optional[int],
    payment_type: Optional[str],
    vpn_key_id: Optional[int] = None,
    balance_to_deduct: int = 0,
) -> tuple[int, str]:
    """
    Создаёт pending order из тарифа БД (без персональной скидки).

    Предпочтительно использовать create_pending_order_from_tariff после get_discounted_tariff.
    """
    tariff = get_tariff_by_id(tariff_id) if tariff_id else None
    if tariff:
        return create_pending_order_from_tariff(
            user_id=user_id,
            tariff=tariff,
            payment_type=payment_type,
            vpn_key_id=vpn_key_id,
            balance_to_deduct=balance_to_deduct,
        )
    with get_db() as conn:
        cursor = conn.execute("""
            INSERT INTO payments
            (user_id, tariff_id, order_id, payment_type, vpn_key_id,
             amount_cents, amount_stars, period_days, status, paid_at, balance_to_deduct, created_at)
            VALUES (?, ?, 'pending', ?, ?, 0, 0, NULL, 'pending', NULL, 0, CURRENT_TIMESTAMP)
        """, (user_id, tariff_id, payment_type, vpn_key_id))
        payment_id = cursor.lastrowid
        order_id = "00" + _int_to_base62(payment_id)
        conn.execute("UPDATE payments SET order_id = ? WHERE id = ?", (order_id, payment_id))
        logger.info(f"Создан pending order: {order_id} (id={payment_id}, user={user_id}, type={payment_type})")
        return payment_id, order_id

def create_paid_order_external(
    order_id: str,
    user_id: int,
    tariff_id: int,
    payment_type: str,
    amount_cents: int,
    amount_stars: int,
    period_days: int
) -> bool:
    """
    Создаёт сразу оплаченный ордер (для внешних платежей).
    
    Используется когда оплата пришла извне (без предварительного pending order).
    
    Args:
        order_id: Внешний ID ордера
        user_id: ID пользователя
        tariff_id: ID тарифа
        payment_type: Тип оплаты ('crypto', 'stars')
        amount_cents: Сумма в центах
        amount_stars: Сумма в звёздах
        period_days: Срок действия
        
    Returns:
        True если успешно
    """
    try:
        with get_db() as conn:
            conn.execute("""
                INSERT INTO payments 
                (user_id, tariff_id, order_id, payment_type, vpn_key_id, 
                 amount_cents, amount_stars, period_days, status, paid_at)
                VALUES (?, ?, ?, ?, NULL, ?, ?, ?, 'pending', NULL)
            """, (
                user_id, tariff_id, order_id, payment_type,
                amount_cents, amount_stars, period_days
            ))
            logger.info(f"Создан external pending order: {order_id} (user={user_id})")
            return True
    except Exception as e:
        logger.error(f"Ошибка создания external order {order_id}: {e}")
        return False

def find_order_by_order_id(order_id: str) -> Optional[Dict[str, Any]]:
    """
    Находит платёж по order_id.
    
    Args:
        order_id: Уникальный ID ордера
    
    Returns:
        Словарь с данными платежа или None
    """
    with get_db() as conn:
        cursor = conn.execute("""
            SELECT p.*, t.duration_days, t.name as tariff_name
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.order_id = ?
        """, (order_id,))
        row = cursor.fetchone()
        return dict(row) if row else None

def complete_order(order_id: str) -> bool:
    """
    Завершает платёж: меняет статус на 'paid'.
    
    Args:
        order_id: ID ордера
    
    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute("""
            UPDATE payments 
            SET status = 'paid', paid_at = CURRENT_TIMESTAMP
            WHERE order_id = ? AND status = 'pending'
        """, (order_id,))
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Order {order_id} завершён (paid)")
        return success

def _apply_order_discount(
    conn: sqlite3.Connection,
    user_id: int,
    tariff: Dict[str, Any],
    existing_discount_reserved: int = 0,
) -> Tuple[Dict[str, Any], int]:
    """
    Скидка процентного промокода уходит в один ордер в этой же транзакции.
    Если она уже зарезервирована этим же ордером или успешно забрана у пользователя —
    сохраняется в discount_reserved. Иначе ордер считается по полной цене тарифа в БД.
    """
    pct = int(tariff.get('discount_percent') or 0)
    if pct <= 0:
        if existing_discount_reserved > 0:
            conn.execute(
                "UPDATE users SET next_discount_percent = MAX(COALESCE(next_discount_percent, 0), ?) WHERE id = ?",
                (existing_discount_reserved, user_id),
            )
        return tariff, 0
    if existing_discount_reserved > 0:
        return tariff, existing_discount_reserved
    from database.db_promos import claim_user_discount
    if claim_user_discount(conn, user_id):
        return tariff, pct
    row = conn.execute(
        "SELECT duration_days, price_cents, price_stars, price_rub, traffic_limit_gb FROM tariffs WHERE id = ?",
        (tariff.get('id'),),
    ).fetchone()
    if not row:
        return tariff, 0
    full = dict(tariff)
    full.update(dict(row))
    full['discount_percent'] = 0
    logger.info(f"Скидка user {user_id} уже использована, ордер по полной цене тарифа {tariff.get('id')}")
    return full, 0


def update_order_tariff(
    order_id: str,
    tariff_id: Optional[int],
    payment_type: Optional[str] = None,
    tariff: Optional[Dict[str, Any]] = None,
    balance_to_deduct: Optional[int] = None,
    telegram_id: Optional[int] = None,
) -> bool:
    """
    Обновляет тариф и суммы в ордере.

    Если передан tariff (скидочный) — суммы берутся из него.
    Меняется только pending-ордер на покупку (не topup), по которому ещё не
    выставлен счёт у внешнего провайдера; при telegram_id — только свой ордер.
    Возвращает False, если ордер менять нельзя — вызывающий создаёт новый.
    """
    tariff = tariff or (get_tariff_by_id(tariff_id) if tariff_id is not None else None)
    if not tariff:
        return False

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT p.id, p.user_id, p.payment_type, p.balance_to_deduct,
                   COALESCE(p.balance_reserved, 0) AS balance_reserved,
                   COALESCE(p.discount_reserved, 0) AS discount_reserved,
                   p.status, p.purpose, p.vpn_key_id,
                   p.yookassa_payment_id, p.wata_link_id, p.platega_transaction_id,
                   p.cardlink_bill_id, p.provider_invoice_id, u.telegram_id
            FROM payments p
            LEFT JOIN users u ON u.id = p.user_id
            WHERE p.order_id = ?
            """,
            (order_id,),
        ).fetchone()
        if not row:
            conn.rollback()
            return False
        if row['status'] != 'pending' or (row['purpose'] or '') == 'topup':
            logger.warning(f"update_order_tariff: ордер {order_id} не pending-покупка, изменение отклонено")
            conn.rollback()
            return False
        if telegram_id is not None and row['telegram_id'] != telegram_id:
            logger.warning(f"update_order_tariff: ордер {order_id} чужой (tg={telegram_id}), изменение отклонено")
            conn.rollback()
            return False
        if any(row[c] for c in ('yookassa_payment_id', 'wata_link_id', 'platega_transaction_id',
                                'cardlink_bill_id', 'provider_invoice_id')):
            logger.info(f"update_order_tariff: по ордеру {order_id} уже выставлен счёт, нужен новый ордер")
            conn.rollback()
            return False

        effective_type = payment_type or row['payment_type']
        _check_tariff_purchasable(tariff, effective_type, row['vpn_key_id'])

        user_id = row['user_id']
        _release_user_pending_holds_in_tx(conn, user_id, exclude_order_id=order_id)

        old_bal_res = int(row['balance_reserved'] or 0)
        if old_bal_res > 0:
            conn.execute(
                "UPDATE users SET personal_balance = COALESCE(personal_balance, 0) + ? WHERE id = ?",
                (old_bal_res, user_id),
            )

        priced, disc_reserved = _apply_order_discount(
            conn, user_id, tariff, existing_discount_reserved=int(row['discount_reserved'] or 0)
        )
        amount_cents, amount_stars, period_days = charged_amounts_from_tariff(priced, effective_type)
        requested_bal = (
            int(balance_to_deduct)
            if balance_to_deduct is not None
            else int(row['balance_to_deduct'] or 0)
        )
        actual_bal = _reserve_balance_in_tx(conn, user_id, requested_bal, amount_cents, effective_type)
        remaining_cents = max(0, amount_cents - actual_bal) if actual_bal else amount_cents

        cursor = conn.execute("""
            UPDATE payments
            SET tariff_id = ?,
                amount_cents = ?,
                amount_stars = ?,
                period_days = ?,
                payment_type = COALESCE(?, payment_type),
                balance_to_deduct = ?,
                balance_reserved = ?,
                discount_reserved = ?
            WHERE order_id = ? AND status = 'pending'
              AND yookassa_payment_id IS NULL
              AND wata_link_id IS NULL
              AND platega_transaction_id IS NULL
              AND cardlink_bill_id IS NULL
              AND (provider_invoice_id IS NULL OR provider_invoice_id = '')
        """, (
            tariff_id,
            remaining_cents,
            amount_stars,
            period_days,
            payment_type,
            actual_bal,
            actual_bal,
            disc_reserved,
            order_id,
        ))
        if cursor.rowcount == 0:
            conn.rollback()
            return False
        conn.commit()
        logger.info(f"Order {order_id} обновлен на тариф {tariff_id} (тип: {effective_type})")
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def update_payment_type(order_id: str, payment_type: str) -> bool:
    """
    Обновляет тип оплаты в ордере.
    
    Args:
        order_id: ID ордера
        payment_type: Новый тип оплаты ('crypto', 'stars')
        
    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute("""
            UPDATE payments 
            SET payment_type = ?
            WHERE order_id = ?
        """, (payment_type, order_id))
        success = cursor.rowcount > 0
        if success:
             logger.info(f"Order {order_id} тип оплаты обновлен на {payment_type}")
        return success

def update_payment_key_id(order_id: str, vpn_key_id: int) -> bool:
    """
    Привязывает созданный VPN-ключ к платежу.
    
    Args:
        order_id: ID ордера
        vpn_key_id: ID ключа
    
    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute("""
            UPDATE payments 
            SET vpn_key_id = ?
            WHERE order_id = ?
        """, (vpn_key_id, order_id))
        return cursor.rowcount > 0

def mark_order_fulfilled(order_id: str) -> None:
    """Фиксирует момент фактической выдачи (продление/создание ключа)."""
    with get_db() as conn:
        conn.execute(
            "UPDATE payments SET fulfilled_at = CURRENT_TIMESTAMP WHERE order_id = ?",
            (order_id,)
        )


def claim_order_fulfillment(order_id: str) -> bool:
    """
    Атомарно захватывает выдачу ордера.
    True = этот поток должен выполнить extend/create; False = уже выдано.
    """
    with get_db() as conn:
        cursor = conn.execute(
            """
            UPDATE payments
            SET fulfilled_at = CURRENT_TIMESTAMP
            WHERE order_id = ? AND status = 'paid' AND fulfilled_at IS NULL
            """,
            (order_id,),
        )
        return cursor.rowcount > 0


def release_order_fulfillment(order_id: str) -> None:
    """Снимает claim выдачи, чтобы retry мог повторить extend/create."""
    with get_db() as conn:
        conn.execute(
            """
            UPDATE payments
            SET fulfilled_at = NULL
            WHERE order_id = ? AND status = 'paid' AND fulfilled_at IS NOT NULL
            """,
            (order_id,),
        )


def get_unfulfilled_paid_orders(limit: int = 20) -> list:
    """
    Paid-ордера без fulfilled_at (выдача или зачисление topup оборвалось после complete_order).
    Берёт только свежие сбои за последние 7 дней.
    """
    with get_db() as conn:
        cursor = conn.execute(
            """
            SELECT * FROM payments
            WHERE status = 'paid'
              AND fulfilled_at IS NULL
              AND paid_at IS NOT NULL
              AND datetime(paid_at) > datetime('now', '-7 days')
            ORDER BY paid_at ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [dict(r) for r in cursor.fetchall()]


def mark_referral_paid(order_id: str) -> bool:
    """Ставит referral_paid_at, если ещё не стоял. True = только что отметили."""
    with get_db() as conn:
        cursor = conn.execute("""
            UPDATE payments
            SET referral_paid_at = CURRENT_TIMESTAMP
            WHERE order_id = ? AND referral_paid_at IS NULL
        """, (order_id,))
        return cursor.rowcount > 0


def mark_user_notified(order_id: str) -> bool:
    """Ставит user_notified_at, если ещё не стоял. True = только что отметили."""
    with get_db() as conn:
        cursor = conn.execute("""
            UPDATE payments
            SET user_notified_at = CURRENT_TIMESTAMP
            WHERE order_id = ? AND user_notified_at IS NULL
        """, (order_id,))
        return cursor.rowcount > 0


def claim_balance_to_deduct(order_id: str) -> int:
    """
    Атомарно финализирует списание частичного баланса по ордеру.
    - Если сумма уже была удержана в balance_reserved (> 0) при создании ордера,
      помечает резерв финализированным (balance_reserved = -balance_reserved),
      НЕ меняя balance_to_deduct (нужен для расчёта рефералки) и НЕ списывая повторно с users.
    - Если это legacy-ордер без резерва (balance_reserved == 0, balance_to_deduct > 0),
      атомарно списывает сумму с users.personal_balance и фиксирует balance_reserved = -deducted.
    Возвращает фактически подтверждённую сумму списания с баланса при первом вызове и 0 при повторных.
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT id, user_id, status, COALESCE(purpose, '') AS purpose,
                   COALESCE(balance_to_deduct, 0) AS balance_to_deduct,
                   COALESCE(balance_reserved, 0) AS balance_reserved
            FROM payments
            WHERE order_id = ?
            """,
            (order_id,),
        ).fetchone()
        if not row or row['purpose'] == 'topup' or row['status'] == 'canceled':
            conn.rollback()
            return 0
        reserved = int(row['balance_reserved'] or 0)
        bal = int(row['balance_to_deduct'] or 0)
        if reserved < 0:
            conn.rollback()
            return 0
        if reserved > 0:
            cur = conn.execute(
                "UPDATE payments SET balance_reserved = ? WHERE id = ? AND balance_reserved = ?",
                (-reserved, row['id'], reserved),
            )
            if cur.rowcount > 0:
                conn.commit()
                return reserved
            conn.rollback()
            return 0
        if bal > 0:
            urow = conn.execute(
                "SELECT COALESCE(personal_balance, 0) AS bal FROM users WHERE id = ?",
                (row['user_id'],),
            ).fetchone()
            avail = max(0, int(urow['bal'] or 0)) if urow else 0
            actual = min(avail, bal)
            if actual > 0:
                conn.execute(
                    "UPDATE users SET personal_balance = personal_balance - ? WHERE id = ? AND personal_balance >= ?",
                    (actual, row['user_id'], actual),
                )
            conn.execute(
                "UPDATE payments SET balance_reserved = ?, balance_to_deduct = ? WHERE id = ? AND COALESCE(balance_reserved, 0) = 0",
                (-max(actual, 1), actual, row['id']),
            )
            conn.commit()
            return actual
        conn.rollback()
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_paid_auto_renew_order(
    user_id: int,
    tariff_id: Optional[int],
    vpn_key_id: int,
    amount_cents: int,
    period_days: int,
) -> str:
    """Записывает успешное автопродление с баланса в таблицу payments для аудита и истории."""
    with get_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO payments
            (user_id, tariff_id, order_id, payment_type, vpn_key_id,
             amount_cents, amount_stars, period_days, status,
             paid_at, fulfilled_at, referral_paid_at, user_notified_at, created_at)
            VALUES (?, ?, 'pending', 'balance', ?, ?, 0, ?, 'paid',
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (user_id, tariff_id, vpn_key_id, int(amount_cents), int(period_days)),
        )
        payment_id = cursor.lastrowid
        order_id = "00" + _int_to_base62(payment_id)
        conn.execute("UPDATE payments SET order_id = ? WHERE id = ?", (order_id, payment_id))
        logger.info(f"Записан ордер автопродления: {order_id} (key={vpn_key_id}, {amount_cents} коп)")
        return order_id


def get_pending_orders_for_polling(max_age_hours: int = 3, limit: int = 30) -> List[Dict[str, Any]]:
    """
    Возвращает свежие pending-ордера внешних провайдеров, по которым выставлен инвойс,
    для фонового опроса статуса (fallback если webhook не дошёл).
    """
    with get_db() as conn:
        cursor = conn.execute(
            """
            SELECT *
            FROM payments
            WHERE status = 'pending'
              AND (
                  created_at IS NULL
                  OR datetime(created_at) >= datetime('now', ?)
              )
              AND (
                  (payment_type = 'yookassa_qr' AND yookassa_payment_id IS NOT NULL AND yookassa_payment_id != '')
                  OR (payment_type = 'wata' AND wata_link_id IS NOT NULL AND wata_link_id != '')
                  OR (payment_type = 'platega' AND platega_transaction_id IS NOT NULL AND platega_transaction_id != '')
                  OR (payment_type = 'cardlink' AND cardlink_bill_id IS NOT NULL AND cardlink_bill_id != '')
                  OR (payment_type IN ('cryptobot', 'heleket') AND provider_invoice_id IS NOT NULL AND provider_invoice_id != '' AND provider_invoice_id != 'reserved')
              )
            ORDER BY id DESC
            LIMIT ?
            """,
            (f"-{int(max_age_hours)} hours", int(limit)),
        )
        return [dict(r) for r in cursor.fetchall()]


def cleanup_stale_pending_orders(hold_ttl_minutes: int = 120, delete_age_hours: int = 24) -> Tuple[int, int]:
    """
    1) Освобождает удержанные резервы (balance_reserved / discount_reserved) по зависшим
       pending-ордерам старше hold_ttl_minutes, переводя их в 'canceled'.
    2) Удаляет пустые брошенные pending-ордера без внешних инвойсов и резервов старше delete_age_hours.
    """
    conn = get_connection()
    released = 0
    deleted = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        stale_holds = conn.execute(
            """
            SELECT id, user_id, order_id,
                   COALESCE(balance_reserved, 0) AS balance_reserved,
                   COALESCE(discount_reserved, 0) AS discount_reserved
            FROM payments
            WHERE status = 'pending'
              AND created_at IS NOT NULL
              AND datetime(created_at) < datetime('now', ?)
              AND (COALESCE(balance_reserved, 0) > 0 OR COALESCE(discount_reserved, 0) > 0)
            """,
            (f"-{int(hold_ttl_minutes)} minutes",),
        ).fetchall()
        for r in stale_holds:
            cur = conn.execute(
                """
                UPDATE payments
                SET status = 'canceled', balance_to_deduct = 0, balance_reserved = 0, discount_reserved = 0
                WHERE id = ? AND status = 'pending'
                """,
                (r['id'],),
            )
            if cur.rowcount > 0:
                bal_res = int(r['balance_reserved'] or 0)
                disc_res = int(r['discount_reserved'] or 0)
                if bal_res > 0:
                    conn.execute(
                        "UPDATE users SET personal_balance = COALESCE(personal_balance, 0) + ? WHERE id = ?",
                        (bal_res, r['user_id']),
                    )
                if disc_res > 0:
                    conn.execute(
                        "UPDATE users SET next_discount_percent = MAX(COALESCE(next_discount_percent, 0), ?) WHERE id = ?",
                        (disc_res, r['user_id']),
                    )
                released += 1

        del_cur = conn.execute(
            """
            DELETE FROM payments
            WHERE status = 'pending'
              AND created_at IS NOT NULL
              AND datetime(created_at) < datetime('now', ?)
              AND COALESCE(balance_reserved, 0) = 0
              AND COALESCE(discount_reserved, 0) = 0
              AND yookassa_payment_id IS NULL
              AND wata_link_id IS NULL
              AND platega_transaction_id IS NULL
              AND cardlink_bill_id IS NULL
              AND (provider_invoice_id IS NULL OR provider_invoice_id = '')
            """,
            (f"-{int(delete_age_hours)} hours",),
        )
        deleted = del_cur.rowcount
        conn.commit()
        if released or deleted:
            logger.info(f"Очистка pending-ордеров: освобождено резервов={released}, удалено пустых={deleted}")
        return released, deleted
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def has_recent_balance_payment(user_id: int, tariff_id: int, vpn_key_id: Optional[int], seconds: int = 20) -> bool:
    """Та же покупка с баланса только что прошла — защита от двойного нажатия."""
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM payments
            WHERE user_id = ? AND tariff_id = ? AND payment_type = 'balance' AND status = 'paid'
              AND ((? IS NULL AND vpn_key_id IS NULL) OR vpn_key_id = ?)
              AND paid_at > datetime('now', ?)
            LIMIT 1
            """,
            (user_id, tariff_id, vpn_key_id, vpn_key_id, f"-{int(seconds)} seconds"),
        ).fetchone()
        return row is not None


def save_provider_invoice_id(order_id: str, invoice_id: str) -> bool:
    """
    Сохраняет универсальный ID инвойса провайдера (CryptoBot, Heleket).

    Args:
        order_id: Наш внутренний order_id
        invoice_id: ID инвойса в системе провайдера
    """
    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE payments SET provider_invoice_id = ? WHERE order_id = ?",
            (invoice_id, order_id)
        )
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Сохранён provider_invoice_id={invoice_id} для order_id={order_id}")
        return success


def find_order_by_provider_invoice_id(invoice_id: str) -> Optional[Dict[str, Any]]:
    """Находит ордер по ID инвойса провайдера (CryptoBot, Heleket)."""
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT * FROM payments WHERE provider_invoice_id = ?",
            (invoice_id,)
        )
        row = cursor.fetchone()
        return dict(row) if row else None


def create_pending_topup_order(user_id: int, amount_cents: int, payment_type: str) -> tuple[int, str]:
    """
    Создаёт pending order пополнения баланса (purpose='topup').

    Args:
        user_id: Внутренний ID пользователя
        amount_cents: Сумма пополнения в копейках
        payment_type: Способ оплаты

    Returns:
        Кортеж (payment_id, order_id)
    """
    with get_db() as conn:
        cursor = conn.execute("""
            INSERT INTO payments
            (user_id, tariff_id, order_id, payment_type, vpn_key_id,
             amount_cents, amount_stars, period_days, status, paid_at, purpose, created_at)
            VALUES (?, NULL, 'pending', ?, NULL, ?, 0, NULL, 'pending', NULL, 'topup', CURRENT_TIMESTAMP)
        """, (user_id, payment_type, amount_cents))
        payment_id = cursor.lastrowid
        order_id = "00" + _int_to_base62(payment_id)
        conn.execute("UPDATE payments SET order_id = ? WHERE id = ?", (order_id, payment_id))
        logger.info(f"Создан pending topup order: {order_id} (user={user_id}, {amount_cents} коп)")
        return payment_id, order_id


def is_order_already_paid(order_id: str) -> bool:
    """
    Проверяет, был ли ордер уже оплачен.
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT status FROM payments WHERE order_id = ?",
            (order_id,)
        )
        row = cursor.fetchone()
        return bool(row and row['status'] == 'paid')


def is_order_fulfilled(order_id: str) -> bool:
    """Проверяет, завершена ли фактическая выдача (status='paid' и fulfilled_at IS NOT NULL)."""
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT status, fulfilled_at FROM payments WHERE order_id = ?",
            (order_id,),
        )
        row = cursor.fetchone()
        return bool(row and row['status'] == 'paid' and row['fulfilled_at'] is not None)

def get_key_payments_history(key_id: int) -> List[Dict[str, Any]]:
    """
    Получает историю платежей по ключу.
    
    Args:
        key_id: ID ключа
    
    Returns:
        Список платежей с названиями тарифов
    """
    with get_db() as conn:
        cursor = conn.execute("""
            SELECT p.*, t.name as tariff_name
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.vpn_key_id = ? AND p.status = 'paid'
            ORDER BY p.paid_at DESC
        """, (key_id,))
        return [dict(row) for row in cursor.fetchall()]

def get_referral_levels() -> List[Dict[str, Any]]:
    """
    Получить все уровни реферальной системы.
    
    Returns:
        Список [{level_number, percent, enabled}, ...]
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT level_number, percent, enabled FROM referral_levels ORDER BY level_number"
        )
        return [dict(row) for row in cursor.fetchall()]

def get_active_referral_levels() -> List[tuple]:
    """
    Получить только включённые уровни.
    
    Returns:
        Список кортежей [(level_num, percent), ...]
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT level_number, percent FROM referral_levels WHERE enabled = 1 ORDER BY level_number"
        )
        return [(row['level_number'], row['percent']) for row in cursor.fetchall()]

def update_referral_level(level_number: int, percent: int, enabled: bool) -> bool:
    """
    Обновить уровень реферальной системы.
    
    Args:
        level_number: Номер уровня (1, 2, 3)
        percent: Процент (1-100)
        enabled: Включён ли уровень
    
    Returns:
        True если успешно
    """
    with get_db() as conn:
        cursor = conn.execute(
            "UPDATE referral_levels SET percent = ?, enabled = ? WHERE level_number = ?",
            (percent, 1 if enabled else 0, level_number)
        )
        success = cursor.rowcount > 0
        if success:
            logger.info(f"Уровень {level_number} обновлён: {percent}%, enabled={enabled}")
        return success

def get_referral_stats(user_id: int) -> List[Dict[str, Any]]:
    """
    Статистика по уровням для пользователя.
    
    Args:
        user_id: Внутренний ID пользователя (реферера)
    
    Returns:
        Список [{level, count, total_reward_cents, total_reward_days}, ...]
    """
    with get_db() as conn:
        cursor = conn.execute("""
            SELECT 
                level,
                COUNT(*) as paying_count,
                COALESCE(SUM(total_reward_cents), 0) as total_reward_cents,
                COALESCE(SUM(total_reward_days), 0) as total_reward_days
            FROM referral_stats
            WHERE referrer_id = ?
            GROUP BY level
            ORDER BY level
        """, (user_id,))
        rewards = {row['level']: dict(row) for row in cursor.fetchall()}
        
        # Общее количество приглашенных по уровням
        # Используем рекурсивный CTE (WITH RECURSIVE) для получения дерева рефералов
        cursor = conn.execute("""
            WITH RECURSIVE referral_tree(id, level) AS (
                SELECT id, 1 
                FROM users 
                WHERE referred_by = ?
                UNION ALL
                SELECT u.id, rt.level + 1 
                FROM users u
                JOIN referral_tree rt ON u.referred_by = rt.id
                WHERE rt.level < 10
            )
            SELECT level, COUNT(*) as total_count 
            FROM referral_tree 
            GROUP BY level
        """, (user_id,))
        counts = {row['level']: row['total_count'] for row in cursor.fetchall()}
        
        result = []
        # Объединяем данные (и те, где есть вознаграждения, и те, где есть только регистрации)
        all_levels = set(list(rewards.keys()) + list(counts.keys()))
        for level in sorted(all_levels):
            rew = rewards.get(level, {
                'level': level,
                'total_reward_cents': 0,
                'total_reward_days': 0
            })
            # Заменяем 'count' на 'total_count', чтобы показывать всех приглашённых
            rew['count'] = counts.get(level, 0)
            result.append(rew)
            
        return result

def update_referral_stat(
    referrer_id: int, 
    referral_id: int, 
    level: int, 
    reward_cents: int, 
    reward_days: int
) -> bool:
    """
    Обновить статистику реферала (INSERT ON CONFLICT DO UPDATE).
    
    Args:
        referrer_id: ID реферера
        referral_id: ID реферала
        level: Уровень (1, 2, 3)
        reward_cents: Вознаграждение в копейках
        reward_days: Вознаграждение в днях
    
    Returns:
        True если успешно
    """
    with get_db() as conn:
        conn.execute("""
            INSERT INTO referral_stats (referrer_id, referral_id, level, total_payments_count, total_reward_cents, total_reward_days)
            VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(referrer_id, referral_id, level) DO UPDATE SET
                total_payments_count = total_payments_count + 1,
                total_reward_cents = total_reward_cents + excluded.total_reward_cents,
                total_reward_days = total_reward_days + excluded.total_reward_days
        """, (referrer_id, referral_id, level, reward_cents, reward_days))
        return True

def is_referral_enabled() -> bool:
    """Включена ли реферальная система."""
    return get_setting('referral_enabled', '0') == '1'

def get_referral_reward_type() -> str:
    """Тип начисления: 'days' или 'balance'."""
    return get_setting('referral_reward_type', 'days')

def get_referral_conditions_text() -> str:
    """Текст условий реферальной программы."""
    return get_setting('referral_conditions_text', '')

def update_referral_setting(key: str, value: str) -> bool:
    """
    Обновить настройку реферальной системы.
    
    Args:
        key: Ключ настройки
        value: Значение
    
    Returns:
        True если успешно
    """
    return set_setting(key, value) is not None
