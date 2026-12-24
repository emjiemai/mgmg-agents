"""SAP → MG: goods that SAP received at a shop's warehouse appear in MG by themselves (2026-12-22, spec 42).

The owner: «sapdagi prixod boʻladigan tovarlar SAPga kiritilganidan keyin avtomatik ravishda Billzda paydo boʻlishi
kerak» — «Billz» here is MG, our own shop system (emjiemai/mg).

**What counts as goods coming in.** In SAP nothing is received from a supplier straight into a shop (45 days checked
22.12): goods receipts land in 01 / 02 and reach the shops by *stock transfer*. So every line that brings goods INTO a
warehouse of ``MG_SAP_WAREHOUSES`` counts: a goods receipt PO, a goods receipt, a transfer from a warehouse that is no
MG shop. A transfer between two MG shops is not new goods: left for a person (reason ``shop_move``). A shop may have several
warehouses (23.12: Abay also has Tanita's, the ambassador's and the faulty goods'); a transfer between them changes nothing in MG,
and one added to the setting later counts from the moment its own stock is put into MG (``opening.py``).

**How.** The SAP push (every 30 min) already keeps those lines in ``stock_moves``. ``tick`` (API loop, 5 min) takes the
ones not handled yet and makes one finished «Import» in MG per SAP document and shop. SAP is not touched at all.

**Never twice.** ``mg_stock_in`` has one row per SAP line. A line is marked ``sending`` with its reference before MG is
called, the reference is in the MG document's comment, and after a lost answer MG is asked first whether it has it. One
run at a time (database lock). ▶️ «from now» marks everything SAP already sent as ``before``: MG's opening stock covers it.

**Never back into SAP.** MG has its own SAP sender: with it on, an MG import becomes a goods receipt in SAP — the same
goods a second time. While MG says its sending is on (or doesn't say), nothing is put into MG.

**No price guessed.** An item MG doesn't know gets a card that is inactive and priced 0; the till hides it until a person
sets the price. Prices of products MG has are never changed. Cost (supply price) isn't sent.

Off until ▶️ in Admin Bot ``/mgkirim``. IT sees counts, document numbers and item names, no sums.

Primus (2026-12-24, ``division.py``): the same on ``/mgkirim_primus``, with tables and a switch of its own.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import Any, Callable, Iterable

from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import division
from integrations.mg_shop.client import MgShopError
from integrations.mg_shop.sap_drafts import all_warehouses, parse_warehouses
from integrations.mg_shop.writer import RIGHTS, MgRefused, MgStockWriter

log = setup_logging("mg_stock_in")

AGENT = "mg-stock-in"
COMMANDS = ("/mgkirim", "/мгкирим")
PRIMUS_COMMANDS = ("/mgkirim_primus", "/мгкирим_примус")
SWITCH_PREFIX = "mgi"  # mgi:new / mgi:on / mgi:off / mgi:now (Admin Bot /mgkirim)
LOCK_KEY = 4_220_122  # pg advisory lock: one run at a time, also while Render swaps two instances

KINDS = {"receipt": "R", "transfer": "T", "goods_receipt": "G"}  # stock_moves.kind → letter in the reference
KIND_WORDS = {"receipt": "приход", "transfer": "кўчириш", "goods_receipt": "кирим"}
BACKDATED_DAYS = 31     # a document dated earlier than this before ▶️ is old data arriving late, not new goods
PUSH_MAX_AGE_HOURS = 3  # ▶️ «from now» needs a fresh SAP push, or goods already in the opening stock would come again
DOCS_PER_RUN = 40       # the rest five minutes later: MG is one small server that also serves the tills
HELD_EVERY = 3600.0     # held lines alone are tried again hourly

HOLDS = {
    "shop_move": "дўкондан дўконга кўчириш — MG'да қўлда қилинади",
    "no_card": "SAP товар карточкаси ҳали келмаган (кейинги push'да келади)",
    "not_for_sale": "SAP'да сотиладиган товар эмас",
    "barcode_twice": "штрих-коди SAP'да икки товарда — SAP'да тузатинг",
    "barcode_other": "штрих-коди MG'да бошқа SAP товарига боғланган",
    "sku_twice": "SKU'си MG'да бир нечта товарда",
    "not_a_product": "MG'да оддий товар эмас (хизмат, тўплам ёки вариантли)",
    "mg_refused": "MG қабул қилмади",
    "no_price": "MG'да фаол, лекин бу дўконда нархи йўқ (касса 0 сўмга сотиб юборарди) — нархини қўйинг",
    "draft_left": "MG'да қоралама бўлиб қолди, ўзи ёпилмаяпти — MG → Kirim'да қўлда якунланг",
    "queued": "навбатда, ўзи киради",
    "in_mg": "дўконнинг ўз омборидан кўчирилган, MG'да бор деб ҳисобланди",
}
STOPS = {
    "mg_sap_on": "MG'нинг ўз SAP юборувчиси ёқиқ: кирим SAP'га қайтиб, товар икки марта кирарди. Ўчирилсин",
    "rights": "MG фойдаланувчисида ҳуқуқ етишмайди",
    "no_shop": "MG'да бундай дўкон топилмади (MG_SAP_WAREHOUSES)",
    "no_warehouse": "SAP'да бундай омбор йўқ (MG_SAP_WAREHOUSES)",
    "whs_twice": "битта SAP омбори икки дўконга ёзилган (MG_SAP_WAREHOUSES)",
    "unreachable": "MG жавоб бермади",
}


@dataclass(frozen=True)
class Line:
    """One SAP document line that brings goods into a shop's warehouse, and what we did with it so far."""
    kind: str
    entry: int
    line: int
    num: int | None
    day: date
    item: str
    name: str
    qty: float
    whs: str
    from_whs: str | None = None
    state: str | None = None   # None (new) / held / sending
    reason: str | None = None
    ref: str | None = None

    @property
    def doc(self) -> tuple[str, int]:
        return self.kind, self.entry


@dataclass
class Result:
    status: str = "ok"                                        # ok / off / busy / not_configured / stopped
    stop: str | None = None                                   # a STOPS key
    stop_names: list[str] = field(default_factory=list)
    docs: list[tuple[str, str, int | None, int]] = field(default_factory=list)  # (shop, kind, SAP №, lines)
    inactive: list[str] = field(default_factory=list)         # went in, but the till won't show them (no price)
    held: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))  # newly held: reason → item names
    cancelled: list[str] = field(default_factory=list)        # SAP cancelled the document after MG got it


class Catalog:
    """MG's products of one shop, found by SAP code, then barcode, then SKU = ItemCode. Never by name."""

    def __init__(self, products: Iterable[dict[str, Any]]) -> None:
        self.by_sap: dict[str, dict[str, Any]] = {}
        self.by_barcode: dict[str, dict[str, Any]] = {}
        self.by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for p in products:
            self.add(p)

    def add(self, p: dict[str, Any]) -> None:
        for value, index in ((p.get("sap_code"), self.by_sap), (p.get("barcode"), self.by_barcode)):
            if str(value or "").strip():
                index[str(value).strip()] = p
        if str(p.get("sku") or "").strip():
            self.by_sku[str(p["sku"]).strip().lower()].append(p)

    def find(self, card: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        """(product, None), (None, None) = MG doesn't have it, or (None, why it must wait)."""
        code, barcode = card["code"], card["barcode"]
        p = self.by_sap.get(code)
        if p is None and barcode and not card["barcode_twice"]:
            p = self.by_barcode.get(barcode)
            if p is not None and str(p.get("sap_code") or "").strip() not in ("", code):
                return None, "barcode_other"
        if p is None:
            same = self.by_sku.get(code.lower(), [])
            if len(same) > 1:
                return None, "sku_twice"
            p = same[0] if same else None
        if p is None:
            return None, "barcode_twice" if card["barcode_twice"] else None
        if p.get("type", "product") != "product" or p.get("is_variative"):
            return None, "not_a_product"
        return p, None


def reference(line: Line, n: int) -> str:
    """``SAP-T1234-05-1``: the SAP document, the warehouse, the n-th import made for them. In the MG comment."""
    return f"SAP-{KINDS[line.kind]}{line.entry}-{line.whs}-{n}"


def comment(line: Line, ref: str) -> str:
    return f"SAP {KIND_WORDS[line.kind]} №{line.num or line.entry} · {line.day:%d.%m.%Y} [{ref}]"


Shops = dict[str, tuple[str, ...]]  # MG shop name (lower case) → its SAP warehouses


def stop_reason(boot: dict[str, Any], shops: Shops, sap_warehouses: Iterable[str]) -> tuple[str | None, list[str]]:
    """Why nothing may be put into MG now: (a STOPS key or None, names)."""
    if boot.get("sap") is not False:  # on — or an MG version that doesn't say
        return "mg_sap_on", []
    user = boot.get("user") or {}
    if not user.get("is_owner"):
        missing = [label for right, label in RIGHTS.items() if right not in (user.get("permissions") or [])]
        if missing:
            return "rights", missing
    twice = [w for w, n in Counter(w for whs in shops.values() for w in whs).items() if n > 1] or division.now().also_garmins(all_warehouses(shops))
    if twice:
        return "whs_twice", twice
    known = {str(s.get("name") or "").strip().lower() for s in boot["shops"]}
    lost = [name for name in shops if name not in known]
    if lost:
        return "no_shop", lost
    unknown = sorted(set(all_warehouses(shops)) - set(sap_warehouses))
    return ("no_warehouse", unknown) if unknown else (None, [])


def split_moves(lines: list[Line], shops: Shops) -> tuple[list[Line], list[Line], list[Line]]:
    """(goods new to the shop, transfers from another MG shop, transfers inside one shop). Decided when a line is first seen: one being
    sent, or held as new goods, stays new goods whatever warehouse is added to the setting later."""
    shop = {w: name for name, whs in shops.items() for w in whs}
    new: list[Line] = []
    moves: list[Line] = []
    inside: list[Line] = []
    for x in lines:
        known = x.state == "sending" or (x.state == "held" and x.reason != "shop_move")
        src = shop.get(x.from_whs or "") if x.kind == "transfer" and not known else None
        (new if src is None else inside if src == shop.get(x.whs) else moves).append(x)
    return new, moves, inside


def opened(shops: Shops, sw: dict[str, Any] | None) -> Shops:
    """The shops with only the warehouses whose stock is in MG."""
    have = set((sw or {}).get("warehouses") or [])
    return {name: tuple(w for w in whs if w in have) for name, whs in shops.items()}


def not_opened(shops: Shops, sw: dict[str, Any] | None) -> list[str]:
    """Warehouses added to the setting since this was started: their stock is still to be put into MG (📥)."""
    return [w for name, whs in shops.items() for w in whs if w not in opened(shops, sw)[name]] if sw else []


# ---------------------------------------------------------------------------------------------------- database

async def switch() -> dict[str, Any] | None:
    from integrations.common.db import fetch_one

    return await fetch_one("SELECT enabled, from_day, started_at, stop, stop_names, warehouses FROM mg_stock_switch")


async def last_push() -> datetime | None:
    from integrations.common.db import fetch_one

    row = await fetch_one("SELECT max(captured_at) AS at FROM sap_gateway_snapshots WHERE tool = 'stock_transfers'")
    return row["at"] if row else None


async def set_switch(target: str, by: str, run_id: uuid.UUID) -> str:
    """``new`` = on, only documents that reach us from now; ``on`` = on, also what came during a pause; ``off``.
    Returns "" or why it was refused."""
    from integrations.common.db import connection, execute, log_action
    from integrations.common.timeutil import now_local, today_local

    if target == "new":
        at = await last_push()
        if at is None or now_local() - at > timedelta(hours=PUSH_MAX_AGE_HOURS):
            return "stale_push"
        async with connection() as conn:  # the baseline and the switch together
            await conn.execute(
                "INSERT INTO mg_stock_in (kind, doc_entry, line_num, state) "
                "SELECT kind, doc_entry, line_num, 'before' FROM stock_moves WHERE kind = ANY(%s) "
                "ON CONFLICT (kind, doc_entry, line_num) DO UPDATE SET state = 'before', reason = NULL, updated_at = now() "
                "WHERE mg_stock_in.state = 'held'", (list(KINDS),))
            await conn.execute(*started(by, today_local()))
    elif target == "on":
        if not await execute("UPDATE mg_stock_switch SET enabled = TRUE, set_by = %s, set_at = now()", (by,)):
            return "never_started"
    else:
        await execute("UPDATE mg_stock_switch SET enabled = FALSE, set_by = %s, set_at = now()", (by,))
    await log_action(agent=AGENT, action=f"switch_{target}", target_system="postgres", status="success", run_id=run_id,
                     mode="write", payload={})
    return ""


def started(by: str, today: date) -> tuple[str, tuple[Any, ...]]:
    """On from now, for every warehouse of the setting."""
    return ("INSERT INTO mg_stock_switch (id, enabled, from_day, set_by, warehouses) VALUES (TRUE, TRUE, %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET enabled = TRUE, from_day = EXCLUDED.from_day, set_by = EXCLUDED.set_by, "
            "warehouses = EXCLUDED.warehouses, started_at = now(), set_at = now(), stop = NULL, stop_names = '{}'",
            (today - timedelta(days=BACKDATED_DAYS), by, all_warehouses(parse_warehouses(division.now().warehouses))))


async def pending(warehouses: list[str], from_day: date) -> list[Line]:
    """Lines into the shops' warehouses that aren't in MG yet. Documents MG itself made in SAP («MG-…», «MG #…»,
    «EMG pos #…» since 22.12) never count; a line being sent stays in the list even if SAP cancelled it meanwhile (its answer has to be settled)."""
    from integrations.common.db import fetch_all

    rows = await fetch_all(
        "SELECT m.kind, m.doc_entry, m.line_num, m.doc_num, m.doc_date, m.item_code, m.item_name, m.quantity, m.to_whs, "
        "m.from_whs, i.state, i.reason, i.ref FROM stock_moves m "
        "LEFT JOIN mg_stock_in i ON (i.kind, i.doc_entry, i.line_num) = (m.kind, m.doc_entry, m.line_num) "
        "WHERE m.kind = ANY(%s) AND m.to_whs = ANY(%s) AND m.quantity > 0 AND m.item_code IS NOT NULL "
        "AND (i.state = 'sending' OR (NOT m.cancelled AND m.doc_date >= %s AND (i.state IS NULL OR i.state = 'held') "
        "AND coalesce(m.comments, '') !~ '^(MG( #|P?-)|EMG pos #)')) "
        "ORDER BY m.doc_date, m.doc_entry, m.line_num", (list(KINDS), warehouses, from_day))
    return [Line(r["kind"], r["doc_entry"], r["line_num"], r["doc_num"], r["doc_date"], r["item_code"],
                 r["item_name"] or r["item_code"], float(r["quantity"]), r["to_whs"], r["from_whs"], r["state"], r["reason"],
                 r["ref"]) for r in rows]


async def sap_cards(codes: Iterable[str]) -> dict[str, dict[str, Any]]:
    """The item cards from the latest SAP push: name, barcode (and whether another item has it too), for sale or not."""
    from integrations.common.db import fetch_all

    rows = await fetch_all(
        "WITH p AS (SELECT raw->>'ItemCode' AS code, raw->>'ItemName' AS name, trim(coalesce(raw->>'CodeBars', '')) AS barcode, "
        "raw->>'SellItem' AS sell FROM v_sap_gateway_latest WHERE tool = 'products') "
        "SELECT code, name, barcode, sell, barcode <> '' AND (SELECT count(*) FROM p q WHERE q.barcode = p.barcode) > 1 AS twice "
        "FROM p WHERE code = ANY(%s)", (sorted(set(codes)),))
    return {r["code"]: {"code": r["code"], "name": (r["name"] or r["code"]).strip(), "barcode": r["barcode"],
                        "barcode_twice": bool(r["twice"]), "sold": r["sell"] != "N"} for r in rows}


async def sap_warehouses() -> dict[str, str]:
    """SAP's warehouses: code → name."""
    from integrations.common.db import fetch_all

    return {r["code"]: r["name"] or r["code"] for r in await fetch_all(
        "SELECT raw->>'WhsCode' AS code, raw->>'WhsName' AS name FROM v_sap_gateway_latest WHERE tool = 'warehouses'") if r["code"]}


async def _mark(lines: Iterable[Line], state: str, *, reason: str | None = None, ref: str | None = None,
                mg_doc: str | None = None) -> None:
    from integrations.common.db import connection

    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO mg_stock_in (kind, doc_entry, line_num, state, reason, ref, mg_doc) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (kind, doc_entry, line_num) DO UPDATE SET state = EXCLUDED.state, reason = EXCLUDED.reason, "
                "ref = coalesce(EXCLUDED.ref, mg_stock_in.ref), mg_doc = coalesce(EXCLUDED.mg_doc, mg_stock_in.mg_doc), "
                "updated_at = now()",
                [(x.kind, x.entry, x.line, state, reason, ref, mg_doc) for x in lines])


async def _forget(lines: Iterable[Line]) -> None:
    from integrations.common.db import execute

    for x in lines:
        await execute("DELETE FROM mg_stock_in WHERE kind = %s AND doc_entry = %s AND line_num = %s AND state = 'sending'",
                      (x.kind, x.entry, x.line))


async def _next_number(line: Line) -> int:
    from integrations.common.db import fetch_one

    row = await fetch_one("SELECT count(DISTINCT ref) AS n FROM mg_stock_in WHERE kind = %s AND doc_entry = %s "
                          "AND state IN ('sent', 'sending') AND ref LIKE %s", (line.kind, line.entry, f"SAP-%-{line.whs}-%"))
    return int(row["n"]) + 1 if row else 1


async def _cancelled_later() -> list[str]:
    """Documents SAP cancelled after MG got them — named once; a person takes the goods out in MG."""
    from integrations.common.db import fetch_all

    rows = await fetch_all(
        "UPDATE mg_stock_in i SET reason = 'cancelled_in_sap', updated_at = now() FROM stock_moves m "
        "WHERE (i.kind, i.doc_entry, i.line_num) = (m.kind, m.doc_entry, m.line_num) AND i.state = 'sent' AND m.cancelled "
        "AND i.reason IS DISTINCT FROM 'cancelled_in_sap' RETURNING i.kind, coalesce(m.doc_num, m.doc_entry) AS num")
    return sorted({f"{KIND_WORDS[r['kind']]} №{r['num']}" for r in rows})


# ---------------------------------------------------------------------------------------------------- the run

_held_tried = division.Own(float)


async def run(run_id: uuid.UUID, *, force: bool = False, client: Callable[[], MgStockWriter] = MgStockWriter) -> Result:
    """Puts what is waiting into MG. ``force`` = the held lines too, now (Admin Bot's 🔁)."""
    from integrations.common.db import connection
    from integrations.mg_shop.client import configured

    sw = await switch()
    if not sw or not sw["enabled"]:
        return Result("off")
    shops = parse_warehouses(division.now().warehouses)
    if not configured() or not shops:
        return Result("not_configured")
    async with connection() as conn:  # the lock lives as long as this transaction; everything else commits by itself
        row = await (await conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK_KEY + division.now().lock,))).fetchone()
        if not row["ok"]:
            return Result("busy")
        return await _run(sw, shops, run_id, force, client)


async def _run(sw: dict[str, Any], shops: Shops, run_id: uuid.UUID, force: bool,
               client: Callable[[], MgStockWriter]) -> Result:
    from integrations.common.db import audited, execute

    res = Result(cancelled=await _cancelled_later())
    own = opened(shops, sw)
    lines, moves, inside = split_moves(await pending(all_warehouses(own), sw["from_day"]), own)
    if inside:
        await _mark(inside, "before", reason="same_shop")
    await _hold(moves, "shop_move", res)
    held_due = force or time.monotonic() - _held_tried.here >= HELD_EVERY or _held_tried.here == 0.0
    if not held_due:
        lines = [x for x in lines if x.state != "held"]
    if not lines:
        return res
    if held_due:
        _held_tried.here = time.monotonic()
    async with audited(agent=AGENT, action="goods_into_mg", target_system="mg", run_id=run_id, target_ref="documents",
                       mode="write", payload={"lines_waiting": len(lines)}) as ctx:
        try:
            async with client() as mg:
                await _into_mg(mg, lines, shops, res)
        except MgShopError as exc:  # the lines keep their state; the next round goes on from there
            log.warning("mg stock in: {}", exc)
            res.status, res.stop = "stopped", "unreachable"
        ctx["payload"].update(documents=len(res.docs), lines=sum(d[3] for d in res.docs), stop=res.stop,
                              held=sum(len(v) for v in res.held.values()), inactive=len(res.inactive))
    if (res.stop, res.stop_names) == (sw["stop"], list(sw["stop_names"] or [])):
        res.stop_names = []
        res.stop = None  # already told
    else:
        await execute("UPDATE mg_stock_switch SET stop = %s, stop_names = %s", (res.stop, res.stop_names))
    return res


async def _hold(lines: list[Line], reason: str, res: Result, detail: str = "") -> None:
    """Held lines are named once, when the reason is new."""
    fresh = [x for x in lines if not (x.state == "held" and x.reason == reason)]
    if fresh:
        await _mark(fresh, "held", reason=reason)
        for x in fresh:
            name = f"{x.name} ({detail})" if detail else x.name
            if name not in res.held[reason]:
                res.held[reason].append(name)


async def _settle(mg: MgStockWriter, lines: list[Line], res: Result) -> list[Line]:
    """Lines whose last answer was lost: does MG have the document? Returns the lines still to be sent."""
    waiting: dict[str, list[Line]] = defaultdict(list)
    for x in lines:
        if x.state == "sending":
            waiting[x.ref or ""].append(x)
    if not waiting:
        return lines
    docs = await mg.imports()
    again: set[tuple[str, int, int]] = set()
    for ref, group in waiting.items():
        doc = next((d for d in docs if ref and f"[{ref}]" in str(d.get("comment") or "")), None)
        if doc is None:
            await _forget(group)
            again.update((x.kind, x.entry, x.line) for x in group)
            continue
        if doc.get("status") == "draft" and not await _finish(mg, str(doc["id"]), group, ref, res):
            continue
        # Cancelled in MG by a person: their decision, never made again.
        await _mark(group, "sent", reason="cancelled_in_mg" if doc.get("status") == "cancelled" else None, mg_doc=str(doc["id"]))
    return [x for x in lines if x.state != "sending" or (x.kind, x.entry, x.line) in again]


async def _finish(mg: MgStockWriter, doc_id: str, lines: list[Line], ref: str, res: Result) -> bool:
    """Closes the draft. Refused by MG: the lines stay «sending» (never a second document) and it is told once."""
    try:
        await mg.finish(doc_id)
        return True
    except MgRefused as exc:
        if any(x.reason != "draft_left" for x in lines):
            await _mark(lines, "sending", reason="draft_left", ref=ref, mg_doc=doc_id)
            res.held["draft_left"].append(f"{comment(lines[0], ref)} — {exc}")
        return False


async def _into_mg(mg: MgStockWriter, lines: list[Line], shops: Shops, res: Result) -> None:
    boot = await mg.boot()
    res.stop, res.stop_names = stop_reason(boot, shops, await sap_warehouses())
    if res.stop:
        res.status = "stopped"
        return
    lines = await _settle(mg, lines, res)
    cards = await sap_cards(x.item for x in lines)
    shop_ids = {str(s["name"]).strip().lower(): (str(s["id"]), str(s["name"]).strip()) for s in boot["shops"]}
    made = 0
    for shop_key, whs in shops.items():
        docs: dict[tuple[str, int, str], list[Line]] = defaultdict(list)
        for x in lines:
            if x.whs in whs:
                docs[(*x.doc, x.whs)].append(x)
        if not docs:
            continue
        shop_id, shop_name = shop_ids[shop_key]
        catalog = Catalog(await mg.shop_catalog(shop_id))
        for group in docs.values():
            if made >= DOCS_PER_RUN:
                return
            made += await _one_document(mg, group, shop_id, shop_name, catalog, cards, res)


async def _one_document(mg: MgStockWriter, group: list[Line], shop_id: str, shop_name: str, catalog: Catalog,
                        cards: dict[str, dict[str, Any]], res: Result) -> int:
    """One SAP document's lines for one shop → one finished MG import. Lines that can't go in yet are held, the rest go."""
    qty: dict[str, float] = defaultdict(float)
    ready: list[Line] = []
    inactive: list[str] = []
    for x in group:
        card = cards.get(x.item)
        if card is None:
            await _hold([x], "no_card", res)
            continue
        product, why = catalog.find(card)
        if why is None and product is None and not card["sold"]:
            why = "not_for_sale"
        if product is not None and not product.get("archived") and not product.get("retail"):
            why = "no_price"  # on sale in the other shop, priced 0 here
        if why:
            await _hold([x], why, res)
            continue
        if product is None:
            try:
                pid = await mg.add_product(name=card["name"], sku=card["code"], barcode=card["barcode"])
            except MgRefused as exc:
                await _hold([x], "mg_refused", res, str(exc))
                continue
            product = {"id": pid, "name": card["name"], "sku": card["code"], "barcode": card["barcode"], "type": "product",
                       "archived": 1, "retail": 0}
            catalog.add(product)
        if product.get("archived") and product["name"] not in inactive:
            inactive.append(product["name"])
        qty[str(product["id"])] += x.qty
        ready.append(x)
    if not ready:
        return 0
    ref = reference(ready[0], await _next_number(ready[0]))
    await _mark(ready, "sending", ref=ref)  # committed before MG is called
    try:
        doc = await mg.add_import(shop_id=shop_id, comment=comment(ready[0], ref),
                                  items=[{"product_id": p, "qty": round(q, 3)} for p, q in qty.items()])
    except MgRefused as exc:  # nothing was saved
        await _hold(ready, "mg_refused", res, str(exc))
        return 1
    if not await _finish(mg, doc, ready, ref, res):
        return 1
    await _mark(ready, "sent", ref=ref, mg_doc=doc)
    res.docs.append((shop_name, ready[0].kind, ready[0].num, len(ready)))
    res.inactive += [n for n in inactive if n not in res.inactive]
    return 1


async def tick() -> None:
    """The API loop's round (5 min), each division by itself."""
    await division.each(_tick, lambda d, exc: log.error("SAP → MG goods failed ({}): {}", d.key, type(exc).__name__))


async def _tick() -> None:
    """The admin is told only what needs a person, once."""
    run_id = uuid.uuid4()
    res = await run(run_id)
    text = notice(res)
    if text:
        from integrations.org_bot.admin import tell_admin

        await tell_admin(division.now().message(text), run_id)


# ---------------------------------------------------------------------------------------------------- Admin Bot /mgkirim

def _names(names: list[str], limit: int = 8) -> str:
    more = f" ва яна {len(names) - limit}" if len(names) > limit else ""
    return ", ".join(escape(n) for n in names[:limit]) + more


def _stop_line(stop: str, names: list[str]) -> str:
    return f"⛔ {STOPS.get(stop, stop)}" + (f": {_names(names)}" if names else "")


PRICE_HINT = "MG → Каталог → «Nofaol»: нарх қўйиб, архивдан чиқаринг"


def notice(res: Result) -> str | None:
    """What a person has to do after a run; None = nothing."""
    parts = []
    if res.stop:
        parts.append(_stop_line(res.stop, res.stop_names))
    if res.inactive:
        parts.append(f"Нархи йўқ ёки нофаол — кассада кўринмайди ({len(res.inactive)}): {_names(res.inactive)}\n{PRICE_HINT}.")
    parts += [f"Ўтмади — {HOLDS[reason]}: {_names(names)}" for reason, names in res.held.items() if names]
    if res.cancelled:
        parts.append(f"SAP'да бекор қилинди, MG'да эса турибди: {_names(res.cancelled)} — MG'да ҳисобдан чиқаринг.")
    if not parts:
        return None
    if res.docs:
        parts.insert(0, "Кирди: " + "; ".join(f"{escape(shop)} — SAP {KIND_WORDS[k]} №{num or '?'} ({n} қатор)"
                                              for shop, k, num, n in res.docs[:8]))
    return "📦 <b>SAP → MG: товар кирими</b>\n" + "\n".join(parts)


async def check(client: Callable[[], MgStockWriter] = MgStockWriter) -> tuple[str | None, list[str], list[str]]:
    """(why MG can't take goods now or None, names, products with stock but no price)."""
    shops = parse_warehouses(division.now().warehouses)
    try:
        async with client() as mg:
            boot = await mg.boot()
            stop, names = stop_reason(boot, shops, await sap_warehouses())
            if stop:
                return stop, names, []
            shop_ids = [str(s["id"]) for s in boot["shops"] if str(s["name"]).strip().lower() in shops]
            no_price: list[str] = []
            for shop_id in shop_ids:
                for p in await mg.shop_catalog(shop_id):
                    if (p.get("qty") or 0) > 0 and not p.get("retail") and p["name"] not in no_price:
                        no_price.append(p["name"])
            return None, [], no_price
    except MgShopError as exc:
        return "unreachable", [str(exc)], []


async def counts(warehouses: list[str]) -> dict[str, Any]:
    """For /mgkirim: what went in, what is held, what the last 30 days would have been."""
    from integrations.common.db import fetch_all, fetch_one
    from integrations.common.timeutil import today_local

    sent = await fetch_one("SELECT count(DISTINCT ref) AS docs, count(*) AS lines, max(updated_at) AS last FROM mg_stock_in "
                           "WHERE state = 'sent'")
    held = await fetch_all(
        "SELECT i.reason, count(*) AS n, array_agg(DISTINCT m.item_name) AS names FROM mg_stock_in i JOIN stock_moves m "
        "ON (i.kind, i.doc_entry, i.line_num) = (m.kind, m.doc_entry, m.line_num) "
        "WHERE (i.state = 'held' OR i.reason = 'draft_left') AND NOT m.cancelled "
        "GROUP BY 1 ORDER BY 2 DESC")
    month = await fetch_one(
        "SELECT count(DISTINCT (kind, doc_entry)) AS docs, count(*) AS lines FROM stock_moves WHERE kind = ANY(%s) "
        "AND to_whs = ANY(%s) AND NOT coalesce(from_whs = ANY(%s) AND kind = 'transfer', false) AND NOT cancelled "
        "AND doc_date > %s", (list(KINDS), warehouses, warehouses, today_local() - timedelta(days=30)))
    return {"sent": sent, "held": held, "month": month}


def overview(sw: dict[str, Any] | None, shops: Shops, push_at: datetime | None, c: dict[str, Any],
             checked: tuple[str | None, list[str], list[str]]) -> str:
    from integrations.common.timeutil import to_local

    stamp = lambda at: f"{to_local(at):%d.%m %H:%M}" if at else "—"  # noqa: E731
    on = bool(sw and sw["enabled"])
    lines = ["📦 <b>SAP → MG: товар кирими</b>",
             f"Ҳолат: ▶️ Ёқилган ({stamp(sw['started_at'])} дан кейинги ҳужжатлар)" if on else "Ҳолат: ⏸ Ўчиқ",
             "Дўконлар: " + "; ".join(f"{escape(name.title())} ← {escape(', '.join(whs))}" for name, whs in shops.items()),
             f"SAP маълумоти охирги марта келган: {stamp(push_at)}"]
    stop, names, no_price = checked
    lines.append(_stop_line(stop, names) if stop else "✅ MG уланди, ҳуқуқлар ва дўконлар жойида")
    if new := not_opened(shops, sw):
        lines.append(f"🆕 Созламага қўшилган, қолдиғи MG'да ҳали йўқ омбор: {_names(new)}. 📥 ни босинг: шундан кейин уларнинг товари ҳам кўринади")
    if sw:
        lines.append(f"MG'га кирди: {c['sent']['docs']} ҳужжат, {c['sent']['lines']} қатор · охиргиси {stamp(c['sent']['last'])}")
    else:
        lines.append(f"Охирги 30 кунда SAP'да шу дўконларга {c['month']['docs']} ҳужжат, {c['month']['lines']} қатор кирган. "
                     "Ёқилса, фақат шундан кейинги янгилари MG'га ўтади — ҳозирги қолдиқ MG'да аввал бўлиши керак (📥).")
    for r in c["held"]:
        lines.append(f"• Ўтмади — {HOLDS.get(r['reason'], r['reason'])}: {r['n']} — {_names([n or '?' for n in r['names']])}")
    if no_price:
        lines.append(f"• Қолдиғи бор, нархи йўқ ({len(no_price)}): {_names(no_price)}\n  {PRICE_HINT}.")
    lines.append("\nSAP'га ҳеч нарса ёзилмайди.")
    return "\n".join(lines)


def buttons(sw: dict[str, Any] | None, new: list[str] | None = None) -> dict[str, Any]:
    """``new``: warehouses added to the setting while this is on."""
    def b(text: str, target: str) -> dict[str, str]:
        return {"text": text, "callback_data": f"{SWITCH_PREFIX}:{target}"}

    if sw and sw["enabled"]:
        added = [[b(f"📥 Янги омбор қолдиғини киритиш ({len(new)})", "open")]] if new else []
        return {"inline_keyboard": added + [[b("🔁 Ҳозир текшириш", "now"), b("⏸ Тўхтатиш", "off")]]}
    opening = [b("📥 Бошланғич қолдиқни киритиш", "open")]  # opening.py: SAP's stock + BILLZ's prices, then ▶️
    if sw:
        return {"inline_keyboard": [[b("▶️ Давом этиш", "on")], [b("🔄 Шу пайтдан бошлаш", "new")], opening]}
    return {"inline_keyboard": [opening, [b("▶️ Қолдиқсиз, шу пайтдан ёқиш", "new")]]}


REFUSED = {
    "stale_push": f"SAP маълумоти {PUSH_MAX_AGE_HOURS} соатдан эски. Аввал SAP push ишласин.",
    "never_started": "Ҳали бир марта ҳам ёқилмаган.",
}


async def screen() -> tuple[str, dict[str, Any]]:
    """/mgkirim's text and buttons."""
    from integrations.mg_shop.client import configured

    shops = parse_warehouses(division.now().warehouses)
    if not configured() or not shops:
        return ("📦 SAP → MG: уланмаган. Render'да MG_SHOP_URL, MG_SHOP_LOGIN, MG_SHOP_PASSWORD ва MG_SAP_WAREHOUSES керак "
                "(масалан «Abay=G.A._01,G.A._02;Minor=05»). MG фойдаланувчисининг ҳуқуқлари: "
                + ", ".join(f"«{x}»" for x in RIGHTS.values()) + "."), {"inline_keyboard": []}
    sw = await switch()
    text, keyboard = overview(sw, shops, await last_push(), await counts(all_warehouses(shops)), await check()), buttons(sw, not_opened(shops, sw))
    if division.now().price_list is None:
        return text, keyboard
    from integrations.common.db import fetch_one  # Primus: SAP's prices too (prices.py, 2026-12-24)
    from integrations.mg_shop import prices

    own, office = await prices.switch(), await fetch_one("SELECT program FROM mg_gate_switch")
    head, _, tail = text.rpartition("\n\n")
    return (f"{head}\n\n{prices.line(own, office and office['program'])}\n\n{tail}",
            {"inline_keyboard": keyboard["inline_keyboard"] + [prices.buttons(own, SWITCH_PREFIX)]})
