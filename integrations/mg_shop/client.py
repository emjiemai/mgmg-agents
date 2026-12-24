"""MG shop system — read-only client (2026-12-21, spec 42).

MG (repo emjiemai/mg, Node + SQLite) is the company's own till: shops, receipts, returns, stock. Its API, as read in
the repo (server/app.ts) on 2026-12-21:

  * ``POST /api/login`` ``{"login", "password"}`` → a session cookie (httpOnly, 30 days); 5 wrong tries = 1 minute wait.
  * ``GET /api/sales?from=YYYY-MM-DD&to=YYYY-MM-DD`` — receipts of those days (Tashkent days), newest first, ≤ 1000,
    the user's own shops; needs ``sales.history``.
  * ``GET /api/sales/{id}`` — one receipt: header (``number``, ``type`` SALE / RETURN / EXCHANGE, ``at`` UTC, ``shop``,
    ``customer``, ``cashback_used``, ``offline``) + ``items`` (kind sale / return, product_id, qty, price, discount,
    total, name, seller) + ``payments`` (name, amount) + ``gift`` + ``debt``. Money in whole so'm.
  * ``GET /api/catalog`` — every product with ``barcode``, ``sku``, ``type`` (product / service / bundle); needs
    ``products.view``.

The MG user for this is made in MG (Settings → roles) with **only** «View all sales» + «View catalog»: it cannot sell,
return or change anything. On top of that this client has no writing method: after ``/api/login`` it only GETs (and
``/api/logout`` ends its own session at the end). Since 2026-12-22 goods SAP received are put into MG by a separate class
(``writer.py``, used by ``stock_in.py`` alone); with it on, the same MG user also needs its four rights.

Since 2026-12-24 MG is two divisions behind one address (``division.py``): a login belongs to one of them, and Primus's client says
«X-Division: primus» with every request. ``boot`` refuses an answer of the other division.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import httpx

from integrations.common.config import settings
from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import division

log = setup_logging("mg_shop")

TIMEOUT = 20.0
PAUSE = 0.15  # between receipt reads: MG is one small server that also serves the tills
MAX_RECEIPTS = 1000  # MG's own list limit


class MgShopError(RuntimeError):
    """MG could not be read (not configured, refused, or answered something unexpected)."""


def configured() -> bool:
    here = division.now()
    return bool(settings.mg_shop_url.strip() and here.login and here.password)


class MgShopClient:
    """``async with MgShopClient() as mg: await mg.receipts(day_from, day_to)`` — read-only."""

    def __init__(self, base_url: str | None = None, login: str | None = None, password: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = (base_url if base_url is not None else settings.mg_shop_url).strip().rstrip("/")
        self.division = division.now()
        self.login = login if login is not None else self.division.login
        self.password = password if password is not None else self.division.password
        self._transport = transport
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "MgShopClient":
        if not (self.base_url and self.login and self.password):
            raise MgShopError(f"MG_SHOP_URL / {self.division.env('login')} / {self.division.env('password')} are not set")
        if not self.base_url.startswith("https://") and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise MgShopError("MG_SHOP_URL must be https:// (the password and receipts travel over it)")
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=TIMEOUT, transport=self._transport, follow_redirects=False,
                                       headers={} if self.division is division.GARMIN else {"X-Division": self.division.key})
        r = await self._http.post("/api/login", json={"login": self.login, "password": self.password})
        if r.status_code != 200:
            await self._http.aclose()
            raise MgShopError(f"MG login refused (HTTP {r.status_code})")
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._http:
            try:
                await self._http.post("/api/logout", json={})  # ends this session only; without a JSON body MG refuses (415)
            except httpx.HTTPError:
                pass
            await self._http.aclose()

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        """The only way this client reads: GET, JSON back. There is no method that writes."""
        assert self._http is not None, "use 'async with MgShopClient()'"
        r = await self._http.get(path, params=params)
        if r.status_code == 403 and self.division is not division.GARMIN and path == "/api/boot":
            raise MgShopError(f"бу логин MG'нинг {self.division.title} бўлимида очилмаган")
        if r.status_code != 200:
            raise MgShopError(f"MG {path.split('?')[0]}: HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as exc:
            raise MgShopError(f"MG {path}: not JSON") from exc

    async def boot(self) -> dict[str, Any]:
        """The signed-in user's rights, the shops, and ``sap``: whether MG's own SAP sending is on."""
        data = await self._get("/api/boot")
        if not isinstance(data, dict) or not isinstance(data.get("shops"), list):
            raise MgShopError("MG boot: no shops")
        if (data.get("division") or division.GARMIN.key) != self.division.key:  # an MG from before the split doesn't say: it is Garmin's
            raise MgShopError(f"бу логин MG'нинг {self.division.title} бўлимида очилмаган")
        return data

    async def catalog(self) -> list[dict[str, Any]]:
        data = await self._get("/api/catalog")
        products = data.get("products") if isinstance(data, dict) else None
        if not isinstance(products, list):
            raise MgShopError("MG catalog: no product list")
        return products

    async def receipt_list(self, day_from: date, day_to: date) -> list[dict[str, Any]]:
        rows = await self._get("/api/sales", {"from": day_from.isoformat(), "to": day_to.isoformat()})
        if not isinstance(rows, list):
            raise MgShopError("MG sales: no list")
        if len(rows) >= MAX_RECEIPTS:
            log.warning("mg sales list hit MG's limit of {} receipts", len(rows))
        return rows

    async def receipt(self, receipt_id: str) -> dict[str, Any]:
        data = await self._get(f"/api/sales/{receipt_id}")
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise MgShopError("MG receipt: no items")
        return data

    async def receipts(self, day_from: date, day_to: date) -> list[dict[str, Any]]:
        """Every receipt of those days with its lines and payments, oldest first."""
        out = []
        for row in reversed(await self.receipt_list(day_from, day_to)):
            out.append(await self.receipt(str(row["id"])))
            await asyncio.sleep(PAUSE)
        return out
