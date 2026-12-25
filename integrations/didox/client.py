"""Didox, the company's e-invoices and acts — read-only (2026-12-25, the owner: «we are going to connect Didox too»; spec 44).

Written from Didox's own API pages (https://api-docs.didox.uz, read 25.12.2026). Two keys go with every request: the **partner token**
(given to a company by Didox's account manager) and the **user token**, got by signing in with a password, good for six hours.

Read-only by construction, like 1C's client: ``get`` knows three addresses, and the only thing ever POSTed is the sign-in. It matters
here: signing, rejecting and cancelling need the E-IMZO key, which this program never has, but making a draft or deleting one doesn't.

Signing in is guarded, because Didox blocks an account after wrong passwords (423, 429): one try per call and never a repeat by itself.
``DidoxRefused`` tells ``sync.py`` to stay away until the settings change or the admin asks again. The address may only be one of
Didox's two, so the password can't be sent anywhere else, and no message or log line carries it, the token or the person's tax number.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx

from integrations.common.config import settings
from integrations.common.db import audited
from integrations.common.http import request_with_retry

HOSTS = frozenset({"api-partners.didox.uz", "testapi3.didox.uz"})   # real, and Didox's own test copy
PATHS = frozenset({"/v2/documents", "/v2/documents/statistics/all", "/v1/profile"})
TOKEN_SECONDS = 330 * 60   # they say 360 minutes
PAGE = 100                 # the most one page may hold
MAX_PAGES = 200

_token: dict[str, Any] = {"key": "", "value": "", "until": 0.0}


class DidoxError(RuntimeError):
    """Didox could not be read; the message has no secrets and may be shown."""


class DidoxRefused(DidoxError):
    """The sign-in was refused: trying again by itself could block the account. ``why``: partner, password, unknown, blocked, many, company."""

    def __init__(self, why: str) -> None:
        super().__init__(f"sign-in refused: {why}")
        self.why = why


def digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def fingerprint() -> str:
    """Which settings a refusal belongs to: changes with any of them, tells nothing about them."""
    said = "|".join((settings.didox_url.strip(), login(), company(), settings.didox_password.get_secret_value()))
    return hmac.new(settings.didox_partner_token.get_secret_value().encode(), said.encode(), hashlib.sha256).hexdigest()[:16]


def company() -> str:
    return digits(settings.didox_company_inn)


def login() -> str:
    """Who signs in: a person (their INN / ПИНФЛ, then into the company) or, when empty, the company itself."""
    return digits(settings.didox_login) or company()


def forget_token() -> None:
    _token.update(key="", value="", until=0.0)


class DidoxClient:
    """Reads one company's documents. ``transport``: tests, instead of the network."""

    def __init__(self, agent: str = "didox", run_id: uuid.UUID | str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.agent, self.run_id, self._transport = agent, run_id, transport
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "DidoxClient":
        if not settings.didox_configured:
            raise DidoxError("Didox is not configured (DIDOX_PARTNER_TOKEN / DIDOX_PASSWORD)")
        address = urlsplit(settings.didox_url.strip())
        if address.scheme != "https" or address.hostname not in HOSTS or address.port not in (None, 443):
            raise DidoxError("DIDOX_URL is not Didox's address")
        self._http = httpx.AsyncClient(
            base_url=f"https://{address.hostname}", timeout=60.0, transport=self._transport, follow_redirects=False,
            headers={"Partner-Authorization": settings.didox_partner_token.get_secret_value().strip(), "Accept-Language": "ru"})
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._http is not None:
            await self._http.aclose()

    # ------------------------------------------------------------------------------------------------ signing in

    async def _post(self, path: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> httpx.Response:
        """The sign-in and nothing else: once, never repeated."""
        assert self._http is not None
        if not (path.startswith("/v1/auth/") and path.endswith(("/password/ru", "/login/ru"))):
            raise DidoxError("only the sign-in is ever posted")
        try:
            return await self._http.post(path, json=body, headers=headers)
        except httpx.HTTPError as exc:   # its text would carry the address with the tax number
            raise DidoxError(f"no answer at sign-in ({type(exc).__name__})") from None

    async def _sign_in(self) -> str:
        key = fingerprint()
        if _token["value"] and _token["key"] == key and time.monotonic() < _token["until"]:
            return _token["value"]
        forget_token()
        async with audited(agent=self.agent, action="didox_login", target_system="didox", run_id=self.run_id):
            answer = await self._post(f"/v1/auth/{login()}/password/ru", {"password": settings.didox_password.get_secret_value()})
            token = self._token_of(answer, {422: "password", 423: "blocked", 429: "many"})
            if login() != company():
                answer = await self._post(f"/v1/auth/company/{company()}/login/ru", {}, {"user-key": token})
                token = self._token_of(answer, {423: "blocked", 429: "many"}, otherwise="company")
            profile = await self._read("/v1/profile", {}, token)
            tin = digits((profile or {}).get("tin")) if isinstance(profile, dict) else ""
            if tin != company():   # somebody else's documents must never get into ours
                raise DidoxRefused("company")
        _token.update(key=key, value=token, until=time.monotonic() + TOKEN_SECONDS)
        return token

    @staticmethod
    def _token_of(answer: httpx.Response, refused: dict[int, str], otherwise: str = "partner") -> str:
        if refused.get(answer.status_code) == "password" and "not registered" in answer.text[:300].lower():
            raise DidoxRefused("unknown")
        if 400 <= answer.status_code < 500:
            raise DidoxRefused(refused.get(answer.status_code, otherwise))
        try:
            token = answer.json().get("token") if answer.status_code == 200 else None
        except (ValueError, AttributeError):
            token = None
        if not isinstance(token, str) or not token.strip():
            raise DidoxError(f"no token at sign-in (HTTP {answer.status_code})")
        return token.strip()

    # ------------------------------------------------------------------------------------------------ reading

    async def _read(self, path: str, params: dict[str, Any], token: str) -> Any:
        assert self._http is not None
        try:
            answer = await request_with_retry(self._http, "GET", path, params=params, headers={"user-key": token})
        except httpx.HTTPStatusError as exc:
            raise DidoxError(f"{path}: HTTP {exc.response.status_code}") from None
        except httpx.HTTPError as exc:
            raise DidoxError(f"{path}: no answer ({type(exc).__name__})") from None
        if answer.status_code == 401:
            raise PermissionError(path)
        if answer.status_code != 200:
            raise DidoxError(f"{path}: HTTP {answer.status_code}")
        try:
            return answer.json()
        except ValueError:
            raise DidoxError(f"{path}: not JSON") from None

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET one of ``PATHS``. A token that ended early is renewed once."""
        if path not in PATHS:
            raise DidoxError(f"not an address this program reads: {path[:60]}")
        async with audited(agent=self.agent, action="didox_get", target_system="didox", run_id=self.run_id, target_ref=path):
            for attempt in (1, 2):
                try:
                    return await self._read(path, params or {}, await self._sign_in())
                except PermissionError:
                    forget_token()
                    if attempt == 2:
                        raise DidoxError(f"{path}: HTTP 401 with a new token") from None

    async def documents(self, owner: int, since: str, statuses: tuple[int, ...]) -> tuple[list[dict[str, Any]], bool]:
        """Every document of one direction (1 = sent by us, 0 = sent to us) changed since that day, and whether that is all of them.

        A document changed while the pages are being read can move to another page, so a count that doesn't add up is read again once.
        """
        found: dict[str, dict[str, Any]] = {}
        for _ in (1, 2):
            total = 0
            for page in range(1, MAX_PAGES + 1):
                body = await self.get("/v2/documents", {"page": page, "limit": PAGE, "owner": owner, "dateFromUpdated": since,
                                                        "status": ",".join(map(str, statuses))})
                if not isinstance(body, dict) or not isinstance(body.get("data"), list):
                    raise DidoxError("/v2/documents: an answer of another shape")
                total = int(body.get("total") or 0)
                for item in body["data"]:
                    if isinstance(item, dict) and item.get("doc_id"):
                        found[str(item["doc_id"])] = item
                if not body["data"] or page * PAGE >= total:
                    break
            if len(found) >= total:
                return list(found.values()), True
        return list(found.values()), False
