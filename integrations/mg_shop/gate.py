"""MG sales → SAP B1, as document DRAFTS (2026-12-22, the owner: «just build gate that enters sales to MG and it lands to
SAP»; spec 42). Admin Bot ``/mgsotuv``; off until ▶️.

    MG receipt → (this module) → ``mg_gate`` → the office program → SAP «Drafts»

It follows changes, not a timetable (the owner, 22.12): MG can't call us, so the office program asks every 20 seconds, each
question makes us look at MG's newest receipts (``look``, one light request), and only a new receipt sets anything going. The
API loop (5 min) does the rest: receipts that came in late, held ones again, what the admin must hear.

The owner, all along: «be careful because every entrance might cost, tax problem», «dont add any product there! it eats
tax». So what lands in SAP is a **draft** of the A/R invoice (or credit memo for a return): SAP's own documentation says a
draft posts nothing to stock or accounting. Accounting opens it, checks it, picks the serial numbers (MG has none, SAP
wants them for many watches) and presses Add — that, by a person, makes the document. Nothing in this module can add a real
document, a payment or a product; what comes after the draft, behind two switches of its own, is ``finish.py``.

Render can't reach SAP (office network), so ``scripts/mg-setup/mg-sales-gate.mjs`` runs on the office computer: it asks
``POST /webhooks/mg-gate`` for what waits, looks in SAP for the receipt number first (``NumAtCard`` = ``MG-<№>``), puts the
draft in and answers with SAP's number. An answer lost on the way is safe: the document is offered again after ten minutes
and SAP is searched before anything is sent.

Goods that come back (the owner, 22.12: «is it possible to remove or change the sale? when customer decides to buy cheaper or
wants to return»). A finished MG receipt can't be edited: a return or an exchange is a new receipt that names the old one. Not
one of the 549 sales documents SAP has sent us so far is a credit memo, so none is made without need:

  * the sale never left us → it is counted again without those goods; nothing left → nothing goes;
  * it is a draft in SAP → that draft (ours, still as we made it) is taken out, a new one follows with what the customer kept;
  * accounting has added it, or the return is in another month than the sale → the document stays, a draft credit memo follows;
  * a person changed, closed, removed or cancelled it in SAP → nothing is touched, the admin is told.

Only the office program sees SAP, so it decides which of these it is, at the moment it looks (``take_out``); until its answer
the return is ``linked``. Every change of a document already given to it makes a new ``version``: when an answer is about an
older one, it looks again.

States: held (something is missing: the reason, tried again every round) → waiting → sending → landed / failed (SAP said
no; 🔁 tries again); linked and void = a return on its way / nothing of it goes to SAP (also: paid by bank transfer). Only receipts made after ▶️. Admin Bot
sees counts, item names and SAP's words — never a sum.

Two divisions since 2026-12-24 (``division.py``): the same for Primus, on ``/mgsotuv_primus``, with switches and tables of its own. One office
program serves both; an answer to it holds the work of one of them, Garmin's first.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import escape
from typing import Any, Callable

import httpx

from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import division, finish, prices, sap_drafts
from integrations.mg_shop.client import MgShopClient, MgShopError, configured

log = setup_logging("mg_gate")

AGENT = "mg-sales-gate"
COMMANDS = ("/mgsotuv", "/мгсотув")
PRIMUS_COMMANDS = ("/mgsotuv_primus", "/мгсотув_примус")
SWITCH_PREFIX = "mgg"      # mgg:ask / new / on / off / retry / show (Primus: mggp, division.keys)
LOCK_KEY = 4_220_123       # + division.lock
WINDOW_DAYS = 14           # receipts are looked for this far back (an offline sale can come in days later)
READS_PER_RUN = 60         # receipts read one by one per round: MG is a small server that also serves the tills
TAKE = 5                   # documents given to the office program at once
RESEND_MINUTES = 10
MAX_TRIES = 5
LOOK_SECONDS = 15          # not more often, however many times the office program asks
SILENT_MINUTES = 45        # documents wait and the office program hasn't asked for this long → the admin is told once
OBJECT_CODES = {"invoice": "13", "credit_note": "14"}  # SAP: A/R invoice, A/R credit memo
REF = re.compile(r"^MGP?-\d{1,9}(-R)?$")  # of any division
PROGRAM = 2                # the office program that can take its own draft out of SAP; an older one gets only new documents
NOT_KNOWN_THERE = "⚠️ Офисдаги дастур эски бўлса, бу чекларни олмайди: янги mg-sales-gate.mjs ни (8-версия) қўйинг."
DIVISIONS_PROGRAM = 8      # ... that knows Primus's receipts (MGP-…); an older one gets Garmin's only
RESULTS = ("landed", "failed", "gone", "missing", "by_hand")
BANK = "bank"              # paid by bank transfer: accounting enters the whole receipt by hand (MG's «sap_by_hand», 23.12)
HANDS_OFF = ("missing", "by_hand")  # accounting dealt with this sale by hand: nothing about it is sent any more
NO_ANSWER = "бир неча марта уринилди, SAP'дан жавоб келмади"
OLD_PROGRAM = ("⚠️ Офисдаги дастур эски: қайтариш ва алмаштиришни SAP'да тузата олмайди. "
               "Янги mg-sales-gate.mjs ни эскисининг ўрнига қўйиб, қайта ишга туширинг")
COMMENT_MAX = 250          # SAP's «Remarks» holds 254

STOPS = {
    "not_configured": "Render'да MG_SHOP_URL, MG_SHOP_LOGIN, MG_SHOP_PASSWORD керак",
    "settings": "Render'да созлама етишмайди",
    "unreachable": "MG жавоб бермаяпти",
    "rights": "MG фойдаланувчисида ҳуқуқ етишмайди. MG → Settings → роль: «View all sales» белгилансин",
    "mg_sap_on": "MG'нинг ўз SAP юборувчиси ёқиқ: сотув SAP'га икки марта тушарди. Ўчирилсин",
    "no_shop": "MG'да бундай дўкон топилмади (MG_SAP_WAREHOUSES)",
    "whs_twice": "Бу SAP омбори Garmin дўконига ҳам ёзилган (MG_SAP_WAREHOUSES)",
    "number_twice": "Бу чек рақами SAP'га аввал юборилган, лекин MG'да бошқа чек. Улар юборилмади, қўлда текширилсин",
}


@dataclass
class Result:
    stop: str | None = None
    stop_names: list[str] = field(default_factory=list)
    waiting: int = 0
    held: int = 0


def missing_settings() -> list[str]:
    here, out = division.now(), []
    if not sap_drafts.parse_warehouses(here.warehouses):
        out.append(here.env("warehouses"))
    if not here.card_code:
        out.append(here.env("card_code"))
    return out


def _money(n: float) -> str:
    return f"{round(n):,}".replace(",", " ")


def _sums(receipt: dict[str, Any], sign: int) -> str:
    """Money taken (1) or given back (-1): «Uzcard 4 000 000, Cash 500 000»."""
    return ", ".join(f"{p.get('name')} {_money(abs(float(p['amount'])))}" for p in receipt.get("payments") or []
                     if float(p.get("amount") or 0) * sign > 0)


def remarks(receipt: dict[str, Any], base: str, about: str = "", goods: str = "sale") -> str:
    """What accounting needs beside the lines: how it was paid, and what MG knows that SAP has no field for."""
    parts = [base] + ([about] if about else [])
    if numbers := finish.serials(finish.note(receipt, goods)):  # what the seller scanned: accounting picks the same one if the draft is left to it
        parts.append("S/N " + ", ".join(numbers))
    if paid := _sums(receipt, 1):
        parts.append("тўлов: " + paid)
    if back := _sums(receipt, -1):
        parts.append("пул қайтарилди: " + back)
    if receipt.get("debt"):
        parts.append("қарзга")
    if int(receipt.get("gift") or 0):
        parts.append(f"совға карта {_money(float(receipt['gift']))}")
    if int(receipt.get("cashback_used") or 0):
        parts.append(f"кешбэк {_money(float(receipt['cashback_used']))}")
    if receipt.get("customer"):
        parts.append("MG'да харидор номи бор")
    return " · ".join(parts)[:COMMENT_MAX]


def sap_draft(d: sap_drafts.Draft, receipt: dict[str, Any], original: dict[str, Any] | None = None) -> dict[str, Any]:
    """The body for SAP's ``Drafts``. Nothing about VAT in it: that is accounting's work in SAP (the owner, 2026-12-22).
    ``original``: the receipt whose goods came back. An exchange holds only the difference in money, so its invoice says how
    the first receipt was paid too."""
    about = ""
    if original:
        about = f"№{original['number']} чекда" + ("н қайтди" if d.kind == "credit_note" else "ги товар ўрнига")
        if d.kind == "invoice" and (paid := _sums(original, 1)):
            about += f" (унда тўлов: {paid})"
    return {"DocObjectCode": OBJECT_CODES[d.kind], **d.payload, "Comments": remarks(receipt, str(d.payload["Comments"]), about, "return" if d.kind == "credit_note" else "sale")}


def came_back(receipt: dict[str, Any]) -> dict[str, Any]:
    """A return's goods as MG has them, and the words about it for the document they are taken out of."""
    exchange, paid = any(i.get("kind") == "sale" for i in receipt["items"]), _sums(receipt, -1)
    note = f"№{receipt['number']} чекда бир қисми " + ("алмаштирилди" if exchange else "қайтарилди" + (f", пул: {paid}" if paid else ""))
    return {"items": [{"product_id": str(i["product_id"]), "qty": float(i["qty"]), "total": int(i["total"])}
                      for i in receipt["items"] if i.get("kind") == "return"], "note": note}


def kept(receipt: dict[str, Any], returns: list[dict[str, Any]]) -> dict[str, Any]:
    """The receipt with only the goods the customer kept; ``returns`` = the ``came_back`` of what is taken out of it."""
    if not returns:
        return receipt
    left: dict[str, dict[str, Any]] = {}
    for i in receipt["items"]:
        if i.get("kind") == "sale":
            one = left.setdefault(str(i["product_id"]), {**i, "qty": 0.0, "total": 0})
            one["qty"], one["total"] = one["qty"] + float(i["qty"]), one["total"] + int(i["total"])
    for b in (i for r in returns for i in r["items"]):
        if one := left.get(b["product_id"]):
            one["qty"], one["total"] = one["qty"] - b["qty"], one["total"] - b["total"]
    return {**receipt, "items": [i for i in left.values() if round(i["qty"], 3) > 0] + [i for i in receipt["items"] if i.get("kind") != "sale"]}


def _with_note(comments: str, note: str) -> str:
    return f"{comments[:COMMENT_MAX - len(note) - 3]} · {note}"


# ------------------------------------------------------------------------------------------------ MG → mg_gate (API loop)

async def switch() -> dict[str, Any] | None:
    from integrations.common.db import fetch_one

    return await fetch_one("SELECT enabled, started_at, seen_at, stop, stop_names, silent_told, program, numbers, pay_from, pay_checked, "
                           "real_from, real_checked, batch_from, batch_checked, serial_from, serial_checked, back_from, back_checked, swap_checked, back_names FROM mg_gate_switch")


async def _stop_reason(mg: MgShopClient) -> tuple[str | None, list[str]]:
    boot = await mg.boot()
    if boot.get("sap") is not False:
        return "mg_sap_on", []
    user = boot.get("user") or {}
    if not user.get("is_owner") and "sales.history" not in (user.get("permissions") or []):
        return "rights", []
    names = {str(s["name"]).strip().lower() for s in boot["shops"]}
    shops = sap_drafts.parse_warehouses(division.now().warehouses)
    if both := division.now().also_garmins(sap_drafts.all_warehouses(shops)):
        return "whs_twice", both
    lost = [s for s in shops if s not in names]
    return ("no_shop", lost) if lost else (None, [])


async def check(client: Callable[[], MgShopClient] = MgShopClient) -> tuple[str | None, list[str]]:
    """Why sales can't be taken now (a STOPS key, names), or (None, [])."""
    if not configured():
        return "not_configured", []
    if missing := missing_settings():
        return "settings", missing
    try:
        async with client() as mg:
            return await _stop_reason(mg)
    except (MgShopError, httpx.HTTPError) as exc:
        return "unreachable", [type(exc).__name__ if isinstance(exc, httpx.HTTPError) else str(exc)]


class OneSignIn:
    """The same MG session for every look: asking every 20 seconds must not mean signing in every 20 seconds. Used under
    ``LOCK_KEY``, so by one round at a time. After any error the next round signs in again."""

    mg = division.Own(lambda: None)

    async def __aenter__(self) -> MgShopClient:
        if self.mg.here is None:
            mg = MgShopClient()
            await mg.__aenter__()
            self.mg.here = mg
        return self.mg.here

    async def __aexit__(self, exc_type: Any, *exc: Any) -> None:
        if exc_type is not None and self.mg.here is not None:
            mg, self.mg.here = self.mg.here, None
            await mg.__aexit__(None, None, None)


async def collect(client: Callable[[], Any] = OneSignIn, newest_only: bool = False) -> Result:
    """New MG receipts → ``mg_gate``. A receipt already waiting, sent or refused by SAP is left alone; held ones are built
    again (the item may be in SAP now). ``newest_only``: the quick look — today's and yesterday's new receipts, no held ones."""
    from integrations.common.db import connection, fetch_all
    from integrations.common.timeutil import today_local

    sw = await switch()
    if not sw or not sw["enabled"]:
        return Result("off")
    async with connection() as conn:
        row = await (await conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK_KEY + division.now().lock,))).fetchone()
        if not row["ok"]:
            return Result("busy")
        if not configured():
            return Result("not_configured")
        if missing := missing_settings():
            return Result("settings", missing)
        try:
            async with client() as mg:
                if not newest_only:
                    stop, names = await _stop_reason(mg)
                    if stop:
                        return Result(stop, names)
                today = today_local()
                oldest = (await fetch_all("SELECT min(day) AS day FROM mg_gate WHERE state = 'held'"))[0]["day"]
                day_from = max(sap_drafts.local_day(sw["started_at"].isoformat()), today - timedelta(days=WINDOW_DAYS))
                day_from = max(day_from, today - timedelta(days=1)) if newest_only else min(day_from, oldest or day_from)
                rows = await fetch_all("SELECT receipt_id, bool_or(state = 'held') AS held FROM mg_gate GROUP BY 1")
                held = {r["receipt_id"] for r in rows if r["held"]}
                done = {r["receipt_id"] for r in rows} - held
                new = [r for r in reversed(await mg.receipt_list(day_from, today))
                       if str(r["id"]) not in done and (_at(r) >= sw["started_at"] or str(r["id"]) in held)]
                if newest_only:
                    new = [r for r in new if str(r["id"]) not in held]
                if not new:
                    return Result()
                if newest_only:  # before anything is taken: MG's own SAP sending must be off
                    stop, names = await _stop_reason(mg)
                    if stop:
                        return Result(stop, names)
                mapping = await sap_drafts.load_mapping()
                products = {str(p["id"]): p for p in await mg.catalog()}
                res, read, known = Result(), [], done | held
                for r in new[:READS_PER_RUN]:  # everything is read first: a sale and its return then follow each other at once
                    receipt = await mg.receipt(str(r["id"]))
                    back = receipt.get("parent_id") and any(i.get("kind") == "return" for i in receipt["items"])
                    original = await mg.receipt(str(receipt["parent_id"])) if back else None
                    if newest_only and original and str(original["id"]) not in known and _at(original) >= sw["started_at"]:
                        continue  # an offline sale that came in late and is returned already: the full round takes both, in order
                    known.add(str(receipt["id"]))
                    read.append((receipt, original))
                for receipt, original in read:
                    await _keep(receipt, original, products, mapping, res)
                if len(new) > READS_PER_RUN:
                    log.info("mg gate: {} receipts left for the next round", len(new) - READS_PER_RUN)
                return res
        except (MgShopError, httpx.HTTPError) as exc:
            return Result("unreachable", [type(exc).__name__ if isinstance(exc, httpx.HTTPError) else str(exc)])


_LAST_LOOK = division.Own(float)


async def look() -> None:
    """The office program asked: is there a new receipt in MG? Whatever goes wrong here, the 5-minute round repeats and says."""
    if time.monotonic() - _LAST_LOOK.here < LOOK_SECONDS:
        return
    _LAST_LOOK.here = time.monotonic()
    try:
        await collect(newest_only=True)
    except Exception as exc:  # noqa: BLE001 — the documents already waiting must still go out
        log.warning("mg gate look failed: {}", type(exc).__name__)


def _at(receipt: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(receipt["at"]).replace("Z", "+00:00"))


def for_accounting(kind: str, receipt: dict[str, Any], original: dict[str, Any] | None) -> bool:
    """MG: a receipt paid by bank transfer, fully or in part, is entered by accounting, and so is what comes back from it. Goods
    that come back from a sale we did send are ours to put right, however the money went back."""
    return bool((original if kind == "credit_note" and original else receipt).get("sap_by_hand"))


async def _keep(receipt: dict[str, Any], original: dict[str, Any] | None, products: dict[str, dict[str, Any]],
                mapping: sap_drafts.Mapping, res: Result) -> None:
    """One MG receipt → its documents: an invoice for what was sold; what came back (from ``original``) comes out of that
    sale's draft, or becomes a credit memo."""
    from integrations.common.db import connection

    async with connection() as conn:
        returns = await _taken(conn, f"{division.now().mark}-{receipt['number']}")  # a held sale is built again: without what came back since
        for d in sap_drafts.receipt_drafts(kept(receipt, returns), products, mapping):
            body = sap_draft(d, receipt, original)
            old = await _one(conn, "SELECT receipt_id, state FROM mg_gate WHERE ref = %s", body["NumAtCard"])
            if old and old["receipt_id"] != str(receipt["id"]):  # MG's numbers started again: never sent twice
                res.stop = "number_twice"
                res.stop_names.append(body["NumAtCard"])
            elif old and old["state"] != "held":
                continue
            elif for_accounting(d.kind, receipt, original):
                await _put(conn, receipt, d, body, "void", {}, res, error=BANK)
            elif d.kind == "invoice":
                for r in returns:
                    body["Comments"] = _with_note(body["Comments"], r["note"])
                await _put(conn, receipt, d, body, "held" if d.blocks else "waiting", d.blocks, res)
                await finish.plan(conn, body["NumAtCard"], receipt, returns)
            else:
                sale = await _one(conn, "SELECT * FROM mg_gate WHERE receipt_id = %s AND kind = 'invoice' FOR UPDATE",
                                  str(receipt.get("parent_id")))
                if sale:
                    body["DocumentLines"] = _same_warehouse(body["DocumentLines"], sale)
                if original and sale and sale["found_as"] != "Invoices" and f"{sale['day']:%Y-%m}" == f"{d.day:%Y-%m}":
                    await _take_out(conn, sale, original, receipt, d, body, products, mapping, res)
                else:
                    await _put(conn, receipt, d, body, "held" if d.blocks else "waiting", d.blocks, res)
                await finish.plan(conn, body["NumAtCard"], receipt, [], "back")


async def _one(conn: Any, sql: str, *args: Any) -> dict[str, Any] | None:
    return await (await conn.execute(sql, args)).fetchone()


def _same_warehouse(lines: list[dict[str, Any]], sale: dict[str, Any]) -> list[dict[str, Any]]:
    """Goods the customer keeps or brings back stay with the warehouse they were sold from, wherever SAP has that item now."""
    sold_from = {x["ItemCode"]: x["WarehouseCode"] for x in sale["sent"] or sale["body"]["DocumentLines"] if x.get("WarehouseCode")}
    return [{**x, "WarehouseCode": sold_from[x["ItemCode"]]} if x["ItemCode"] in sold_from else x for x in lines]


async def _taken(conn: Any, ref: str) -> list[dict[str, Any]]:
    """What has come out of this sale so far (returns that went as credit memos are not among them)."""
    rows = await (await conn.execute("SELECT came_back FROM mg_gate WHERE original = %s AND state IN ('linked', 'void') ORDER BY created_at",
                                     (ref,))).fetchall()
    return [r["came_back"] for r in rows]


async def _put(conn: Any, receipt: dict[str, Any], d: sap_drafts.Draft, body: dict[str, Any], state: str, blocks: dict[str, list[str]],
               res: Result, original: str | None = None, error: str | None = None) -> None:
    """A new row, or a held one again."""
    await conn.execute(
        "INSERT INTO mg_gate (ref, receipt_id, kind, day, shop, body, state, blocks, original, came_back, error) "
        "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s::jsonb, %s) ON CONFLICT (ref) DO UPDATE SET "
        "body = EXCLUDED.body, state = EXCLUDED.state, blocks = EXCLUDED.blocks, original = EXCLUDED.original, "
        "came_back = EXCLUDED.came_back, error = EXCLUDED.error, "
        "told = mg_gate.told AND mg_gate.blocks = EXCLUDED.blocks AND EXCLUDED.error IS NULL, updated_at = now() WHERE mg_gate.state = 'held'",
        (body["NumAtCard"], str(receipt["id"]), d.kind, d.day, d.shop, json.dumps(body, ensure_ascii=False), state,
         json.dumps(blocks, ensure_ascii=False), original,
         json.dumps(came_back(receipt), ensure_ascii=False) if d.kind == "credit_note" else None, error))
    if state == "held":
        res.held += 1
    elif state != "void":
        res.waiting += 1


async def _take_out(conn: Any, sale: dict[str, Any], original: dict[str, Any], receipt: dict[str, Any], d: sap_drafts.Draft,
                    body: dict[str, Any], products: dict[str, dict[str, Any]], mapping: sap_drafts.Mapping, res: Result) -> None:
    """The goods of a return come out of their sale, which is no real document yet as far as we know. ``body``: the credit memo,
    kept for the case that the office program finds a real one."""
    ref = sale["ref"]
    if sale["error"] in HANDS_OFF:
        return await _put(conn, receipt, d, body, "void", {}, res, ref, sale["error"])
    back = came_back(receipt)
    rest = next((x for x in sap_drafts.receipt_drafts(kept(original, [*await _taken(conn, ref), back]), products, mapping)
                 if x.kind == "invoice"), None)
    blocks = rest.blocks if rest else {}
    await finish.halt(conn, ref, rest is not None)
    if blocks and sale["handed"]:  # SAP has frozen an item the customer kept: the draft there stays as it is until that is solved
        return await _put(conn, receipt, d, body, "held", blocks, res, ref)
    new = json.dumps({**sale["body"], "DocumentLines": _same_warehouse(rest.payload["DocumentLines"], sale) if rest else [],
                      "Comments": _with_note(str(sale["body"]["Comments"]), back["note"])}, ensure_ascii=False)
    if sale["state"] == "sending":  # in the office program's hands at this moment: its answer decides, never two at work on one number
        await conn.execute("UPDATE mg_gate SET body = %s::jsonb, version = version + 1, take_out = TRUE WHERE ref = %s", (new, ref))
    elif sale["handed"]:  # SAP may have it: the office program looks
        await conn.execute("UPDATE mg_gate SET body = %s::jsonb, version = version + 1, take_out = TRUE, state = 'waiting', tries = 0, "
                           "error = NULL, told = FALSE, updated_at = now() WHERE ref = %s", (new, ref))
    else:
        await conn.execute("UPDATE mg_gate SET body = %s::jsonb, state = %s, blocks = %s::jsonb, updated_at = now() WHERE ref = %s",
                           (new, "void" if rest is None else "held" if blocks else "waiting", json.dumps(blocks, ensure_ascii=False), ref))
    await _put(conn, receipt, d, body, "linked" if sale["handed"] else "void", d.blocks, res, ref)


# ------------------------------------------------------------------------------- the office program (POST /webhooks/mg-gate)

async def exchange(body: dict[str, Any]) -> dict[str, Any]:
    """The office program's one call: what it did last time, and what to do next (nothing while the gate is off).

    One answer holds the work of one division: Primus's only when Garmin has none, and only for a program that knows its receipts. Whatever
    goes wrong with Primus never reaches Garmin's answer; an answer about a Primus sale that gets lost so is asked for again, like any other."""
    if body.get("prices"):  # SAP's price list, read by the program because our last answer asked for it (prices.py)
        return await prices.take(body["prices"])
    results, finished, program = body.get("results") or [], body.get("finished") or [], body.get("program") or 1
    if not isinstance(results, list) or len(results) > 50 or not isinstance(program, int):
        return {"ok": False, "error": "results must be a short list"}
    for r in results:
        if (not isinstance(r, dict) or not REF.match(str(r.get("ref") or "")) or r.get("state") not in RESULTS
                or not isinstance(r.get("version") or 1, int)):
            return {"ok": False, "error": "bad result"}
    if not isinstance(finished, list) or len(finished) > 50 or not all(finish.good(r) for r in finished):
        return {"ok": False, "error": "bad result"}
    mine = lambda d: {**body, "results": [r for r in results if d.owns(r["ref"])], "finished": [r for r in finished if d.owns(r["ref"])]}  # noqa: E731
    answer = await _exchange(mine(division.GARMIN), program, True)
    if program < DIVISIONS_PROGRAM and not any(division.PRIMUS.owns(r["ref"]) for r in [*results, *finished]):
        return answer
    answer["gates"] = {division.GARMIN.key: answer["enabled"]}
    with division.use(division.PRIMUS) as primus:
        try:
            other = await _exchange(mine(primus), program, not answer["docs"] and not answer["finish"])
            if body.get("take") and not (answer["docs"] or answer["finish"] or other["docs"] or other["finish"]):  # sales first
                answer["prices"] = await prices.wanted(program)
        except Exception as exc:  # noqa: BLE001
            log.error("mg gate: Primus's part failed: {}", type(exc).__name__)
            return answer
    return {"ok": True, "enabled": answer["enabled"] or other["enabled"], "gates": answer["gates"] | {primus.key: other["enabled"]},
            "docs": answer["docs"] or other["docs"], "finish": answer["finish"] or other["finish"], "waiting": answer["waiting"] + other["waiting"],
            **({"prices": answer["prices"]} if answer.get("prices") else {}),
            "places": sorted({*answer["places"], *other["places"]})}


async def _exchange(body: dict[str, Any], program: int, give: bool) -> dict[str, Any]:
    """One division's part. ``give`` = False: its answers are taken, but nothing new is handed out this time."""
    from integrations.common.db import connection, log_action

    results, finished, take = body["results"], body["finished"], give and bool(body.get("take"))
    if take:
        await look()
    async with connection() as conn:
        asks = bool(body.get("take"))  # numbers: this program can look batch and serial numbers up in SAP
        sw = await _one(conn, "UPDATE mg_gate_switch SET seen_at = now(), silent_told = FALSE, program = COALESCE(%s, program), "
                              "numbers = COALESCE(%s, numbers) RETURNING enabled, numbers",
                        min(program, 99) if asks else None, (program >= finish.NUMBERS_PROGRAM and body.get("numbers") is True) if asks else None)
        done = [x for x in [await _settle(conn, r) for r in results] if x]
        ended = [x for x in [await finish.settle(conn, r) for r in finished] if x]
        docs: list[dict[str, Any]] = []
        jobs: list[dict[str, Any]] = []
        if sw and sw["enabled"] and take:
            await conn.execute("UPDATE mg_gate SET state = 'failed', error = %s, told = FALSE, "
                               "updated_at = now() WHERE state = 'sending' AND tries >= %s "
                               "AND updated_at < now() - make_interval(mins => %s)", (NO_ANSWER, MAX_TRIES, RESEND_MINUTES))
            rows = await (await conn.execute(
                "UPDATE mg_gate SET state = 'sending', handed = TRUE, tries = tries + 1, updated_at = now(), "
                "sent = CASE WHEN take_out THEN sent ELSE body->'DocumentLines' END WHERE ref IN ("
                "SELECT ref FROM mg_gate WHERE (state = 'waiting' OR (state = 'sending' AND updated_at < now() - make_interval(mins => %s))) "
                "AND (%s OR NOT (take_out OR version > 1)) ORDER BY take_out DESC, day, created_at, ref LIMIT %s FOR UPDATE SKIP LOCKED) "
                "RETURNING ref, kind, body, version, take_out, in_sap AS known, sent",
                (RESEND_MINUTES, program >= PROGRAM, TAKE))).fetchall()
            docs = [dict(r) for r in rows]
            if not docs and program >= finish.PROGRAM:  # drafts first; under the lock taken on mg_gate_switch above
                try:
                    async with conn.transaction():  # whatever goes wrong here, the drafts go on
                        jobs = await finish.hand_out(conn, sw["numbers"], program)
                except Exception as exc:  # noqa: BLE001
                    log.error("mg gate: the next invoice / payment could not be chosen: {}", type(exc).__name__)
        left = await _one(conn, "SELECT count(*) AS n FROM mg_gate WHERE state = 'waiting'")
    for what, action in ((done, "sales_into_sap_drafts"), (ended, "invoices_and_payments")):
        if what:
            counts = {x: what.count(x) for x in sorted(set(what))}
            await log_action(agent=AGENT, action=action, target_system="sap", status="failure" if {"failed", "wrong"} & set(counts) else "success",
                             run_id=uuid.uuid4(), mode="write", payload=counts)
    return {"ok": True, "enabled": bool(sw and sw["enabled"]), "docs": docs, "finish": jobs, "waiting": left["n"],
            "places": sap_drafts.all_warehouses(sap_drafts.parse_warehouses(division.now().warehouses))}


def _only_moved(row: dict[str, Any]) -> bool:
    """The draft is to come out of SAP for its warehouse only: the goods are the same."""
    was, now = [sorted((x["ItemCode"], x["Quantity"]) for x in lines or []) for lines in (row["sent"], row["body"]["DocumentLines"])]
    return was == now


async def _settle(conn: Any, r: dict[str, Any]) -> str | None:
    """One answer of the office program → the row, and the returns waiting for it. None: nothing to note."""
    ref, state, version = str(r["ref"]), r["state"], r.get("version") or 1
    row = await _one(conn, "SELECT kind, body, sent, state, version, tries, take_out FROM mg_gate WHERE ref = %s FOR UPDATE", ref)
    if row is None or version > row["version"]:
        return None
    entry = int(r["doc_entry"]) if str(r.get("doc_entry") or "").isdigit() else None
    found = str(r.get("found_as") or "draft")[:20]
    # Goods came back while it was at work; or the rest of a sale was to go in, and a real document is there already (somebody
    # added the old draft just then): it looks again and compares.
    if (state in ("landed", "failed") and version < row["version"]) or (
            state == "landed" and found == "Invoices" and version > 1 and not row["take_out"]):
        await conn.execute("UPDATE mg_gate SET state = 'waiting', take_out = TRUE, handed = TRUE, in_sap = in_sap OR %s, tries = 0, "
                           "doc_entry = COALESCE(%s, doc_entry), updated_at = now() WHERE ref = %s", (state == "landed", entry, ref))
        return None
    if state in ("gone", *HANDS_OFF):  # what it found under this number; true for a newer version as well
        if not row["take_out"]:
            return None
        # It took the draft out itself the last time, and that answer got lost. But where only the warehouse was to change, the new draft would
        # become a real invoice by itself: if it was a person who deleted the old one, the sale may be in SAP by hand. That one is left to them.
        if state == "missing" and row["tries"] > 1 and not _only_moved(row):
            state = "gone"
    elif row["state"] not in (("sending",) if state == "failed" else ("sending", "waiting", "failed")):
        return None
    credit = False  # do the returns that waited for this answer need a credit memo?
    if state == "failed":
        await conn.execute("UPDATE mg_gate SET state = 'failed', error = %s, told = FALSE, updated_at = now() WHERE ref = %s",
                           (str(r.get("error") or "?")[:300], ref))
        return state
    if state == "landed":
        credit = row["take_out"] and found == "Invoices" and not r.get("same")  # accounting has added it: a real document is never touched
        await conn.execute("UPDATE mg_gate SET state = 'landed', take_out = FALSE, handed = TRUE, in_sap = TRUE, doc_entry = %s, found_as = %s, "
                           "sent = CASE WHEN %s THEN sent ELSE body->'DocumentLines' END, error = NULL, updated_at = now() WHERE ref = %s",
                           (entry, found, credit, ref))
    elif state == "gone":  # nothing of it is in SAP: what the customer kept goes in as a new draft
        await conn.execute("UPDATE mg_gate SET state = %s, take_out = FALSE, handed = FALSE, in_sap = FALSE, doc_entry = NULL, found_as = NULL, "
                           "tries = 0, error = NULL, updated_at = now() WHERE ref = %s", ("waiting" if row["body"]["DocumentLines"] else "void", ref))
    elif _only_moved(row):  # nothing came back, only the warehouse was to change (finish.py), and a person was faster: it stays as SAP has it
        await conn.execute("UPDATE mg_gate SET state = 'landed', take_out = FALSE, body = jsonb_set(body, '{DocumentLines}', sent), "
                           "updated_at = now() WHERE ref = %s", (ref,))
    else:  # a person dealt with it in SAP
        await conn.execute("UPDATE mg_gate SET state = %s, take_out = FALSE, error = %s, told = FALSE, updated_at = now() WHERE ref = %s",
                           ("landed" if state == "by_hand" else "void", state, ref))
    if row["kind"] == "invoice":
        await conn.execute("UPDATE mg_gate SET state = CASE WHEN NOT %s THEN 'void' WHEN blocks = '{}'::jsonb THEN 'waiting' ELSE 'held' END, "
                           "updated_at = now() WHERE original = %s AND state = 'linked'", (credit, ref))
        if credit:
            await finish.reopen(conn, ref)
    return state


# ------------------------------------------------------------------------------------------------------ Admin Bot /mgsotuv

def _names(names: list[str], limit: int = 8) -> str:
    more = f" ва яна {len(names) - limit}" if len(names) > limit else ""
    return ", ".join(escape(str(n)) for n in names[:limit]) + more


def _stop_line(stop: str, names: list[str]) -> str:
    return f"⛔ {STOPS.get(stop, stop)}" + (f": {_names(names)}" if names else "")


def problem_lines(rows: list[dict[str, Any]]) -> list[str]:
    """Held / refused documents → lines: receipt numbers, item names, SAP's words; no sums."""
    from integrations.org_bot.tone import mask_money

    held: dict[str, tuple[list[str], list[str]]] = {}
    out = []
    for r in rows:
        if r["state"] == "held":
            for code, names in (r["blocks"] or {}).items():
                refs, items = held.setdefault(code, ([], []))
                refs.append(r["ref"])
                items += [n for n in names if n not in items]
        elif r["error"] in HANDS_OFF:
            ref = r.get("original") or r["ref"]
            out.append(f"• {ref}: товар қайтди, лекин " + (
                "SAP'да уни кимдир қўлда ўзгартирган, ёпган ёки бекор қилган, шунинг учун тегилмади. Қайтган товарни бухгалтерия "
                "SAP'да ўзи чиқарсин" if r["error"] == "by_hand" else
                "SAP'да бу рақамли қоралама ҳам, ҳужжат ҳам йўқ (қўлда ўчирилган). Сотув қўлда киритилган бўлса, қайтаришни ҳам "
                "бухгалтерия қўлда киритсин"))
        elif r.get("take_out"):
            out.append(f"• {r['ref']}: товар қайтди ёки омбори ўзгарди, лекин SAP'даги эски қоралама ўчмади — {escape(mask_money(r['error'] or '?'))}. "
                       "Уни SAP'да қўлда ўчириб (Document Drafts), 🔁 босинг")
        else:
            out.append(f"• {r['ref']}: SAP қабул қилмади — {escape(mask_money(r['error'] or '?'))}")
    lines = [f"• Кутмоқда — {sap_drafts.BLOCKS.get(code, code)}: {_names(refs)}" + (f" ({_names(items)})" if items else "")
             for code, (refs, items) in held.items()]
    return lines + out[:10] + ([f"• … ва яна {len(out) - 10} та"] if len(out) > 10 else [])


async def tick() -> None:
    """The API loop's round (5 min), each division by itself."""
    await division.each(_tick, lambda d, exc: log.error("MG → SAP sales failed ({}): {}", d.key, type(exc).__name__))


async def _tick() -> None:
    """The admin hears only what needs a person, once."""
    from integrations.common.db import execute, fetch_all, fetch_one
    from integrations.common.timeutil import now_local
    from integrations.org_bot.admin import tell_admin

    res = await collect()
    if res.stop in ("off", "busy"):
        return
    run_id, parts = uuid.uuid4(), []
    sw = await switch()
    if (res.stop, res.stop_names) != (sw["stop"], sw["stop_names"]):
        await execute("UPDATE mg_gate_switch SET stop = %s, stop_names = %s", (res.stop, res.stop_names))
        if res.stop and res.stop != "unreachable":  # MG asleep for a round is no news; /mgsotuv shows it
            parts.append(_stop_line(res.stop, res.stop_names))
    rows = await fetch_all("UPDATE mg_gate SET told = TRUE WHERE NOT told AND (state IN ('held', 'failed') OR error = ANY(%s)) "
                           "RETURNING ref, state, blocks, error, take_out, original", (list(HANDS_OFF),))
    parts += problem_lines(sorted(rows, key=lambda r: r["ref"]))
    parts += await finish.unheard()
    await finish.forget()
    if sw["program"] < PROGRAM:
        rows = await fetch_all("UPDATE mg_gate SET told = TRUE WHERE NOT told AND state = 'waiting' AND (take_out OR version > 1) RETURNING ref")
        if rows:
            parts.append(f"{OLD_PROGRAM}. Кутмоқда: {_names([r['ref'] for r in rows])}")
    if 9 <= now_local().hour < 21 and not sw["silent_told"]:
        late = await fetch_one("SELECT count(*) AS n FROM mg_gate WHERE state IN ('waiting', 'sending') "
                               "AND updated_at < now() - make_interval(mins => %s)", (SILENT_MINUTES,))
        if late["n"] and (sw["seen_at"] is None or now_local() - sw["seen_at"] > timedelta(minutes=SILENT_MINUTES)):
            await execute("UPDATE mg_gate_switch SET silent_told = TRUE")
            parts.append(f"• Офис компьютеридаги дастур ишламаяпти: {late['n']} ҳужжат кутмоқда. mg-sales-gate.mjs ишга туширилсин.")
    if parts:
        await tell_admin(division.now().message("🧾 <b>MG → SAP: сотувлар</b>\n" + "\n".join(parts)), run_id)


ASK = ("🧾 <b>MG → SAP: сотувлар дарвозаси</b>\n"
       "Шу пайтдан кейинги ҳар бир MG чеки SAP'га <b>қоралама</b> (Draft) бўлиб тушади.\n\n"
       "• Қоралама қолдиқ ва бухгалтерияга таъсир қилмайди. Ҳақиқий ҳужжатни бухгалтер SAP'да ўзи текшириб, Add босиб киритади.\n"
       "• ҚҚС (НДС) бўйича ҳеч нарса қўйилмайди: уни бухгалтерия SAP'да ўзи қилади.\n"
       "• Товар, нарх, тўлов ҳужжати қўшилмайди. SAP'да йўқ товар сотилса, чек кутиб туради.\n"
       "• Товар қайтса ёки алмаштирилса: сотув SAP'да ҳали қоралама бўлса, ўша қоралама тузатилади ёки ўчади. Бухгалтер уни "
       "аллақачон киритган бўлса, унга тегилмайди: қайтариш учун кредит-нота қораламаси тушади.\n"
       "• Шу чекларни SAP'га қўлда ҳам киритиш керак эмас, акс ҳолда икки марта бўлади.\n\n"
       "Бухгалтерия рози бўлса, ёқинг.")


def ask_buttons() -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Ёқиш, шу пайтдан", "callback_data": f"{SWITCH_PREFIX}:new"}],
                                [{"text": "↩️ Орқага", "callback_data": f"{SWITCH_PREFIX}:show"}]]}


def buttons(sw: dict[str, Any] | None, failed: int = 0, ends: dict[str, int] | None = None) -> dict[str, Any]:
    def b(text: str, target: str) -> dict[str, str]:
        return {"text": text, "callback_data": f"{SWITCH_PREFIX}:{target}"}

    rows = [[b("🔁 Рад этилганларни қайта юбориш", "retry")]] if failed else []
    if sw and sw["enabled"]:
        more = finish.buttons(sw, ends, SWITCH_PREFIX) if ends else []
        return {"inline_keyboard": rows + more + [[b("🔄 Янгилаш", "show"), b("⏸ Ҳаммасини тўхтатиш", "off")]]}
    if sw:
        return {"inline_keyboard": rows + [[b("▶️ Давом этиш (танаффусдагилар билан)", "on")], [b("▶️ Шу пайтдан бошлаш", "ask")]]}
    return {"inline_keyboard": [[b("▶️ Ёқиш", "ask")]]}


NOT_ON = "❗️ <b>Ёқилмади.</b> Сабаби ⛔ қаторида. Тузатгач, ▶️ ни яна босинг.\n\n"


def overview(sw: dict[str, Any] | None, counts: dict[str, int], problems: list[dict[str, Any]], stop: str | None,
             names: list[str], ends: dict[str, int] | None = None, numberless: list[dict[str, Any]] | None = None) -> str:
    from integrations.common.timeutil import to_local

    stamp = lambda at: f"{to_local(at):%d.%m %H:%M}" if at else "ҳали йўқ"  # noqa: E731
    on = bool(sw and sw["enabled"])
    lines = ["🧾 <b>MG → SAP: сотувлар дарвозаси</b>",
             f"Ҳолат: ▶️ Ёқилган ({stamp(sw['started_at'])} дан кейинги чеклар)" if on else "Ҳолат: ⏸ Ўчиқ, SAP'га ҳеч нарса тушмайди",
             _stop_line(stop, names) if stop else "✅ MG уланди, созламалар жойида"]
    if sw:
        lines.append(f"Офисдаги дастур охирги марта сўраган: {stamp(sw['seen_at'])}")
        lines.append(f"SAP'га қоралама бўлиб тушди: {counts.get('landed', 0)} · навбатда {counts.get('waiting', 0) + counts.get('sending', 0)}"
                     f" · кутмоқда {counts.get('held', 0)} · рад этилди {counts.get('failed', 0)}")
        if counts.get(BANK):
            lines.append(f"Банк ўтказмаси билан тўланган, SAP'га юборилмади (бухгалтерия қўлда киритади): {counts[BANK]}")
        if counts.get("void"):
            lines.append(f"Товари қайтгани учун SAP'да ҳужжати йўқ сотувлар: {counts['void']}")
        if on and sw["seen_at"] and sw["program"] < PROGRAM:
            lines.append(OLD_PROGRAM + ".")
        if on and not sw["seen_at"] and division.now() is not division.GARMIN:
            lines.append(NOT_KNOWN_THERE)
        if on and ends:
            lines += finish.status_lines(sw, ends, stamp)
    lines += problem_lines(problems) + finish.number_lines(numberless or [])
    lines.append("\nТовар SAP'га ҳеч қачон қўшилмайди." if sw and sw.get("real_from") else
                 "\nSAP'га фақат қоралама тушади: ҳақиқий ҳужжатни бухгалтер ўзи киритади. Товар қўшилмайди.")
    return "\n".join(lines)


async def screen() -> tuple[str, dict[str, Any]]:
    from integrations.common.db import fetch_all

    sw = await switch()
    counts = {r["state"]: r["n"] for r in await fetch_all("SELECT CASE WHEN error = 'bank' THEN 'bank' ELSE state END AS state, count(*) AS n FROM mg_gate "
                                                          "WHERE state <> 'void' OR kind = 'invoice' GROUP BY 1")}
    problems = await fetch_all("SELECT ref, state, blocks, error, take_out, original FROM mg_gate WHERE state IN ('held', 'failed') "
                               "OR (error = ANY(%s) AND updated_at > now() - interval '7 days') ORDER BY created_at DESC LIMIT 60",
                               (list(HANDS_OFF),))
    stop, names = await check()
    ends = await finish.counts()
    return (overview(sw, counts, problems, stop, names, ends, await finish.waiting_for_numbers()),
            buttons(sw, counts.get("failed", 0) + ends["failed"], ends))


async def set_switch(target: str, by: str, run_id: uuid.UUID) -> str:
    """``new`` = on, receipts from now; ``on`` = on, the pause's receipts too; ``off``; ``retry`` = refused ones again.
    Returns "" or why not (shown to the person)."""
    from integrations.common.db import execute, log_action

    if target in ("new", "on"):
        stop, names = await check()
        if stop:  # recorded too: the pop-up is gone in a second (22.12: «i pressed it, nothing changed»)
            await log_action(agent=AGENT, action=f"switch_{target}_refused", target_system="postgres", status="failure", run_id=run_id,
                             mode="write", error_message=f"{stop}: {', '.join(names)}"[:300])
            return re.sub(r"<[^>]+>", "", _stop_line(stop, names))[:190]
    if target == "new":
        await execute("INSERT INTO mg_gate_switch (id, enabled, set_by) VALUES (TRUE, TRUE, %s) ON CONFLICT (id) DO UPDATE SET "
                      "enabled = TRUE, started_at = now(), pay_from = NULL, real_from = NULL, batch_from = NULL, serial_from = NULL, back_from = NULL, "
                      "stop = NULL, stop_names = '{}', silent_told = FALSE, "
                      "set_by = EXCLUDED.set_by, set_at = now()", (by,))
    elif target == "on":
        if not await execute("UPDATE mg_gate_switch SET enabled = TRUE, set_by = %s, set_at = now()", (by,)):
            return "Ҳали бир марта ҳам ёқилмаган"
    elif target == "retry":
        # in_sap = FALSE: after a person took the old draft out by hand, nothing there is right, and the new one goes in
        await execute("UPDATE mg_gate SET state = 'waiting', tries = 0, error = NULL, in_sap = FALSE, updated_at = now() WHERE state = 'failed'")
        await execute("UPDATE mg_gate_finish SET state = 'open', tries = 0, error = NULL, next_at = now(), updated_at = now() WHERE state = 'failed'")
    else:
        await execute("UPDATE mg_gate_switch SET enabled = FALSE, pay_from = NULL, real_from = NULL, batch_from = NULL, serial_from = NULL, back_from = NULL, "
                      "set_by = %s, set_at = now()", (by,))
    await log_action(agent=AGENT, action=f"switch_{target}", target_system="postgres", status="success", run_id=run_id,
                     mode="write", payload={})
    return ""
