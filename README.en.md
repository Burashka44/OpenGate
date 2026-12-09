<p align="center">
  <img src="OpenGateStore_en.png" alt="OpenGate VPN Store" width="100%">
</p>

<h1 align="center">OpenGate</h1>

<p align="center">
  <b>Turnkey Telegram VPN subscription store: 3x-UI 2.x / 3.x &amp; LucX, cards / Stars / crypto payments, instant delivery, admin panel, referrals and promo codes.</b>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/aiogram-3.x-2CA5E0?logo=telegram&logoColor=white" alt="aiogram 3">
  <img src="https://img.shields.io/badge/3x--UI-2.x%20%2F%203.x%20%2B%20LucX-10B981" alt="3x-UI 2.x / 3.x + LucX">
  <img src="https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white" alt="SQLite WAL">
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white" alt="Docker Compose">
  <img src="https://img.shields.io/badge/deploy-systemd-EE0000?logo=linux&logoColor=white" alt="systemd">
</p>

<p align="center">
  <a href="README.MD">Русский</a> · <b>English</b>
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#reliability--security">Security</a> ·
  <a href="#commands">Commands</a> ·
  <a href="#documentation">Documentation</a>
</p>

---

## What it is

**OpenGate** turns a Telegram bot into a self-service VPN subscription store. Customers pick a plan,
pay with their preferred method and **receive a working subscription URL immediately** — no admin
intervention needed. The bot handles renewals, traffic metering, referral payouts and keeps VPN
panels reconciled with the database.

> The bot is the **single source of truth** for expiry dates and quotas: panel state is synced
> from the database, never the other way around.

### Highlights

- **3x-UI 2.x, 3x-UI 3.x & LucX** — automatic API detection (legacy cookie, CSRF/Bearer, client-centric), single subscription URL across all inbounds.
- **Broad payment coverage** — cards & SBP (Cardlink, YooKassa, WATA, Platega), Telegram Stars, CryptoBot, Heleket, custom crypto processor and internal balance.
- **Hardened money path** — idempotent fulfillment, paid-amount verification, automatic refund of duplicate Stars payments, anti-tampering and double-tap protection.
- **Full Telegram admin panel** — servers, plans, users, promo codes, broadcasts, live-preview message editor and daily backups.

---

## Features

### Payments

| Method | Notes |
| :--- | :--- |
| **Cardlink** (cards / SBP) | Recommended: deep-link return to the bot, automatic status check |
| **YooKassa** | Telegram Payments plus direct QR / REST with no webhooks |
| **WATA**, **Platega** | Russian acquiring: cards and SBP via QR |
| **Telegram Stars** | Native in-Telegram payments, amount validation and duplicate auto-refund |
| **CryptoBot**, **Heleket** | Crypto payments with webhooks and instant crediting |
| **Custom crypto processor** | HMAC-SHA256 signature, deep-link callback |
| **Internal balance** | Top-ups, full or partial payments, auto-renewal, double-tap protection |

### VPN panels

OpenGate works with the **3x-UI / LucX** family in **subscription** mode (one subscription link
covering all server protocols) as well as single-key mode:

| Panel | Author / Repository | Why pick it |
| :--- | :--- | :--- |
| **3x-UI 2.x / 3.x** (`panel_type=xui`) | [MHSanaei/3x-ui](https://github.com/MHSanaei/3x-ui) | Auto-detects 2.x (inbound API) and 3.x (client-centric API + CSRF/Bearer): VLESS, Reality, VMess, Trojan, Shadowsocks, Hysteria2 |
| **LucX** (`panel_type=lucx`) | [AlexeyLCP/lucx-ui](https://github.com/AlexeyLCP/lucx-ui) | **Recommended.** Same bot flow, while one subscription carries fallback protocols next to Xray: **mieru** (`mierus://`), AmneziaWG, NaiveProxy and more |

> [!NOTE]
> Other panels (Marzban, etc.) are not supported. Two-factor authentication (2FA) on the 3x-UI
> panel must be disabled for bot logins.

### Sales and marketing

- **Promo codes in 4 types** — bonus days (not burned if the user has no active key), percentage discount (single-order), balance credit, trial reset
- **Up to 3 referral levels** — bonus days or balance rewards, per-user multipliers
- **Free trial** — with an optional channel-subscription gate
- **Ad campaigns** — UTM deep links (`/start ad_…`) and conversion stats
- **Broadcasts** — preserves HTML formatting, handles Telegram flood limits and sends expiry reminders

### Keys and traffic

- Per-plan traffic quotas with **exact remaining quota carried over** on server switches
- Safe key replacement: new client is provisioned before the old one is removed
- Monthly auto-reset and alerts at 10 / 5 / 3 % remaining
- Server and plan groups to keep tiers and regions isolated
- Key renaming, payment history, branded subscription page at `/sub/{token}`

### Administration

- Complete admin UI inside Telegram: servers, plans, groups, users, payments, editable texts
- **Message editor with live preview** — text/photo/video support, compatible with Redis FSM
- **Daily backups** at 03:05: ZIP sent to Telegram plus local `.db` files rotated for 7 days
- **Monitoring** — 5-minute panel healthchecks and auto-maintenance if all panels go down
- Log download and cleanup, user search, statistics, bot restart

---

## Quick start

### Option 1. VPS + systemd (production)

Requires Ubuntu 22.04+, at least 1 vCPU / 1 GB RAM / 10 GB SSD and an installed 3x-UI or LucX panel.

```bash
git clone https://github.com/Burashka44/OpenGate.git /opt/OpenGate
cd /opt/OpenGate
sudo bash install.sh
```

Select **1) Install** and provide your `BOT_TOKEN` (from [@BotFather](https://t.me/BotFather)) and
Telegram ID. The installer sets up a virtualenv, `opengate` system user and a hardened systemd unit.

```bash
systemctl status opengate      # service status
journalctl -u opengate -f      # live logs
sudo bash install.sh update    # server-side update
```

### Option 2. Docker Compose

```bash
cp .env.example .env    # set BOT_TOKEN and ADMIN_IDS
docker compose up -d --build
docker compose logs -f
```

Database, logs and backups persist in `./data`, `./logs` and `./backup` (isolating SQLite data from `/app/database` code). The entrypoint fixes
volume ownership (`0600`/`0700`) for the `opengate` user automatically on startup.

### Next steps

1. Open the bot → **Admin panel**.
2. Add a VPN server (connection test is required before saving).
3. Create plans and, optionally, server groups.
4. Enable payment providers following **[INTEGRATIONS.md](INTEGRATIONS.md)**.
5. Complete **[SMOKE_CHECKLIST.md](SMOKE_CHECKLIST.md)** before taking real payments.

> [!IMPORTANT]
> `config.py`, `.env`, `opengate.env` and `database/vpn_bot.db` are gitignored so secrets and live
> data never enter the repository.

---

## Reliability & Security

```
Telegram ──> aiogram 3 (polling) ──> SQLite (WAL, auto-migrations v39)
                  │                        │
                  │                        └─> keys, payments, holds, promos, referrals
                  ├─> payment APIs ──> background poller, amount check & idempotent fulfillment
                  ├─> VPN panel (3x-UI 2.x/3.x / LucX) + circuit breaker + sync queue
                  └─> aiohttp: /sub/{token}, signed /qr, webhooks, /healthz
```

Built-in production safeguards:

- **Idempotent payments & fulfillment** — duplicate webhooks, double taps or retries never issue two keys or double referrals
- **Order tamper protection** — foreign, paid or top-up orders cannot be rewritten; hidden plans cannot be purchased; Telegram Stars/Card amounts are verified before and after payment, with automatic Stars refund on duplicates
- **Webhook outbox** — background retry loop for webhook events
- **Circuit breaker & healthcheck** — failing panels are temporarily sidelined; full outage enables maintenance mode
- **Global ban & FSM TTL** — banned users are blocked across all buttons and payments; expired or interrupted flows never get stuck
- **Optional panel TLS verification** — self-signed panel certificates work out of the box; enable CA verification via `/ops_set panel_ssl_verify 1`

---

## Commands

### Customer

| Command | Description |
| :--- | :--- |
| `/start` | Home screen with welcome text and plans |
| `/mykeys` | My keys: status, traffic, server switch, renewal |
| `/promo` | Redeem a promo code |
| `/topup` | Top up internal balance |
| `/help` | Help page |

### Administrator

| Command | Description |
| :--- | :--- |
| `/ops` | Operational settings overview |
| `/ops_set KEY VALUE` | Change a whitelisted setting (e.g. `panel_ssl_verify 1`) |
| `/maintenance on\|off` | Maintenance mode: pauses purchases and renewals |
| `/promo_add`, `/promo_list`, `/promo_del` | Manage promo codes |
| `/promo_on`, `/promo_off` | Enable or disable a promo code |
| `/ad_add`, `/ad_list`, `/ad_del` | Ad campaigns and UTM tracking |
| `/update` | Update from GitHub (on writable git checkouts, with automatic rollback if `pip` fails) |

> [!TIP]
> Register only customer commands in [@BotFather](https://t.me/BotFather) — keep admin commands out
> of the public menu.

---

## Operations & Verification

The built-in web server is off by default. Enable it with `web_enabled=1` (binds `127.0.0.1:web_port`,
expose via nginx / Caddy):

| Route | Purpose |
| :--- | :--- |
| `/healthz` | Liveness probe |
| `/sub/{token}` | Branded subscription page |
| `/webhook/cryptobot`, `/webhook/heleket` | Payment webhook intake |

For persistent dialog state across restarts, point `redis_fsm_url` to a Redis instance.

### Pre-deploy verification

```bash
python -m pytest tests -v       # isolated temp-DB audit suite
python tools/verify_payments.py # static & import checks for payments
python -m compileall -q bot database web main.py
```

## Documentation

| File | Contents |
| :--- | :--- |
| **[ADMIN_GUIDE.md](ADMIN_GUIDE.md)** | Manual install, admin panel, backups, sync, editable texts |
| **[INTEGRATIONS.md](INTEGRATIONS.md)** | Payment & external services, `settings` keys, first-run checklist |
| **[SMOKE_CHECKLIST.md](SMOKE_CHECKLIST.md)** | Production smoke checklist |

---

## Credits

OpenGate builds upon great open-source VPN control panels:

- **[3x-ui](https://github.com/MHSanaei/3x-ui)** by [@MHSanaei](https://github.com/MHSanaei) — the upstream Xray control panel.
- **[LucX-UI](https://github.com/AlexeyLCP/lucx-ui)** by [@AlexeyLCP](https://github.com/AlexeyLCP) — the extended 3x-ui fork with AmneziaWG, mieru, NaiveProxy, and unified subscriptions.

---

<p align="center">
  <sub>Before launching publicly, replace the demo branding, donation links and
  <code>GITHUB_REPO_URL</code> with your own — see the branding section in INTEGRATIONS.md.</sub>
</p>
