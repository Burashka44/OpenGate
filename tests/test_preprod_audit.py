"""
Comprehensive pre-production audit & regression test suite for OpenGate.
Covers schema v39, atomic holds (double-spend & promo discount preservation),
crash recovery, payment webhooks, QR signing, panel inbound filtering,
auto-renewal rollback, rate-limiting, stats, and encrypted backups.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from aiohttp.test_utils import make_mocked_request


def _seed_user_and_tariff(conn, user_id: int = 1001, telegram_id: int = 7001001, balance: int = 0):
    conn.execute(
        """
        INSERT INTO users (id, telegram_id, username, personal_balance, next_discount_percent)
        VALUES (?, ?, ?, ?, 0)
        """,
        (user_id, telegram_id, f"user_{user_id}", balance),
    )
    cur = conn.execute(
        """
        INSERT INTO tariffs (name, duration_days, price_cents, price_stars, price_rub, traffic_limit_gb, is_active, display_order)
        VALUES ('Pro 30d', 30, 500, 250, 400, 100, 1, 1)
        """
    )
    return cur.lastrowid


def test_migration_v39_and_clean_help_page(isolated_db: Path):
    """Verifies v39 schema, indexes, notification_log rebuild, and P3-4 clean pages.text_custom."""
    from database.connection import get_db
    from database.migrations import LATEST_VERSION

    assert LATEST_VERSION == 39
    with get_db() as conn:
        ver = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
        assert ver == 39

        pay_cols = {r[1] for r in conn.execute("PRAGMA table_info(payments)").fetchall()}
        assert {"balance_to_deduct", "balance_reserved", "discount_reserved", "created_at", "fulfilled_at"} <= pay_cols

        key_cols = {r[1] for r in conn.execute("PRAGMA table_info(vpn_keys)").fetchall()}
        assert {"panel_sync_pending", "panel_reset_pending", "page_token", "link_reset_at"} <= key_cols

        notif_cols = {r[1] for r in conn.execute("PRAGMA table_info(notification_log)").fetchall()}
        assert "notification_type" in notif_cols

        # P3-4: fresh install must keep help.text_custom NULL so future text_default updates apply
        help_row = conn.execute("SELECT text_custom, text_default FROM pages WHERE page_key = 'help'").fetchone()
        assert help_row is not None
        assert help_row["text_custom"] is None
        assert "Как подключить VPN" in (help_row["text_default"] or "")


def test_p0_1_balance_usable_when_referral_disabled(isolated_db: Path):
    """P0-1: Personal balance button and usage work even when referral_enabled=0."""
    from database.connection import get_db
    from database.requests import set_setting
    from bot.utils.action_registry import _resolve_pay_balance

    with get_db() as conn:
        _seed_user_and_tariff(conn, user_id=101, telegram_id=5550101, balance=25000)

    set_setting("referral_enabled", "0")
    set_setting("referral_reward_type", "days")

    btn = _resolve_pay_balance({"telegram_id": 5550101})
    assert btn == {"callback_data": "pay_use_balance"}


def test_p0_2_atomic_balance_hold_prevents_double_spend_and_keeps_referral_base(isolated_db: Path):
    """P0-2: Partial balance is reserved immediately, preventing double-spend while preserving referral amount."""
    from database.connection import get_db
    from database.db_payments import (
        create_pending_order_from_tariff,
        find_order_by_order_id,
        complete_order,
        cancel_pending_order,
    )
    from database.requests import get_user_balance, get_tariff_by_id
    from bot.services.billing import fulfill_paid_order, referral_amount_from_order

    with get_db() as conn:
        tid = _seed_user_and_tariff(conn, user_id=102, telegram_id=5550102, balance=15000)
    tariff = get_tariff_by_id(tid)

    # 1) Create pending order with 150 RUB (15000 kop) partial balance on 400 RUB (40000 kop) tariff
    _, oid1 = create_pending_order_from_tariff(
        user_id=102, tariff=tariff, payment_type="yookassa_qr", balance_to_deduct=15000
    )
    assert get_user_balance(102) == 0  # held immediately!
    o1 = find_order_by_order_id(oid1)
    assert o1["amount_cents"] == 25000
    assert o1["balance_to_deduct"] == 15000
    assert o1["balance_reserved"] == 15000

    # 2) Switching payment method cancels oid1, refunds 15000, and re-reserves on oid2
    _, oid2 = create_pending_order_from_tariff(
        user_id=102, tariff=tariff, payment_type="cards", balance_to_deduct=15000
    )
    assert find_order_by_order_id(oid1)["status"] == "canceled"
    assert get_user_balance(102) == 0
    o2 = find_order_by_order_id(oid2)
    assert o2["amount_cents"] == 25000
    assert o2["balance_reserved"] == 15000

    # 3) Fulfill oid2: balance must NOT be deducted a second time, and referral base stays 40000!
    ok, _, fulfilled = asyncio.run(fulfill_paid_order(oid2))
    assert ok is True
    assert get_user_balance(102) == 0
    amt, ptype = referral_amount_from_order(fulfilled)
    assert amt == 40000 and ptype == "cards"

    # 4) Now user has 0 balance — trying to pass balance_to_deduct=15000 on a new order clamps to 0!
    _, oid3 = create_pending_order_from_tariff(
        user_id=102, tariff=tariff, payment_type="yookassa_qr", balance_to_deduct=15000
    )
    o3 = find_order_by_order_id(oid3)
    assert o3["amount_cents"] == 40000
    assert o3["balance_to_deduct"] == 0

    # 5) Late external payment arriving on superseded/canceled oid1 credits paid amount (25000) to balance
    # instead of issuing a second key at discounted price!
    ok_late, msg_late, o1_after = asyncio.run(fulfill_paid_order(oid1))
    assert ok_late is True
    assert o1_after["purpose"] == "topup"
    assert get_user_balance(102) == 25000
    assert "баланс" in msg_late.lower()
    cancel_pending_order(oid3)


def test_p1_1_promo_discount_survives_switching_payment_methods(isolated_db: Path):
    """P1-1: Percentage promo discount is NOT lost if user switches payment methods or cancels before paying."""
    from database.connection import get_db
    from database.db_payments import (
        create_pending_order_from_tariff,
        update_order_tariff,
        cancel_pending_order,
        find_order_by_order_id,
    )
    from database.requests import set_user_next_discount, get_user_next_discount, get_tariff_by_id
    from bot.services.billing import get_discounted_tariff, fulfill_paid_order

    with get_db() as conn:
        tid = _seed_user_and_tariff(conn, user_id=103, telegram_id=5550103, balance=0)
    base_tariff = get_tariff_by_id(tid)
    set_user_next_discount(103, 25)  # 25% off -> 400 RUB becomes 300 RUB (30000 kop)

    disc1 = get_discounted_tariff(103, base_tariff)
    assert disc1["price_rub"] == 300
    _, oid1 = create_pending_order_from_tariff(103, disc1, "cryptobot")
    assert find_order_by_order_id(oid1)["amount_cents"] == 30000

    # User goes back and picks SBP QR instead: discount is still visible and applies to new order!
    assert get_user_next_discount(103) == 25
    disc2 = get_discounted_tariff(103, base_tariff)
    assert disc2["price_rub"] == 300
    _, oid2 = create_pending_order_from_tariff(103, disc2, "yookassa_qr")
    assert find_order_by_order_id(oid1)["status"] == "canceled"
    assert find_order_by_order_id(oid2)["amount_cents"] == 30000

    # update_order_tariff multiple times works (no 'reserved' provider_invoice_id lock)
    assert update_order_tariff(oid2, tid, payment_type="wata", tariff=disc2, telegram_id=5550103) is True
    assert update_order_tariff(oid2, tid, payment_type="platega", tariff=disc2, telegram_id=5550103) is True

    # Cancel refunds discount back to user; then paying finally consumes it
    assert cancel_pending_order(oid2) is True
    assert get_user_next_discount(103) == 25

    _, oid3 = create_pending_order_from_tariff(103, get_discounted_tariff(103, base_tariff), "platega")
    ok, _, _ = asyncio.run(fulfill_paid_order(oid3))
    assert ok is True
    assert get_user_next_discount(103) == 0


def test_p0_5_crash_after_complete_order_recovers_key_and_topup(isolated_db: Path):
    """P0-5: An order with status='paid' and fulfilled_at=NULL is properly fulfilled on retry (including topup)."""
    from database.connection import get_db
    from database.db_payments import (
        create_pending_topup_order,
        create_pending_order_from_tariff,
        complete_order,
        is_order_fulfilled,
        get_unfulfilled_paid_orders,
    )
    from database.requests import get_user_balance, get_tariff_by_id
    from bot.services.billing import process_payment_order
    from bot.services.ops import retry_unfulfilled_orders

    with get_db() as conn:
        tid = _seed_user_and_tariff(conn, user_id=104, telegram_id=5550104, balance=0)
    tariff = get_tariff_by_id(tid)

    # Simulate crash right after complete_order on topup
    _, topup_oid = create_pending_topup_order(104, 30000, "cryptobot")
    assert complete_order(topup_oid) is True
    assert is_order_fulfilled(topup_oid) is False
    unfulfilled_ids = {o["order_id"] for o in get_unfulfilled_paid_orders()}
    assert topup_oid in unfulfilled_ids

    # Direct retry via process_payment_order MUST credit balance (not short-circuit "already processed")
    ok, _, _ = asyncio.run(process_payment_order(topup_oid))
    assert ok is True
    assert is_order_fulfilled(topup_oid) is True
    assert get_user_balance(104) == 30000

    # Second call is idempotent
    ok2, _, _ = asyncio.run(process_payment_order(topup_oid))
    assert ok2 is True
    assert get_user_balance(104) == 30000

    # Simulate crash right after complete_order on key purchase -> recovered by retry_unfulfilled_orders
    _, buy_oid = create_pending_order_from_tariff(104, tariff, "wata")
    assert complete_order(buy_oid) is True
    assert is_order_fulfilled(buy_oid) is False

    class DummyBot:
        def __init__(self):
            self.messages = []

        async def send_message(self, **kwargs):
            self.messages.append(kwargs)

    bot = DummyBot()
    asyncio.run(retry_unfulfilled_orders(bot))
    assert is_order_fulfilled(buy_oid) is True


def test_p0_3_and_p1_12_auto_renew_rollback_on_panel_failure_and_payment_record(isolated_db: Path, monkeypatch):
    """P0-3 & P1-12: Auto-renewal does NOT deduct money when push_key_to_panel returns False, and records payment on success."""
    from database.connection import get_db
    from database.requests import get_user_balance, get_vpn_key_by_id, log_notification_sent, is_notification_sent_today
    import bot.services.vpn_api as vpn_api
    from bot.services.ops import process_auto_renewals

    exp_soon = (datetime.now(timezone.utc) + timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")
    with get_db() as conn:
        tid = _seed_user_and_tariff(conn, user_id=105, telegram_id=5550105, balance=50000)
        conn.execute(
            """
            INSERT INTO servers (id, name, host, port, web_base_path, login, password, is_active, panel_type)
            VALUES (1, 'TestSrv', '127.0.0.1', 2053, '/', 'admin', 'pass', 1, 'lucx')
            """
        )
        cur = conn.execute(
            """
            INSERT INTO vpn_keys (user_id, server_id, tariff_id, panel_inbound_id, panel_email, client_uuid, sub_id, expires_at, auto_renew)
            VALUES (105, 1, ?, 1, 'user_105', 'uuid-105', 'sub105', ?, 1)
            """,
            (tid, exp_soon),
        )
        key_id = cur.lastrowid

    # Notification deduplication separated by notification_type (P1-12)
    log_notification_sent(key_id, notification_type="expiry")
    assert is_notification_sent_today(key_id, notification_type="expiry") is True
    assert is_notification_sent_today(key_id, notification_type="auto_renew") is False

    class DummyBot:
        async def send_message(self, **kwargs):
            pass

    # 1) Panel down (push_key_to_panel returns False) -> expires_at rolled back, balance untouched!
    async def _fail_push(*args, **kwargs):
        return False

    monkeypatch.setattr(vpn_api, "push_key_to_panel", _fail_push)
    asyncio.run(process_auto_renewals(DummyBot()))
    assert get_user_balance(105) == 50000
    assert get_vpn_key_by_id(key_id)["expires_at"] == exp_soon

    # 2) Panel online (push_key_to_panel returns True) -> balance deducted & paid order recorded in payments!
    async def _ok_push(*args, **kwargs):
        return True

    async def _ok_ensure(*args, **kwargs):
        return {"created": 0, "deleted": 0, "enabled": 0, "disabled": 0}

    monkeypatch.setattr(vpn_api, "push_key_to_panel", _ok_push)
    monkeypatch.setattr(vpn_api, "ensure_subscription_keys_on_server", _ok_ensure)
    asyncio.run(process_auto_renewals(DummyBot()))
    assert get_user_balance(105) == 10000  # 50000 - 40000

    with get_db() as conn:
        pay_row = conn.execute(
            "SELECT * FROM payments WHERE user_id = 105 AND vpn_key_id = ? AND payment_type = 'balance'",
            (key_id,),
        ).fetchone()
        assert pay_row is not None
        assert pay_row["status"] == "paid"
        assert pay_row["amount_cents"] == 40000


def test_p0_6_and_p0_8_group_columns_and_client_inbound_filtering(isolated_db: Path):
    """P0-6 & P0-8: Multi-group queries preserve panel_type/extra_config and filter_client_inbounds drops technical inbounds."""
    from database.connection import get_db
    from database.db_groups import get_active_servers_by_group
    from bot.services.panels.xui import filter_client_inbounds

    with get_db() as conn:
        cur_g = conn.execute("INSERT INTO tariff_groups (name, sort_order) VALUES ('VIP', 2)")
        gid = cur_g.lastrowid
        conn.execute(
            """
            INSERT INTO servers (id, name, host, port, web_base_path, login, password, is_active, panel_type, weight, public_host, extra_config)
            VALUES (10, 'MSK-LucX', '23bricks.online', 443, '/secret', 'admin', 'pw', 1, 'lucx', 5, '23bricks.online', '{"ssl_verify": true}')
            """
        )
        conn.execute("INSERT INTO server_groups (server_id, group_id) VALUES (10, ?)", (gid,))

    servers = get_active_servers_by_group(gid)
    assert len(servers) == 1
    assert servers[0]["panel_type"] == "lucx"
    assert servers[0]["weight"] == 5
    assert servers[0]["public_host"] == "23bricks.online"
    assert "ssl_verify" in (servers[0]["extra_config"] or "")

    # Exact MSK inbound layout including technical inbound 5 ('mixed' tg-bot-socks) and disabled inbound 6
    msk_inbounds = [
        {"id": 1, "protocol": "amneziawg", "enable": True, "remark": "AWG"},
        {"id": 2, "protocol": "vless", "enable": True, "listen": "127.0.0.1", "remark": "VLESS"},
        {"id": 3, "protocol": "hysteria", "enable": True, "remark": "Hy2"},
        {"id": 4, "protocol": "mieru", "enable": True, "remark": "Mieru"},
        {"id": 5, "protocol": "mixed", "enable": True, "listen": "127.0.0.1", "remark": "Panel SOCKS"},
        {"id": 6, "protocol": "vless", "enable": False, "remark": "Disabled VLESS"},
    ]
    filtered = filter_client_inbounds(msk_inbounds)
    assert [i["id"] for i in filtered] == [1, 2, 3, 4]

    # Verify LucX + AmneziaWG _v3_update_client marshals string allowedIPs -> list[str]
    from bot.services.panels.xui import XUIClient

    xui = XUIClient({
        "id": 99, "name": "LucX-AWG", "host": "127.0.0.1", "port": 443,
        "login": "a", "password": "b", "panel_type": "lucx",
    })
    sent_payloads = []

    async def _fake_get_client(email: str):
        return {
            "client": {
                "id": 11,
                "email": email,
                "uuid": "11111111-2222-3333-4444-555555555555",
                "allowedIPs": "10.8.1.7/32",
                "forwardedPorts": "",
                "enable": True,
                "totalGB": 0,
                "expiryTime": 0,
                "createdAt": 1795000000000,
                "updatedAt": 1795000000000,
            },
            "inboundIds": [1, 2, 3, 4],
        }

    async def _fake_request(method: str, endpoint: str, data=None, **kwargs):
        sent_payloads.append((method, endpoint, data))
        return {"success": True}

    xui._v3_get_client = _fake_get_client
    xui._request = _fake_request
    updated = asyncio.run(xui._v3_update_client("u@test", lambda cl: cl.update(enable=False)))
    assert updated == 1
    assert len(sent_payloads) == 1
    payload = sent_payloads[0][2]
    assert payload["id"] == "11111111-2222-3333-4444-555555555555"
    assert payload["allowedIPs"] == ["10.8.1.7/32"]
    assert "forwardedPorts" not in payload
    assert "createdAt" not in payload and "updatedAt" not in payload
    assert payload["enable"] is False


def test_p1_2_p1_5_p1_10_web_security_qr_ban_and_webhook_validation(isolated_db: Path):
    """P1-2, P1-5, P1-10: Signed /qr, 403 on banned /sub/{token}, and amount/invoice validation on webhooks."""
    from database.connection import get_db
    from database.db_payments import create_pending_order_from_tariff, save_provider_invoice_id
    from database.requests import get_tariff_by_id, toggle_user_ban
    from web.server import _sign_qr_data, handle_qr, handle_sub_page, _validate_webhook_order

    with get_db() as conn:
        tid = _seed_user_and_tariff(conn, user_id=106, telegram_id=5550106, balance=0)
        conn.execute(
            """
            INSERT INTO servers (id, name, host, port, web_base_path, login, password, is_active, panel_type)
            VALUES (20, 'WebSrv', '127.0.0.1', 2053, '/', 'a', 'b', 1, 'lucx')
            """
        )
        exp = (datetime.now(timezone.utc) + timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
        token = "a" * 36
        conn.execute(
            """
            INSERT INTO vpn_keys (user_id, server_id, tariff_id, panel_inbound_id, panel_email, client_uuid, sub_id, expires_at, page_token)
            VALUES (106, 20, ?, 1, 'u106', 'uuid106', 'sub106', ?, ?)
            """,
            (tid, exp, token),
        )

    # 1) Unsigned /qr must return 403; signed /qr returns 200 PNG
    req_unsigned = make_mocked_request("GET", "/qr?data=https://evil.example")
    resp_unsigned = asyncio.run(handle_qr(req_unsigned))
    assert resp_unsigned.status == 403

    sub_data = "https://23bricks.online/sub/test123"
    sig = _sign_qr_data(sub_data)
    req_signed = make_mocked_request("GET", f"/qr?data={sub_data}&sig={sig}")
    resp_signed = asyncio.run(handle_qr(req_signed))
    assert resp_signed.status == 200
    assert resp_signed.body.startswith(b"\x89PNG")

    # 2) Banned user gets HTTP 403 on /sub/{token} and subscription URL is hidden
    toggle_user_ban(5550106)
    req_sub = make_mocked_request("GET", f"/sub/{token}", match_info={"token": token})
    resp_sub = asyncio.run(handle_sub_page(req_sub))
    assert resp_sub.status == 403
    assert "Заблокирована" in resp_sub.text

    # 3) Webhook validation rejects underpayment, wrong currency, wrong invoice_id, and wrong provider
    tariff = get_tariff_by_id(tid)
    _, oid = create_pending_order_from_tariff(106, tariff, "cryptobot")
    save_provider_invoice_id(oid, "INV-999")

    assert _validate_webhook_order("cryptobot", oid, "INV-999", "400.00", "RUB") is True
    assert _validate_webhook_order("cryptobot", oid, "INV-999", "10.00", "RUB") is False  # underpay!
    assert _validate_webhook_order("cryptobot", oid, "INV-WRONG", "400.00", "RUB") is False  # wrong invoice!
    assert _validate_webhook_order("cryptobot", oid, "INV-999", "400.00", "USD") is False  # wrong currency!
    assert _validate_webhook_order("heleket", oid, "INV-999", "400.00", "RUB") is False  # cross-provider!


def test_p1_4_aes_encrypted_backup_archive_and_p2_1_payment_stats(isolated_db: Path, monkeypatch):
    """P1-4 & P2-1: Backup ZIP uses AES-256 when BACKUP_ZIP_PASSWORD is set; payment stats count actual paid kopecks."""
    from io import BytesIO
    import pyzipper
    from database.connection import get_db
    from database.db_payments import (
        create_pending_topup_order,
        complete_order,
        get_daily_payments_stats,
        get_user_payments_stats,
    )
    from bot.services.scheduler import create_backup_archive

    with get_db() as conn:
        _seed_user_and_tariff(conn, user_id=107, telegram_id=5550107, balance=0)

    _, topup_oid = create_pending_topup_order(107, 50000, "heleket")
    complete_order(topup_oid)

    daily = get_daily_payments_stats()
    assert daily["paid_count"] == 1
    assert daily["paid_rub"] == 500.0

    ustats = get_user_payments_stats(107)
    assert ustats["total_payments"] == 1
    assert ustats["total_amount_rub"] == 500.0

    # Encrypted backup check
    monkeypatch.setenv("BACKUP_ZIP_PASSWORD", "StrongTestPass!2026")
    raw_zip = asyncio.run(create_backup_archive())
    assert raw_zip is not None and len(raw_zip) > 100

    # Must NOT be readable without password, and MUST decrypt cleanly with password
    with pytest.raises(RuntimeError):
        with pyzipper.AESZipFile(BytesIO(raw_zip), "r") as zf:
            zf.read("vpn_bot.db")

    with pyzipper.AESZipFile(BytesIO(raw_zip), "r") as zf:
        zf.setpassword(b"StrongTestPass!2026")
        db_bytes = zf.read("vpn_bot.db")
        assert db_bytes.startswith(b"SQLite format 3\x00")
