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
* **A warehouse added to a shop that sells already** (23.12, the owner: Tanita's G.A._02, the ambassador's 10 and the faulty goods' 06): the
  same button, while the automatic goods-in runs. One import with their pieces; a card only for what MG doesn't have yet, and a
  price MG has is never touched. Pieces that came to it from a shop's own warehouse after that shop was filled are in MG already: they are
  not counted a second time (from another MG shop: named, a person moves them in MG).
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from typing import Any, Awaitable, Callable, Iterable

from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import division
from integrations.mg_shop import stock_in as si
from integrations.mg_shop.client import MgShopError, configured
from integrations.mg_shop.sap_drafts import all_warehouses, local_day, parse_warehouses
from integrations.mg_shop.writer import MgRefused, MgStockWriter

log = setup_logging("mg_opening")

REFUSED = {
    "nothing_new": "Киритиладиган янги омбор йўқ: MG_SAP_WAREHOUSES даги ҳамма омборнинг қолдиғи MG'да бор",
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
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))  # shop → priced cards for MG
    unpriced: list[dict[str, Any]] = field(default_factory=list)                              # cards to make inactive
    stock: dict[str, dict[str, float]] = field(default_factory=lambda: defaultdict(dict))     # warehouse → item code → pieces
    left: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))             # si.HOLDS reason → names
    empty_cards: int = 0


@dataclass
class Result:
    refused: str = ""
    names: list[str] = field(default_factory=list)
    shops: list[tuple[str, int]] = field(default_factory=list)  # («Abay ← G.A._01», items) loaded now
    already: list[str] = field(default_factory=list)
    plans: list[Plan] = field(default_factory=list)
    first: bool = False  # a shop was filled for the first time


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


def _row(card: dict[str, Any], som: int) -> dict[str, Any]:
    return {"name": card["name"], "sku": card["code"], "barcode": card["barcode"], "retail": som}


def make_plan(stock: dict[str, dict[str, float]], cards: dict[str, dict[str, Any]], prices: dict[str, Prices], shops: si.Shops,
              names: dict[str, str] | None = None) -> Plan:
    """An empty shop's stock. ``stock``: warehouse → SAP item → pieces; ``prices``: shop → its BILLZ prices; ``shops``: shop → its warehouses."""
    plan = Plan()
    where: dict[str, list[str]] = defaultdict(list)
    for whs, items in stock.items():
        for code, qty in items.items():
            if qty > 0:
                where[code].append(whs)
    for code, card in sorted(cards.items()):
        here = where.get(code, [])  # nothing in SAP, but BILLZ has it on a shelf: that shop
        shelf = [x for x, whs in shops.items() if set(whs) & set(here)] or [x for x, p in prices.items() if p.has(card)]
        if not shelf:
            continue
        why = "barcode_twice" if card["barcode_twice"] else "" if card["sold"] else "not_for_sale"
        if why:
            if here:
                plan.left[why].append(card["name"])
            continue
        price = {x: p.of(card) for x, p in prices.items()}
        if all(price[x] for x in shelf):
            for shop, som in price.items():
                if som:
                    plan.rows[shop].append(_row(card, som))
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


def added_plan(stock: dict[str, dict[str, float]], cards: dict[str, dict[str, Any]], prices: dict[str, Prices], shops: si.Shops,
               known: dict[str, si.Catalog], names: dict[str, str] | None = None) -> Plan:
    """Warehouses added to shops that sell already (``shops``: only the new warehouses; ``known``: shop → what MG has there)."""
    plan, put = Plan(), set()

    def price(shop: str, code: str, row: dict[str, Any]) -> None:
        if (shop, code) not in put:
            put.add((shop, code))
            plan.rows[shop].append(row)

    for shop, whs in shops.items():
        for code in sorted({c for w in whs for c, n in stock[w].items() if n > 0}):
            card = cards.get(code)
            product, why = known[shop].find(card) if card else (None, "no_card")
            if card and why is None and product is None and not card["sold"]:
                why = "not_for_sale"
            if card and why is None and product is None:
                som = {x: p.of(card) for x, p in prices.items()}
                if som[shop]:
                    for x, n in som.items():
                        if n:
                            price(x, code, _row(card, n))
                elif card not in plan.unpriced:
                    plan.unpriced.append(card)
            elif product is not None and not product.get("archived") and not product.get("retail"):  # on sale in another shop, priced 0 here
                if n := prices[shop].of(card):
                    price(shop, code, {"name": product["name"], "sku": str(product.get("sku") or ""), "barcode": str(product.get("barcode") or ""), "retail": n})
                else:
                    why = "no_price"
            if why:
                plan.left[why].append(card["name"] if card else (names or {}).get(code, code))
                continue
            for w in whs:
                if stock[w].get(code, 0) > 0:
                    plan.stock[w][code] = stock[w][code]
    return plan


async def _billz(shops: Iterable[str], run_id: uuid.UUID) -> tuple[dict[str, Prices], list[str]]:
    """({MG shop: prices}, MG shops BILLZ doesn't know). A division that isn't in BILLZ has none: every card waits for a person's price."""
    if not division.now().billz:
        return {shop: Prices() for shop in shops}, []
    from integrations.billz.client import BillzClient

    async with BillzClient(agent=si.AGENT, run_id=run_id) as billz:
        names = [str(s.get("name") or "") for s in await billz.shops()]
        found = {shop: billz_shop(shop, names) for shop in shops}
        missing = [shop.title() for shop, b in found.items() if not b]
        if missing:
            return {}, missing
        products = await billz.catalog()
    return {shop: prices_of(products, str(b)) for shop, b in found.items()}, []


async def _snapshot(warehouses: list[str], since: dict[str, date],
                    from_day: date) -> tuple[str, dict[str, dict[str, float]], dict[str, str], list[dict[str, Any]]]:
    """(why not, stock, item names, what came here from a warehouse that was in MG by then: ``since`` = warehouse → day) — and, in the
    same transaction, every SAP line known so far into these warehouses becomes ``before``: it is in this stock already (``in_mg``: MG has the
    piece where it came from; remembered, a second press after a break counts the same). One out of them into a warehouse MG has is new goods
    there: it left before this stock was read."""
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
            return "stale_push", {}, {}, []
        if at["moves"] < at["stock"] or (at["receipts"] and at["receipts"] < at["stock"]):  # the push sends the stock first
            return "push_running", {}, {}, []
        rows = await (await conn.execute(
            "SELECT raw->>'WhsCode' AS whs, raw->>'ItemCode' AS code, raw->>'ItemName' AS name, (raw->>'OnHand')::float AS qty "
            "FROM v_sap_gateway_latest WHERE tool = 'stock_items' AND raw->>'WhsCode' = ANY(%s)", (warehouses,))).fetchall()
        moved = [r for r in await (await conn.execute(
            "SELECT m.doc_entry, m.line_num, m.to_whs AS whs, m.from_whs AS src, m.item_code AS code, m.item_name AS name, m.quantity::float AS qty, "
            "m.doc_date AS day FROM stock_moves m LEFT JOIN mg_stock_in i USING (kind, doc_entry, line_num) WHERE m.kind = 'transfer' AND NOT m.cancelled "
            "AND m.to_whs = ANY(%s) AND m.from_whs = ANY(%s) AND (i.state IS DISTINCT FROM 'before' OR i.reason = 'in_mg')",
            (warehouses, list(since)))).fetchall() if r["day"] >= since[r["src"]]]
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO mg_stock_in (kind, doc_entry, line_num, state, reason) VALUES ('transfer', %s, %s, 'before', 'in_mg') "
                "ON CONFLICT (kind, doc_entry, line_num) DO UPDATE SET state = 'before', reason = 'in_mg', updated_at = now() "
                "WHERE mg_stock_in.state <> 'sent'", [(r["doc_entry"], r["line_num"]) for r in moved])
        await conn.execute(
            "INSERT INTO mg_stock_in (kind, doc_entry, line_num, state) "
            "SELECT kind, doc_entry, line_num, 'before' FROM stock_moves WHERE kind = ANY(%s) AND to_whs = ANY(%s) "
            "ON CONFLICT (kind, doc_entry, line_num) DO UPDATE SET state = 'before', reason = NULL, updated_at = now() "
            "WHERE mg_stock_in.state IN ('held', 'sending')", (list(si.KINDS), warehouses))
        await conn.execute(
            "INSERT INTO mg_stock_in (kind, doc_entry, line_num, state, reason) "
            "SELECT kind, doc_entry, line_num, 'held', 'queued' FROM stock_moves WHERE kind = 'transfer' AND NOT cancelled "
            "AND from_whs = ANY(%s) AND to_whs = ANY(%s) AND doc_date >= %s ON CONFLICT (kind, doc_entry, line_num) DO NOTHING",
            (warehouses, list(since), from_day))
    stock: dict[str, dict[str, float]] = {w: {} for w in warehouses}
    for r in rows:
        stock[r["whs"]][r["code"]] = r["qty"] or 0
    return "", stock, {r["code"]: r["name"] or r["code"] for r in rows}, moved


async def _all_cards() -> dict[str, dict[str, Any]]:
    from integrations.common.db import fetch_all

    codes = [r["code"] for r in await fetch_all(
        "SELECT raw->>'ItemCode' AS code FROM v_sap_gateway_latest WHERE tool = 'products'") if r["code"]]
    return await si.sap_cards(codes)


async def load(by: str, run_id: uuid.UUID, *, client: Callable[[], MgStockWriter] = MgStockWriter,
               billz: Callable[[Iterable[str], uuid.UUID], Awaitable[tuple[dict[str, Prices], list[str]]]] = _billz) -> Result:
    """Fills the empty shops, then switches the automatic goods-in on; with that on already, adds the warehouses it doesn't know yet."""
    from integrations.billz.client import BillzError
    from integrations.common.db import audited, connection, execute
    from integrations.common.timeutil import today_local

    shops = parse_warehouses(division.now().warehouses)
    if not configured() or not shops:
        return Result("not_configured")
    sw = await si.switch()
    on = bool(sw and sw["enabled"])
    if on and not si.not_opened(shops, sw):
        return Result("nothing_new")
    res = Result()
    async with connection() as conn:
        if not (await (await conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (si.LOCK_KEY + division.now().lock,))).fetchone())["ok"]:
            return Result("busy")
        async with audited(agent=si.AGENT, action="opening_stock", target_system="mg", run_id=run_id, target_ref="documents",
                           mode="write", payload={}) as ctx:
            try:
                async with client() as mg:
                    await _load(mg, shops, sw if on else None, run_id, res, billz)
            except MgRefused as exc:
                res.refused, res.names = "mg_refused", [str(exc)]
            except MgShopError as exc:
                log.warning("opening stock: {}", exc)
                res.refused = "unreachable"
            except BillzError as exc:
                log.warning("opening stock: {}", exc)
                res.refused = "billz"
            ctx["payload"].update(refused=res.refused, shops=len(res.shops), items=sum(n for _, n in res.shops),
                                  unpriced=sum(len(p.unpriced) for p in res.plans))
        if not res.refused:
            if on:
                await execute("UPDATE mg_stock_switch SET warehouses = %s", (all_warehouses(shops),))
            else:
                await execute(*si.started(by, today_local()))
            si._held_tried.here = 0.0  # what was queued goes in with the next round
    return res


async def _load(mg: MgStockWriter, shops: si.Shops, running: dict[str, Any] | None, run_id: uuid.UUID, res: Result,
                billz: Callable[..., Any]) -> None:
    """``running``: the switch, if the automatic goods-in is on: what it knows already is never loaded again."""
    boot = await mg.boot()
    res.refused, res.names = si.stop_reason(boot, shops, await si.sap_warehouses())
    if res.refused:
        return
    res.refused = ""
    ids = {str(x["name"]).strip().lower(): (str(x["id"]), str(x["name"]).strip()) for x in boot["shops"]}
    docs = await mg.imports()
    since: dict[str, date] = {w: local_day(running["started_at"].isoformat()) for w in running["warehouses"] or []} if running else {}
    first: dict[str, tuple[str, ...]] = {}
    added: dict[str, tuple[str, ...]] = {}
    for shop, whs in shops.items():
        for w in whs:
            doc = next((d for d in docs if f"[SAP-OPEN-{w}]" in str(d.get("comment") or "") and d.get("status") != "cancelled"), None)
            if doc is None:
                continue
            if doc.get("status") == "draft":
                await mg.finish(str(doc["id"]))
            if w not in since:
                res.already.append(f"{ids[shop][1]} ← {w}")
            since[w] = local_day(str(doc["created_at"]))
        if rest := tuple(w for w in whs if w not in since):
            (first if len(rest) == len(whs) else added)[shop] = rest
    for shop in first:
        if any(p.get("qty") for p in await mg.shop_catalog(ids[shop][0])):
            res.names.append(ids[shop][1])
    if res.names:
        res.refused = "not_empty"
        return
    for todo in (first, added):
        if todo and not res.refused:
            await _fill(mg, todo, shops, ids, since, todo is added, running, run_id, res, billz)
    res.first = bool(first)


async def _fill(mg: MgStockWriter, todo: si.Shops, shops: si.Shops, ids: dict[str, tuple[str, str]], since: dict[str, date], added: bool,
                running: dict[str, Any] | None, run_id: uuid.UUID, res: Result, billz: Callable[..., Any]) -> None:
    """``todo``: shop → the warehouses to put in now; ``added``: these shops sell already."""
    from integrations.common.db import execute
    from integrations.common.timeutil import today_local

    prices, res.names = await billz(shops if added else todo, run_id)
    if res.names:
        res.refused = "no_billz_shop"
        return
    res.refused, stock, names, moved = await _snapshot(all_warehouses(todo), since,
                                                       running["from_day"] if running else today_local() - timedelta(days=si.BACKDATED_DAYS))
    if res.refused:
        return
    cards = await _all_cards()
    shop_of = {w: shop for shop, whs in shops.items() for w in whs}
    for m in moved:  # MG has these pieces already, in the shop they came from; one may have gone on to the shop's next new warehouse since
        n = m["qty"]
        for w in (m["whs"], *todo[shop_of[m["whs"]]]):
            off = min(n, stock[w].get(m["code"], 0))
            stock[w][m["code"]] = stock[w].get(m["code"], 0) - off
            n -= off
    if added:
        known = {shop: si.Catalog(await mg.shop_catalog(ids[shop][0])) for shop in todo}
        plan = added_plan(stock, cards, prices, todo, known, names)
    else:
        plan = make_plan(stock, cards, prices, todo, names)
    for m in moved:
        why, name = "in_mg" if shop_of[m["whs"]] == shop_of.get(m["src"]) else "shop_move", m["name"] or m["code"]
        if name not in plan.left[why]:
            plan.left[why].append(name)
    res.plans.append(plan)

    for shop, rows in plan.rows.items():
        await mg.add_cards(ids[shop][0], rows)
    catalog = si.Catalog(await mg.shop_catalog(ids[next(iter(todo))][0]))
    for card in plan.unpriced:
        if catalog.find(card)[0] is None:
            await mg.add_product(name=card["name"], sku=card["code"], barcode=card["barcode"])
    for shop, whs in todo.items():  # one import for all of a shop's new warehouses: after a break the shop has them all or none
        shop_id, name = ids[shop]
        catalog = si.Catalog(await mg.shop_catalog(shop_id))
        qty: Counter[str] = Counter()
        kinds: Counter[str] = Counter()
        for w in whs:
            for code, n in plan.stock[w].items():
                product, why = catalog.find(cards[code])
                if product is not None:
                    qty[str(product["id"])] += n  # type: ignore[assignment]
                    kinds[w] += 1
                elif cards[code]["name"] not in plan.left[why or "mg_refused"]:
                    plan.left[why or "mg_refused"].append(cards[code]["name"])
        if qty:
            doc = await mg.add_import(shop_id=shop_id, items=[{"product_id": p, "qty": round(n, 3)} for p, n in qty.items()],
                                      comment=f"SAP бошланғич қолдиқ · {today_local():%d.%m.%Y} {''.join(f'[SAP-OPEN-{w}]' for w in whs)}")
            await mg.finish(doc)
        if running:
            await execute("UPDATE mg_stock_switch SET warehouses = warehouses || %s::text[]", (list(whs),))
        res.shops += [(f"{name} ← {w}", kinds[w]) for w in whs]


# ---------------------------------------------------------------------------------------------------- Admin Bot

ASK = ("📥 <b>Бошланғич қолдиқ</b>\n"
       "SAP'даги ҳозирги қолдиқ MG'нинг бўш дўконларига киритилади, нархлар BILLZ'дан олинади. Кейин автоматик кирим ёқилади.\n"
       "Аввал MG'даги синов маълумотлари тозаланган бўлиши керак. SAP'га ҳеч нарса ёзилмайди.\nБошлаймизми?")


def ask_added(new: list[str], shops: si.Shops, names: dict[str, str], kinds: dict[str, int]) -> str:
    """The question before warehouses are added to shops that sell already."""
    lines = [f"• {escape(shop.title())} ← <b>{escape(w)}</b> ({escape(names.get(w, '?'))}): {kinds.get(w, 0)} хил товар"
             for shop, whs in shops.items() for w in whs if w in new]
    faulty = [w for w in new if "fault" in names.get(w, "").lower()]
    return ("📥 <b>Янги омборлар қолдиғи</b>\nSAP'даги ҳозирги қолдиғи дўконнинг MG'даги қолдиғига қўшилади:\n" + "\n".join(lines) + "\n\n"
            "• MG'даги нархлар ўзгармайди. MG'да йўқ товарга BILLZ нархи қўйилади, нархи топилмаса, у нофаол бўлиб туради.\n"
            "• Сотилганда SAP қораламасига товар турган омбор ёзилади.\n"
            "• Кассада бу товарлар дўконнинг бошқа товаридан ажралиб турмайди."
            + (f"\n\n❗️ {', '.join(escape(w) for w in faulty)}: SAP'да бу <b>нуқсонли товарлар</b> омбори. Улар ҳам кассада соз товардек, тўлиқ нархда сотилади. "
               "Керак бўлмаса, уни MG_SAP_WAREHOUSES дан олиб ташланг." if faulty else "")
            + "\n\nSAP'га ҳеч нарса ёзилмайди. Бошлаймизми?")


async def question() -> str:
    from integrations.common.db import fetch_all

    shops, sw = parse_warehouses(division.now().warehouses), await si.switch()
    if not (new := si.not_opened(shops, sw)):
        return ASK
    kinds = {r["whs"]: r["n"] for r in await fetch_all(
        "SELECT raw->>'WhsCode' AS whs, count(*) AS n FROM v_sap_gateway_latest WHERE tool = 'stock_items' AND raw->>'WhsCode' = ANY(%s) "
        "AND (raw->>'OnHand')::float > 0 GROUP BY 1", (new,))}
    return ask_added(new, shops, await si.sap_warehouses(), kinds)


def ask_buttons() -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Ҳа, киритиш", "callback_data": f"{si.SWITCH_PREFIX}:open2"},
                                 {"text": "❌ Йўқ", "callback_data": f"{si.SWITCH_PREFIX}:show"}]]}


def report(res: Result) -> str:
    """Counts of items and names without a price — no pieces, no sums."""
    head = "📥 <b>MG'га қолдиқ киритиш</b>\n"
    if res.refused:
        why = REFUSED.get(res.refused) or si.STOPS.get(res.refused, res.refused)
        names = f": {si._names(res.names)}" if res.names else ""
        return f"{head}⛔ {escape(why)}{names}." + (f"\n{NOTHING_LOST}" if res.shops or res.refused in ("unreachable", "mg_refused") else "")
    lines = [f"✅ {escape(shop)}: {n} хил товар киритилди" for shop, n in res.shops]
    lines += [f"✅ {escape(shop)}: аввал киритилган, тегилмади" for shop in res.already]
    left: dict[str, list[str]] = defaultdict(list)
    for plan in res.plans:
        for why, names_ in plan.left.items():
            left[why] += names_
    if empty := sum(p.empty_cards for p in res.plans):
        lines.append(f"Қолдиқсиз карточка: {empty} (BILLZ'да бор, SAP'да 0) — санашда керак бўлади.")
    if unpriced := [c["name"] for p in res.plans for c in p.unpriced]:
        lines.append(f"Нархи топилмади — нофаол, кассада кўринмайди ({len(unpriced)}): {si._names(unpriced)}\n{si.PRICE_HINT}.")
    lines += [f"Киритилмади — {si.HOLDS[why]} ({len(names_)}): {si._names(names_)}" for why, names_ in left.items() if names_]
    lines.append("▶️ Автоматик кирим ёқиқ: бундан кейинги SAP кўчиришлари ўзи келади.")
    if res.first:
        lines.append("❗ Сотувни бошлашдан олдин дўконда тўлиқ санаш керак: MG → Tovarlar → Inventarizatsiya.")
    return head + "\n".join(lines)
