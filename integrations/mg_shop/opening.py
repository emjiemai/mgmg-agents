"""MG's opening stock: what SAP says is in each shop, with BILLZ's prices (2026-12-22, the owner; spec 42).

«Delete fake data from MG's database and then fill it with real one» — without the Director's role, so Admin Bot
``/mgkirim`` → 📥, and nothing but counts and names of items without a price is shown to IT.

* **Quantities: SAP** (the owner's choice): ``stock_items`` of the last push, the warehouses of ``MG_SAP_WAREHOUSES``. SAP and
  BILLZ disagree on many items, so the shops count everything in MG (Stocktaking) before they sell in it.
* **Prices: BILLZ**, each shop's own retail price, found by barcode, else SKU = SAP ItemCode. Two different prices for one
  barcode = no price. An item in stock in a shop without a price there gets an inactive card: the till would sell it for 0.
* **Cards without stock** for what BILLZ still has on a shop's shelf and SAP knows but counts as 0: without a card the
  shop couldn't count it.
* **Only into an empty shop.** One import per shop, ``[SAP-OPEN-<warehouse>]`` in its comment; pressed again after a break, a
  shop that has it is left alone. The stock and the baseline of ``mg_stock_in`` are read in one transaction, so a transfer is
  either in the opening stock or comes later by itself — never both, never neither.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from html import escape
from typing import Any, Awaitable, Callable, Iterable

from integrations.common.config import settings
from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import stock_in as si
from integrations.mg_shop.client import MgShopError, configured
from integrations.mg_shop.sap_drafts import parse_warehouses
from integrations.mg_shop.writer import MgRefused, MgStockWriter

log = setup_logging("mg_opening")

REFUSED = {
    "on": "Аввал ⏸ Тўхтатинг: бошланғич қолдиқ фақат автоматик кирим ўчиқ турганда киритилади",
    "busy": "Ҳозир бошқа юклаш кетяпти, бир дақиқадан кейин қайта босинг",
    "not_configured": "Render'да MG_SHOP_URL, MG_SHOP_LOGIN, MG_SHOP_PASSWORD ва MG_SAP_WAREHOUSES керак",
    "stale_push": f"SAP маълумоти {si.PUSH_MAX_AGE_HOURS} соатдан эски. Аввал SAP push ишласин",
    "push_running": "SAP маълумоти ҳозир янгиланяпти, икки дақиқадан кейин қайта босинг",
    "not_empty": "MG'да бу дўконда аллақачон қолдиқ бор. Аввал синов маълумотлари тозалансин",
    "no_billz_shop": "BILLZ'да бундай дўкон топилмади, нархларни ололмайман",
    "billz": "BILLZ жавоб бермади, нархларни ололмадим",
    "mg_refused": "MG қабул қилмади",
}
NOTHING_LOST = "Қайта боссангиз, қолган жойидан давом этади."


@dataclass
class Prices:
    """One BILLZ shop: its prices and what it has on the shelf, by barcode and by SKU."""
    barcode: dict[str, int] = field(default_factory=dict)
    sku: dict[str, int] = field(default_factory=dict)
    stocked: set[str] = field(default_factory=set)  # "b:<barcode>" / "s:<sku>"

    def of(self, card: dict[str, Any]) -> int | None:
        return self.barcode.get(card["barcode"]) or self.sku.get(card["code"].lower())

    def has(self, card: dict[str, Any]) -> bool:
        return (bool(card["barcode"]) and f"b:{card['barcode']}" in self.stocked) or f"s:{card['code'].lower()}" in self.stocked


@dataclass
class Plan:
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))  # warehouse → priced cards for MG
    unpriced: list[dict[str, Any]] = field(default_factory=list)                              # cards to make inactive
    stock: dict[str, dict[str, float]] = field(default_factory=lambda: defaultdict(dict))     # warehouse → item code → pieces
    left: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))             # si.HOLDS reason → names
    empty_cards: int = 0


@dataclass
class Result:
    refused: str = ""
    names: list[str] = field(default_factory=list)
    shops: list[tuple[str, int]] = field(default_factory=list)  # (shop, items) loaded now
    already: list[str] = field(default_factory=list)
    plan: Plan = field(default_factory=Plan)


def billz_shop(mg_shop: str, billz_shops: Iterable[str]) -> str | None:
    """MG «Abay» or «Garmin Abay» → BILLZ «GARMIN ABAY»: the only shop whose name has all of MG's words."""
    words = set(mg_shop.lower().split())
    found = [b for b in billz_shops if words <= set(b.lower().split())]
    return found[0] if words and len(found) == 1 else None


def prices_of(products: Iterable[dict[str, Any]], shop: str) -> Prices:
    """A BILLZ shop's so'm prices. The same barcode or SKU with two different prices is dropped, not guessed."""
    out = Prices()
    seen: dict[str, set[int]] = defaultdict(set)
    for p in products:
        keys = [f"{kind}:{str(value).strip().lower() if kind == 's' else str(value).strip()}"
                for kind, value in (("b", p.get("barcode")), ("s", p.get("sku"))) if str(value or "").strip()]
        price = next((x for x in p.get("shop_prices") or [] if x.get("shop_name") == shop), {})
        som = int(float(price.get("retail_price") or 0) + 0.5) if price.get("retail_currency") == "UZS" else 0
        left = next((x.get("active_measurement_value") or 0 for x in p.get("shop_measurement_values") or []
                     if x.get("shop_name") == shop), 0)
        for key in keys:
            if som > 0:
                seen[key].add(som)
            if left > 0:
                out.stocked.add(key)
    for key, values in seen.items():
        if len(values) == 1:
            (out.barcode if key[0] == "b" else out.sku)[key[2:]] = next(iter(values))
    return out


def make_plan(stock: dict[str, dict[str, float]], cards: dict[str, dict[str, Any]], prices: dict[str, Prices],
              names: dict[str, str] | None = None) -> Plan:
    """What goes into MG. ``stock``: warehouse → SAP item → pieces; ``prices``: warehouse → that shop's BILLZ prices."""
    plan = Plan()
    where: dict[str, list[str]] = defaultdict(list)
    for whs, items in stock.items():
        for code, qty in items.items():
            if qty > 0:
                where[code].append(whs)
    for code, card in sorted(cards.items()):
        here = where.get(code, [])
        shelf = here or [w for w, p in prices.items() if p.has(card)]  # nothing in SAP, but BILLZ has it on the shelf
        if not shelf:
            continue
        why = "barcode_twice" if card["barcode_twice"] else "" if card["sold"] else "not_for_sale"
        if why:
            if here:
                plan.left[why].append(card["name"])
            continue
        price = {w: prices[w].of(card) for w in prices}
        if all(price[w] for w in shelf):
            for whs, som in price.items():
                if som:
                    plan.rows[whs].append({"name": card["name"], "sku": code, "barcode": card["barcode"], "retail": som})
        elif here:
            plan.unpriced.append(card)
        else:
            continue  # no stock in SAP and no price: nothing to put in
        plan.empty_cards += not here
        for whs in here:
            plan.stock[whs][code] = stock[whs][code]
    for code in sorted(set(where) - set(cards)):
        plan.left["no_card"].append((names or {}).get(code, code))
    return plan


async def _billz(shops: dict[str, str], run_id: uuid.UUID) -> tuple[dict[str, Prices], list[str]]:
    """({warehouse: prices}, MG shops BILLZ doesn't know)."""
    from integrations.billz.client import BillzClient

    async with BillzClient(agent=si.AGENT, run_id=run_id) as billz:
        names = [str(s.get("name") or "") for s in await billz.shops()]
        found = {shop: billz_shop(shop, names) for shop in shops}
        missing = [shop.title() for shop, b in found.items() if not b]
        if missing:
            return {}, missing
        products = await billz.catalog()
    return {shops[shop]: prices_of(products, str(b)) for shop, b in found.items()}, []


async def _snapshot(warehouses: list[str]) -> tuple[str, dict[str, dict[str, float]], dict[str, str]]:
    """(why not, stock, item names) — and, in the same transaction, every SAP line known so far into these warehouses
    becomes ``before``: it is in this stock already."""
    from integrations.common.db import connection
    from integrations.common.timeutil import now_local

    async with connection() as conn:
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        at = await (await conn.execute(
            "SELECT max(captured_at) FILTER (WHERE tool = 'stock_items') AS stock, "
            "max(captured_at) FILTER (WHERE tool = 'stock_transfers') AS moves, "
            "max(captured_at) FILTER (WHERE tool = 'goods_receipts') AS receipts "
            "FROM v_sap_gateway_latest WHERE tool IN ('stock_items', 'stock_transfers', 'goods_receipts')")).fetchone()
        if not at["stock"] or not at["moves"] or now_local() - min(at["stock"], at["moves"]) > timedelta(hours=si.PUSH_MAX_AGE_HOURS):
            return "stale_push", {}, {}
        if at["moves"] < at["stock"] or (at["receipts"] and at["receipts"] < at["stock"]):  # the push sends the stock first
            return "push_running", {}, {}
        rows = await (await conn.execute(
            "SELECT raw->>'WhsCode' AS whs, raw->>'ItemCode' AS code, raw->>'ItemName' AS name, (raw->>'OnHand')::float AS qty "
            "FROM v_sap_gateway_latest WHERE tool = 'stock_items' AND raw->>'WhsCode' = ANY(%s)", (warehouses,))).fetchall()
        await conn.execute(
            "INSERT INTO mg_stock_in (kind, doc_entry, line_num, state) "
            "SELECT kind, doc_entry, line_num, 'before' FROM stock_moves WHERE kind = ANY(%s) AND to_whs = ANY(%s) "
            "ON CONFLICT (kind, doc_entry, line_num) DO UPDATE SET state = 'before', reason = NULL, updated_at = now() "
            "WHERE mg_stock_in.state IN ('held', 'sending')", (list(si.KINDS), warehouses))
    stock: dict[str, dict[str, float]] = {w: {} for w in warehouses}
    for r in rows:
        stock[r["whs"]][r["code"]] = r["qty"] or 0
    return "", stock, {r["code"]: r["name"] or r["code"] for r in rows}


async def _all_cards() -> dict[str, dict[str, Any]]:
    from integrations.common.db import fetch_all

    codes = [r["code"] for r in await fetch_all(
        "SELECT raw->>'ItemCode' AS code FROM v_sap_gateway_latest WHERE tool = 'products'") if r["code"]]
    return await si.sap_cards(codes)


async def load(by: str, run_id: uuid.UUID, *, client: Callable[[], MgStockWriter] = MgStockWriter,
               billz: Callable[[dict[str, str], uuid.UUID], Awaitable[tuple[dict[str, Prices], list[str]]]] = _billz) -> Result:
    """Fills the empty shops, then switches the automatic goods-in on."""
    from integrations.billz.client import BillzError
    from integrations.common.db import audited, connection, execute
    from integrations.common.timeutil import today_local

    shops = parse_warehouses(settings.mg_sap_warehouses)
    if not configured() or not shops:
        return Result("not_configured")
    sw = await si.switch()
    if sw and sw["enabled"]:
        return Result("on")
    res = Result()
    async with connection() as conn:
        if not (await (await conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (si.LOCK_KEY,))).fetchone())["ok"]:
            return Result("busy")
        async with audited(agent=si.AGENT, action="opening_stock", target_system="mg", run_id=run_id, target_ref="documents",
                           mode="write", payload={}) as ctx:
            try:
                async with client() as mg:
                    await _load(mg, shops, run_id, res, billz)
            except MgRefused as exc:
                res.refused, res.names = "mg_refused", [str(exc)]
            except MgShopError as exc:
                log.warning("opening stock: {}", exc)
                res.refused = "unreachable"
            except BillzError as exc:
                log.warning("opening stock: {}", exc)
                res.refused = "billz"
            ctx["payload"].update(refused=res.refused, shops=len(res.shops), items=sum(n for _, n in res.shops),
                                  unpriced=len(res.plan.unpriced))
        if not res.refused:
            await execute(
                "INSERT INTO mg_stock_switch (id, enabled, from_day, set_by) VALUES (TRUE, TRUE, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET enabled = TRUE, from_day = EXCLUDED.from_day, set_by = EXCLUDED.set_by, "
                "started_at = now(), set_at = now(), stop = NULL, stop_names = '{}'",
                (today_local() - timedelta(days=si.BACKDATED_DAYS), by))
    return res


async def _load(mg: MgStockWriter, shops: dict[str, str], run_id: uuid.UUID, res: Result, billz: Callable[..., Any]) -> None:
    from integrations.common.timeutil import today_local

    boot = await mg.boot()
    res.refused, res.names = si.stop_reason(boot, shops, await si.sap_warehouse_codes())
    if res.refused:
        return
    res.refused = ""
    ids = {str(s["name"]).strip().lower(): (str(s["id"]), str(s["name"]).strip()) for s in boot["shops"]}
    docs = await mg.imports()
    todo: dict[str, str] = {}
    for shop, whs in shops.items():
        doc = next((d for d in docs if f"[SAP-OPEN-{whs}]" in str(d.get("comment") or "") and d.get("status") != "cancelled"), None)
        if doc is None:
            todo[shop] = whs
            continue
        if doc.get("status") == "draft":
            await mg.finish(str(doc["id"]))
        res.already.append(ids[shop][1])
    if not todo:
        return
    for shop in todo:
        if any(p.get("qty") for p in await mg.shop_catalog(ids[shop][0])):
            res.names.append(ids[shop][1])
    if res.names:
        res.refused = "not_empty"
        return
    prices, res.names = await billz(todo, run_id)
    if res.names:
        res.refused = "no_billz_shop"
        return
    res.refused, stock, names = await _snapshot(sorted(todo.values()))
    if res.refused:
        return
    cards = await _all_cards()
    res.plan = plan = make_plan(stock, cards, prices, names)

    for shop, whs in todo.items():
        if plan.rows[whs]:
            await mg.add_cards(ids[shop][0], plan.rows[whs])
    catalog = si.Catalog(await mg.shop_catalog(ids[next(iter(todo))][0]))
    for card in plan.unpriced:
        if catalog.find(card)[0] is None:
            await mg.add_product(name=card["name"], sku=card["code"], barcode=card["barcode"])
    for shop, whs in todo.items():
        shop_id, name = ids[shop]
        catalog = si.Catalog(await mg.shop_catalog(shop_id))
        qty: Counter[str] = Counter()
        for code, n in plan.stock[whs].items():
            product, why = catalog.find(cards[code])
            if product is None:
                plan.left[why or "mg_refused"].append(cards[code]["name"])
                continue
            qty[str(product["id"])] += n  # type: ignore[assignment]
        if qty:
            doc = await mg.add_import(shop_id=shop_id, comment=f"SAP бошланғич қолдиқ · {today_local():%d.%m.%Y} [SAP-OPEN-{whs}]",
                                      items=[{"product_id": p, "qty": round(n, 3)} for p, n in qty.items()])
            await mg.finish(doc)
        res.shops.append((name, len(qty)))


# ---------------------------------------------------------------------------------------------------- Admin Bot

ASK = ("📥 <b>Бошланғич қолдиқ</b>\n"
       "SAP'даги ҳозирги қолдиқ MG'нинг бўш дўконларига киритилади, нархлар BILLZ'дан олинади. Кейин автоматик кирим ёқилади.\n"
       "Аввал MG'даги синов маълумотлари тозаланган бўлиши керак. SAP'га ҳеч нарса ёзилмайди.\nБошлаймизми?")


def ask_buttons() -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Ҳа, киритиш", "callback_data": f"{si.SWITCH_PREFIX}:open2"},
                                 {"text": "❌ Йўқ", "callback_data": f"{si.SWITCH_PREFIX}:show"}]]}


def report(res: Result) -> str:
    """Counts of items and names without a price — no pieces, no sums."""
    head = "📥 <b>Бошланғич қолдиқ</b>\n"
    if res.refused:
        why = REFUSED.get(res.refused) or si.STOPS.get(res.refused, res.refused)
        names = f": {si._names(res.names)}" if res.names else ""
        return f"{head}⛔ {escape(why)}{names}." + (f"\n{NOTHING_LOST}" if res.shops or res.refused in ("unreachable", "mg_refused") else "")
    lines = [f"✅ {escape(shop)}: {n} хил товар киритилди" for shop, n in res.shops]
    lines += [f"✅ {escape(shop)}: аввал киритилган, тегилмади" for shop in res.already]
    if res.plan.empty_cards:
        lines.append(f"Қолдиқсиз карточка: {res.plan.empty_cards} (BILLZ'да бор, SAP'да 0) — санашда керак бўлади.")
    if res.plan.unpriced:
        lines.append(f"Нархи топилмади — нофаол, кассада кўринмайди ({len(res.plan.unpriced)}): "
                     f"{si._names([c['name'] for c in res.plan.unpriced])}\n{si.PRICE_HINT}.")
    lines += [f"Киритилмади — {si.HOLDS[why]} ({len(names)}): {si._names(names)}" for why, names in res.plan.left.items() if names]
    lines.append("▶️ Автоматик кирим ёқилди: бундан кейинги SAP кўчиришлари ўзи келади.")
    lines.append("❗ Сотувни бошлашдан олдин дўконда тўлиқ санаш керак: MG → Tovarlar → Inventarizatsiya.")
    return head + "\n".join(lines)
