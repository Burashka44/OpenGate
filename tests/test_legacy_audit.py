"""
Ported legacy audit verification checks (formerly root verify_audit.py & verify_audit_deep.py),
now running hermetically on isolated temporary SQLite databases via pytest.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from pathlib import Path

import pytest


def test_critical_imports(isolated_db: Path):
    mods = [
        "bot.services.billing",
        "bot.services.ops",
        "bot.services.vpn_api",
        "bot.services.webhook_outbox",
        "bot.services.circuit_breaker",
        "bot.services.http_utils",
        "bot.services.panels.base",
        "bot.services.panels.xui",
        "web.server",
        "database.db_payments",
        "bot.handlers.user.payments.balance",
        "bot.handlers.user.payments.keys_config",
        "bot.handlers.admin.servers",
        "bot.handlers.admin.ops",
        "main",
    ]
    for m in mods:
        __import__(m)


def test_panel_factory_and_circuit_breaker(isolated_db: Path):
    from bot.services import vpn_api as va
    from bot.services.vpn_api import get_client_from_server_data, KNOWN_PANEL_TYPES
    from bot.services.panels.base import VPNAPIError
    from bot.services.panels.xui import XUIClient
    from bot.services.circuit_breaker import record_failure, record_success, is_open, assert_closed

    va._clients.clear()
    c1 = get_client_from_server_data({
        "id": 9101, "name": "x", "host": "127.0.0.1", "port": 2053,
        "login": "a", "password": "b", "web_base_path": "/", "panel_type": "",
    })
    assert isinstance(c1, XUIClient)

    va._clients.clear()
    c2 = get_client_from_server_data({
        "id": 9102, "name": "l", "host": "127.0.0.1", "port": 443,
        "login": "a", "password": "b", "protocol": "https", "panel_type": "lucx",
        "web_base_path": "/",
    })
    assert isinstance(c2, XUIClient) and hasattr(c2, "ensure_lucx_client")

    va._clients.clear()
    with pytest.raises(VPNAPIError):
        get_client_from_server_data({
            "id": 9103, "name": "bad", "host": "h", "port": 1,
            "login": "a", "password": "b", "panel_type": "mieru_panel",
        })

    assert KNOWN_PANEL_TYPES == frozenset({"xui", "lucx"})

    sid = 777001
    record_success(sid)
    assert not is_open(sid)
    for _ in range(3):
        record_failure(sid)
    assert is_open(sid)
    with pytest.raises(VPNAPIError):
        assert_closed(sid)
    record_success(sid)
    assert not is_open(sid)


def test_heleket_signature_and_webhook_outbox(isolated_db: Path):
    from web.server import _heleket_sign_ok
    from bot.services.webhook_outbox import enqueue_webhook_event, claim_pending, mark_done

    api_key = "test_api_key"
    payload = {"order_id": "00abc", "status": "paid", "amount": "10"}
    js = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    encoded = base64.b64encode(js.encode()).decode()
    sign = hashlib.md5((encoded + api_key).encode()).hexdigest()
    data = {**payload, "sign": sign}
    raw = json.dumps(data).encode()
    assert _heleket_sign_ok(raw, api_key, data) is True

    bad_data = {**payload, "sign": "0" * len(sign)}
    assert _heleket_sign_ok(raw, api_key, bad_data) is False

    # PHP slash-escape variant
    payload2 = {"order_id": "00x", "url": "https://a/b", "status": "paid"}
    js2 = json.dumps(payload2, separators=(",", ":"), ensure_ascii=False).replace("/", "\\/")
    enc2 = base64.b64encode(js2.encode()).decode()
    sign2 = hashlib.md5((enc2 + api_key).encode()).hexdigest()
    data2 = {**payload2, "sign": sign2}
    raw2 = json.dumps(data2).encode()
    assert _heleket_sign_ok(raw2, api_key, data2) is True

    eid = f"verify-{int(time.time() * 1000)}"
    assert enqueue_webhook_event("test", eid, "00verify", {"x": 1}) is True
    assert enqueue_webhook_event("test", eid, "00verify", {"x": 1}) is False
    rows = [r for r in claim_pending(50) if r.get("event_id") == eid]
    assert len(rows) == 1
    mark_done(rows[0]["id"])


def test_notify_and_referral_idempotency(isolated_db: Path):
    from database.connection import get_db
    from database.db_payments import (
        create_pending_order_from_tariff,
        find_order_by_order_id,
        mark_referral_paid,
        mark_user_notified,
        claim_balance_to_deduct,
    )
    from bot.services.billing import pay_referral_once, notify_payment_once, referral_amount_from_order

    with get_db() as conn:
        conn.execute(
            "INSERT INTO users (id, telegram_id, username, personal_balance) VALUES (999001, 999001, 'verify_bot', 15000)"
        )

    tariff = {"id": None, "price_cents": 800, "price_stars": 80, "price_rub": 400, "duration_days": 30, "name": "t"}
    _, oid2 = create_pending_order_from_tariff(
        user_id=999001, tariff=tariff, payment_type="cards", balance_to_deduct=15000
    )
    o2 = find_order_by_order_id(oid2)
    assert o2["amount_cents"] == 25000 and int(o2["balance_to_deduct"]) == 15000
    assert referral_amount_from_order(o2) == (40000, "cards")

    assert claim_balance_to_deduct(oid2) == 15000
    assert claim_balance_to_deduct(oid2) == 0

    assert mark_referral_paid(oid2) is True
    assert mark_referral_paid(oid2) is False
    assert mark_user_notified(oid2) is True
    assert mark_user_notified(oid2) is False

    _, oid_bal = create_pending_order_from_tariff(
        999001, {"id": None, "price_cents": 0, "price_stars": 0, "price_rub": 100, "duration_days": 7}, "balance"
    )
    order_bal = find_order_by_order_id(oid_bal)
    asyncio.run(pay_referral_once(order_bal))
    assert find_order_by_order_id(oid_bal)["referral_paid_at"] is not None

    class FakeBot:
        def __init__(self):
            self.sent = []

        async def send_message(self, **kwargs):
            self.sent.append(kwargs)

    bot1 = FakeBot()
    first = asyncio.run(notify_payment_once(bot1, find_order_by_order_id(oid_bal), "✅ test"))
    assert first is True and len(bot1.sent) == 1

    bot2 = FakeBot()
    second = asyncio.run(notify_payment_once(bot2, find_order_by_order_id(oid_bal), "✅ again"))
    assert second is False and len(bot2.sent) == 0
