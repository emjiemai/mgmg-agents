"""MG shop system — the one client that writes, and only goods coming in (2026-12-22, the owner; spec 42).

Used by ``stock_in.py``, ``opening.py`` and ``prices.py`` alone: goods that SAP received at a shop's warehouse become an «Import» document in MG. As read
in MG's repo (server/app.ts, core.ts, commit bc8131f), the calls it may make are fixed here:

  * ``POST /api/products``                 — a card for an item MG doesn't have yet (inactive, no price: see below);
  * ``POST /api/products/import``          — cards with a price and no quantity: the opening stock (opening.py), and SAP's prices for a
                                            division BILLZ doesn't know (prices.py, 2026-12-24);
  * ``POST /api/products/bulk``            — inactive cards made active once they have such a price (prices.py), nothing else in it;
  * ``POST /api/documents``                — an ``import`` document, saved as a draft (moves nothing);
  * ``POST /api/documents/{id}/finish``    — the draft closed: MG adds its quantities to the shop's stock.

It has no call for sales, returns, money, transfers, write-offs or settings. The MG user needs a role with
«View catalog», «Edit catalog», «View warehouse documents» and «Imports and purchase orders» — nothing else (+ «View all
sales» for /mgsap's drafts); not the owner's account.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from integrations.mg_shop.client import MgShopClient, MgShopError

RIGHTS = {  # MG permission → its name on MG's roles screen
    "products.view": "View catalog",
    "products.edit": "Edit catalog",
    "stock.view": "View warehouse documents",
    "stock.import": "Imports and purchase orders",
}


class MgRefused(MgShopError):
    """MG answered «no» (4xx): nothing was saved by that call."""


class MgStockWriter(MgShopClient):
    """``async with MgStockWriter() as mg: doc = await mg.add_import(...); await mg.finish(doc)``."""

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        try:
            return await super()._get(path, params)
        except httpx.HTTPError as exc:
            raise MgShopError(f"MG {path.split('?')[0]}: {type(exc).__name__}") from exc

    async def __aenter__(self) -> "MgStockWriter":
        try:
            await super().__aenter__()
        except httpx.HTTPError as exc:
            raise MgShopError(f"MG not reachable: {type(exc).__name__}") from exc
        return self

    async def _send(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        assert self._http is not None, "use 'async with MgStockWriter()'"
        try:
            r = await self._http.post(path, json=body)
        except httpx.HTTPError as exc:  # no answer: it may or may not have been saved — the caller looks before resending
            raise MgShopError(f"MG {path}: {type(exc).__name__}") from exc
        if 400 <= r.status_code < 500 and r.status_code not in (401, 408, 429):
            try:
                message = str(r.json().get("error") or "")
            except (ValueError, AttributeError):
                message = ""
            raise MgRefused(message or f"HTTP {r.status_code}")
        if r.status_code != 200:
            raise MgShopError(f"MG {path}: HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError as exc:
            raise MgShopError(f"MG {path}: not JSON") from exc
        return data if isinstance(data, dict) else {}

    async def shop_catalog(self, shop_id: str) -> list[dict[str, Any]]:
        """Every product, archived ones too, with this shop's price and quantity."""
        data = await self._get("/api/catalog", {"shop": shop_id})
        products = data.get("products") if isinstance(data, dict) else None
        if not isinstance(products, list):
            raise MgShopError("MG catalog: no product list")
        return products

    async def imports(self) -> list[dict[str, Any]]:
        """MG's newest 500 import documents (id, status, comment)."""
        rows = await self._get("/api/documents", {"type": "import"})
        if not isinstance(rows, list):
            raise MgShopError("MG documents: no list")
        return rows

    async def add_product(self, *, name: str, sku: str, barcode: str) -> str:
        """A new card, inactive and without a price: MG's till would sell an active product priced 0 for 0."""
        data = await self._send("/api/products", {"name": name, "sku": sku, "barcode": barcode, "no_barcode": not barcode,
                                                  "retail": 0, "archived": 1})
        if not data.get("id"):
            raise MgShopError("MG product: no id")
        return str(data["id"])

    async def add_cards(self, shop_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Cards with this shop's price (name, sku, barcode, retail), no stock: all of them or none. A new card gets the
        price in every shop until the other shop's own list comes; a missing barcode is not invented. A card MG has gets the price only."""
        return await self._send("/api/products/import", {"shop_id": shop_id, "rows": rows, "options": {"barcodes": False}})

    async def activate(self, product_ids: list[str]) -> None:
        """Inactive cards → on sale. Only prices.py, only cards whose price MG has just shown."""
        await self._send("/api/products/bulk", {"ids": product_ids, "set": {"archived": 0}})

    async def add_import(self, *, shop_id: str, comment: str, items: list[dict[str, Any]]) -> str:
        """A draft import. Items carry product_id and qty only, so MG keeps its own prices."""
        data = await self._send("/api/documents", {"type": "import", "shop_id": shop_id, "comment": comment, "items": items})
        if not data.get("id"):
            raise MgShopError("MG import: no id")
        return str(data["id"])

    async def finish(self, doc_id: str) -> None:
        await self._send(f"/api/documents/{quote(doc_id, safe='')}/finish", {})
