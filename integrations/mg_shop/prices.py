"""SAP's price list → MG's selling prices, for a division BILLZ doesn't know: Primus (2026-12-24, the owner; spec 42).

«None of the price are coming to the mg from primus, and it's all in inactive»; «Kapitalbankdan olish kerak, oʻzgargan vaqti oʻzgarishi
kerak»; «Primusga yevroda ham kiritilarkan».

**From where.** SAP's price list «Розничный» (№1): dollars, euros, so'm. Render can't reach SAP, so the office program (9 and later) reads
the list when our server asks, every ``READ_HOURS``, and sends it here. SAP is only read.

**What it becomes.** price × Kapitalbank's rate (``rates.py``), whole so'm, no tax added (the owner: there is none on it). MG's price
follows the bank within half an hour and SAP's list within about ``READ_HOURS`` (💲 «now»: a few minutes). That price is what a sale takes to SAP.

**Whose price it is.** Only a price that is empty or that we put there ourselves is ever changed: one a person typed into MG stays theirs.

**Active.** A card our goods-in made is inactive because it had no price. Once MG itself shows the right price for it, it is made active,
once: a card a person puts away later stays away. Goods SAP has no price for are left alone (79 on 24.12: «hozircha teginmay tur»).

Off until 💲 on Admin Bot ``/mgkirim_primus``. IT sees counts and the bank's rate, no prices.
"""

from __future__ import annotations

import json
import math
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from html import escape
from typing import Any, Callable

from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import division, rates
from integrations.mg_shop.client import MgShopError
from integrations.mg_shop.sap_drafts import all_warehouses, parse_warehouses
from integrations.mg_shop.writer import MgStockWriter

log = setup_logging("mg_prices")

AGENT = "mg-prices"
PROGRAM = 9             # office programs older than this can't read SAP's price list
READ_HOURS = 3
ASK_MINUTES = 15        # a list asked for and not come: asked again after this
EVERY = 1800.0          # the bank's rate and MG's cards are looked at this often
ROWS_MAX = 5000
CHUNK = 500             # prices in one call to MG
LOOKED = division.Own(float)


@dataclass
class Result:
    status: str = "ok"      # ok / off / busy / no_list / stopped
    stop: str = ""          # why nothing could be done, in words
    changed: int = 0        # prices put into MG now
    opened: int = 0         # cards made active now
    priced: int = 0         # goods in MG with SAP's price
    empty: int = 0          # in MG, no price in SAP: left alone
    own: int = 0            # a person's own price in MG: left alone
    foreign: int = 0        # SAP's price is in a currency we have no rate for


def offered() -> bool:
    return division.now().price_list is not None


async def switch() -> dict[str, Any] | None:
    from integrations.common.db import fetch_one

    return await fetch_one("SELECT enabled, set_by, set_at, asked_at, read_at, rates, stop, counts, done_at FROM mg_price_switch")


async def set_switch(on: bool, by: str, run_id: uuid.UUID) -> None:
    from integrations.common.db import execute, log_action

    await execute("INSERT INTO mg_price_switch (id, enabled, set_by) VALUES (TRUE, %s, %s) ON CONFLICT (id) DO UPDATE SET "
                  "enabled = EXCLUDED.enabled, set_by = EXCLUDED.set_by, set_at = now(), asked_at = NULL", (on, by))
    LOOKED.here = 0.0
    await log_action(agent=AGENT, action="switch_on" if on else "switch_off", target_system="postgres", status="success", run_id=run_id,
                     mode="write", payload={})


async def again() -> None:
    """💲 «now»: SAP's list is read once more as well."""
    from integrations.common.db import execute

    await execute("UPDATE mg_price_switch SET asked_at = NULL")


# ------------------------------------------------------------------------------------------------ SAP's list, from the office program

async def wanted(program: int) -> dict[str, Any] | None:
    """What the office program should read now, or None. Asked for once in ``READ_HOURS``; an answer that never came, sooner."""
    from integrations.common.db import fetch_one

    d = division.now()
    if program < PROGRAM or not offered():
        return None
    row = await fetch_one(
        "UPDATE mg_price_switch SET asked_at = now() WHERE enabled AND (asked_at IS NULL OR (asked_at < now() - make_interval(mins => %s) "
        "AND (read_at IS NULL OR read_at < now() - make_interval(hours => %s)))) RETURNING TRUE AS ask", (ASK_MINUTES, READ_HOURS))
    return {"division": d.key, "list": d.price_list, "places": all_warehouses(parse_warehouses(d.warehouses))} if row else None


def good(row: Any) -> bool:
    return (isinstance(row, list) and len(row) == 3 and isinstance(row[0], str) and 0 < len(row[0].strip()) <= 50
            and (row[1] is None or (isinstance(row[1], (int, float)) and not isinstance(row[1], bool) and math.isfinite(row[1])
                                    and 0 <= row[1] < 1e12))
            and isinstance(row[2], str) and len(row[2]) <= 10)


async def take(body: Any) -> dict[str, Any]:
    """The list as the program read it: ``{division, list, rows: [[item code, price, currency], …]}``."""
    from integrations.common.db import connection, log_action

    found = [d for d in division.ALL if isinstance(body, dict) and d.key == body.get("division") and d.price_list is not None]
    rows = body.get("rows") if isinstance(body, dict) else None
    if (not found or body.get("list") != found[0].price_list or not isinstance(rows, list) or not 0 < len(rows) <= ROWS_MAX
            or not all(good(r) for r in rows)):
        return {"ok": False, "error": "bad price list"}
    clean = {str(code).strip(): (price or None, str(cur).strip().upper()) for code, price, cur in rows}
    with division.use(found[0]):
        async with connection() as conn:
            async with conn.cursor() as cur_:
                await cur_.executemany(
                    "INSERT INTO mg_price (code, price, currency) VALUES (%s, %s, %s) ON CONFLICT (code) DO UPDATE SET "
                    "price = EXCLUDED.price, currency = EXCLUDED.currency, seen_at = now()", [(c, p, cur) for c, (p, cur) in clean.items()])
            await conn.execute("UPDATE mg_price_switch SET read_at = now()")
        LOOKED.here = 0.0  # the next round uses it
        await log_action(agent=AGENT, action="price_list_read", target_system="sap", status="success", run_id=uuid.uuid4(), mode="read",
                         payload={"items": len(clean), "priced": sum(p is not None for p, _ in clean.values())})
    return {"ok": True, "enabled": True, "docs": [], "finish": [], "waiting": 0, "places": []}


# ------------------------------------------------------------------------------------------------ → MG

def _ours(product: dict[str, Any], row: dict[str, Any]) -> bool:
    """The price in MG is empty or one we put there (also one whose answer got lost)."""
    return not product.get("retail") or int(product["retail"]) in (row["put"], row["trying"])


def plan(products: list[dict[str, Any]], rows: dict[str, dict[str, Any]], rate: rates.Rates, res: Result) -> list[tuple[dict[str, Any], str, int]]:
    """[(MG's product, SAP code, price it should have)] for every card whose price is ours to keep; the others are counted."""
    by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in products:
        if str(p.get("sku") or "").strip():
            by_sku[str(p["sku"]).strip().lower()].append(p)
    out = []
    for code, same in by_sku.items():
        row = rows.get(code)
        if row is None or len(same) != 1 or same[0].get("type", "product") != "product" or same[0].get("is_variative"):
            continue
        som = rate.price(float(row["price"]), row["currency"]) if row["price"] is not None else 0
        if row["price"] is None or som == 0:
            res.empty += 1
        elif som is None:
            res.foreign += 1
        elif not _ours(same[0], row) and int(same[0]["retail"]) != som:
            res.own += 1
        else:
            res.priced += 1
            out.append((same[0], row["code"], som))
    return out


async def run(run_id: uuid.UUID, *, client: Callable[[], MgStockWriter] = MgStockWriter,
              rate_of: Callable[[str], Any] = rates.kapitalbank) -> Result:
    """The prices MG should have now, put there; then the cards that waited for one are made active."""
    from integrations.common.db import audited, connection, execute
    from integrations.mg_shop.client import configured
    from integrations.mg_shop.stock_in import LOCK_KEY

    sw = await switch() if offered() else None
    if not sw or not sw["enabled"]:
        return Result("off")
    if not sw["read_at"] or not configured():
        return Result("no_list")
    async with connection() as conn:  # the lock of the goods coming in: one of them at a time works on MG's cards
        if not (await (await conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK_KEY + division.now().lock,))).fetchone())["ok"]:
            return Result("busy")
        async with audited(agent=AGENT, action="prices_into_mg", target_system="mg", run_id=run_id, target_ref="products", mode="write",
                           payload={}) as ctx:
            res, used = Result(), None
            try:
                used = await rate_of(division.now().rate)
                async with client() as mg:
                    await _into_mg(mg, used, res)
            except (rates.RateError, MgShopError) as exc:
                res.status, res.stop = "stopped", str(exc)[:200]
                log.warning("mg prices: {}", exc)
            ctx["payload"].update(changed=res.changed, opened=res.opened, priced=res.priced, left_empty=res.empty, own=res.own, stopped=bool(res.stop))
    counts = {k: getattr(res, k) for k in ("priced", "empty", "own", "foreign")}
    if res.stop:
        await execute("UPDATE mg_price_switch SET stop = %s", (res.stop,))
    else:
        await execute("UPDATE mg_price_switch SET stop = NULL, counts = %s::jsonb, rates = %s::jsonb, done_at = now()",
                      (json.dumps(counts), json.dumps({**used.som, "at": used.at, "side": used.side})))
    return res


async def _into_mg(mg: MgStockWriter, rate: rates.Rates, res: Result) -> None:
    from integrations.common.db import execute, fetch_all

    shops = parse_warehouses(division.now().warehouses)
    rows = {str(r["code"]).lower(): r for r in await fetch_all("SELECT code, price::float8 AS price, currency, put, trying, opened FROM mg_price")}
    boot = await mg.boot()
    for shop in [s for s in boot["shops"] if str(s["name"]).strip().lower() in shops]:
        shop_id, here = str(shop["id"]), Result()
        todo = plan(await mg.shop_catalog(shop_id), rows, rate, here)
        res.priced, res.empty, res.own, res.foreign = (max(getattr(res, k), getattr(here, k)) for k in ("priced", "empty", "own", "foreign"))
        change = [x for x in todo if int(x[0].get("retail") or 0) != x[2]]
        for i in range(0, len(change), CHUNK):
            part = change[i:i + CHUNK]
            codes, soms = [c for _, c, _ in part], [s for _, _, s in part]
            # Written down before MG is called: a price whose answer got lost is still known as ours.
            await execute("UPDATE mg_price p SET trying = x.som FROM unnest(%s::text[], %s::bigint[]) AS x(code, som) WHERE p.code = x.code",
                          (codes, soms))
            answer = await mg.add_cards(shop_id, [{"name": p["name"], "sku": p["sku"], "barcode": p.get("barcode") or "", "retail": som}
                                                  for p, _, som in part])
            if answer.get("created"):  # each was in MG a moment ago
                log.error("mg prices: MG made {} new card(s) out of prices", answer["created"])
            res.changed += len(part)
        # What MG shows now is what counts: written down as ours, and only a card with that very price is made active.
        now_ = {str(p["id"]): p for p in await mg.shop_catalog(shop_id)} if change else {str(p["id"]): p for p, _, _ in todo}
        kept = [(p, c, som) for p, c, som in todo if int((now_.get(str(p["id"])) or {}).get("retail") or 0) == som]
        if len(kept) < len(todo):
            log.warning("mg prices: {} price(s) not in MG after the call", len(todo) - len(kept))
        await execute("UPDATE mg_price p SET put = x.som, put_at = now() FROM unnest(%s::text[], %s::bigint[]) AS x(code, som) "
                      "WHERE p.code = x.code AND p.put IS DISTINCT FROM x.som", ([c for _, c, _ in kept], [s for _, _, s in kept]))
        shut = [(str(p["id"]), c) for p, c, _ in kept if now_[str(p["id"])].get("archived") and not rows[c.lower()]["opened"]]
        for i in range(0, len(shut), CHUNK):
            await mg.activate([pid for pid, _ in shut[i:i + CHUNK]])
            res.opened += len(shut[i:i + CHUNK])
        await execute("UPDATE mg_price SET opened = TRUE WHERE code = ANY(%s) AND NOT opened", ([c for _, c, _ in kept],))


async def tick() -> None:
    """The API loop's round (5 min), each division by itself."""
    await division.each(_tick, lambda d, exc: log.error("MG prices failed ({}): {}", d.key, type(exc).__name__))


async def _tick() -> None:
    """The admin hears of it when goods became active, and once when it stops."""
    if not offered() or (LOOKED.here and time.monotonic() - LOOKED.here < EVERY):
        return
    before = await switch()
    if not before or not before["enabled"] or not before["read_at"]:
        return
    run_id = uuid.uuid4()
    res = await run(run_id)
    if res.status != "busy":
        LOOKED.here = time.monotonic()
    text = notice(res, before["stop"])
    if text:
        from integrations.org_bot.admin import tell_admin

        await tell_admin(division.now().message(text), run_id)


# ---------------------------------------------------------------------------------------------------- Admin Bot /mgkirim_primus

def notice(res: Result, told: str | None) -> str | None:
    if res.stop:
        return None if told else (f"💲 <b>MG нархлари янгиланмади</b>: {escape(res.stop)}.\nMG'даги нархлар ўзгармади. "
                                  "Ҳар ярим соатда қайта уринаман.")
    if not res.opened:
        return None
    return (f"💲 <b>SAP нархлари MG'га қўйилди</b>\nНархи қўйилиб, фаол бўлди: {res.opened} та товар, энди кассада кўринади."
            + (f"\nSAP'да нархи йўқ, нофаол турибди: {res.empty} та." if res.empty else ""))


def line(sw: dict[str, Any] | None, program: int | None) -> str:
    """The lines of /mgkirim_primus about prices."""
    from integrations.common.timeutil import now_utc, to_local

    if not sw or not sw["enabled"]:
        return "💲 Нархлар: ⏸ ўчиқ. Ёқилса, SAP'даги «Розничный» нархлари Kapitalbank курси билан сўмга ўтади, нархи бор товарлар фаол бўлади."
    stamp = lambda at: f"{to_local(at):%d.%m %H:%M}"  # noqa: E731
    out = ["💲 Нархлар: ▶️ ёқилган (SAP «Розничный»)"]
    if not sw["read_at"]:
        out.append("SAP нархлари кутилмоқда: офис дастури юборади (бир неча дақиқа)." if (program or 0) >= PROGRAM else
                   f"⚠️ Офис дастури эски ({program or '?'}). Янги mg-sales-gate.mjs ({PROGRAM}) ни mgmg-sap папкасига қўйиб, қайта ишга туширинг.")
        return "\n".join(out)
    out.append(f"SAP'дан ўқилган: {stamp(sw['read_at'])}")
    if now_utc() - sw["read_at"] > timedelta(hours=4 * READ_HOURS):
        out[-1] += " ⚠️ эски, офис дастури ишлаяптими?"
    if r := sw["rates"]:
        out.append(f"Kapitalbank ({rates.SIDES.get(r.get('side'), '')}, {r.get('at')}): " + ", ".join(
            f"1 {c} = {r[c]:,.0f} сўм".replace(",", " ") for c in rates.CURRENCIES if c in r))
    if c := sw["counts"]:
        out.append(f"Нархи SAP'дан: {c['priced']} та · SAP'да нархи йўқ: {c['empty']} та"
                   + (f" · нархи MG'да қўлда қўйилган, тегилмайди: {c['own']} та" if c.get("own") else "")
                   + (f" · валютаси бошқа: {c['foreign']} та" if c.get("foreign") else ""))
    if sw["stop"]:
        out.append(f"⛔ Ҳозир янгиланмаяпти: {escape(sw['stop'])}")
    return "\n".join(out)


def buttons(sw: dict[str, Any] | None, prefix: str) -> list[dict[str, str]]:
    if sw and sw["enabled"]:
        return [{"text": "💲 Нархларни ҳозир янгилаш", "callback_data": f"{prefix}:price_now"}, {"text": "⏸ Нархлар", "callback_data": f"{prefix}:price_off"}]
    return [{"text": "💲 SAP нархларини ёқиш", "callback_data": f"{prefix}:price_on"}]
