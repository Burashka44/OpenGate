"""
Встроенный aiohttp веб-сервер OpenGate.

Работает внутри процесса бота (единый event loop, единая SQLite-БД в WAL).
Включается настройкой web_enabled=1; порт — web_port (по умолчанию 8081).
Наружу публикуется через reverse-proxy (nginx/caddy) по адресу web_public_url.

Маршруты:
- GET  /healthz                — liveness-проба
- GET  /sub/{token}            — брендированная subscription page ключа
- POST /webhook/cryptobot      — вебхук Crypto Pay (мгновенное зачисление)
- POST /webhook/heleket        — вебхук Heleket
"""
import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, Optional

from aiohttp import web

logger = logging.getLogger(__name__)

BOT_APP_KEY = web.AppKey("bot", object)

# Простой rate-limit для /qr (IP → timestamps), с ограничением памяти
_QR_HITS: Dict[str, Deque[float]] = defaultdict(deque)
_QR_LIMIT_PER_MIN = 30
_QR_MAX_IPS = 2000
_QR_FALLBACK_SECRET = secrets.token_bytes(32)


def _get_qr_secret() -> bytes:
    """Ключ HMAC для подписи параметров /qr (защита от open-QR фишинга и CPU DoS)."""
    env_tok = os.environ.get("BOT_TOKEN", "").strip()
    if env_tok:
        return hashlib.sha256(f"opengate-qr:{env_tok}".encode("utf-8")).digest()
    try:
        from config import BOT_TOKEN
        if BOT_TOKEN:
            return hashlib.sha256(f"opengate-qr:{BOT_TOKEN}".encode("utf-8")).digest()
    except Exception:
        pass
    return _QR_FALLBACK_SECRET


def _sign_qr_data(data: str) -> str:
    """Возвращает 32-символьный hex HMAC-SHA256 для строки QR."""
    return hmac.new(_get_qr_secret(), data.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

# Фоновые задачи вебхуков (сильные ссылки + лог исключений)
_background_tasks: set = set()


def _spawn(coro):
    """Запускает корутину в фоне с удержанием Task и логированием ошибок."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)

    def _on_done(t: asyncio.Task) -> None:
        _background_tasks.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.exception("webhook background task failed: %s", exc)

    task.add_done_callback(_on_done)
    return task


def _client_ip(request: web.Request) -> str:
    """IP для rate-limit: X-Real-IP только от localhost/proxy peer."""
    peer = request.remote or "unknown"
    if peer in ("127.0.0.1", "::1", "localhost"):
        forwarded = (
            request.headers.get("X-Real-IP")
            or (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        )
        if forwarded:
            return forwarded
    return peer


async def drain_background_tasks(timeout: float = 20.0) -> None:
    """Дожидается завершения фоновых webhook-задач при shutdown."""
    pending = [t for t in list(_background_tasks) if not t.done()]
    if not pending:
        return
    try:
        await asyncio.wait(pending, timeout=timeout)
    except Exception as e:
        logger.warning(f"drain_background_tasks: {e}")


# ============================================================================
# SUBSCRIPTION PAGE
# ============================================================================

_SUB_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{title}</title>
<style>
  :root {{
    --bg: #0f1220; --card: #191d33; --text: #eef0ff; --muted: #9aa0c3;
    --accent: #6c7bff; --ok: #3ddc84; --warn: #ffb454; --bad: #ff5470;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg); color: var(--text);
    min-height: 100vh; display: flex; justify-content: center; padding: 24px 16px;
  }}
  .wrap {{ width: 100%; max-width: 480px; }}
  h1 {{ font-size: 22px; margin-bottom: 4px; }}
  .sub {{ color: var(--muted); font-size: 14px; margin-bottom: 20px; }}
  .card {{
    background: var(--card); border-radius: 16px; padding: 20px; margin-bottom: 16px;
  }}
  .row {{ display: flex; justify-content: space-between; padding: 6px 0; font-size: 15px; }}
  .row .k {{ color: var(--muted); }}
  .status {{ font-weight: 600; }}
  .status.ok {{ color: var(--ok); }} .status.bad {{ color: var(--bad); }}
  .bar {{ height: 8px; background: #262b4a; border-radius: 4px; overflow: hidden; margin-top: 8px; }}
  .bar i {{ display: block; height: 100%; background: var(--accent); width: {traffic_pct}%; }}
  .link-box {{
    background: #10132a; border: 1px dashed #3a4066; border-radius: 10px;
    padding: 12px; font-family: monospace; font-size: 12px; word-break: break-all;
    color: var(--muted); margin: 12px 0;
  }}
  .btn {{
    display: block; text-align: center; text-decoration: none; color: #fff;
    background: var(--accent); border-radius: 12px; padding: 14px; font-size: 16px;
    font-weight: 600; margin-bottom: 10px; border: none; width: 100%; cursor: pointer;
  }}
  .btn.ghost {{ background: #262b4a; }}
  .apps {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
  .apps .btn {{ margin-bottom: 0; font-size: 14px; padding: 12px; }}
  .qr {{ text-align: center; margin: 16px 0; }}
  .qr img {{ width: 200px; height: 200px; border-radius: 12px; background: #fff; padding: 8px; }}
  .footer {{ text-align: center; color: var(--muted); font-size: 12px; margin-top: 24px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>🔐 {title}</h1>
  <div class="sub">Подписка {key_name}</div>

  <div class="card">
    <div class="row"><span class="k">Статус</span><span class="status {status_class}">{status_text}</span></div>
    <div class="row"><span class="k">Действует до</span><span>{expires_at}</span></div>
    <div class="row"><span class="k">Осталось</span><span>{days_left}</span></div>
    {traffic_block}
  </div>

  {sub_block}

  <div class="footer">Обновлено {updated_at} · OpenGate</div>
</div>
<script>
function copySub() {{
  var el = document.getElementById('suburl');
  if (!el) return;
  navigator.clipboard.writeText(el.textContent.trim()).then(function() {{
    var b = document.getElementById('copybtn');
    b.textContent = '✅ Скопировано';
    setTimeout(function() {{ b.textContent = '📋 Скопировать ссылку'; }}, 1500);
  }});
}}
</script>
</body>
</html>"""


def _build_sub_block(sub_url: Optional[str]) -> str:
    """HTML-блок со ссылкой подписки, QR и кнопками клиентов."""
    if not sub_url:
        return (
            '<div class="card">Ссылка подписки недоступна. '
            'Откройте бота и получите ключ в разделе «Мои ключи».</div>'
        )
    import urllib.parse
    safe_url = html.escape(sub_url, quote=True)
    encoded = urllib.parse.quote(sub_url, safe='')
    sig = _sign_qr_data(sub_url)
    b64 = base64.b64encode(sub_url.encode()).decode()
    qr_src = f"/qr?data={encoded}&amp;sig={sig}"
    return f"""
  <div class="card">
    <div class="qr"><img src="{qr_src}" alt="QR"></div>
    <div class="link-box" id="suburl">{safe_url}</div>
    <button class="btn ghost" id="copybtn" onclick="copySub()">📋 Скопировать ссылку</button>
    <div class="apps">
      <a class="btn" href="happ://add/{encoded}">Happ</a>
      <a class="btn" href="v2raytun://import/{encoded}">v2RayTun</a>
      <a class="btn" href="streisand://import/{encoded}">Streisand</a>
      <a class="btn" href="hiddify://import/{encoded}">Hiddify</a>
      <a class="btn" href="v2box://install-sub?url={encoded}">V2Box</a>
      <a class="btn" href="sub://{html.escape(b64, quote=True)}">FoXray</a>
    </div>
  </div>"""


async def handle_sub_page(request: web.Request) -> web.Response:
    """GET /sub/{token} — subscription page ключа."""
    from database.requests import get_key_by_page_token
    from bot.services.vpn_api import get_subscription_url_for_key, format_traffic
    from database.db_keys import is_key_active, is_traffic_exhausted

    token = request.match_info.get('token', '')
    if not token or len(token) < 24 or len(token) > 128:
        return web.Response(status=404, text="Not found")
    key = get_key_by_page_token(token)
    if not key:
        return web.Response(status=404, text="Not found")

    is_banned = bool(key.get('is_banned'))
    exhausted = is_traffic_exhausted(key)
    time_active = is_key_active(key)
    active = time_active and not is_banned and not exhausted

    if is_banned:
        status_text = "Заблокирована"
    elif not time_active:
        status_text = "Неактивна"
    elif exhausted:
        status_text = "Трафик исчерпан"
    else:
        status_text = "Активна"

    # Срок действия (UTC-aware)
    days_left = "—"
    expires_str = "—"
    try:
        raw_exp = str(key['expires_at']).strip()
        if raw_exp.endswith('Z'):
            raw_exp = raw_exp[:-1] + '+00:00'
        expires = datetime.fromisoformat(raw_exp)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        expires_str = expires.strftime("%d.%m.%Y %H:%M UTC")
        delta = expires - datetime.now(timezone.utc)
        days_left = f"{max(0, delta.days)} дн." if delta.total_seconds() > 0 else "истёк"
    except Exception:
        pass

    # Трафик
    traffic_block = ""
    traffic_pct = 0
    limit = key.get('traffic_limit', 0) or 0
    used = key.get('traffic_used', 0) or 0
    if limit > 0:
        traffic_pct = min(100, int(used / limit * 100))
        traffic_block = (
            f'<div class="row"><span class="k">Трафик</span>'
            f'<span>{html.escape(format_traffic(used))} / {html.escape(format_traffic(limit))}</span></div>'
            f'<div class="bar"><i></i></div>'
        )

    sub_url = await get_subscription_url_for_key(key) if active else None

    key_name = html.escape(str(key.get('custom_name') or f"#{key['id']}"))
    page_html = _SUB_PAGE_TEMPLATE.format(
        title=html.escape(str(key.get('server_name') or "VPN")),
        key_name=key_name,
        status_class="ok" if active else "bad",
        status_text=status_text,
        expires_at=html.escape(expires_str),
        days_left=html.escape(days_left),
        traffic_block=traffic_block,
        traffic_pct=traffic_pct,
        sub_block=_build_sub_block(sub_url if active else None),
        updated_at=html.escape(datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")),
    )
    return web.Response(
        status=403 if is_banned else 200,
        text=page_html,
        content_type='text/html',
    )


async def handle_qr(request: web.Request) -> web.Response:
    """GET /qr?data=...&sig=... — подписанный PNG QR-код (для subscription page)."""
    peer = _client_ip(request)
    now = time.monotonic()

    if len(_QR_HITS) >= _QR_MAX_IPS and peer not in _QR_HITS:
        stale_ips = [ip for ip, dq in _QR_HITS.items() if not dq or (now - dq[-1] > 60.0)]
        for ip in stale_ips:
            _QR_HITS.pop(ip, None)
        if len(_QR_HITS) >= _QR_MAX_IPS:
            _QR_HITS.pop(next(iter(_QR_HITS)), None)

    q = _QR_HITS[peer]
    while q and now - q[0] > 60.0:
        q.popleft()
    if len(q) >= _QR_LIMIT_PER_MIN:
        return web.Response(status=429, text="Too many requests")
    q.append(now)

    data = request.query.get('data', '')
    sig = request.query.get('sig', '')
    if not data or len(data) > 2048:
        return web.Response(status=400, text="Bad request")
    expected_sig = _sign_qr_data(data)
    if not sig or len(sig) != len(expected_sig) or not hmac.compare_digest(expected_sig, sig):
        return web.Response(status=403, text="Forbidden")

    from bot.utils.key_generator import generate_qr_code
    png = await asyncio.to_thread(generate_qr_code, data)
    return web.Response(
        body=png,
        content_type='image/png',
        headers={"Cache-Control": "private, max-age=300"},
    )


# ============================================================================
# ВЕБХУКИ ПЛАТЕЖЕЙ
# ============================================================================

async def _fulfill_webhook_order(request: web.Request, order_id: str, provider: str) -> None:
    """Выдача по вебхуку без outbox: fulfill → referral once → notify once → алерт."""
    from bot.services.billing import complete_webhook_payment
    from bot.services.http_utils import log_ctx

    bot = request.app.get(BOT_APP_KEY)
    log_ctx(logger, logging.INFO, f"Webhook {provider} fulfill start", order_id=order_id)
    success, text, order = await complete_webhook_payment(bot, order_id)
    if not (success and order):
        logger.warning(f"Webhook {provider}: ордер {order_id} не обработан: {text}")


async def _enqueue_or_fulfill(
    request: web.Request, provider: str, event_id: str, order_id: str, payload: dict
) -> None:
    from database.requests import get_setting
    if get_setting('webhook_outbox_enabled', '1') == '1' and event_id:
        from bot.services.webhook_outbox import enqueue_webhook_event, process_outbox
        enqueued = enqueue_webhook_event(provider, event_id, order_id, payload)
        if enqueued:
            bot = request.app.get(BOT_APP_KEY)
            await process_outbox(bot)
        return
    await _fulfill_webhook_order(request, order_id, provider)


def _heleket_sign_ok(raw_body: bytes, api_key: str, data: dict) -> bool:
    """
    Проверка подписи Heleket с PHP slash-escape fallback и length-safe compare.
    """
    sign = data.get('sign') or ''
    if not isinstance(sign, str) or not sign:
        return False

    payload = {k: v for k, v in data.items() if k != 'sign'}

    def _md5_sign(obj: dict) -> str:
        payload_json = json.dumps(obj, separators=(',', ':'), ensure_ascii=False)
        encoded = base64.b64encode(payload_json.encode()).decode()
        return hashlib.md5((encoded + api_key).encode()).hexdigest()

    candidates = [_md5_sign(payload)]
    # PHP json_encode escapes / as \/
    try:
        payload_json_slash = json.dumps(payload, separators=(',', ':'), ensure_ascii=False).replace('/', '\\/')
        encoded = base64.b64encode(payload_json_slash.encode()).decode()
        candidates.append(hashlib.md5((encoded + api_key).encode()).hexdigest())
    except Exception:
        pass

    # Raw body without sign field (если пришло как есть)
    try:
        raw_obj = json.loads(raw_body)
        if isinstance(raw_obj, dict):
            raw_obj.pop('sign', None)
            candidates.append(_md5_sign(raw_obj))
    except Exception:
        pass

    for expected in candidates:
        if len(expected) != len(sign):
            continue
        if hmac.compare_digest(expected, sign):
            return True
    return False


def _validate_webhook_order(
    provider: str,
    order_id: str,
    invoice_id: Optional[str],
    paid_rub_raw: Optional[Any],
    currency: Optional[str],
) -> bool:
    """
    Сверяет входящий платёжный вебхук с ордером в БД:
    провайдер, ID инвойса, валюта (RUB) и сумма в копейках.
    """
    from database.requests import find_order_by_order_id

    if not order_id:
        return False
    order = find_order_by_order_id(order_id)
    if not order:
        logger.warning(f"Webhook {provider}: ордер {order_id} не найден в БД")
        return False

    order_ptype = (order.get('payment_type') or '').strip().lower()
    if order_ptype and order_ptype != provider:
        logger.error(
            f"Webhook {provider}: несовпадение payment_type для {order_id} (в ордере '{order_ptype}')"
        )
        return False

    saved_inv = str(order.get('provider_invoice_id') or '').strip()
    if saved_inv and saved_inv != 'reserved' and invoice_id and saved_inv != str(invoice_id).strip():
        logger.error(
            f"Webhook {provider}: несовпадение invoice_id для {order_id}: "
            f"ожидалось '{saved_inv}', получено '{invoice_id}'"
        )
        return False

    if currency and str(currency).strip().upper() != 'RUB':
        logger.error(
            f"Webhook {provider}: неверная валюта '{currency}' для {order_id} (ожидался RUB)"
        )
        return False

    expected_cents = int(order.get('amount_cents') or 0)
    if expected_cents > 0:
        if paid_rub_raw is None or str(paid_rub_raw).strip() == '':
            logger.error(f"Webhook {provider}: отсутствует сумма платежа для {order_id}")
            return False
        try:
            paid_cents = int(round(float(str(paid_rub_raw).strip()) * 100))
        except (ValueError, TypeError):
            logger.error(f"Webhook {provider}: некорректная сумма '{paid_rub_raw}' для {order_id}")
            return False
        if paid_cents + 1 < expected_cents:
            logger.error(
                f"Webhook {provider}: недоплата по {order_id}: "
                f"ожидалось {expected_cents} коп, получено {paid_cents} коп"
            )
            return False

    return True


async def handle_cryptobot_webhook(request: web.Request) -> web.Response:
    """
    POST /webhook/cryptobot — вебхук Crypto Pay API.

    Подпись: заголовок crypto-pay-api-signature =
    HMAC-SHA256(body, SHA256(app_token)).
    """
    from database.requests import get_cryptobot_token

    token = get_cryptobot_token()
    if not token:
        return web.Response(status=404, text="disabled")

    body = await request.read()
    signature = request.headers.get('crypto-pay-api-signature', '')
    secret = hashlib.sha256(token.encode()).digest()
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    if not isinstance(signature, str) or len(expected) != len(signature) \
            or not hmac.compare_digest(expected, signature):
        logger.warning("CryptoBot webhook: неверная подпись")
        return web.Response(status=403, text="bad signature")

    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return web.Response(status=400, text="bad json")

    if data.get('update_type') == 'invoice_paid':
        payload = data.get('payload', {}) if isinstance(data.get('payload'), dict) else {}
        order_id = str(payload.get('payload') or '').strip()
        raw_inv = payload.get('invoice_id') or payload.get('id')
        invoice_id = str(raw_inv) if raw_inv is not None else ''
        currency_type = str(payload.get('currency_type') or '').lower()
        currency = payload.get('fiat') if currency_type == 'fiat' else (payload.get('fiat') or payload.get('asset'))
        paid_amount = payload.get('amount')
        if order_id and _validate_webhook_order(
            'cryptobot', order_id, invoice_id or None, paid_amount, currency
        ):
            _spawn(_enqueue_or_fulfill(request, 'cryptobot', f"cb:{invoice_id or order_id}", order_id, data))

    return web.Response(text="ok")


async def handle_heleket_webhook(request: web.Request) -> web.Response:
    """
    POST /webhook/heleket — вебхук Heleket.

    Подпись: поле sign = MD5(base64(json без sign) + api_key).
    """
    from database.requests import get_heleket_credentials

    _, api_key = get_heleket_credentials()
    if not api_key:
        return web.Response(status=404, text="disabled")

    raw_body = await request.read()
    try:
        data = json.loads(raw_body)
    except Exception:
        return web.Response(status=400, text="bad json")

    if not isinstance(data, dict) or not _heleket_sign_ok(raw_body, api_key, data):
        logger.warning("Heleket webhook: неверная подпись")
        return web.Response(status=403, text="bad signature")

    status = str(data.get('status', '')).lower()
    order_id = str(data.get('order_id') or '').strip()
    raw_uuid = data.get('uuid')
    invoice_uuid = str(raw_uuid) if raw_uuid is not None else ''
    event_id = str(raw_uuid or data.get('txid') or order_id)
    if status in ('paid', 'paid_over') and order_id:
        paid_amount = data.get('amount')
        currency = data.get('currency')
        if _validate_webhook_order('heleket', order_id, invoice_uuid or None, paid_amount, currency):
            _spawn(_enqueue_or_fulfill(request, 'heleket', f"hk:{event_id}", order_id, data))

    return web.Response(text="ok")


async def handle_healthz(request: web.Request) -> web.Response:
    """GET /healthz — liveness-проба."""
    return web.json_response({"status": "ok"})


# ============================================================================
# ЗАПУСК/ОСТАНОВКА
# ============================================================================

def create_app(bot) -> web.Application:
    """Создаёт aiohttp-приложение с маршрутами."""
    app = web.Application(client_max_size=256 * 1024)
    app[BOT_APP_KEY] = bot
    app.router.add_get('/healthz', handle_healthz)
    app.router.add_get('/sub/{token}', handle_sub_page)
    app.router.add_get('/qr', handle_qr)
    app.router.add_post('/webhook/cryptobot', handle_cryptobot_webhook)
    app.router.add_post('/webhook/heleket', handle_heleket_webhook)
    return app


async def start_web_server(bot) -> Optional[web.AppRunner]:
    """
    Запускает веб-сервер, если web_enabled=1.

    Returns:
        AppRunner для последующей остановки или None
    """
    from database.requests import is_web_enabled, get_web_port

    if not is_web_enabled():
        logger.info("🌐 Веб-сервер отключён (web_enabled=0)")
        return None

    port = get_web_port()
    try:
        from config import WEB_BIND_HOST
        host = (WEB_BIND_HOST or "127.0.0.1").strip() or "127.0.0.1"
    except Exception:
        host = "127.0.0.1"
    app = create_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host=host, port=port)
    await site.start()
    logger.info(f"🌐 Веб-сервер запущен на {host}:{port}")
    return runner


async def stop_web_server(runner: Optional[web.AppRunner]) -> None:
    """Останавливает веб-сервер."""
    if runner:
        await runner.cleanup()
        logger.info("🌐 Веб-сервер остановлен")
