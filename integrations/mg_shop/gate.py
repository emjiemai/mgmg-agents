"""MG sales → SAP B1, as document DRAFTS (2026-12-22, the owner: «just build gate that enters sales to MG and it lands to
SAP»; spec 42). Admin Bot ``/mgsotuv``; off until ▶️.

    MG receipt → (this module) → ``mg_gate`` → the office program → SAP «Drafts»

It follows changes, not a timetable (the owner, 22.12): MG can't call us, so the office program asks every 20 seconds, each
question makes us look at MG's newest receipts (``look``, one light request), and only a new receipt sets anything going. The
API loop (5 min) does the rest: receipts that came in late, held ones again, what the admin must hear.

The owner, all along: «be careful because every entrance might cost, tax problem», «dont add any product there! it eats
tax». So what lands in SAP is a **draft** of the A/R invoice (or credit memo for a return): SAP's own documentation says a
draft posts nothing to stock or accounting. Accounting opens it, checks it, picks the serial numbers (MG has none, SAP
wants them for many watches) and presses Add — that, by a person, makes the document. Nothing here can add a real document,
a payment or a product.

Render can't reach SAP (office network), so ``scripts/mg-setup/mg-sales-gate.mjs`` runs on the office computer: it asks
``POST /webhooks/mg-gate`` for what waits, looks in SAP for the receipt number first (``NumAtCard`` = ``MG-<№>``), puts the
draft in and answers with SAP's number. An answer lost on the way is safe: the document is offered again after ten minutes
and SAP is searched before anything is sent.

States: held (something is missing: the reason, tried again every round) → waiting → sending → landed / failed (SAP said
no; 🔁 tries again). Only receipts made after ▶️. Admin Bot sees counts, item names and SAP's words — never a sum.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import escape
from typing import Any, Callable

import httpx

from integrations.common.config import settings
from integrations.common.logging_setup import setup_logging
from integrations.mg_shop import sap_drafts
from integrations.mg_shop.client import MgShopClient, MgShopError, configured

log = setup_logging("mg_gate")

AGENT = "mg-sales-gate"
COMMANDS = ("/mgsotuv", "/мгсотув")
SWITCH_PREFIX = "mgg"      # mgg:ask / new / on / off / retry / show
LOCK_KEY = 4_220_123
WINDOW_DAYS = 14           # receipts are looked for this far back (an offline sale can come in days later)
READS_PER_RUN = 60         # receipts read one by one per round: MG is a small server that also serves the tills
TAKE = 5                   # documents given to the office program at once
RESEND_MINUTES = 10
MAX_TRIES = 5
LOOK_SECONDS = 15          # not more often, however many times the office program asks
SILENT_MINUTES = 45        # documents wait and the office program hasn't asked for this long → the admin is told once
OBJECT_CODES = {"invoice": "13", "credit_note": "14"}  # SAP: A/R invoice, A/R credit memo
REF = re.compile(r"^MG-\d{1,9}(-R)?$")
COMMENT_MAX = 250          # SAP's «Remarks» holds 254

STOPS = {
    "not_configured": "Render'да MG_SHOP_URL, MG_SHOP_LOGIN, MG_SHOP_PASSWORD керак",
    "settings": "Render'да созлама етишмайди",
    "unreachable": "MG жавоб бермаяпти",
    "rights": "MG фойдаланувчисида ҳуқуқ етишмайди. MG → Settings → роль: «View all sales» белгилансин",
    "mg_sap_on": "MG'нинг ўз SAP юборувчиси ёқиқ: сотув SAP'га икки марта тушарди. Ўчирилсин",
    "no_shop": "MG'да бундай дўкон топилмади (MG_SAP_WAREHOUSES)",
    "number_twice": "Бу чек рақами SAP'га аввал юборилган, лекин MG'да бошқа чек. Улар юборилмади, қўлда текширилсин",
}


@dataclass
class Result:
    stop: str | None = None
    stop_names: list[str] = field(default_factory=list)
    waiting: int = 0
    held: int = 0


def missing_settings() -> list[str]:
    out = []
    if not sap_drafts.parse_warehouses(settings.mg_sap_warehouses):
        out.append("MG_SAP_WAREHOUSES")
    if not settings.mg_sap_card_code.strip():
        out.append("MG_SAP_CARD_CODE")
    return out


def _money(n: float) -> str:
    return f"{round(n):,}".replace(",", " ")


def remarks(receipt: dict[str, Any], base: str) -> str:
    """What accounting needs beside the lines: how it was paid, and what MG knows that SAP has no field for."""
    parts = [base]
    paid = [f"{p.get('name')} {_money(float(p.get('amount') or 0))}" for p in receipt.get("payments") or [] if p.get("amount")]
    if paid:
        parts.append("тўлов: " + ", ".join(paid))
    if receipt.get("debt"):
        parts.append("қарзга")
    if int(receipt.get("gift") or 0):
        parts.append(f"совға карта {_money(float(receipt['gift']))}")
    if int(receipt.get("cashback_used") or 0):
        parts.append(f"кешбэк {_money(float(receipt['cashback_used']))}")
    if receipt.get("customer"):
        parts.append("MG'да харидор номи бор")
    return " · ".join(parts)[:COMMENT_MAX]


def sap_draft(d: sap_drafts.Draft, receipt: dict[str, Any]) -> dict[str, Any]:
    """The body for SAP's ``Drafts``. Nothing about VAT in it: that is accounting's work in SAP (the owner, 2026-12-22)."""
    return {"DocObjectCode": OBJECT_CODES[d.kind], **d.payload, "Comments": remarks(receipt, str(d.payload["Comments"]))}


# ------------------------------------------------------------------------------------------------ MG → mg_gate (API loop)

async def switch() -> dict[str, Any] | None:
    from integrations.common.db import fetch_one

    return await fetch_one("SELECT enabled, started_at, seen_at, stop, stop_names, silent_told FROM mg_gate_switch")


async def _stop_reason(mg: MgShopClient) -> tuple[str | None, list[str]]:
    boot = await mg.boot()
    if boot.get("sap") is not False:
        return "mg_sap_on", []
    user = boot.get("user") or {}
    if not user.get("is_owner") and "sales.history" not in (user.get("permissions") or []):
        return "rights", []
    names = {str(s["name"]).strip().lower() for s in boot["shops"]}
    lost = [s for s in sap_drafts.parse_warehouses(settings.mg_sap_warehouses) if s not in names]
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

    mg: MgShopClient | None = None

    async def __aenter__(self) -> MgShopClient:
        if OneSignIn.mg is None:
            mg = MgShopClient()
            await mg.__aenter__()
            OneSignIn.mg = mg
        return OneSignIn.mg

    async def __aexit__(self, exc_type: Any, *exc: Any) -> None:
        if exc_type is not None and OneSignIn.mg is not None:
            mg, OneSignIn.mg = OneSignIn.mg, None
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
        row = await (await conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK_KEY,))).fetchone()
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
                done = {r["receipt_id"] for r in await fetch_all("SELECT DISTINCT receipt_id FROM mg_gate WHERE state <> 'held'")}
                held = {r["receipt_id"] for r in await fetch_all("SELECT DISTINCT receipt_id FROM mg_gate WHERE state = 'held'")}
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
                res = Result()
                for r in new[:READS_PER_RUN]:
                    receipt = await mg.receipt(str(r["id"]))
                    await _keep(receipt, sap_drafts.receipt_drafts(receipt, products, mapping), res)
                if len(new) > READS_PER_RUN:
                    log.info("mg gate: {} receipts left for the next round", len(new) - READS_PER_RUN)
                return res
        except (MgShopError, httpx.HTTPError) as exc:
            return Result("unreachable", [type(exc).__name__ if isinstance(exc, httpx.HTTPError) else str(exc)])


_LAST_LOOK = [0.0]


async def look() -> None:
    """The office program asked: is there a new receipt in MG? Whatever goes wrong here, the 5-minute round repeats and says."""
    if time.monotonic() - _LAST_LOOK[0] < LOOK_SECONDS:
        return
    _LAST_LOOK[0] = time.monotonic()
    try:
        await collect(newest_only=True)
    except Exception as exc:  # noqa: BLE001 — the documents already waiting must still go out
        log.warning("mg gate look failed: {}", type(exc).__name__)


def _at(receipt: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(receipt["at"]).replace("Z", "+00:00"))


async def _keep(receipt: dict[str, Any], drafts: list[sap_drafts.Draft], res: Result) -> None:
    """An exchange is two documents: both go, or both wait."""
    from integrations.common.db import connection

    blocks: dict[str, list[str]] = defaultdict(list)
    for d in drafts:
        for code, names in d.blocks.items():
            blocks[code] += [n for n in names if n not in blocks[code]]
    state = "held" if blocks else "waiting"
    async with connection() as conn:
        for d in drafts:
            body = sap_draft(d, receipt)
            done = await conn.execute(
                "INSERT INTO mg_gate (ref, receipt_id, kind, day, shop, body, state, blocks) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb) ON CONFLICT (ref) DO UPDATE SET "
                "body = EXCLUDED.body, state = EXCLUDED.state, blocks = EXCLUDED.blocks, "
                "told = mg_gate.told AND mg_gate.blocks = EXCLUDED.blocks, updated_at = now() WHERE mg_gate.state = 'held'",
                (body["NumAtCard"], str(receipt["id"]), d.kind, d.day, d.shop, json.dumps(body, ensure_ascii=False),
                 state, json.dumps(blocks, ensure_ascii=False)))
            if not done.rowcount:  # the number belongs to another receipt (MG's numbers started again): never sent twice
                res.stop = "number_twice"
                res.stop_names.append(body["NumAtCard"])
    if state == "held":
        res.held += len(drafts)
    else:
        res.waiting += len(drafts)


# ------------------------------------------------------------------------------- the office program (POST /webhooks/mg-gate)

async def exchange(body: dict[str, Any]) -> dict[str, Any]:
    """The office program's one call: what it did last time, and what to do next (nothing while the gate is off)."""
    from integrations.common.db import connection, log_action

    results = body.get("results") or []
    if not isinstance(results, list) or len(results) > 50:
        return {"ok": False, "error": "results must be a short list"}
    landed = failed = 0
    if body.get("take"):
        await look()
    async with connection() as conn:
        sw = await (await conn.execute("UPDATE mg_gate_switch SET seen_at = now(), silent_told = FALSE RETURNING enabled")).fetchone()
        for r in results:
            ref, state = str((r or {}).get("ref") or ""), (r or {}).get("state")
            if not REF.match(ref) or state not in ("landed", "failed"):
                return {"ok": False, "error": "bad result"}
            entry = r.get("doc_entry")
            if state == "landed":
                done = await conn.execute(
                    "UPDATE mg_gate SET state = 'landed', doc_entry = %s, found_as = %s, error = NULL, updated_at = now() "
                    "WHERE ref = %s AND state IN ('sending', 'waiting', 'failed')",
                    (int(entry) if str(entry or "").isdigit() else None, str(r.get("found_as") or "draft")[:20], ref))
                landed += done.rowcount
            else:
                done = await conn.execute(
                    "UPDATE mg_gate SET state = 'failed', error = %s, told = FALSE, updated_at = now() "
                    "WHERE ref = %s AND state = 'sending'", (str(r.get("error") or "?")[:300], ref))
                failed += done.rowcount
        docs: list[dict[str, Any]] = []
        if sw and sw["enabled"] and body.get("take"):
            await conn.execute("UPDATE mg_gate SET state = 'failed', error = 'no answer after several tries', told = FALSE, "
                               "updated_at = now() WHERE state = 'sending' AND tries >= %s "
                               "AND updated_at < now() - make_interval(mins => %s)", (MAX_TRIES, RESEND_MINUTES))
            rows = await (await conn.execute(
                "UPDATE mg_gate SET state = 'sending', tries = tries + 1, updated_at = now() WHERE ref IN ("
                "SELECT ref FROM mg_gate WHERE state = 'waiting' OR (state = 'sending' AND updated_at < now() - make_interval(mins => %s)) "
                "ORDER BY day, created_at, ref LIMIT %s FOR UPDATE SKIP LOCKED) RETURNING ref, kind, body",
                (RESEND_MINUTES, TAKE))).fetchall()
            docs = [dict(r) for r in rows]
        left = await (await conn.execute("SELECT count(*) AS n FROM mg_gate WHERE state = 'waiting'")).fetchone()
    if landed or failed:
        await log_action(agent=AGENT, action="sales_into_sap_drafts", target_system="sap", status="failure" if failed else "success",
                         run_id=uuid.uuid4(), mode="write", payload={"landed": landed, "failed": failed})
    return {"ok": True, "enabled": bool(sw and sw["enabled"]), "docs": docs, "waiting": left["n"]}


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
        else:
            out.append(f"• {r['ref']}: SAP қабул қилмади — {escape(mask_money(r['error'] or '?'))}")
    lines = [f"• Кутмоқда — {sap_drafts.BLOCKS.get(code, code)}: {_names(refs)}" + (f" ({_names(items)})" if items else "")
             for code, (refs, items) in held.items()]
    return lines + out[:10] + ([f"• … ва яна {len(out) - 10} та"] if len(out) > 10 else [])


async def tick() -> None:
    """The API loop's round (5 min). The admin hears only what needs a person, once."""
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
    rows = await fetch_all("UPDATE mg_gate SET told = TRUE WHERE NOT told AND state IN ('held', 'failed') "
                           "RETURNING ref, state, blocks, error")
    parts += problem_lines(sorted(rows, key=lambda r: r["ref"]))
    if 9 <= now_local().hour < 21 and not sw["silent_told"]:
        late = await fetch_one("SELECT count(*) AS n FROM mg_gate WHERE state IN ('waiting', 'sending') "
                               "AND updated_at < now() - make_interval(mins => %s)", (SILENT_MINUTES,))
        if late["n"] and (sw["seen_at"] is None or now_local() - sw["seen_at"] > timedelta(minutes=SILENT_MINUTES)):
            await execute("UPDATE mg_gate_switch SET silent_told = TRUE")
            parts.append(f"• Офис компьютеридаги дастур ишламаяпти: {late['n']} ҳужжат кутмоқда. mg-sales-gate.mjs ишга туширилсин.")
    if parts:
        await tell_admin("🧾 <b>MG → SAP: сотувлар</b>\n" + "\n".join(parts), run_id)


ASK = ("🧾 <b>MG → SAP: сотувлар дарвозаси</b>\n"
       "Шу пайтдан кейинги ҳар бир MG чеки SAP'га <b>қоралама</b> (Draft) бўлиб тушади.\n\n"
       "• Қоралама қолдиқ ва бухгалтерияга таъсир қилмайди. Ҳақиқий ҳужжатни бухгалтер SAP'да ўзи текшириб, Add босиб киритади.\n"
       "• ҚҚС (НДС) бўйича ҳеч нарса қўйилмайди: уни бухгалтерия SAP'да ўзи қилади.\n"
       "• Товар, нарх, тўлов ҳужжати қўшилмайди. SAP'да йўқ товар сотилса, чек кутиб туради.\n"
       "• Шу чекларни SAP'га қўлда ҳам киритиш керак эмас, акс ҳолда икки марта бўлади.\n\n"
       "Бухгалтерия рози бўлса, ёқинг.")


def ask_buttons() -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Ёқиш, шу пайтдан", "callback_data": f"{SWITCH_PREFIX}:new"}],
                                [{"text": "↩️ Орқага", "callback_data": f"{SWITCH_PREFIX}:show"}]]}


def buttons(sw: dict[str, Any] | None, failed: int = 0) -> dict[str, Any]:
    def b(text: str, target: str) -> dict[str, str]:
        return {"text": text, "callback_data": f"{SWITCH_PREFIX}:{target}"}

    rows = [[b("🔁 Рад этилганларни қайта юбориш", "retry")]] if failed else []
    if sw and sw["enabled"]:
        return {"inline_keyboard": rows + [[b("🔄 Янгилаш", "show"), b("⏸ Тўхтатиш", "off")]]}
    if sw:
        return {"inline_keyboard": rows + [[b("▶️ Давом этиш (танаффусдагилар билан)", "on")], [b("▶️ Шу пайтдан бошлаш", "ask")]]}
    return {"inline_keyboard": [[b("▶️ Ёқиш", "ask")]]}


NOT_ON = "❗️ <b>Ёқилмади.</b> Сабаби ⛔ қаторида. Тузатгач, ▶️ ни яна босинг.\n\n"


def overview(sw: dict[str, Any] | None, counts: dict[str, int], problems: list[dict[str, Any]], stop: str | None,
             names: list[str]) -> str:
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
    lines += problem_lines(problems)
    lines.append("\nSAP'га фақат қоралама тушади: ҳақиқий ҳужжатни бухгалтер ўзи киритади. Товар қўшилмайди.")
    return "\n".join(lines)


async def screen() -> tuple[str, dict[str, Any]]:
    from integrations.common.db import fetch_all

    sw = await switch()
    counts = {r["state"]: r["n"] for r in await fetch_all("SELECT state, count(*) AS n FROM mg_gate GROUP BY 1")}
    problems = await fetch_all("SELECT ref, state, blocks, error FROM mg_gate WHERE state IN ('held', 'failed') "
                               "ORDER BY created_at DESC LIMIT 60")
    stop, names = await check()
    return overview(sw, counts, problems, stop, names), buttons(sw, counts.get("failed", 0))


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
                      "enabled = TRUE, started_at = now(), stop = NULL, stop_names = '{}', silent_told = FALSE, "
                      "set_by = EXCLUDED.set_by, set_at = now()", (by,))
    elif target == "on":
        if not await execute("UPDATE mg_gate_switch SET enabled = TRUE, set_by = %s, set_at = now()", (by,)):
            return "Ҳали бир марта ҳам ёқилмаган"
    elif target == "retry":
        await execute("UPDATE mg_gate SET state = 'waiting', tries = 0, error = NULL, updated_at = now() WHERE state = 'failed'")
    else:
        await execute("UPDATE mg_gate_switch SET enabled = FALSE, set_by = %s, set_at = now()", (by,))
    await log_action(agent=AGENT, action=f"switch_{target}", target_system="postgres", status="success", run_id=run_id,
                     mode="write", payload={})
    return ""
