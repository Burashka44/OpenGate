"""
Сервис для работы с API 3X-UI панели.

Обеспечивает:
- Авторизацию через сессии
- Управление клиентами (создание, удаление, обновление)
- Получение статистики трафика
- Управление inbound-подключениями
"""

import aiohttp
import asyncio
import logging
import json
import uuid
import time
from typing import Optional, Dict, Any, List
from config import RETRY_CONFIG

logger = logging.getLogger(__name__)


from .base import BaseVPNClient, VPNAPIError

# 3x-UI 2.x требует уникальный email на всю панель, поэтому в режиме subscription
# клиенты в дополнительных inbound получают email вида "<base>__in<inbound_id>".
EMAIL_INBOUND_SUFFIX = "__in"

# Служебные/системные протоколы inbound, в которые НЕЛЬЗЯ добавлять VPN-клиентов
# (например, локальный SOCKS/HTTP прокси панели 'tg-bot-socks' с протоколом 'mixed').
NON_CLIENT_PROTOCOLS = frozenset({
    "mixed",
    "socks",
    "http",
    "dokodemo-door",
    "tun",
    "tproxy",
})


def filter_client_inbounds(inbounds: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """
    Оставляет только включённые клиентские VPN-inbound'ы, отсеивая выключенные
    и технические прокси-inbound'ы (mixed/socks/http/dokodemo-door/tun/tproxy).
    """
    if not inbounds:
        return []
    result: List[Dict[str, Any]] = []
    for inb in inbounds:
        if not isinstance(inb, dict):
            continue
        if not inb.get("enable", True):
            continue
        proto = str(inb.get("protocol") or "").strip().lower()
        if proto in NON_CLIENT_PROTOCOLS:
            continue
        result.append(inb)
    return result


def email_matches(candidate: str, email: str) -> bool:
    """Клиент панели принадлежит ключу с email (сам email или его inbound-вариант)."""
    if not candidate or not email:
        return False
    if candidate == email:
        return True
    prefix = f"{email}{EMAIL_INBOUND_SUFFIX}"
    return candidate.startswith(prefix) and candidate[len(prefix):].isdigit()


def base_email(candidate: str) -> str:
    """'user_1__in7' → 'user_1'; остальные email без изменений."""
    head, sep, tail = (candidate or "").rpartition(EMAIL_INBOUND_SUFFIX)
    return head if sep and head and tail.isdigit() else (candidate or "")


def _as_dict(raw: Any) -> Dict[str, Any]:
    """settings/streamSettings: 2.x отдаёт JSON-строку, 3.x — объект."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _legacy_client_key(protocol: str, client: Dict[str, Any]) -> str:
    """clientId для updateClient/delClient в 3x-UI 2.x: зависит от протокола."""
    if protocol == 'trojan':
        return client.get('password') or ''
    if protocol == 'shadowsocks':
        return client.get('email') or ''
    return client.get('id') or client.get('password') or ''


def _tg_id_int(tg_id: Any) -> int:
    try:
        return int(str(tg_id).strip() or 0)
    except ValueError:
        return 0


class XUIClient(BaseVPNClient):
    """
    Клиент для работы с API 3X-UI панели.
    
    Использует сессионную аутентификацию (cookie-based).
    ВАЖНО: Для 3X-UI куки могут быть привязаны к IP, поэтому используем unsafe=True для CookieJar.
    """
    
    def __init__(self, server: dict):
        """
        Инициализация клиента.

        Args:
            server: Словарь с данными сервера из БД
        """
        self.server = server
        self.server_id = server.get('id')
        self.host = server['host']
        self.port = server['port']
        self.protocol = server.get('protocol', 'https')
        # Гарантируем, что путь начинается со слеша, но НЕ заканчивается им
        # strip('/') убирает слеши и с начала, и с конца
        path = server.get('web_base_path', '').strip('/')
        # Теперь добавляем один слеш в начало (если путь не пустой)
        path = f"/{path}" if path else ""

        self.base_url = f"{self.protocol}://{self.host}:{self.port}{path}"

        self.session: Optional[aiohttp.ClientSession] = None
        self.is_authenticated = False

        # Поддержка 3x-ui v3.0+: panel_mode определяется при первом логине.
        # 'legacy' = v2.x cookie; 'csrf' = v3.0+ cookie + X-CSRF-Token;
        # 'bearer' = v3.0+ через Authorization: Bearer (минует CSRF).
        # None = ещё не определялся (нужен probe /csrf-token).
        self.panel_mode: Optional[str] = None
        self.csrf_token: Optional[str] = None
        raw_extra = server.get('extra_config')
        extra_token = None
        if raw_extra:
            try:
                parsed_extra = json.loads(raw_extra) if isinstance(raw_extra, str) else raw_extra
                if isinstance(parsed_extra, dict) and parsed_extra.get('api_token'):
                    extra_token = str(parsed_extra['api_token']).strip()
            except (json.JSONDecodeError, TypeError):
                pass
        self.api_token: Optional[str] = server.get('api_token') or extra_token or None
        self._auth_lock = asyncio.Lock()

        # Кеш настроек панели (subPort/subPath/subDomain/...) из /panel/setting/all.
        # Используется build_subscription_url() — за сессию запрашивается один раз.
        self._panel_settings: Optional[Dict[str, Any]] = None

        # Client-centric API (/panel/api/clients/*): 3x-UI 3.x и LucX.
        # None = ещё не проверяли (см. uses_client_api).
        self._client_api: Optional[bool] = None

        logger.debug(
            f"Инициализирован XUIClient для {server['name']}: {self.base_url} "
            f"(api_token={'есть' if self.api_token else 'нет'})"
        )
    
    def _ssl_option(self):
        """
        False — не проверять сертификат (самоподписанные панели, как раньше).
        None — обычная проверка TLS.
        Включается настройкой panel_ssl_verify=1 или extra_config {"ssl_verify": true}.
        """
        if (self.protocol or '').lower() != 'https':
            return False
        raw = self.server.get('extra_config')
        if raw:
            try:
                cfg = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(cfg, dict) and cfg.get('ssl_verify'):
                    return None
            except (json.JSONDecodeError, TypeError):
                pass
        try:
            from database.db_settings import get_setting
            if (get_setting('panel_ssl_verify', '0') or '0') == '1':
                return None
        except Exception:
            pass
        return False

    async def _ensure_session(self) -> aiohttp.ClientSession:
        """Создаёт сессию если её нет."""
        if self.session is None or self.session.closed:
            # Unsafe=True важно для IP-адресов и самоподписанных сертификатов
            ssl_opt = self._ssl_option()
            connector = aiohttp.TCPConnector(ssl=ssl_opt) if ssl_opt is False else aiohttp.TCPConnector()
            jar = aiohttp.CookieJar(unsafe=True)
            from bot.services.http_utils import DEFAULT_CLIENT_TIMEOUT
            self.session = aiohttp.ClientSession(connector=connector, cookie_jar=jar, timeout=DEFAULT_CLIENT_TIMEOUT)
            self.is_authenticated = False
            logger.debug(f"Создана новая сессия для {self.server['name']}")
        return self.session
    
    async def _reset_session(self) -> None:
        """
        Сбрасывает текущую сессию.

        Вызывается при ошибках подключения для пересоздания сессии.
        CSRF-токен очищается — он привязан к серверной сессии.
        panel_mode и api_token НЕ сбрасываются — это политика, а не сессионное
        состояние. Их отдельно сбрасывает _invalidate_api_token() при ротации
        токена в панели.
        """
        if self.session and not self.session.closed:
            try:
                await self.session.close()
            except Exception as e:
                logger.debug(f"Ошибка при закрытии сессии: {e}")
        self.session = None
        self.is_authenticated = False
        self.csrf_token = None
        logger.debug(f"Сессия сброшена для {self.server['name']}")

    async def _invalidate_api_token(self) -> None:
        """
        Сбрасывает Bearer-токен (при ротации в панели или 404 на Bearer-запросе).

        Очищает токен в БД (через update_server_api_token), чтобы при следующем
        запуске бот не пытался использовать невалидный токен.
        """
        if self.api_token is None:
            return
        self.api_token = None
        # panel_mode пересоздастся при следующем login() — может оказаться 'csrf'
        # (если токен протух, но панель всё ещё v3.0+) либо 'bearer' снова (если
        # фоновый login успеет вытянуть новый токен).
        self.panel_mode = None
        if self.server_id is not None:
            try:
                from database.db_servers import update_server_api_token
                update_server_api_token(self.server_id, None)
            except Exception as e:
                logger.warning(f"Не удалось очистить api_token в БД для server_id={self.server_id}: {e}")
    
    async def _detect_panel_version(self) -> tuple:
        """
        Определяет версию панели через probe GET /csrf-token.

        - HTTP 200 + JSON.obj → v3.0+ (CSRF middleware активен).
        - HTTP 404 → v2.x (endpoint не существует).
        - Любая другая ошибка → считаем legacy (безопасный фолбэк).

        Запрос идёт напрямую через session, без _request, чтобы не зациклиться.

        Returns:
            Кортеж (mode, csrf_token): ('csrf', '<token>') или ('legacy', None).
        """
        session = await self._ensure_session()
        url = f"{self.base_url}/csrf-token"
        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    try:
                        data = await resp.json()
                        token = data.get('obj') if isinstance(data, dict) else None
                        if isinstance(token, str) and token:
                            logger.info(f"Обнаружена 3x-ui v3.0+ на {self.server['name']} (CSRF активен)")
                            return ('csrf', token)
                    except (json.JSONDecodeError, aiohttp.ContentTypeError):
                        pass
                # 404 или прочее — считаем v2.x
                logger.debug(f"Probe /csrf-token вернул {resp.status}, считаем v2.x legacy режим")
                return ('legacy', None)
        except aiohttp.ClientError as e:
            logger.debug(f"Probe /csrf-token упал ({e}), считаем v2.x legacy режим")
            return ('legacy', None)

    async def _fetch_api_token(self) -> Optional[str]:
        """
        Тянет Bearer-токен с панели v3.0+ через GET /panel/setting/getApiToken.

        Использует уже установленную сессию (cookie) и CSRF-токен.
        На успехе атомарно сохраняет токен в БД.

        Returns:
            Токен или None если получить не удалось.
        """
        if self.csrf_token is None:
            logger.debug("Невозможно вытянуть api_token: csrf_token не установлен")
            return None
        session = await self._ensure_session()
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.csrf_token:
            headers["X-CSRF-Token"] = self.csrf_token
        for ep in ("/panel/setting/getApiToken", "/panel/api/setting/getApiToken"):
            url = f"{self.base_url}{ep}"
            try:
                async with session.get(url, headers=headers) as resp:
                    if resp.status != 200:
                        logger.debug(f"GET {ep} вернул {resp.status}")
                        continue
                    try:
                        data = await resp.json(content_type=None)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict) or not data.get('success'):
                        continue
                    token = data.get('obj')
                    if not isinstance(token, str) or not token:
                        continue
                    if self.server_id is not None:
                        try:
                            from database.db_servers import update_server_api_token
                            update_server_api_token(self.server_id, token)
                        except Exception as e:
                            logger.warning(f"Не удалось сохранить api_token в БД: {e}")
                    return token
            except aiohttp.ClientError as e:
                logger.debug(f"Ошибка при вытягивании api_token ({ep}): {e}")
        return None

    async def _try_bearer_validate(self) -> bool:
        """
        Лёгкий probe-запрос для проверки актуальности Bearer-токена.

        Делает GET /panel/api/inbounds/list с Authorization: Bearer.
        - 200 → токен валиден, переходим в режим 'bearer'.
        - 404/401 → токен невалиден (ротировали в панели).
        - Прочее → считаем невалидным.

        Returns:
            True если токен работает.
        """
        if not self.api_token:
            return False
        session = await self._ensure_session()
        url = f"{self.base_url}/panel/api/inbounds/list"
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Authorization": f"Bearer {self.api_token}",
        }
        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    return True
                logger.info(f"Bearer-токен невалиден (HTTP {resp.status}), нужно обновить")
                return False
        except aiohttp.ClientError as e:
            logger.debug(f"Ошибка при проверке Bearer-токена: {e}")
            return False

    def _build_headers(self, method: str) -> Dict[str, str]:
        """
        Собирает HTTP-заголовки в зависимости от panel_mode.

        - legacy: только базовые AJAX-заголовки.
        - csrf: добавляет X-CSRF-Token для unsafe-методов.
        - bearer: добавляет Authorization: Bearer (CSRF не нужен).
        """
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        }
        if self.panel_mode == 'bearer' and self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        elif self.panel_mode == 'csrf' and self.csrf_token and method.upper() not in ('GET', 'HEAD', 'OPTIONS'):
            headers["X-CSRF-Token"] = self.csrf_token
        return headers

    async def _request(
        self,
        method: str,
        endpoint: str,
        data: Optional[Dict] = None,
        retry: bool = True,
        log_error: bool = True
    ) -> Dict[str, Any]:
        """
        Выполняет HTTP-запрос к API.
        
        Args:
            method: HTTP метод (GET, POST)
            endpoint: Относительный путь (начинается с /panel/... или /login)
            data: Данные для POST запроса
            retry: Повторять ли при ошибках
            
        Returns:
            Ответ API в виде словаря
            
        Raises:
            VPNAPIError: При ошибке запроса
        """
        # URL = https://ip:port/secret_path/panel/...
        url = f"{self.base_url}{endpoint}"

        attempts = RETRY_CONFIG["max_attempts"] if retry else 1
        delays = RETRY_CONFIG["delays"]

        for attempt in range(attempts):
            try:
                # Получаем актуальную сессию (важно, так как она может быть пересоздана в _reset_session)
                session = await self._ensure_session()

                # Если нужна авторизация и мы не авторизованы (и это не запрос логина)
                if not self.is_authenticated and endpoint != "/login":
                    await self.login()

                # Заголовки собираются ПОСЛЕ login() — там определяется panel_mode
                # и устанавливаются csrf_token/api_token, нужные для _build_headers.
                headers = self._build_headers(method)

                logger.debug(f"API запрос: {method} {url} (mode={self.panel_mode})")

                async with session.request(method, url, json=data, headers=headers) as response:
                    text = await response.text()

                    # Bearer протух (ротировали в панели) — обнуляем токен, перелогиниваемся
                    if response.status in (401, 404) and self.panel_mode == 'bearer':
                        logger.warning(
                            f"HTTP {response.status} в режиме bearer — токен невалиден, "
                            f"переключаемся на обычный логин"
                        )
                        await self._invalidate_api_token()
                        await self._reset_session()
                        if attempt < attempts - 1:
                            continue

                    # CSRF-токен устарел (рестарт панели и т.п.) — переподтянуть и повторить
                    if response.status == 403 and self.panel_mode == 'csrf':
                        logger.info("HTTP 403 в режиме csrf — переподтягиваем CSRF-токен")
                        mode, token = await self._detect_panel_version()
                        if mode == 'csrf':
                            self.csrf_token = token
                            if attempt < attempts - 1:
                                continue

                    # Обработка статусов
                    if response.status == 200:
                        try:
                            result = json.loads(text)
                            if result.get("success"):
                                return result
                            
                            # Бывает success=False но есть msg
                            if "msg" in result and not result["success"]:
                                msg = result["msg"].lower()
                                # Проверяем на признаки истечения сессии
                                if any(x in msg for x in ["login", "auth", "session", "token"]):
                                    logger.warning(f"Сессия возможно истекла (msg='{result['msg']}'), пересоздаём...")
                                    await self._reset_session()
                                    if attempt < attempts - 1:
                                        # Сессия будет пересоздана при следующем запросе
                                        continue
                                        
                                raise VPNAPIError(result["msg"])
                            return result
                        except json.JSONDecodeError:
                            # Иногда возвращает HTML при редиректе на логин
                            if "login" in text.lower():
                                logger.warning("Сессия истекла (редирект на логин), пересоздаём...")
                                await self._reset_session()
                                if attempt < attempts - 1:
                                    # Сессия будет пересоздана при следующем запросе
                                    continue
                            logger.error(f"Невалидный JSON: {text[:100]}")
                            raise VPNAPIError("Некорректный ответ сервера")
                    elif response.status == 404:
                         # Некоторые версии X-UI возвращают 404 если сессия истекла
                         # Пытаемся пересоздать сессию
                         logger.warning(f"HTTP 404 (Endpoint not found) для {url}, сессия возможно истекла. Попытка {attempt+1}/{attempts}")
                         await self._reset_session()
                         if attempt < attempts - 1:
                             continue
                         
                         if log_error:
                             logger.error(f"Endpoint not found после {attempts} попыток: {url}")
                         raise VPNAPIError("Ошибка API: Метод не найден (404). Проверьте настройки сервера.")
                    elif response.status == 401:
                        logger.warning("HTTP 401, пересоздаём сессию...")
                        await self._reset_session()
                        if attempt < attempts - 1:
                            continue
                    
                    raise VPNAPIError(f"HTTP {response.status}: {text[:100]}")
                    
            except aiohttp.ClientError as e:
                logger.warning(f"Ошибка подключения (попытка {attempt+1}): {e}")
                # Сбрасываем сессию при ошибках подключения, чтобы пересоздать её
                await self._reset_session()
                if attempt < attempts - 1:
                    await asyncio.sleep(delays[attempt])
                else:
                    raise VPNAPIError(f"Ошибка подключения: {e}")
            except VPNAPIError:
                raise
            except Exception as e:
                logger.error(f"Неожиданная ошибка: {e}")
                raise VPNAPIError(f"Неожиданная ошибка: {e}")
        
        raise VPNAPIError("Превышено количество попыток")

    async def login(self) -> bool:
        """Потокобезопасная авторизация в панели 3X-UI / LucX (с защитой от параллельных пересозданий сессии)."""
        async with self._auth_lock:
            if self.is_authenticated and self.session and not self.session.closed:
                return True
            return await self._login_unlocked()

    async def _login_unlocked(self) -> bool:
        """
        Авторизация в панели 3X-UI с авто-определением версии (v2.x vs v3.0+).

        Алгоритм:
        1. Если есть сохранённый api_token — пробуем Bearer-валидацию (без логина).
           На успехе ставим panel_mode='bearer' и выходим. На неудаче — обнуляем токен.
        2. Probe GET /csrf-token → 200 значит v3.0+, 404 значит v2.x.
        3. На v3.0+: логинимся с заголовком X-CSRF-Token, затем тянем api_token
           через GET /panel/setting/getApiToken и переходим в режим 'bearer'.
        4. На v2.x: обычный POST /login без CSRF.
        """
        logger.info(f"Авторизация на {self.server['name']}...")

        # === Шаг 1: пробуем Bearer, если токен уже сохранён ===
        if self.api_token:
            if await self._try_bearer_validate():
                self.panel_mode = 'bearer'
                self.is_authenticated = True
                logger.info(f"✅ Авторизация через Bearer-токен (v3.0+) на {self.server['name']}")
                return True
            # Bearer не сработал — токен протух, чистим и переходим к обычному логину
            await self._invalidate_api_token()

        # === Шаг 2: определяем версию через probe /csrf-token ===
        mode, csrf_token = await self._detect_panel_version()
        self.panel_mode = mode
        self.csrf_token = csrf_token  # None для legacy, строка для csrf

        # === Шаг 3: обычный POST /login ===
        session = await self._ensure_session()
        url = f"{self.base_url}/login"
        login_headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        }
        if mode == 'csrf' and csrf_token:
            login_headers["X-CSRF-Token"] = csrf_token

        try:
            async with session.post(
                url,
                json={
                    "username": self.server["login"],
                    "password": self.server["password"],
                },
                headers=login_headers,
            ) as resp:
                text = await resp.text()
                if resp.status == 200:
                    data = json.loads(text)
                    if data.get("success"):
                        self.is_authenticated = True
                        logger.info(f"✅ Успешная авторизация на {self.server['name']} (режим={mode})")
                    else:
                        raise VPNAPIError(f"Ошибка логина: {data.get('msg')}")
                elif resp.status == 404:
                    raise VPNAPIError(f"Панель недоступна по пути {self.server['web_base_path']}")
                elif resp.status == 403:
                    raise VPNAPIError("Ошибка CSRF при логине (HTTP 403). Возможно, панель v3.0+ требует X-CSRF-Token")
                else:
                    raise VPNAPIError(f"HTTP {resp.status} при логине")
        except aiohttp.ClientConnectorError:
            raise VPNAPIError(
                f"Не удалось подключиться к {self.server.get('protocol', 'https')}://"
                f"{self.server['host']}:{self.server['port']}"
            )
        except asyncio.TimeoutError:
            raise VPNAPIError("Таймаут при логине")
        except json.JSONDecodeError:
            raise VPNAPIError("Некорректный ответ при логине")

        # === Шаг 4: на v3.0+ автоматически вытягиваем api_token и переходим в bearer ===
        if mode == 'csrf':
            token = await self._fetch_api_token()
            if token:
                self.api_token = token
                self.panel_mode = 'bearer'
                logger.info(
                    f"🔑 Вытянут api_token с {self.server['name']}, "
                    f"переключаемся на Bearer-режим (v3.0+)"
                )
            else:
                logger.info(
                    f"Не удалось вытянуть api_token с {self.server['name']}, "
                    f"остаёмся в режиме csrf (cookie + X-CSRF-Token)"
                )

        return True

    async def get_inbounds(self) -> List[Dict[str, Any]]:
        """
        Получает список подключений (Inbounds).
        
        Returns:
            Список inbound-подключений
        """
        result = await self._request("GET", "/panel/api/inbounds/list")
        inbounds = result.get("obj") or []
        # Единый формат для вызывающего кода: JSON-строки, как в 3x-UI 2.x
        for inbound in inbounds:
            for field in ("settings", "streamSettings", "sniffing"):
                value = inbound.get(field)
                if isinstance(value, (dict, list)):
                    inbound[field] = json.dumps(value, ensure_ascii=False)
        return inbounds

    async def uses_client_api(self) -> bool:
        """
        True, если панель поддерживает client-centric API (3x-UI 3.x, LucX).
        В 3x-UI 3.x старые /panel/api/inbounds/addClient|updateClient|delClient удалены.
        """
        if self._client_api is not None:
            return self._client_api
        if not self.is_authenticated:
            await self.login()
        session = await self._ensure_session()
        url = f"{self.base_url}/panel/api/clients/get/__opengate_probe__"
        try:
            async with session.get(url, headers=self._build_headers("GET")) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    self._client_api = isinstance(data, dict) and 'success' in data
                elif resp.status == 404:
                    self._client_api = False
                else:
                    return False
        except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError):
            return False
        logger.info(
            f"{self.server['name']}: client API {'есть (3x-UI 3.x / LucX)' if self._client_api else 'нет (3x-UI 2.x)'}"
        )
        return self._client_api

    async def _v3_get_client(self, email: str) -> Optional[Dict[str, Any]]:
        """GET /panel/api/clients/get/{email} → {'client': {...}, 'inboundIds': [...]} или None."""
        from urllib.parse import quote
        try:
            result = await self._request(
                "GET", f"/panel/api/clients/get/{quote(email, safe='')}", retry=False, log_error=False
            )
        except VPNAPIError as e:
            if "not found" in str(e).lower():
                return None
            raise
        obj = result.get("obj")
        if isinstance(obj, dict) and isinstance(obj.get("client"), dict):
            return obj
        if isinstance(obj, dict) and obj.get("email"):
            return {"client": obj, "inboundIds": obj.get("inboundIds") or []}
        return None

    async def _v3_update_client(self, email: str, mutate) -> int:
        """Читает клиента, применяет mutate(client) (False = без изменений) и сохраняет."""
        from urllib.parse import quote
        obj = await self._v3_get_client(email)
        if not obj:
            raise VPNAPIError(f"Клиент {email} не найден на панели")
        client = dict(obj["client"])
        if mutate(client) is False:
            return 0
        # В записи клиента 3.x / LucX 'id' — числовой PK, а UUID протокола лежит в 'uuid';
        # update ждёт UUID в 'id', иначе панель перевыпустит секреты и конфиг клиента сломается.
        # На серверах с AmneziaWG GET отдаёт 'allowedIPs' строкой ('10.8.1.7/32'),
        # тогда как Go-структура POST /panel/api/clients/update ждёт []string!
        client.pop("id", None)
        client.pop("createdAt", None)
        client.pop("updatedAt", None)
        record_uuid = client.pop("uuid", None)
        if record_uuid:
            client["id"] = record_uuid

        for list_field in ("allowedIPs", "forwardedPorts"):
            raw_val = client.get(list_field)
            if isinstance(raw_val, str):
                s = raw_val.strip()
                if not s:
                    client.pop(list_field, None)
                elif s.startswith("["):
                    try:
                        parsed = json.loads(s)
                        if isinstance(parsed, list):
                            client[list_field] = parsed
                        else:
                            client.pop(list_field, None)
                    except json.JSONDecodeError:
                        client[list_field] = [x.strip() for x in s.split(",") if x.strip()]
                else:
                    items = [x.strip() for x in s.split(",") if x.strip()]
                    if list_field == "forwardedPorts":
                        try:
                            client[list_field] = [int(x) for x in items]
                        except ValueError:
                            client[list_field] = items
                    else:
                        client[list_field] = items

        client = {k: v for k, v in client.items() if v not in ("", None)}
        await self._request("POST", f"/panel/api/clients/update/{quote(email, safe='')}", data=client)
        return 1

    async def _legacy_update_clients(self, email: str, inbound_id: int, client_uuid: str, mutate) -> int:
        """
        3x-UI 2.x: обновляет всех клиентов ключа (email и его inbound-варианты, а также
        клиента inbound_id/client_uuid) через updateClient с протокольным clientId.
        Все поля клиента сохраняются, mutate меняет только нужные.
        """
        from urllib.parse import quote
        inbounds = await self.get_inbounds()
        found = 0
        updated = 0
        for inbound in inbounds:
            protocol = inbound.get('protocol', '')
            for cl in _as_dict(inbound.get('settings')).get('clients', []):
                by_key = (
                    inbound.get('id') == inbound_id and client_uuid
                    and client_uuid in (cl.get('id'), cl.get('password'))
                )
                if not (by_key or email_matches(cl.get('email', ''), email)):
                    continue
                found += 1
                new_client = dict(cl)
                if mutate(new_client) is False:
                    continue
                key = _legacy_client_key(protocol, cl)
                await self._request(
                    "POST",
                    f"/panel/api/inbounds/updateClient/{quote(key, safe='')}",
                    data={"id": inbound['id'], "settings": json.dumps({"clients": [new_client]})},
                )
                updated += 1
        if not found:
            raise VPNAPIError(f"Клиент {email} не найден на панели")
        return updated

    async def _update_client(self, email: str, inbound_id: int, client_uuid: str, mutate) -> int:
        if await self.uses_client_api():
            return await self._v3_update_client(email, mutate)
        return await self._legacy_update_clients(email, inbound_id, client_uuid, mutate)

    async def get_server_status(self) -> Dict[str, Any]:
        """
        Получает статус сервера (CPU, память, uptime).
        
        Returns:
            Словарь со статусом сервера
        """
        try:
            result = await self._request("GET", "/panel/api/server/status")
            return result.get("obj", {})
        except VPNAPIError:
            # Некоторые версии 3X-UI не имеют этого endpoint
            return {}

    async def get_stats(self) -> Dict[str, Any]:
        """
        Получает статистику сервера.
        
        Returns:
            Словарь со статистикой:
            - total_clients: Общее количество клиентов
            - active_clients: Количество активных клиентов (enable=True)
            - total_traffic_bytes: Общий трафик (up + down)
            - cpu_percent: Загрузка CPU (если доступно)
            - online: True если сервер доступен
        """
        try:
            inbounds = await self.get_inbounds()
            
            total_clients = 0
            active_clients = 0
            total_traffic = 0
            
            for inbound in inbounds:
                # Парсим настройки клиентов
                settings_str = inbound.get("settings", "{}")
                try:
                    settings = json.loads(settings_str)
                    clients = settings.get("clients", [])
                    total_clients += len(clients)
                    
                    for client in clients:
                        if client.get("enable", True):
                            active_clients += 1
                except json.JSONDecodeError:
                    pass
                
                # Трафик inbound
                total_traffic += inbound.get("up", 0)
                total_traffic += inbound.get("down", 0)
            
            # Пробуем получить статус сервера (CPU)
            cpu_percent = None
            try:
                status = await self.get_server_status()
                if status:
                    raw_cpu = status.get("cpu")
                    if raw_cpu is not None:
                        try:
                            cpu_percent = int(float(raw_cpu))
                        except (ValueError, TypeError):
                            pass
            except VPNAPIError:
                pass
            
            return {
                "total_clients": total_clients,
                "active_clients": active_clients,
                "online_clients": await self.get_online_clients_count(),
                "total_traffic_bytes": total_traffic,
                "cpu_percent": cpu_percent,
                "online": True
            }
            
        except VPNAPIError as e:
            logger.warning(f"Ошибка получения статистики: {e}")
            return {
                "total_clients": 0,
                "active_clients": 0,
                "online_clients": 0,
                "total_traffic_bytes": 0,
                "cpu_percent": None,
                "online": False,
                "error": str(e)
            }

    async def get_online_clients_count(self) -> int:
        """
        Получает количество пользователей онлайн.
        
        Returns:
            Количество пользователей онлайн
        """
        try:
            endpoint = (
                "/panel/api/clients/onlines" if await self.uses_client_api()
                else "/panel/api/inbounds/onlines"
            )
            response = await self._request("POST", endpoint, retry=False, log_error=False)
            if response.get("success") and response.get("obj"):
                return len(response["obj"])
        except VPNAPIError:
            pass
        except Exception as e:
            logger.debug(f"Ошибка получения online пользователей: {e}")
        return 0

    async def add_client(
        self,
        inbound_id: int,
        email: str,
        total_gb: int = 0,
        expire_days: int = 30,
        limit_ip: int = 1,
        enable: bool = True,
        tg_id: str = "",
        flow: str = "",
        sub_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Добавляет клиента в inbound.

        Args:
            inbound_id: ID inbound-подключения
            email: Уникальный идентификатор клиента (используем user_{id})
            total_gb: Лимит трафика в ГБ (0 = без лимита)
            expire_days: Срок действия в днях (0 = бессрочно)
            limit_ip: Ограничение по IP (1 = 1 устройство)
            enable: Активен ли клиент
            tg_id: Telegram ID для уведомлений панели
            flow: Параметр flow (напр. 'xtls-rprx-vision' для VLESS Reality/TLS TCP)
            sub_id: Subscription ID. Если передан — используется как есть (для
                режима subscription, где один subId должен быть на всех клиентах
                с одним email). Если None — генерируется новый uuid.

        Returns:
            Словарь с данными созданного клиента

        Raises:
            ValueError: Если expire_days <= 0
        """
        if expire_days <= 0:
            raise ValueError("Срок действия ключа должен быть больше 0 дней")

        if await self.uses_client_api():
            return await self._v3_add_or_attach(
                inbound_id, email, total_gb, expire_days, limit_ip, enable, tg_id, flow, sub_id
            )

        # Определяем протокол inbound для правильной структуры клиента
        protocol = ""
        method = ""
        email_taken_elsewhere = False
        try:
            inbounds = await self.get_inbounds()
            for ib in inbounds:
                settings = _as_dict(ib.get('settings'))
                if ib['id'] == inbound_id:
                    protocol = ib.get('protocol', '')
                    method = settings.get('method', '')
                elif any(cl.get('email') == email for cl in settings.get('clients', [])):
                    email_taken_elsewhere = True
        except Exception:
            pass
        if email_taken_elsewhere:
            email = f"{email}{EMAIL_INBOUND_SUFFIX}{inbound_id}"

        client_uuid = str(uuid.uuid4())
        
        # Для Shadowsocks 2022 требуется base64 пароль определенной длины
        if protocol == 'shadowsocks':
            import base64
            import os
            if method.startswith('2022-'):
                if '128' in method:
                    client_uuid = base64.b64encode(os.urandom(16)).decode('utf-8')
                else:
                    client_uuid = base64.b64encode(os.urandom(32)).decode('utf-8')
            else:
                # Для обычного SS лучше тоже использовать base64 (надежнее, чем uuid с дефисами)
                client_uuid = base64.urlsafe_b64encode(os.urandom(16)).decode('utf-8').rstrip('=')

        # Время истечения (timestamp в мс)
        expire_time = int((time.time() + expire_days * 86400) * 1000) if expire_days > 0 else 0
        
        # Лимит трафика (байты)
        total_bytes = int(total_gb * 1024 ** 3) if total_gb > 0 else 0
        
        # Базовая структура клиента
        client_entry = {
            "email": email,
            "limitIp": limit_ip,
            "totalGB": total_bytes,
            "expiryTime": expire_time,
            "enable": enable,
            "tgId": tg_id,
            "subId": sub_id if sub_id else uuid.uuid4().hex,
            "reset": 0,
        }
        
        # Протокол-зависимые поля
        if protocol in ('trojan', 'shadowsocks', 'mieru', 'hysteria', 'hysteria2'):
            # password-based протоколы (в т.ч. LucX mieru / Hy2)
            client_entry["password"] = client_uuid
            if protocol == 'trojan':
                client_entry["flow"] = flow
            if protocol == 'shadowsocks':
                client_entry["method"] = ""
        else:
            # VLESS / VMess / WireGuard-like — id (UUID)
            client_entry["id"] = client_uuid
            client_entry["flow"] = flow
        
        # Структура для 3X-UI
        client_data = {
            "id": inbound_id,
            "settings": json.dumps({
                "clients": [client_entry]
            })
        }
        
        await self._request("POST", "/panel/api/inbounds/addClient", data=client_data)

        return {
            "uuid": client_uuid,
            "email": email,
            "inbound_id": inbound_id,
            "expire_time": expire_time,
            "total_gb": total_gb,
            "sub_id": client_entry["subId"],
        }

    async def _v3_add_or_attach(
        self, inbound_id: int, email: str, total_gb: int, expire_days: int,
        limit_ip: int, enable: bool, tg_id: str, flow: str, sub_id: Optional[str],
    ) -> Dict[str, Any]:
        """3x-UI 3.x / LucX: один клиент на email; новый inbound — attach к существующему."""
        from urllib.parse import quote
        expire_time = int((time.time() + expire_days * 86400) * 1000)
        total_bytes = int(total_gb * 1024 ** 3) if total_gb > 0 else 0

        existing = await self._v3_get_client(email)
        if existing:
            if inbound_id not in (existing.get("inboundIds") or []):
                await self._request(
                    "POST", f"/panel/api/clients/{quote(email, safe='')}/attach",
                    data={"inboundIds": [inbound_id]},
                )
        else:
            client = {
                "email": email,
                "enable": enable,
                "expiryTime": expire_time,
                "totalGB": total_bytes,
                "limitIp": limit_ip,
                "tgId": _tg_id_int(tg_id),
                "subId": sub_id or uuid.uuid4().hex,
            }
            if flow:
                client["flow"] = flow
            await self._request(
                "POST", "/panel/api/clients/add", data={"client": client, "inboundIds": [inbound_id]}
            )
            existing = await self._v3_get_client(email)
        record = (existing or {}).get("client") or {}
        secret = record.get("uuid") or record.get("password") or record.get("auth") or ""
        return {
            "uuid": str(secret),
            "email": email,
            "inbound_id": inbound_id,
            "expire_time": record.get("expiryTime", expire_time),
            "total_gb": total_gb,
            "sub_id": record.get("subId") or sub_id,
        }

    async def ensure_lucx_client(
        self,
        email: str,
        inbound_ids: List[int],
        *,
        sub_id: str,
        expiry_time_ms: int = 0,
        total_gb_bytes: int = 0,
        enable: bool = True,
        tg_id: str = '',
        limit_ip: int = 1,
    ) -> Dict[str, Any]:
        """
        LucX client-centric API: один клиент панели + attach ко всем inbound.

        На LucX подписка собирается из всех прикреплённых inbound (VLESS/Hy2/mieru/AWG/…).
        Секреты протоколов панель генерирует сама.

        Returns:
            dict с uuid/sub_id/created
        """
        from urllib.parse import quote

        if not inbound_ids:
            raise VPNAPIError("LucX: нет inbound для attach")

        email_path = quote(str(email), safe='')
        created = False

        def _unwrap_client(payload: Any) -> Dict[str, Any]:
            if not isinstance(payload, dict):
                return {}
            obj = payload.get('obj', payload)
            if isinstance(obj, dict) and isinstance(obj.get('client'), dict):
                return obj['client']
            if isinstance(obj, dict) and (obj.get('email') or obj.get('uuid') or obj.get('id')):
                return obj
            return {}

        client_obj: Dict[str, Any] = {}
        try:
            existing = await self._request(
                "GET", f"/panel/api/clients/get/{email_path}", retry=False, log_error=False
            )
            client_obj = _unwrap_client(existing)
        except Exception:
            client_obj = {}

        if client_obj.get('email') == email or client_obj.get('uuid') or client_obj.get('id'):
            # Прикрепляем inbound'ы (идемпотентно)
            try:
                await self._request(
                    "POST",
                    f"/panel/api/clients/{email_path}/attach",
                    data={"inboundIds": inbound_ids},
                )
            except Exception as e:
                logger.warning(f"LucX attach для {email}: {e}")
            # Обновляем лимиты/срок/enable через update_client_full
            try:
                cid = client_obj.get('uuid') or client_obj.get('id') or ''
                await self.update_client_full(
                    inbound_id=inbound_ids[0],
                    client_uuid=str(cid),
                    email=email,
                    expiry_time_ms=expiry_time_ms,
                    total_gb_bytes=total_gb_bytes,
                    enable=enable,
                )
            except Exception as e:
                logger.debug(f"LucX update после attach для {email}: {e}")
        else:
            body = {
                "client": {
                    "email": email,
                    "enable": enable,
                    "expiryTime": expiry_time_ms,
                    "totalGB": total_gb_bytes,
                    "limitIp": limit_ip,
                    "limitHwid": 0,
                    "tgId": _tg_id_int(tg_id),
                    "subId": sub_id,
                },
                "inboundIds": inbound_ids,
            }
            await self._request("POST", "/panel/api/clients/add", data=body)
            created = True
            try:
                existing = await self._request(
                    "GET", f"/panel/api/clients/get/{email_path}", retry=False, log_error=False
                )
                client_obj = _unwrap_client(existing) or {"email": email, "subId": sub_id}
            except Exception:
                client_obj = {"email": email, "subId": sub_id}

        uuid_or_id = (
            client_obj.get('uuid')
            or client_obj.get('id')
            or client_obj.get('password')
            or ''
        )
        if client_obj.get('subId'):
            sub_id = client_obj['subId']

        return {
            "uuid": str(uuid_or_id),
            "email": email,
            "sub_id": sub_id,
            "created": created,
            "inbound_ids": inbound_ids,
        }
    
    async def get_inbound_flow(self, inbound_id: int) -> str:
        """
        Определяет нужное значение flow для inbound.
        Flow = 'xtls-rprx-vision' нужен только для VLESS + TCP + (Reality или TLS).
        """
        try:
            inbounds = await self.get_inbounds()
            for inbound in inbounds:
                if inbound['id'] == inbound_id:
                    protocol = inbound.get('protocol', '')
                    if protocol != 'vless':
                        return ""
                    
                    stream_raw = inbound.get('streamSettings', '{}')
                    if isinstance(stream_raw, str):
                        stream = json.loads(stream_raw)
                    else:
                        stream = stream_raw
                    
                    network = stream.get('network', 'tcp')
                    security = stream.get('security', 'none')
                    
                    # Flow нужен только для VLESS + TCP + (reality | tls)
                    if network == 'tcp' and security in ('reality', 'tls'):
                        return 'xtls-rprx-vision'
                    return ""
        except Exception as e:
            logger.warning(f"Error determining flow for inbound {inbound_id}: {e}")
        return ""
    
    async def get_client_stats(self, email: str) -> Optional[Dict[str, Any]]:
        """
        Получает статистику трафика и протокол конкретного клиента.
        
        Args:
            email: Email/идентификатор клиента
            
        Returns:
            Словарь со статистикой или None:
            - up: Трафик за всё время (up) байт
            - down: Трафик за всё время (down) байт
            - total: Лимит трафика (байт)
            - protocol: Протокол соединения (vless, vmess и т.д.)
        """
        try:
            inbounds = await self.get_inbounds()
            result = None
            seen_rows = set()
            for inbound in inbounds:
                for stats in inbound.get("clientStats") or []:
                    if not email_matches(stats.get("email", ""), email):
                        continue
                    # В 3.x одна строка трафика повторяется во всех прикреплённых inbound
                    row_id = stats.get("id")
                    if row_id is not None:
                        if row_id in seen_rows:
                            continue
                        seen_rows.add(row_id)
                    if result is None:
                        result = {
                            "up": 0,
                            "down": 0,
                            "total": stats.get("total", 0),
                            "protocol": inbound.get("protocol", "vless"),
                            "remark": inbound.get("remark", ""),
                            "expiry_time": stats.get("expiryTime", 0),
                        }
                    result["up"] += stats.get("up", 0) or 0
                    result["down"] += stats.get("down", 0) or 0
            return result
        except Exception as e:
            logger.warning(f"Ошибка получения статистики клиента {email}: {e}")
        return None

    async def _legacy_delete(self, inbound_id: int, protocol: str, client: Dict[str, Any]) -> None:
        """delClient в 2.x; последнего клиента inbound панель удалить не даёт — отключаем его."""
        from urllib.parse import quote
        key = _legacy_client_key(protocol, client)
        try:
            await self._request("POST", f"/panel/api/inbounds/{inbound_id}/delClient/{quote(key, safe='')}")
        except VPNAPIError as e:
            if "no client remained" not in str(e).lower():
                raise
            disabled = dict(client)
            disabled["enable"] = False
            disabled["expiryTime"] = int(time.time() * 1000)
            await self._request(
                "POST",
                f"/panel/api/inbounds/updateClient/{quote(key, safe='')}",
                data={"id": inbound_id, "settings": json.dumps({"clients": [disabled]})},
            )
            logger.warning(
                f"Клиент {client.get('email')} — последний в inbound {inbound_id}: "
                f"панель не позволяет удалить, клиент отключён"
            )

    async def delete_client(self, inbound_id: int, client_uuid: str) -> bool:
        """
        Удаляет клиента из inbound (на 3.x — detach, а если inbound последний — удаление).

        Args:
            inbound_id: ID inbound-подключения
            client_uuid: UUID/пароль клиента (как сохранён в vpn_keys.client_uuid)

        Returns:
            True при успешном удалении (или если клиента уже нет)
        """
        from urllib.parse import quote
        target = None
        protocol = ""
        for inbound in await self.get_inbounds():
            if inbound.get('id') != inbound_id:
                continue
            protocol = inbound.get('protocol', '')
            for cl in _as_dict(inbound.get('settings')).get('clients', []):
                if client_uuid in (cl.get('id'), cl.get('password'), cl.get('auth')):
                    target = cl
                    break
            break
        if not target:
            logger.info(f"delete_client: клиента {client_uuid} уже нет в inbound {inbound_id}")
            return True

        if await self.uses_client_api():
            email = target.get('email', '')
            obj = await self._v3_get_client(email)
            if not obj:
                return True
            others = [i for i in (obj.get("inboundIds") or []) if i != inbound_id]
            if others:
                await self._request(
                    "POST", f"/panel/api/clients/{quote(email, safe='')}/detach",
                    data={"inboundIds": [inbound_id]},
                )
            else:
                await self._request("POST", f"/panel/api/clients/del/{quote(email, safe='')}?keepTraffic=0")
            return True

        await self._legacy_delete(inbound_id, protocol, target)
        return True

    async def delete_clients_by_email_on_server(self, email: str) -> int:
        """
        Удаляет ВСЕХ клиентов с указанным email во всех inbound сервера.

        Используется в режиме subscription при замене ключа, удалении ключа
        и при переключении на режим keys (зачистка дубликатов).

        Args:
            email: Email/идентификатор клиента

        Returns:
            Количество фактически удалённых клиентов
        """
        if await self.uses_client_api():
            from urllib.parse import quote
            if not await self._v3_get_client(email):
                return 0
            await self._request("POST", f"/panel/api/clients/del/{quote(email, safe='')}?keepTraffic=0")
            return 1

        inbounds = await self.get_inbounds()
        deleted = 0
        for inbound in inbounds:
            for client in _as_dict(inbound.get('settings')).get('clients', []):
                if not email_matches(client.get('email', ''), email):
                    continue
                try:
                    await self._legacy_delete(inbound['id'], inbound.get('protocol', ''), client)
                    deleted += 1
                except VPNAPIError as e:
                    logger.warning(
                        f"Не удалось удалить клиента {email} из inbound {inbound['id']}: {e}"
                    )
        return deleted

    async def set_clients_enabled_by_email(self, email: str, enable: bool) -> int:
        """
        Включает/отключает ВСЕХ клиентов с указанным email во всех inbound сервера.

        Используется при истечении трафика или срока действия в режиме subscription:
        панель сама не отключает клиента по нашему счётчику (только по своему totalGB),
        поэтому отключаем вручную.

        Args:
            email: Email клиента
            enable: True — включить, False — отключить

        Returns:
            Количество обновлённых клиентов
        """
        def _set_enable(cl: Dict[str, Any]):
            if bool(cl.get('enable', True)) == enable:
                return False
            cl['enable'] = enable

        try:
            return await self._update_client(email, 0, '', _set_enable)
        except VPNAPIError as e:
            action = "включить" if enable else "отключить"
            logger.warning(f"Не удалось {action} клиента {email}: {e}")
            return 0

    async def get_panel_settings(self, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """
        Получает настройки панели через POST /panel/setting/all.

        В частности возвращает поля subscription server: subEnable, subListen,
        subPort, subPath, subDomain, subURI, subCertFile, subKeyFile, subEncrypt.

        Результат кешируется на уровне клиента; повторные вызовы не делают запросов.

        Args:
            force_refresh: True — игнорировать кеш и сделать новый запрос.

        Returns:
            Словарь настроек или None, если не удалось получить.
        """
        if not force_refresh and self._panel_settings is not None:
            return self._panel_settings
        # 3x-UI 3.x перенесла настройки в /panel/api/setting/all
        endpoint = "/panel/api/setting/all" if await self.uses_client_api() else "/panel/setting/all"
        try:
            resp = await self._request("POST", endpoint)
        except Exception as e:
            logger.warning(f"get_panel_settings: запрос не удался: {e}")
            return None
        if not isinstance(resp, dict) or not resp.get("success"):
            logger.warning(f"get_panel_settings: панель ответила без success: {resp}")
            return None
        obj = resp.get("obj")
        if not isinstance(obj, dict):
            return None
        self._panel_settings = obj
        return obj

    async def build_subscription_url(self, sub_id: str) -> Optional[str]:
        """
        Возвращает HTTP-URL подписки для пользователя, собранный по настройкам
        subscription-server из API панели (subDomain/subPort/subPath/subURI).

        НЕ угадывает порт/путь по host:port API — берёт реальные значения с панели.
        Если у панели subEnable=false или настройки получить не удалось — возвращает
        None: пусть вызывающий код покажет пользователю осмысленную ошибку, а не
        выдаст битый URL.

        Args:
            sub_id: Subscription ID клиента

        Returns:
            Полный URL вида 'https://host:2096/sub/{sub_id}' или None.
        """
        settings = await self.get_panel_settings()
        if not settings:
            logger.warning(
                f"build_subscription_url: не удалось получить настройки панели "
                f"{self.server.get('name', self.server_id)}; URL не строится."
            )
            return None

        # Подписка вообще включена?
        if not settings.get("subEnable"):
            logger.warning(
                f"build_subscription_url: на панели {self.server.get('name', self.server_id)} "
                f"subscription отключена (subEnable=false). Включите её в настройках 3X-UI."
            )
            return None

        # Если админ задал кастомный subURI — это готовый префикс, добавляем только sub_id.
        sub_uri = (settings.get("subURI") or "").strip()
        if sub_uri:
            if not sub_uri.endswith("/"):
                sub_uri = sub_uri + "/"
            return f"{sub_uri}{sub_id}"

        # Собираем URL из компонент.
        from urllib.parse import urlparse
        sub_domain = (settings.get("subDomain") or "").strip()
        if not sub_domain:
            # Берём хост панели (без http://)
            parsed = urlparse(self.base_url)
            sub_domain = parsed.hostname or self.host

        sub_port = settings.get("subPort") or 0
        try:
            sub_port = int(sub_port)
        except (TypeError, ValueError):
            sub_port = 0

        # Путь: 3X-UI кладёт его как '/sub/' или 'sub/' — нормализуем.
        sub_path = settings.get("subPath") or "/"
        if not sub_path.startswith("/"):
            sub_path = "/" + sub_path
        if not sub_path.endswith("/"):
            sub_path = sub_path + "/"

        # Схема: HTTPS если у sub-server задан сертификат, иначе HTTP.
        # subKeyFile + subCertFile вместе означают TLS на sub-port.
        cert_file = (settings.get("subCertFile") or "").strip()
        key_file = (settings.get("subKeyFile") or "").strip()
        scheme = "https" if (cert_file and key_file) else "http"

        port_part = f":{sub_port}" if sub_port and sub_port not in (80 if scheme == "http" else 443,) else ""
        return f"{scheme}://{sub_domain}{port_part}{sub_path}{sub_id}"


    async def update_client_traffic_limit(
        self,
        inbound_id: int,
        client_uuid: str,
        email: str,
        total_gb: int
    ) -> bool:
        """
        Обновляет лимит трафика существующего клиента.

        Args:
            inbound_id: ID inbound-подключения
            client_uuid: UUID клиента
            email: Email/идентификатор клиента
            total_gb: Новый лимит трафика в ГБ (0 = без лимита)

        Returns:
            True при успешном обновлении
        """
        total_bytes = int(total_gb * 1024 ** 3) if total_gb > 0 else 0
        await self._update_client(email, inbound_id, client_uuid, lambda cl: cl.update(totalGB=total_bytes))
        logger.info(f"Обновлен лимит трафика клиента {email}: {total_gb} ГБ")
        return True

    async def disable_reset_for_all_clients(self) -> int:
        """
        Отключает автопродление (сброс трафика/дней) при наступлении 1-го числа месяца для всех клиентов.
        Устанавливает поле reset = 0 для всех клиентов во всех inbounds.

        Returns:
            Количество обновленных клиентов.
        """
        def _clear_reset(cl: Dict[str, Any]):
            if not cl.get('reset'):
                return False
            cl['reset'] = 0

        emails = set()
        for inbound in await self.get_inbounds():
            for client in _as_dict(inbound.get('settings')).get('clients', []):
                if client.get('reset', 0) and client.get('email'):
                    emails.add(base_email(client['email']))

        updated_count = 0
        for email in sorted(emails):
            try:
                updated_count += await self._update_client(email, 0, '', _clear_reset)
                logger.info(f"Отключено автопродление (reset=0) для клиента {email}")
            except Exception as e:
                logger.error(f"Ошибка при отключении автопродления для клиента {email}: {e}")
        return updated_count

    async def update_client_full(
        self,
        inbound_id: int,
        client_uuid: str,
        email: str,
        expiry_time_ms: int,
        total_gb_bytes: int,
        enable: Optional[bool] = None,
    ) -> bool:
        """
        Обновляет ВСЕ параметры клиента на панели данными из нашей БД.
        Единственная функция записи на панель (кроме создания/удаления).

        Протокольные поля (flow, subId, limitIp, tgId, секреты) сохраняются с панели,
        expiryTime и totalGB ВСЕГДА берутся из параметров (из нашей БД).
        Обновляются все клиенты ключа (в режиме subscription — во всех inbound).

        Args:
            inbound_id: ID inbound-подключения
            client_uuid: UUID клиента
            email: Email/идентификатор клиента
            expiry_time_ms: Срок действия в миллисекундах (из нашей БД, 0 = бессрочный)
            total_gb_bytes: Лимит трафика в байтах (из нашей БД, 0 = безлимит)
            enable: Состояние из БД (None — оставить как на панели)

        Returns:
            True при успешном обновлении
        """
        def _apply(cl: Dict[str, Any]):
            cl['totalGB'] = total_gb_bytes
            cl['expiryTime'] = expiry_time_ms
            cl['reset'] = 0  # Не используем auto-reset панели
            if enable is not None:
                cl['enable'] = enable

        await self._update_client(email, inbound_id, client_uuid, _apply)

        from datetime import datetime
        expiry_str = datetime.fromtimestamp(expiry_time_ms / 1000).strftime('%Y-%m-%d %H:%M') if expiry_time_ms > 0 else '∞'
        limit_str = f"{total_gb_bytes / 1024**3:.1f} ГБ" if total_gb_bytes > 0 else '∞'
        logger.info(f"Обновлён клиент {email}: expiry={expiry_str}, limit={limit_str}")
        return True

    async def extend_client_expiry(
        self,
        inbound_id: int,
        client_uuid: str,
        email: str,
        days: int
    ) -> bool:
        """
        Продлевает срок действия клиента на указанное количество дней.
        Если срок уже истек, прибавляет дни к текущему времени.

        Args:
            inbound_id: ID inbound-подключения
            client_uuid: UUID клиента
            email: Email/идентификатор клиента
            days: Количество дней для продления

        Returns:
            True при успешном обновлении
        """
        extension_ms = days * 86400 * 1000

        def _extend(cl: Dict[str, Any]):
            now_ms = int(time.time() * 1000)
            current = cl.get('expiryTime', 0) or 0
            if current == 0:
                return False  # бессрочный остаётся бессрочным
            cl['expiryTime'] = (now_ms if current < now_ms else current) + extension_ms

        await self._update_client(email, inbound_id, client_uuid, _extend)
        logger.info(f"Продлен ключ клиента {email} на {days} дней")
        return True

    async def get_client_config(self, email: str) -> Optional[Dict[str, Any]]:
        """
        Получает полную конфигурацию клиента для подключения.
        
        Args:
            email: Email/идентификатор клиента
            
        Returns:
            Словарь с настройками подключения или None
        """
        try:
            inbounds = await self.get_inbounds()
            for inbound in inbounds:
                settings = json.loads(inbound.get("settings", "{}"))
                clients = settings.get("clients", [])
                
                target_client = None
                for client in clients:
                    if client.get("email") == email:
                        target_client = client
                        break
                
                if target_client:
                    # Нашли клиента, возвращаем конфигурацию
                    stream_settings = json.loads(inbound.get("streamSettings", "{}"))
                    protocol = inbound.get("protocol", "vless")
                    
                    # DEBUG: логируем stream_settings для отладки Reality-параметров
                    logger.debug(f"Stream settings for {email}: {json.dumps(stream_settings, ensure_ascii=False)}")
                    if stream_settings.get("security") == "reality":
                        reality = stream_settings.get("realitySettings", {})
                        logger.info(f"Reality settings for {email}: pbk={reality.get('publicKey')}, sni={reality.get('serverName')}, fp={reality.get('fingerprint')}, shortIds={reality.get('shortIds')}")
                    
                    result = {
                        "uuid": target_client.get("id", ""),
                        "email": target_client.get("email", ""),
                        "port": inbound["port"],
                        "protocol": protocol,
                        "host": self.server["host"],
                        "stream_settings": stream_settings,
                        "inbound_name": inbound.get("remark", "VPN"),
                        "sub_id": target_client.get("subId", ""),
                        "flow": target_client.get("flow", "")
                    }
                    
                    # Протокол-специфичные поля
                    if protocol == 'trojan':
                        result["password"] = target_client.get("password", target_client.get("id", ""))
                    elif protocol == 'shadowsocks':
                        # Для Shadowsocks method хранится в inbound settings, 
                        # а пароль у каждого клиента свой (с fallback на общие)
                        result["method"] = settings.get("method", "aes-256-gcm")
                        result["password"] = target_client.get("password", settings.get("password", ""))
                        result["server_password"] = settings.get("password", "")
                    elif protocol == 'vmess':
                        result["security_method"] = target_client.get("security", "auto")
                    
                    return result
        except Exception as e:
            logger.error(f"Error getting client config for {email}: {e}")
        return None

    async def get_subscription_link(self, sub_id: str) -> Optional[str]:
        """
        Получает VLESS-ссылку через endpoint подписки.
        
        Args:
            sub_id: Subscription ID клиента
            
        Returns:
            Готовая VLESS-ссылка или None если не удалось получить
        """
        session = await self._ensure_session()
        
        # Строим список URL кандидатов
        # 1. С base_path
        # 2. Без base_path
        # 3. /subscribe/ вместо /sub/ (иногда бывает)
        
        from urllib.parse import urlparse
        parsed = urlparse(self.base_url)
        host_url = f"{parsed.scheme}://{parsed.netloc}"
        
        candidates = [
            f"{self.base_url}/sub/{sub_id}",
            f"{host_url}/sub/{sub_id}",
            f"{self.base_url}/subscribe/{sub_id}",
            f"{host_url}/subscribe/{sub_id}"
        ]
        
        for url in candidates:
            try:
                # Важно: Не используем _request, так как это публичный endpoint
                async with session.get(url, ssl=self._ssl_option()) as response:
                    logger.info(f"Sub URL probe: {url} -> {response.status}")

                    if response.status == 200:
                        text = await response.text()
                        text = text.strip()

                        # Если вернул VLESS
                        if text.startswith("vless://") or text.startswith("vmess://") or text.startswith("trojan://"):
                            return text

                        # Если вернул base64
                        try:
                            import base64
                            # Добавляем паддинг если нужно
                            missing_padding = len(text) % 4
                            if missing_padding:
                                text += '=' * (4 - missing_padding)
                            decoded = base64.b64decode(text).decode('utf-8').strip()
                            if decoded.startswith("vless://") or decoded.startswith("vmess://") or decoded.startswith("trojan://"):
                                return decoded
                        except:
                            # Логируем, если это что-то странное
                            if len(text) < 200:
                                logger.debug(f"Unknown response text: {text}")
                            pass
            except Exception as e:
                logger.warning(f"Ошибка получения подписки ({url}): {e}")

        return None

    async def get_database_backup(self) -> bytes:
        """
        Скачивает резервную копию базы данных панели.
        
        Endpoint: GET /panel/api/server/getDb (или фолбэки)
        
        Returns:
            Бинарные данные файла x-ui.db
            
        Raises:
            VPNAPIError: При ошибке скачивания
        """
        session = await self._ensure_session()

        # Авторизуемся если нужно
        if not self.is_authenticated:
            await self.login()

        headers = {
            "Accept": "application/octet-stream",
            "X-Requested-With": "XMLHttpRequest"
        }
        # На v3.0+ через Bearer — обходим необходимость в cookie + CSRF
        if self.panel_mode == 'bearer' and self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"

        # Разные версии X-UI / 3X-UI используют разные пути для скачивания БД
        endpoints = [
            "/panel/api/server/getDb",
            "/panel/setting/getDb",
            "/panel/api/getDb",
            "/server/getDb"
        ]
        
        last_status = None
        for endpoint in endpoints:
            url = f"{self.base_url}{endpoint}"
            try:
                async with session.get(url, headers=headers) as response:
                    last_status = response.status
                    if response.status == 200:
                        data = await response.read()
                        
                        # Проверяем, что скачался действительно SQLite файл
                        # SQLite файлы всегда начинаются с байтов 'SQLite format 3\000'
                        if data.startswith(b'SQLite format 3\x00'):
                            logger.info(f"Скачан бэкап БД панели ({endpoint}): {len(data)} байт")
                            return data
                        else:
                            text = data[:100].decode(errors='ignore')
                            logger.debug(f"Endpoint {endpoint} вернул не БД, а: {text}...")
            except aiohttp.ClientError as e:
                logger.debug(f"Ошибка HTTP при проверке {endpoint}: {e}")
                
        raise VPNAPIError(f"Ошибка скачивания бэкапа: ни один endpoint не вернул файл БД. Последний HTTP статус: {last_status}")

    async def reset_client_traffic(self, inbound_id: int, email: str) -> bool:
        """
        Сбрасывает счётчики трафика (up/down) клиента на панели
        (в режиме subscription — во всех inbound ключа).

        Args:
            inbound_id: ID inbound-подключения
            email: Email/идентификатор клиента

        Returns:
            True при успешном сбросе
        """
        from urllib.parse import quote
        if await self.uses_client_api():
            await self._request("POST", f"/panel/api/clients/resetTraffic/{quote(email, safe='')}")
            logger.info(f"Сброшен трафик клиента {email}")
            return True

        targets = []
        for inbound in await self.get_inbounds():
            for cl in _as_dict(inbound.get('settings')).get('clients', []):
                if email_matches(cl.get('email', ''), email):
                    targets.append((inbound['id'], cl['email']))
        if not targets:
            targets = [(inbound_id, email)]
        for target_inbound, target_email in targets:
            await self._request(
                "POST",
                f"/panel/api/inbounds/{target_inbound}/resetClientTraffic/{quote(target_email, safe='')}"
            )
        logger.info(f"Сброшен трафик клиента {email} ({len(targets)} inbound)")
        return True

    async def update_client_limit(
        self,
        inbound_id: int,
        client_uuid: str,
        email: str,
        total_gb_bytes: int
    ) -> bool:
        """
        Обновляет лимит трафика (totalGB) клиента на панели.

        Args:
            inbound_id: ID inbound-подключения
            client_uuid: UUID клиента
            email: Email/идентификатор клиента
            total_gb_bytes: Новый лимит в байтах

        Returns:
            True при успешном обновлении
        """
        await self._update_client(email, inbound_id, client_uuid, lambda cl: cl.update(totalGB=total_gb_bytes))
        logger.info(f"Обновлён лимит клиента {email}: {total_gb_bytes / (1024**3):.1f} ГБ")
        return True

    async def close(self):
        """Закрывает сессию."""
        if self.session:
            await self.session.close()
            self.session = None


# ============================================================================
# Глобальный кэш клиентов и вспомогательные функции
# ============================================================================
