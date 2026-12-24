"""MG receipts → SAP B1 document DRAFTS (2026-12-21, the owner; spec 42). Drafts only — nothing is sent to SAP.

The owner: «we built our own Billz … from there we enter sales and it automatically enters to SAP B1 … BE CAREFUL
BECAUSE EVERY ENTRANCE MIGHT COST. TAX PROBLEM … JUST MAKE IT READY». So this module builds, for each MG receipt, the
exact SAP Service Layer document that WOULD be posted (``POST /b1s/v1/Invoices`` for a sale, ``/CreditNotes`` for a
return), checks every value it needs against SAP's own data in mgmg-db, and stores the drafts in ``mg_sap_drafts``.
**There is no code here, or anywhere in this repo, that sends a document to SAP**: SAP is reached only through the
gateway's read-only tools. Posting is a separate step, built only after the owner, accounting and the SAP partner
decide what is entered (the questions are in spec 42).

How it mirrors today's manual entry (checked in the SAP push of 21.12, 52 documents of the Garmin shop user in 14
days): one A/R invoice per cheque, in UZS, warehouse G.A._01 / 05 / G.A._02, mostly one walk-in customer, the
salesperson set. ``MG_SAP_MODE=daily`` makes one document per shop and day instead (fewer documents).

A draft is **blocked** while something it needs is missing (an item SAP doesn't know, a shop without a warehouse, no
walk-in customer code) and **ready** otherwise. «Ready» only means it would be complete — it
still goes nowhere. Things that need a rule from accounting (credit, gift cards, cashback, returns, named customers,
offline sales) are counted as questions, never guessed.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from integrations.common.config import settings
from integrations.mg_shop import division

TASHKENT = timezone(timedelta(hours=5))
CURRENCY = "UZS"  # MG keeps money in whole so'm; the shop's SAP invoices are in UZS today
MODES = ("receipt", "daily")

# Missing → the draft is blocked (it could not be posted as it is).
BLOCKS = {
    "no_customer": "SAP'даги харидор коди йўқ (MG_SAP_CARD_CODE)",
    "no_warehouse": "SAP омбори белгиланмаган дўкон",
    "item_unmapped": "SAP'да топилмаган товар (штрих-код ёки SKU = ItemCode)",
    "not_an_item": "хизмат ёки тўплам — SAP'да товар эмас",
}
# Needs a rule from accounting → counted, never guessed; the draft is still built.
ASKS = {
    "return": "қайтариш (SAP'да кредит нота)",
    "debt": "қарзга сотув",
    "gift": "совға карта билан тўлов",
    "cashback": "кешбэк билан тўлов",
    "named_customer": "MG'да харидор номи бор (SAP мижозими?)",
    "seller_unmatched": "сотувчи SAP'да топилмади",
    "offline": "офлайн сотув (кейин юборилган)",
}


@dataclass(frozen=True)
class Mapping:
    """What a draft needs from SAP (mgmg-db's latest push) and from the settings."""
    items_by_barcode: dict[str, str]   # CodeBars → ItemCode (only barcodes on exactly one sellable item)
    item_codes: frozenset[str]         # sellable, not frozen ItemCodes
    warehouses: dict[str, tuple[str, ...]]  # MG shop name (lower case) → its WhsCodes, the main one first
    sap_warehouses: frozenset[str]     # active WhsCodes in SAP
    card_code: str                     # SAP customer for walk-in buyers
    salespeople: dict[str, int]        # normalised SlpName → SlpCode
    mode: str = "receipt"
    stock: dict[tuple[str, str], float] = field(default_factory=dict)  # (ItemCode, WhsCode) → pieces, for shops with several warehouses


@dataclass
class Draft:
    key: str
    kind: str                          # invoice / credit_note
    day: date
    shop: str
    receipts: list[int]
    payload: dict[str, Any]
    blocks: dict[str, list[str]] = field(default_factory=dict)   # code → names (items / shops), may be empty
    asks: Counter = field(default_factory=Counter)

    @property
    def sap_object(self) -> str:
        return "Invoices" if self.kind == "invoice" else "CreditNotes"

    @property
    def status(self) -> str:
        return "blocked" if self.blocks else "ready"


def parse_warehouses(text: str) -> dict[str, tuple[str, ...]]:
    """``"Abay=G.A._01, G.A._02; Minor = 05"`` → {"abay": ("G.A._01", "G.A._02"), "minor": ("05",)}. The first is the shop's main one."""
    out = {}
    for part in (text or "").split(";"):
        if "=" in part:
            name, codes = part.split("=", 1)
            whs = tuple(dict.fromkeys(c.strip() for c in codes.split(",") if c.strip()))
            if name.strip() and whs:
                out[name.strip().lower()] = whs
    return out


def all_warehouses(shops: dict[str, tuple[str, ...]]) -> list[str]:
    return sorted({w for whs in shops.values() for w in whs})


def norm_name(name: str) -> str:
    return re.sub(r"[^\w]", "", (name or "").lower())


def local_day(at: str) -> date:
    """MG stores UTC ISO times; its days are Tashkent days."""
    return datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(TASHKENT).date()


def item_code(product: dict[str, Any] | None, m: Mapping) -> str | None:
    if not product or product.get("type", "product") != "product":
        return None
    barcode = str(product.get("barcode") or "").strip()
    if barcode and barcode in m.items_by_barcode:
        return m.items_by_barcode[barcode]
    sku = str(product.get("sku") or "").strip()
    return sku if sku in m.item_codes else None


# The price the customer paid, whole. VAT is accounting's (the owner, 2026-12-22: «it is not our work»): no tax code, no
# rate and no VAT setting anywhere here; SAP fills the tax by the item's own card and accounting corrects it there.
PRICE_FIELD = "PriceAfterVAT"


def _warehouse(code: str, qty: float, whs: tuple[str, ...], m: Mapping) -> str:
    """The warehouse the goods leave: the shop's first one where SAP has enough of the item, else where it has the most, else the main one."""
    have = [m.stock.get((code, w), 0) for w in whs]
    return next((w for w, n in zip(whs, have) if n >= qty), whs[have.index(max(have))])


def _lines(items: Iterable[dict[str, Any]], products: dict[str, dict[str, Any]], whs: tuple[str, ...], m: Mapping,
           blocks: dict[str, list[str]]) -> list[dict[str, Any]]:
    """MG lines of one kind → SAP DocumentLines, one per item (quantities and totals added up)."""
    qty: dict[str, float] = defaultdict(float)
    total: dict[str, int] = defaultdict(int)
    for it in items:
        product = products.get(str(it.get("product_id")))
        code = item_code(product, m)
        if code is None:
            name = str(it.get("name") or (product or {}).get("name") or "?")
            reason = "not_an_item" if product and product.get("type", "product") != "product" else "item_unmapped"
            if name not in blocks.setdefault(reason, []):
                blocks[reason].append(name)
            continue
        qty[code] += float(it.get("qty") or 0)
        total[code] += int(it.get("total") or 0)
    out = []
    for code in qty:
        q = round(qty[code], 3)
        if q <= 0:
            continue
        line = {"ItemCode": code, "Quantity": q, PRICE_FIELD: round(total[code] / q, 2)}
        if whs:
            line["WarehouseCode"] = _warehouse(code, q, whs, m)
        out.append(line)
    return out


def _header(m: Mapping, day: date, ref: str, comment: str, slp: int | None) -> dict[str, Any]:
    head: dict[str, Any] = {"CardCode": m.card_code, "DocDate": day.isoformat(), "DocDueDate": day.isoformat(),
                            "TaxDate": day.isoformat(), "DocCurrency": CURRENCY, "NumAtCard": ref, "Comments": comment}
    if slp is not None:
        head["SalesPersonCode"] = slp
    return head


def _common_blocks(m: Mapping, shop: str) -> tuple[tuple[str, ...], dict[str, list[str]]]:
    blocks: dict[str, list[str]] = {}
    if not m.card_code:
        blocks["no_customer"] = []
    whs = m.warehouses.get(shop.strip().lower(), ())
    if not whs or whs[0] not in m.sap_warehouses:
        blocks["no_warehouse"] = [shop]
        whs = ()
    return tuple(w for w in whs if w in m.sap_warehouses), blocks


def _asks(receipt: dict[str, Any], m: Mapping) -> tuple[Counter, int | None]:
    asks: Counter = Counter()
    if receipt.get("debt"):
        asks["debt"] += 1
    if int(receipt.get("gift") or 0):
        asks["gift"] += 1
    if int(receipt.get("cashback_used") or 0):
        asks["cashback"] += 1
    if receipt.get("customer"):
        asks["named_customer"] += 1
    if receipt.get("offline"):
        asks["offline"] += 1
    sellers = Counter(str(i.get("seller") or "") for i in receipt.get("items", []) if i.get("kind") == "sale")
    slp = None
    if sellers:
        top = sellers.most_common(1)[0][0]
        slp = m.salespeople.get(norm_name(top))
        if slp is None and (person := division.now().seller(top)):  # «Giyosiddin» in MG is «Махкамов Ғиёсиддин» in SAP
            same = [code for name, code in m.salespeople.items() if person.name.search(name)]
            slp = same[0] if len(same) == 1 else None
        if slp is None:
            asks["seller_unmatched"] += 1
    return asks, slp


def receipt_drafts(receipt: dict[str, Any], products: dict[str, dict[str, Any]], m: Mapping) -> list[Draft]:
    """One MG receipt → an invoice for what was sold and / or a credit note for what came back (an exchange: both)."""
    number = int(receipt["number"])
    shop = str(receipt.get("shop") or "")
    day = local_day(str(receipt["at"]))
    whs, base_blocks = _common_blocks(m, shop)
    asks, slp = _asks(receipt, m)
    out = []
    for kind, item_kind, suffix in (("invoice", "sale", ""), ("credit_note", "return", "-R")):
        items = [i for i in receipt.get("items", []) if i.get("kind") == item_kind]
        if not items:
            continue
        blocks = {k: list(v) for k, v in base_blocks.items()}
        lines = _lines(items, products, whs, m, blocks)
        kind_asks = Counter(asks)
        if kind == "credit_note":
            kind_asks["return"] += 1
        payload = _header(m, day, f"{division.now().mark}-{number}{suffix}", f"MG чек №{number} · {shop}", slp)
        payload["DocumentLines"] = lines
        out.append(Draft(f"r:{receipt['id']}:{kind}", kind, day, shop, [number], payload, blocks, kind_asks))
    return out


def daily_drafts(receipts: list[dict[str, Any]], products: dict[str, dict[str, Any]], m: Mapping) -> list[Draft]:
    """``MG_SAP_MODE=daily``: one invoice (and one credit note) per shop and day, items added up."""
    groups: dict[tuple[date, str], list[dict[str, Any]]] = defaultdict(list)
    for r in receipts:  # one group per shop and day: the same shop's name in any letter case is one shop
        groups[(local_day(str(r["at"])), str(r.get("shop") or "").strip().lower())].append(r)
    out = []
    for (day, _), rs in sorted(groups.items()):
        shop = str(rs[0].get("shop") or "").strip()
        whs, base_blocks = _common_blocks(m, shop)
        asks: Counter = Counter()
        for r in rs:
            a, _ = _asks(r, m)
            a.pop("seller_unmatched", None)  # one document for many sellers: no salesperson on it
            asks.update(a)
        for kind, item_kind, suffix in (("invoice", "sale", ""), ("credit_note", "return", "-R")):
            items = [i for r in rs for i in r.get("items", []) if i.get("kind") == item_kind]
            if not items:
                continue
            numbers = sorted({int(r["number"]) for r in rs if any(i.get("kind") == item_kind for i in r.get("items", []))})
            blocks = {k: list(v) for k, v in base_blocks.items()}
            lines = _lines(items, products, whs, m, blocks)
            kind_asks = Counter(asks)
            if kind == "credit_note":
                kind_asks["return"] += len(numbers)
            ref = f"MG-{day:%Y%m%d}-{whs[0] if whs else 'X'}{suffix}"
            payload = _header(m, day, ref, f"MG {day:%d.%m.%Y} · {shop} · {len(numbers)} та чек", None)
            payload["DocumentLines"] = lines
            out.append(Draft(f"d:{day.isoformat()}:{shop.lower()}:{kind}", kind, day, shop, numbers, payload, blocks,
                             kind_asks))
    return out


def build(receipts: list[dict[str, Any]], products: dict[str, dict[str, Any]], m: Mapping) -> list[Draft]:
    if m.mode == "daily":
        return daily_drafts(receipts, products, m)
    return [d for r in receipts for d in receipt_drafts(r, products, m)]


def summary_text(drafts: list[Draft], receipts: int, day_from: date, day_to: date, mode: str) -> str:
    """Admin Bot /mgsap: counts and the names of what to map — never a sum (IT sees no company figures)."""
    period = f"{day_from:%d.%m}" if day_from == day_to else f"{day_from:%d.%m}–{day_to:%d.%m}"
    ready = sum(d.status == "ready" for d in drafts)
    kinds = Counter(d.kind for d in drafts)
    lines = [
        "🧾 MG → SAP: фақат қоралама. SAP'га ҳеч нарса юборилмайди.",
        f"{period} · MG чеклари: {receipts} · усул: {'ҳар чекка битта ҳужжат' if mode != 'daily' else 'дўкон ва кунга битта ҳужжат'}",
        f"SAP ҳужжат қораламаси: {len(drafts)} (фактура {kinds['invoice']}, кредит нота {kinds['credit_note']}) — "
        f"тайёр {ready}, тўхтаган {len(drafts) - ready}",
    ]
    block_counts: Counter = Counter()
    names: dict[str, list[str]] = defaultdict(list)
    for d in drafts:
        for code, items in d.blocks.items():
            block_counts[code] += 1
            for n in items:
                if n not in names[code]:
                    names[code].append(n)
    if block_counts:
        lines.append("")
        lines.append("Тўхтатган сабаблар:")
        for code in BLOCKS:
            if block_counts[code]:
                shown = [html.escape(n) for n in names[code][:8]]
                more = f" ва яна {len(names[code]) - len(shown)}" if len(names[code]) > len(shown) else ""
                tail = f" — {', '.join(shown)}{more}" if shown else ""
                lines.append(f"• {BLOCKS[code]}: {block_counts[code]}{tail}")
    asks: Counter = Counter()
    for d in drafts:
        asks.update(d.asks)
    if asks:
        lines.append("")
        lines.append("Бухгалтерия қоидаси керак:")
        for code in ASKS:
            if asks[code]:
                lines.append(f"• {ASKS[code]}: {asks[code]}")
    if not drafts:
        lines.append("Бу кунларда MG'да чек йўқ.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------- database / run

async def load_mapping() -> Mapping:
    from integrations.common.db import fetch_all

    by_barcode: dict[str, set[str]] = defaultdict(set)
    codes = set()
    for r in await fetch_all(
            "SELECT raw->>'ItemCode' code, raw->>'CodeBars' bars, raw->>'SellItem' sell, raw->>'frozenFor' frozen "
            "FROM v_sap_gateway_latest WHERE tool = 'products'"):
        if not r["code"] or r["sell"] == "N" or r["frozen"] == "Y":
            continue
        codes.add(r["code"])
        if (r["bars"] or "").strip():
            by_barcode[r["bars"].strip()].add(r["code"])
    whs = {r["code"] for r in await fetch_all(
        "SELECT raw->>'WhsCode' code FROM v_sap_gateway_latest WHERE tool = 'warehouses' "
        "AND coalesce(raw->>'Inactive', 'N') <> 'Y'") if r["code"]}
    slp = {}
    for r in await fetch_all("SELECT raw->>'SlpCode' code, raw->>'SlpName' name FROM v_sap_gateway_latest "
                             "WHERE tool = 'sales_people' AND coalesce(raw->>'Active', 'Y') <> 'N'"):
        if r["name"] and str(r["code"] or "").lstrip("-").isdigit() and int(r["code"]) >= 0:
            slp[norm_name(r["name"])] = int(r["code"])
    mode = settings.mg_sap_mode.strip().lower()
    shops = parse_warehouses(division.now().warehouses)
    several = sorted({w for own in shops.values() if len(own) > 1 for w in own})
    stock = {(r["item"], r["whs"]): r["qty"] or 0 for r in await fetch_all(
        "SELECT raw->>'ItemCode' item, raw->>'WhsCode' whs, (raw->>'OnHand')::float qty FROM v_sap_gateway_latest "
        "WHERE tool = 'stock_items' AND raw->>'WhsCode' = ANY(%s)", (several,))} if several else {}
    return Mapping(
        items_by_barcode={b: next(iter(c)) for b, c in by_barcode.items() if len(c) == 1},
        item_codes=frozenset(codes), warehouses=shops, stock=stock,
        sap_warehouses=frozenset(whs), card_code=division.now().card_code, salespeople=slp,
        mode=mode if mode in MODES else "receipt")


async def store(drafts: list[Draft]) -> None:
    """Keeps the newest build of each draft (status ready / blocked). No column says «sent»: nothing is."""
    from integrations.common.db import execute

    for d in drafts:
        await execute(
            "INSERT INTO mg_sap_drafts (key, kind, sap_object, day, shop, receipts, payload, blocks, asks, status) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s) "
            "ON CONFLICT (key) DO UPDATE SET payload = EXCLUDED.payload, receipts = EXCLUDED.receipts, "
            "blocks = EXCLUDED.blocks, asks = EXCLUDED.asks, status = EXCLUDED.status, built_at = now()",
            (d.key, d.kind, d.sap_object, d.day, d.shop, json.dumps(d.receipts), json.dumps(d.payload, ensure_ascii=False),
             json.dumps(d.blocks, ensure_ascii=False), json.dumps(dict(d.asks)), d.status))


async def run(day_from: date, day_to: date) -> tuple[list[Draft], int, str]:
    """Reads MG, builds and stores the drafts; returns (drafts, receipts read, mode)."""
    from integrations.mg_shop.client import MgShopClient

    m = await load_mapping()
    async with MgShopClient() as mg:
        products = {str(p["id"]): p for p in await mg.catalog()}
        receipts = await mg.receipts(day_from, day_to)
    drafts = build(receipts, products, m)
    await store(drafts)
    return drafts, len(receipts), m.mode
