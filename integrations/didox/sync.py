"""Didox's documents into our own table, every hour (2026-12-25, spec 44). Reads Didox, writes only ``didox_documents`` / ``didox_state``.

Kept here, not asked live, for three reasons: one sign-in serves everybody (Didox limits them), the 09:00 report and the analyst answer
at once, and the Boss's Claude sees the table like any other. Drafts aren't read: they aren't documents yet.

After a refused sign-in nothing is tried again until the settings change or the admin presses 🔁 on ``/didox``: more wrong passwords would
block the account the accountants work in.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from integrations.common.config import settings
from integrations.common.db import connection, execute, fetch_one, log_action
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import now_utc, to_local, today_local
from integrations.didox import client as api
from integrations.didox.client import DidoxClient, DidoxError, DidoxRefused, digits

AGENT = "didox"
log = setup_logging(AGENT)

FIRST_DAY = date(2026, 1, 1)
OVERLAP_DAYS = 2               # asked again each time: their list comes from a search index that may lag
EVERY = timedelta(minutes=55)
HOURS = range(7, 23)
STALE = timedelta(hours=6)     # older than this = «not read» in the report

INVOICES = ("001", "002", "008", "023")
WAITING, DEAD = (1, 2, 6, 60), (4, 5, 40, 50)
STATUSES = (1, 2, 3, 4, 5, 6, 8, 40, 50, 60, 110, 140, 150, 160, 170, 190, 200, 210, 240, 250, 260, 310, 340, 360)  # all but drafts (0, 55)
PRIVATE = ("partnerPhone", "sellerAccount", "agent_fio", "agent_tin")   # not kept: nobody here needs them

_lock = asyncio.Lock()


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _number(value: Any) -> float | None:
    try:
        return None if value in (None, "") else round(float(value), 2)
    except (TypeError, ValueError):
        return None


def amount(item: dict[str, Any]) -> float | None:
    """What the document is for, with VAT; acts and others may fill only the plain total."""
    for name in ("total_delivery_sum_with_vat", "total_delivery_sum", "total_sum"):
        if value := _number(item.get(name)):
            return value
    return None


def row(item: dict[str, Any], owner: int) -> dict[str, Any] | None:
    """One document as we keep it; None = without an id or a readable status."""
    try:
        status = int(item.get("doc_status"))
    except (TypeError, ValueError):
        return None
    if not item.get("doc_id"):
        return None
    try:
        changed = datetime.fromtimestamp(int(item["updated_unix"]), timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError):
        changed = None
    kind = _number(item.get("factura_type"))
    return {"company": api.company(), "owner": owner, "doc_id": str(item["doc_id"]), "doctype": str(item.get("doctype") or ""),
            "factura_type": None if kind is None else int(kind), "number": str(item.get("name") or "").strip()[:200],
            "doc_date": _day(item.get("doc_date")), "status": status, "partner_inn": digits(item.get("partnerTin")),
            "partner_name": str(item.get("partnerCompany") or "").strip()[:300], "contract": str(item.get("contract_number") or "").strip()[:200] or None,
            "contract_date": _day(item.get("contract_date")), "amount": amount(item), "vat": _number(item.get("total_vat_sum")),
            "sent_on": _day(item.get("signed")), "changed": changed,
            "raw": json.dumps({k: v for k, v in item.items() if k not in PRIVATE}, ensure_ascii=False)}


UPSERT = """INSERT INTO didox_documents (company_inn, owner, doc_id, doctype, factura_type, number, doc_date, status, partner_inn, partner_name,
                contract_number, contract_date, amount, vat, sent_on, changed_at, raw)
            VALUES (%(company)s, %(owner)s, %(doc_id)s, %(doctype)s, %(factura_type)s, %(number)s, %(doc_date)s, %(status)s, %(partner_inn)s,
                    %(partner_name)s, %(contract)s, %(contract_date)s, %(amount)s, %(vat)s, %(sent_on)s, %(changed)s, %(raw)s)
            ON CONFLICT (company_inn, owner, doc_id) DO UPDATE SET doctype = EXCLUDED.doctype, factura_type = EXCLUDED.factura_type,
                number = EXCLUDED.number, doc_date = EXCLUDED.doc_date, status = EXCLUDED.status, partner_inn = EXCLUDED.partner_inn,
                partner_name = EXCLUDED.partner_name, contract_number = EXCLUDED.contract_number, contract_date = EXCLUDED.contract_date,
                amount = EXCLUDED.amount, vat = EXCLUDED.vat, sent_on = EXCLUDED.sent_on, changed_at = EXCLUDED.changed_at, raw = EXCLUDED.raw,
                seen_at = now()"""


async def state() -> dict[str, Any]:
    return await fetch_one("SELECT * FROM didox_state WHERE id = 1") or {}


def held(st: dict[str, Any]) -> bool:
    """These very settings were refused: no more tries by itself."""
    return bool(st.get("refused")) and st.get("refused_for") == api.fingerprint()


async def read_now(run_id: uuid.UUID, by_hand: bool = False, transport: Any = None) -> str:
    """One reading. Returns ok / part / refused / failed / off / held; never raises for what Didox does."""
    if not settings.didox_configured:
        return "off"
    async with _lock:
        st = await state()
        if held(st) and not by_hand:
            return "held"
        await execute("UPDATE didox_state SET tried_at = now() WHERE id = 1")
        since = st.get("read_from") or FIRST_DAY
        today, complete, rows = today_local(), True, []
        try:
            async with DidoxClient(agent=AGENT, run_id=run_id, transport=transport) as didox:
                for owner in (1, 0):
                    items, whole = await didox.documents(owner, since.isoformat(), STATUSES)
                    complete = complete and whole
                    rows += [r for item in items if (r := row(item, owner))]
        except DidoxRefused as exc:
            await execute("UPDATE didox_state SET refused = %s, refused_for = %s, error = NULL WHERE id = 1", (exc.why, api.fingerprint()))
            await log_action(agent=AGENT, action="read", target_system="didox", status="failure", run_id=run_id, error_message=str(exc))
            if not by_hand:
                from integrations.org_bot.admin import tell_admin

                await tell_admin(f"📄 <b>Didox</b>: {REFUSED[exc.why]}\nЎзим қайта уринмайман (ҳисоб блокланмасин). Тузатгач: /didox", run_id)
            return "refused"
        except DidoxError as exc:
            await execute("UPDATE didox_state SET error = %s WHERE id = 1", (str(exc)[:300],))
            log.warning("Didox not read: {}", str(exc)[:200])
            return "failed"
        async with connection() as conn:
            async with conn.cursor() as cur:
                if rows:
                    await cur.executemany(UPSERT, rows)
                await cur.execute(
                    """UPDATE didox_state SET refused = NULL, refused_for = NULL, error = %(error)s,
                              read_at = CASE WHEN %(whole)s THEN now() ELSE read_at END,
                              read_from = CASE WHEN %(whole)s THEN %(next)s ELSE read_from END,
                              counts = (SELECT jsonb_build_object('documents', count(*), 'we_sign', count(*) FILTER (WHERE status = 2),
                                               'they_sign', count(*) FILTER (WHERE status = 1)) FROM didox_documents WHERE company_inn = %(company)s)
                       WHERE id = 1""",
                    {"error": None if complete else "the pages didn't add up to the total", "whole": complete,
                     "next": today - timedelta(days=OVERLAP_DAYS), "company": api.company()})
        await log_action(agent=AGENT, action="read", target_system="didox", status="success" if complete else "failure", run_id=run_id,
                         error_message=None if complete else "the pages didn't add up to the total",
                         payload={"changed": len(rows), "complete": complete})
        return "ok" if complete else "part"


async def tick(now: datetime) -> str | None:
    """The API's 5-minute round: once an hour in the day."""
    if not settings.didox_configured or now.hour not in HOURS:
        return None
    st = await state()
    if held(st) or (st.get("tried_at") and now_utc() - st["tried_at"] < EVERY):
        return None
    return await read_now(uuid.uuid4())


def fresh(st: dict[str, Any]) -> bool:
    return bool(st.get("read_at")) and now_utc() - st["read_at"] < STALE


# ---------------------------------------------------------------------------------------------------- Admin Bot /didox (status only)

COMMANDS = ("/didox", "/дидокс")
AGAIN = "ddx"   # the button's callback
REFUSED = {
    "partner": "партнёр токени қабул қилинмади (DIDOX_PARTNER_TOKEN)",
    "password": "парол нотўғри (DIDOX_PASSWORD)",
    "unknown": "бундай фойдаланувчи Didox'да йўқ (DIDOX_LOGIN)",
    "blocked": "ҳисоб блокланган, Didox техёрдамига мурожаат қилинг",
    "many": "кириш уринишлари кўпайиб кетган, бироз кутинг",
    "company": "бу фойдаланувчи компанияга кира олмади: Didox'да унга компания бўйича рухсат беринг",
}


def missing() -> list[str]:
    return [name for name, value in (("DIDOX_PARTNER_TOKEN", settings.didox_partner_token.get_secret_value().strip()),
                                     ("DIDOX_PASSWORD", settings.didox_password.get_secret_value())) if not value]


async def screen() -> tuple[str, dict[str, Any]]:
    """What IT sees: connected or not, when it was read, how many documents. Never an amount or a name."""
    from integrations.telegram.bot import escape

    if not settings.didox_configured:
        return ("📄 <b>Didox уланмаган.</b>\nRender → mgmg-api → Environment'га киритинг: " + ", ".join(missing()) + "\n\n"
                "• <b>DIDOX_PARTNER_TOKEN</b>: Didox аккаунт менежери беради (t.me/Didox_account)\n"
                "• <b>DIDOX_PASSWORD</b>: Didox кабинетидаги парол (Профиль → Аккаунт)\n"
                "• <b>DIDOX_LOGIN</b>: фақат кўриш рухсати бор ходимнинг ИНН ёки ПИНФЛи; бўш қолса, компаниянинг ўзи киради\n\n"
                "<i>ЭЦП калити керак эмас: бот фақат ўқийди, имзоламайди.</i>"), {"inline_keyboard": []}
    st = await state()
    lines = []
    if held(st):
        lines.append(f"❌ <b>Didox'га кириб бўлмади</b>: {REFUSED.get(st['refused'], st['refused'])}.\nЎзим қайта уринмайман, ҳисоб блокланмасин.")
    elif st.get("read_at"):
        lines.append(f"{'✅' if fresh(st) else '⚠️'} <b>Didox уланган.</b> Охирги ўқиш: {to_local(st['read_at']):%d.%m %H:%M} (ҳар соат).")
    else:
        lines.append("⏳ <b>Didox</b>: ҳали бирор марта тўлиқ ўқилмаган.")
    counts = st.get("counts") or {}
    if counts:
        lines.append(f"Ҳужжатлар: {counts.get('documents', 0)} та · бизнинг имзони кутаётгани: {counts.get('we_sign', 0)} та · "
                     f"ҳамкор имзосини кутаётгани: {counts.get('they_sign', 0)} та")
    if st.get("error") and not held(st):
        lines.append(f"⚠️ Охирги уриниш: {escape(str(st['error'])[:200])}")
    lines.append("\n<i>Суммалар ва номлар фақат бухгалтерия ҳисоботида (09:00) ва Директорга кўринади. Бот Didox'да ҳеч нарсани ўзгартирмайди.</i>")
    return "\n".join(lines), {"inline_keyboard": [[{"text": "🔁 Ҳозир ўқиш", "callback_data": f"{AGAIN}:now"}]]}
