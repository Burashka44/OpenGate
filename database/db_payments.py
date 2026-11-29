import sqlite3
import logging
import secrets
import string
import datetime
from typing import Optional, List, Dict, Any, Tuple
from .connection import get_db

logger = logging.getLogger(__name__)
BASE62_ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'

from .db_tariffs import get_tariff_by_id
from .db_settings import get_setting, set_setting


__all__ = [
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
    'find_order_by_order_id',
    'complete_order',
    'update_order_tariff',
    'update_payment_type',
    'update_payment_key_id',
    'is_order_already_paid',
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
    'get_key_payments_history',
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
    Получает статистику оплат пользователя.
    
    Args:
        user_id: Внутренний ID пользователя
    
    Returns:
        Словарь со статистикой:
        - total_payments: количество платежей
        - total_amount_cents: общая сумма в центах
        - total_amount_stars: общая сумма в звёздах
        - last_payment_at: дата последней оплаты
        - tariffs: список уникальных тарифов
    """
    with get_db() as conn:
        # Общая статистика
        cursor = conn.execute("""
            SELECT 
                COUNT(*) as total_payments,
                COALESCE(SUM(CASE WHEN payment_type = 'crypto' THEN amount_cents ELSE 0 END), 0) as total_amount_cents,
                COALESCE(SUM(CASE WHEN payment_type = 'stars' THEN amount_stars ELSE 0 END), 0) as total_amount_stars,
                COALESCE(SUM(CASE WHEN payment_type = 'cards' THEN t.price_rub ELSE 0 END), 0) as total_amount_rub,
                MAX(paid_at) as last_payment_at
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.user_id = ? AND p.status = 'paid'
        """, (user_id,))
        stats = dict(cursor.fetchone())
        
        # Уникальные тарифы
        cursor = conn.execute("""
            SELECT DISTINCT t.name 
            FROM payments p
            JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.user_id = ?
        """, (user_id,))
        stats['tariffs'] = [row['name'] for row in cursor.fetchall()]
        
        return stats

def get_daily_payments_stats() -> Dict[str, Any]:
    """
    Получает статистику платежей за последние 24 часа.
    
    Returns:
        Словарь со статистикой:
        - paid_count: количество успешных платежей
        - paid_cents: сумма успешных в центах
        - paid_stars: сумма успешных в звёздах
        - pending_count: количество ожидающих (неоплаченных)
    """
    with get_db() as conn:
        # 1. Считаем USDT (crypto)
        cursor = conn.execute("""
            SELECT 
                COUNT(*) as count,
                COALESCE(SUM(amount_cents), 0) as total_cents
            FROM payments
            WHERE status = 'paid' 
            AND payment_type = 'crypto'
            AND paid_at >= datetime('now', '-1 day')
        """)
        crypto_row = cursor.fetchone()
        
        # 2. Считаем Stars
        cursor = conn.execute("""
            SELECT 
                COUNT(*) as count,
                COALESCE(SUM(amount_stars), 0) as total_stars
            FROM payments
            WHERE status = 'paid' 
            AND payment_type = 'stars'
            AND paid_at >= datetime('now', '-1 day')
        """)
        stars_row = cursor.fetchone()
        
        # 3. Считаем Карты (Cards - Рубли)
        cursor = conn.execute("""
            SELECT 
                COUNT(*) as count,
                COALESCE(SUM(t.price_rub), 0) as total_rub
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.status = 'paid' 
            AND p.payment_type = 'cards'
            AND p.paid_at >= datetime('now', '-1 day')
        """)
        cards_row = cursor.fetchone()
        
        # 4. Считаем QR-оплату (ЮКасса QR/СБП - Рубли)
        cursor = conn.execute("""
            SELECT
                COUNT(*) as count,
                COALESCE(SUM(t.price_rub), 0) as total_rub
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.status = 'paid'
            AND p.payment_type = 'yookassa_qr'
            AND p.paid_at >= datetime('now', '-1 day')
        """)
        qr_row = cursor.fetchone()

        # 5. Считаем WATA (Карта/СБП - Рубли)
        cursor = conn.execute("""
            SELECT
                COUNT(*) as count,
                COALESCE(SUM(t.price_rub), 0) as total_rub
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.status = 'paid'
            AND p.payment_type = 'wata'
            AND p.paid_at >= datetime('now', '-1 day')
        """)
        wata_row = cursor.fetchone()

        # 6. Считаем Platega (СБП - Рубли)
        cursor = conn.execute("""
            SELECT
                COUNT(*) as count,
                COALESCE(SUM(t.price_rub), 0) as total_rub
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.status = 'paid'
            AND p.payment_type = 'platega'
            AND p.paid_at >= datetime('now', '-1 day')
        """)
        platega_row = cursor.fetchone()

        # 7. Считаем Cardlink (Карта/СБП - Рубли)
        cursor = conn.execute("""
            SELECT
                COUNT(*) as count,
                COALESCE(SUM(t.price_rub), 0) as total_rub
            FROM payments p
            LEFT JOIN tariffs t ON p.tariff_id = t.id
            WHERE p.status = 'paid'
            AND p.payment_type = 'cardlink'
            AND p.paid_at >= datetime('now', '-1 day')
        """)
        cardlink_row = cursor.fetchone()

        paid_count = (crypto_row['count'] if crypto_row else 0) + \
                     (stars_row['count'] if stars_row else 0) + \
                     (cards_row['count'] if cards_row else 0) + \
                     (qr_row['count'] if qr_row else 0) + \
                     (wata_row['count'] if wata_row else 0) + \
                     (platega_row['count'] if platega_row else 0) + \
                     (cardlink_row['count'] if cardlink_row else 0)
        total_cents = crypto_row['total_cents'] if crypto_row else 0
        total_stars = stars_row['total_stars'] if stars_row else 0
        total_rub = (cards_row['total_rub'] if cards_row else 0) + \
                    (qr_row['total_rub'] if qr_row else 0) + \
                    (wata_row['total_rub'] if wata_row else 0) + \
                    (platega_row['total_rub'] if platega_row else 0) + \
                    (cardlink_row['total_rub'] if cardlink_row else 0)
        
        return {
            'paid_count': paid_count,
            'paid_cents': total_cents,
            'paid_stars': total_stars,
            'paid_rub': total_rub,
            'pending_count': 0 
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


def create_pending_order_from_tariff(
    user_id: int,
    tariff: Dict[str, Any],
    payment_type: Optional[str],
    vpn_key_id: Optional[int] = None,
    balance_to_deduct: int = 0,
) -> tuple[int, str]:
    """
    Создаёт pending order с суммами из переданного тарифа (уже со скидкой).

    Handlers должны передавать результат get_discounted_tariff, а не сырой тариф из БД.
    """
    _check_tariff_purchasable(tariff, payment_type, vpn_key_id)
    tariff_id = tariff.get('id')

    with get_db() as conn:
        priced = _apply_order_discount(conn, user_id, tariff)
        amount_cents, amount_stars, period_days = charged_amounts_from_tariff(priced, payment_type)
        # Partial balance: в amount_cents пишем оставшуюся к оплате сумму (если доплата).
        remaining_cents = amount_cents
        if balance_to_deduct and payment_type in RUB_AMOUNT_PAYMENT_TYPES:
            remaining_cents = max(0, amount_cents - int(balance_to_deduct))
        cursor = conn.execute("""
            INSERT INTO payments
            (user_id, tariff_id, order_id, payment_type, vpn_key_id,
             amount_cents, amount_stars, period_days, status, paid_at, balance_to_deduct)
            VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, 'pending', NULL, ?)
        """, (
            user_id, tariff_id, payment_type, vpn_key_id,
            remaining_cents if balance_to_deduct else amount_cents,
            amount_stars,
            period_days,
            int(balance_to_deduct or 0),
        ))
        payment_id = cursor.lastrowid
        order_id = "00" + _int_to_base62(payment_id)
        conn.execute("UPDATE payments SET order_id = ? WHERE id = ?", (order_id, payment_id))
        logger.info(
            f"Создан pending order: {order_id} (id={payment_id}, user={user_id}, "
            f"type={payment_type}, amount_cents={remaining_cents if balance_to_deduct else amount_cents}, "
            f"balance_to_deduct={balance_to_deduct})"
        )
        return payment_id, order_id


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
             amount_cents, amount_stars, period_days, status, paid_at, balance_to_deduct)
            VALUES (?, ?, 'pending', ?, ?, 0, 0, NULL, 'pending', NULL, ?)
        """, (user_id, tariff_id, payment_type, vpn_key_id, int(balance_to_deduct or 0)))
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

def _apply_order_discount(conn, user_id: int, tariff: Dict[str, Any]) -> Dict[str, Any]:
    """
    Скидка процентного промокода уходит в один ордер в этой же транзакции.
    Если её уже забрали — ордер считается по цене тарифа в БД.
    """
    if int(tariff.get('discount_percent') or 0) <= 0:
        return tariff
    from database.db_promos import claim_user_discount
    if claim_user_discount(conn, user_id):
        return tariff
    row = conn.execute(
        "SELECT duration_days, price_cents, price_stars, price_rub, traffic_limit_gb FROM tariffs WHERE id = ?",
        (tariff.get('id'),),
    ).fetchone()
    if not row:
        return tariff
    full = dict(tariff)
    full.update(dict(row))
    full['discount_percent'] = 0
    logger.info(f"Скидка user {user_id} уже использована, ордер по полной цене тарифа {tariff.get('id')}")
    return full


def update_order_tariff(
    order_id: str,
    tariff_id: int,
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
    tariff = tariff or get_tariff_by_id(tariff_id)
    if not tariff:
        return False

    with get_db() as conn:
        row = conn.execute(
            """
            SELECT p.user_id, p.payment_type, p.balance_to_deduct, p.status, p.purpose, p.vpn_key_id,
                   p.yookassa_payment_id, p.wata_link_id, p.platega_transaction_id,
                   p.cardlink_bill_id, p.provider_invoice_id, u.telegram_id
            FROM payments p
            LEFT JOIN users u ON u.id = p.user_id
            WHERE p.order_id = ?
            """,
            (order_id,)
        ).fetchone()
        if not row:
            return False
        if row['status'] != 'pending' or (row['purpose'] or '') == 'topup':
            logger.warning(f"update_order_tariff: ордер {order_id} не pending-покупка, изменение отклонено")
            return False
        if telegram_id is not None and row['telegram_id'] != telegram_id:
            logger.warning(f"update_order_tariff: ордер {order_id} чужой (tg={telegram_id}), изменение отклонено")
            return False
        if any(row[c] for c in ('yookassa_payment_id', 'wata_link_id', 'platega_transaction_id',
                                'cardlink_bill_id', 'provider_invoice_id')):
            logger.info(f"update_order_tariff: по ордеру {order_id} уже выставлен счёт, нужен новый ордер")
            return False
        _check_tariff_purchasable(tariff, payment_type or row['payment_type'], row['vpn_key_id'])
        tariff = _apply_order_discount(conn, row['user_id'], tariff)
        effective_type = payment_type or row['payment_type']
        amount_cents, amount_stars, period_days = charged_amounts_from_tariff(tariff, effective_type)
        bal = int(balance_to_deduct) if balance_to_deduct is not None else int(row['balance_to_deduct'] or 0)
        if bal and effective_type in RUB_AMOUNT_PAYMENT_TYPES:
            amount_cents = max(0, amount_cents - bal)

        cursor = conn.execute("""
            UPDATE payments
            SET tariff_id = ?,
                amount_cents = ?,
                amount_stars = ?,
                period_days = ?,
                payment_type = COALESCE(?, payment_type),
                balance_to_deduct = ?,
                provider_invoice_id = COALESCE(NULLIF(provider_invoice_id, ''), 'reserved')
            WHERE order_id = ? AND status = 'pending'
              AND (provider_invoice_id IS NULL OR provider_invoice_id = '')
        """, (
            tariff_id,
            amount_cents,
            amount_stars,
            period_days,
            payment_type,
            bal,
            order_id,
        ))
        success = cursor.rowcount > 0
        if not success:
            conn.rollback()
            return False
        logger.info(f"Order {order_id} обновлен на тариф {tariff_id} (тип: {payment_type})")
        return True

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
    Paid-ордера без fulfilled_at (выдача оборвалась после complete_order).
    Не трогает topup старше 7 дней без vpn_key — только свежие сбои.
    """
    with get_db() as conn:
        cursor = conn.execute(
            """
            SELECT * FROM payments
            WHERE status = 'paid'
              AND fulfilled_at IS NULL
              AND (purpose IS NULL OR purpose != 'topup')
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
    Атомарно забирает balance_to_deduct (ставит 0).
    Возвращает сумму к списанию или 0, если уже забрали / нечего списывать.
    """
    with get_db() as conn:
        row = conn.execute(
            "SELECT balance_to_deduct FROM payments WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if not row:
            return 0
        bal = int(row['balance_to_deduct'] or 0)
        if bal <= 0:
            return 0
        cursor = conn.execute(
            """
            UPDATE payments
            SET balance_to_deduct = 0
            WHERE order_id = ? AND balance_to_deduct = ?
            """,
            (order_id, bal),
        )
        if cursor.rowcount > 0:
            return bal
        return 0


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
             amount_cents, amount_stars, period_days, status, paid_at, purpose)
            VALUES (?, NULL, 'pending', ?, NULL, ?, 0, NULL, 'pending', NULL, 'topup')
        """, (user_id, payment_type, amount_cents))
        payment_id = cursor.lastrowid
        order_id = "00" + _int_to_base62(payment_id)
        conn.execute("UPDATE payments SET order_id = ? WHERE id = ?", (order_id, payment_id))
        logger.info(f"Создан pending topup order: {order_id} (user={user_id}, {amount_cents} коп)")
        return payment_id, order_id


def is_order_already_paid(order_id: str) -> bool:
    """
    Проверяет, был ли ордер уже оплачен.
    
    Args:
        order_id: ID ордера
    
    Returns:
        True если статус = 'paid'
    """
    with get_db() as conn:
        cursor = conn.execute(
            "SELECT status FROM payments WHERE order_id = ?",
            (order_id,)
        )
        row = cursor.fetchone()
        return row and row['status'] == 'paid'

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
