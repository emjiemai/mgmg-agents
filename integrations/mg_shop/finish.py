"""MG → SAP: a draft becomes real, and its payment goes in (2026-12-23, the owner: «it landed to drafts so now it needs to work for
real … 50210 and etc», then «be careful, it is very risky, double or triple check»; spec 42).

Two switches on Admin Bot ``/mgsotuv``, both off until pressed, both only for receipts made after that:

  * 💵 **payments**: once the invoice is real in SAP (accounting picked the serial number and pressed Add), the program enters the
    customer's payment into the accounts the company named: 50210, 57221 …;
  * 🧾 **invoices**: a sale whose items need no serial and no batch number becomes a real A/R invoice by itself (the owner's choice;
    13 of the shops' last 60 invoices). SAP wants such a number on the rest and MG has none, so those stay drafts for a person.

Only a plain sale: nothing came back, no credit, gift card or cashback, the money adds up to the goods, and MG's account for each
payment is the one in ``ACCOUNTS`` / ``CASH`` below. Everything else is left to accounting.

The brakes: one sale at a time; after each switch-on the program does **one** and waits until a person has looked at it in SAP (✅);
the office program tries the first payment of each kind as a payment draft, reads it back and deletes it; everything real is read
back, and the first thing that is not as expected turns both switches off (``wrong``). VAT stays SAP's own (the item's card):
nothing about it is set or judged here. Admin Bot hears receipt numbers and SAP's words, never a sum.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import timedelta
from html import escape
from typing import Any

PROGRAM = 3                 # the office program that can do this
RESEND_MINUTES = 20         # the office program writes nothing for a job older than 5 minutes, so two never work on one sale
MAX_TRIES = 5
KEEP_DAYS = 45              # how long an invoice is waited for
STATES = ("waiting", "real", "paid", "by_hand", "failed", "wrong")

# The company's SAP accounts (Murod, 21.12; the cash ones again from Shaxzod, 23.12). MG sends the account with each payment; it has to
# be the same one, so that a slip in MG's Settings can't put money into a wrong account. Humo has none in MG (23.12): the owner named 57202, so an empty
# one is filled in here, and only for Humo.
ACCOUNTS = {"uzcard": "57221", "humo": "57202", "visa": "57223", "mastercard": "57204", "unionpay": "57209", "click": "57225",
            "payme": "57206", "paynet": "57208", "uzum pay": "57227"}
EMPTY_IN_MG = {"humo"}
CASH = {("abay", "cash"): "50210", ("abay", "cash 999"): "50211", ("minor", "cash"): "50220", ("minor", "cash 999"): "50221"}

WHY = {
    "goods": "товар қайтган ёки алмаштирилган",
    "other": "қарз, совға карта ёки кешбэк бор",
    "sum": "тўлов суммаси товарлар суммасига тенг эмас",
    "account": "тўлов турининг SAP счёти MG'да йўқ ёки келишилганидан бошқа",
    "changed": "SAP'даги фактура сотувдан фарқ қилади (ўзгартирилган, бекор қилинган ёки икки марта киритилган)",
    "partly": "фактурага SAP'да қўлда бошқача тўлов киритилган",
    "rounding": "SAP'даги жами тўловдан тийинларга фарқ қилади (яхлитлаш)",
    "missing": "SAP'да бу рақамли қоралама ҳам, фактура ҳам йўқ",
}
TOLD = ("account", "changed", "partly", "rounding", "missing")  # the rest is ordinary: only counted on /mgsotuv


def _key(name: Any) -> str:
    return " ".join(str(name or "").lower().split())


def payments(receipt: dict[str, Any], returns: list[Any] | None = None) -> tuple[list[dict[str, Any]], str | None, list[str]]:
    """How it was paid, one entry for each SAP account, or ([], why a person enters it, names)."""
    items = receipt.get("items") or []
    if returns or receipt.get("parent_id") or not items or any(i.get("kind") != "sale" for i in items):
        return [], "goods", []
    if receipt.get("debt") or int(receipt.get("gift") or 0) or int(receipt.get("cashback_used") or 0):
        return [], "other", []
    amounts: dict[str, int] = defaultdict(int)
    wrong = []
    shop = _key(receipt.get("shop"))
    for p in receipt.get("payments") or []:
        amount = int(p.get("amount") or 0)
        if amount != float(p.get("amount") or 0) or amount < 0:
            return [], "sum", []
        if not amount:
            continue
        name = _key(p.get("name"))
        account = str(p.get("sap_account") or "").strip() or (ACCOUNTS[name] if name in EMPTY_IN_MG else "")
        if not account or account != (CASH.get((shop, name)) or ACCOUNTS.get(name)):
            wrong.append(str(p.get("name") or "?"))
        amounts[account] += amount
    if wrong:
        return [], "account", sorted(set(wrong))
    if not amounts or sum(amounts.values()) != sum(int(i.get("total") or 0) for i in items):
        return [], "sum", []
    return [{"account": a, "side": "cash" if a.startswith("50") else "transfer", "amount": n} for a, n in amounts.items()], None, []


async def _one(conn: Any, sql: str, *args: Any) -> dict[str, Any] | None:
    return await (await conn.execute(sql, args)).fetchone()


async def plan(conn: Any, ref: str, receipt: dict[str, Any], returns: list[Any]) -> None:
    """A new sale: will its invoice and payment be ours to make? Nothing is kept while both switches are off."""
    pays, why, names = payments(receipt, returns)
    await conn.execute(
        "INSERT INTO mg_gate_finish (ref, made_at, total, pays, state, error, names, tell) "
        "SELECT %s::text, %s::timestamptz, %s::bigint, %s::jsonb, %s::text, %s::text, %s::text[], %s::text[] FROM mg_gate_switch s "
        "WHERE %s::timestamptz >= LEAST(s.pay_from, s.real_from) "
        "ON CONFLICT (ref) DO NOTHING",
        (ref, receipt["at"], sum(p["amount"] for p in pays), json.dumps(pays), "by_hand" if why else "open", why, names,
         [why] if why in TOLD else [], receipt["at"]))


async def halt(conn: Any, ref: str, left: bool) -> None:
    """Goods came back while the sale was no real document yet: its payment is no longer simply what the customer paid. If the office
    program was at work on it just then, a part of the payment may be in SAP already: accounting has to look."""
    await conn.execute("UPDATE mg_gate_finish SET state = %s, error = 'goods', updated_at = now(), "
                       "tell = CASE WHEN state = 'sending' OR payments <> '{}' THEN array_append(tell, 'half') ELSE tell END "
                       "WHERE ref = %s AND state IN ('open', 'sending', 'failed')",
                       ("by_hand" if left else "void", ref))


# What may be done now. «may»: the switch was on when the receipt was made, and either a person has looked at the first one done since
# then (checked), or none has been done, tried or refused yet. Under the lock the caller holds on mg_gate_switch.
DUE = """
WITH s AS (SELECT * FROM mg_gate_switch WHERE enabled AND stop IS DISTINCT FROM 'mg_sap_on'),
may AS (SELECT s.pay_from, s.real_from,
    s.pay_checked OR NOT EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.pay_from AND (paid_on IS NOT NULL OR state = 'failed')) AS pay,
    s.real_checked OR NOT EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.real_from AND (made_on IS NOT NULL OR state = 'failed')) AS real FROM s),
due AS (SELECT f.ref, COALESCE(f.made_at >= may.pay_from AND may.pay, FALSE) AS pay,
    COALESCE(f.made_at >= may.real_from AND may.real AND f.made_on IS NULL AND NOT f.person, FALSE) AS real, f.state, f.next_at
    FROM may, mg_gate_finish f JOIN mg_gate g USING (ref)
    WHERE g.state = 'landed' AND NOT g.take_out AND f.made_at > now() - make_interval(days => %s)
    AND ((f.state = 'open' AND f.next_at <= now()) OR f.state = 'sending')
    AND NOT EXISTS (SELECT 1 FROM mg_gate_finish x WHERE x.state = 'sending' AND x.updated_at > now() - make_interval(mins => %s)))
SELECT * FROM due WHERE pay OR real ORDER BY state = 'sending' DESC, next_at, ref LIMIT 1
"""


async def hand_out(conn: Any) -> list[dict[str, Any]]:
    """The next sale to finish (one, or none)."""
    await conn.execute("UPDATE mg_gate_finish SET state = 'failed', error = 'SAP: no answer', tell = array_append(tell, 'failed'), updated_at = now() "
                       "WHERE state = 'sending' AND tries >= %s AND updated_at < now() - make_interval(mins => %s)", (MAX_TRIES, RESEND_MINUTES))
    due = await _one(conn, DUE, KEEP_DAYS, RESEND_MINUTES)
    if not due:
        return []
    row = await _one(conn, "UPDATE mg_gate_finish f SET state = 'sending', tries = f.tries + 1, real_tried = f.real_tried OR %s, updated_at = now() "
                           "FROM mg_gate g WHERE f.ref = %s AND g.ref = f.ref RETURNING f.ref, f.total, f.pays, g.sent AS lines, g.body->>'CardCode' AS card",
                     due["real"], due["ref"])
    return [{**row, "pay": due["pay"], "real": due["real"]}] if row else []


def good(r: Any) -> bool:
    return (isinstance(r, dict) and isinstance(r.get("ref"), str) and r.get("state") in STATES and r.get("why") in (None, "changed", "partly", "rounding", "missing")
            and all(isinstance(r.get(k, False), bool) for k in ("made", "person", "by_person")) and isinstance(r.get("payments") or [], list)
            and all(isinstance(n, int) for n in [*(r.get("payments") or []), r.get("invoice") or 0]))


async def settle(conn: Any, r: dict[str, Any]) -> str | None:
    """The office program's answer about one sale. What it did in SAP is always kept, even when the sale has changed meanwhile."""
    row = await _one(conn, "SELECT f.*, s.pay_checked, s.real_checked FROM mg_gate_finish f, mg_gate_switch s WHERE f.ref = %s FOR UPDATE OF f", r["ref"])
    if row is None:
        return None
    ref, state, invoice, tell = row["ref"], r["state"], r.get("invoice"), []
    # an invoice where we had tried to make one and heard no answer is ours
    if row["made_on"] is None and invoice and (r.get("made") or (row["real_tried"] and row["tries"] > 1)):
        await conn.execute("UPDATE mg_gate_finish SET made_on = now() WHERE ref = %s", (ref,))
        await conn.execute("UPDATE mg_gate SET found_as = 'Invoices', doc_entry = %s, updated_at = now() WHERE ref = %s AND state = 'landed' AND NOT take_out",
                           (invoice, ref))
        tell += [] if row["real_checked"] else ["first_made"]
    paid = list(dict.fromkeys([*(row["payments"] or []), *(r.get("payments") or [])]))
    await conn.execute("UPDATE mg_gate_finish SET invoice = COALESCE(%s, invoice), payments = %s WHERE ref = %s", (invoice, paid, ref))
    if state == "paid":
        ours = not r.get("by_person")
        await conn.execute("UPDATE mg_gate_finish SET state = 'paid', error = NULL, paid_on = COALESCE(paid_on, CASE WHEN %s THEN now() END), updated_at = now() "
                           "WHERE ref = %s", (ours, ref))
        tell += ["first_paid"] if ours and row["paid_on"] is None and not row["pay_checked"] else []
    elif state == "wrong":  # said whatever has happened to the sale meanwhile
        await conn.execute("UPDATE mg_gate_switch SET pay_from = NULL, real_from = NULL")
        await conn.execute("UPDATE mg_gate_finish SET state = 'failed', error = %s, updated_at = now() WHERE ref = %s", (str(r.get("error") or "?")[:300], ref))
        tell.append("wrong")
    elif row["state"] != "sending":
        state = None
    elif state in ("waiting", "real"):  # looked at again: soon at first, less and less often later
        error = str(r["error"])[:300] if r.get("error") else None
        await conn.execute("UPDATE mg_gate_finish SET state = 'open', tries = 0, person = person OR %s, error = COALESCE(%s, error), real_tried = FALSE, updated_at = now(), "
                           "next_at = now() + LEAST(GREATEST((now() - created_at) / 20, interval '10 minutes'), interval '2 hours') WHERE ref = %s",
                           (bool(r.get("person")), error, ref))
        tell += ["refused"] if error else []
        state = "real" if state == "real" else None
    elif state == "by_hand":
        await conn.execute("UPDATE mg_gate_finish SET state = 'by_hand', error = %s, updated_at = now() WHERE ref = %s", (r.get("why") or "changed", ref))
        tell.append(r.get("why") or "changed")
    else:
        await conn.execute("UPDATE mg_gate_finish SET state = 'failed', error = %s, updated_at = now() WHERE ref = %s", (str(r.get("error") or "?")[:300], ref))
        tell.append("failed")
    if tell:
        await conn.execute("UPDATE mg_gate_finish SET tell = tell || %s WHERE ref = %s", (tell, ref))
    return state


# ------------------------------------------------------------------------------------------------------ Admin Bot /mgsotuv

def _refs(rows: list[dict[str, Any]]) -> str:
    return ", ".join(r["ref"] for r in rows[:8]) + (f" ва яна {len(rows) - 8}" if len(rows) > 8 else "")


def news(rows: list[dict[str, Any]]) -> list[str]:
    """What the admin hears once: receipt numbers, payment names, SAP's words. No sums."""
    from integrations.org_bot.tone import mask_money

    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        for code in r["tell"]:
            by[code].append(r)
    out = []
    for r in by["wrong"]:
        out.append(f"🛑 {r['ref']}: SAP'даги натижа кутилганидек эмас — {escape(mask_money(r['error'] or '?'))}. Тўловлар ва ҳақиқий фактуралар "
                   "<b>тўхтатилди</b>, сотувлар яна фақат қоралама бўлиб тушади. Бу чекни бухгалтерия SAP'да текширсин")
    if by["first_made"]:
        out.append(f"🧾 Биринчи ҳақиқий фактура SAP'да: {_refs(by['first_made'])}. Бухгалтерия текширсин; тўғри бўлса, /mgsotuv да ✅ босинг. Унгача кейингиси қилинмайди")
    if by["first_paid"]:
        out.append(f"💵 Биринчи тўлов SAP'да: {_refs(by['first_paid'])}. Бухгалтерия счёт ва суммани текширсин; тўғри бўлса, /mgsotuv да ✅ босинг. "
                   "Унгача кейингиси киритилмайди")
    out += [f"• {r['ref']}: тўлов ёки фактура SAP'га кирмади — {escape(mask_money(r['error'] or '?'))}. /mgsotuv да 🔁 босинг ёки бухгалтерия "
            "уни қўлда киритсин" for r in by["failed"][:8]]
    out += [f"• {r['ref']}: ҳақиқий фактура бўлмади, қоралама қолди, уни бухгалтер киритади — {escape(mask_money(r['error'] or '?'))}" for r in by["refused"][:8]]
    if by["half"]:
        out.append(f"• {_refs(by['half'])}: товар айнан тўлов киритилаётган пайтда қайтди. Тўлов SAP'да тўлиқ, қисман ёки умуман йўқ бўлиши мумкин: "
                   "бухгалтерия шу рақамли фактура ва тўловини SAP'да текширсин")
    for code in TOLD:
        if rows_ := by[code]:
            names = sorted({n for r in rows_ for n in r["names"] or []})
            out.append(f"• Тўловини бухгалтерия қўлда киритади — {WHY[code]}: {_refs(rows_)}" + (f" ({escape(', '.join(names))})" if names else ""))
    return out


async def unheard() -> list[str]:
    """What the admin has not heard yet; taken out of «tell» as it is read."""
    from integrations.common.db import fetch_all

    return news(await fetch_all("WITH t AS (SELECT ref, tell FROM mg_gate_finish WHERE tell <> '{}' ORDER BY ref FOR UPDATE) "
                                "UPDATE mg_gate_finish f SET tell = '{}' FROM t WHERE f.ref = t.ref RETURNING f.ref, t.tell, f.error, f.names"))


def status_lines(sw: dict[str, Any], n: dict[str, int], stamp: Any) -> list[str]:
    """``n``: counts from ``counts()``."""
    if sw["pay_from"]:
        out = [f"💵 Тўловлар: ▶️ {stamp(sw['pay_from'])} дан кейинги чеклар · киритилди {n['paid']} · фактура кутилмоқда {n['open']} · "
               f"бухгалтерия қўлда {n['by_hand']} · рад этилди {n['failed']}"]
        if n["paid"] and not sw["pay_checked"]:
            out.append("   ⏳ Биринчи тўлов SAP'да. Бухгалтерия текширгач, ✅ босинг, кейин давом этади")
    else:
        out = ["💵 Тўловлар: ⏸ бухгалтерия қўлда киритади"]
    if sw["real_from"]:
        out.append(f"🧾 Ҳақиқий фактура (серия ва партиясиз товарлар): ▶️ {stamp(sw['real_from'])} дан кейинги чеклар · қилинди {n['made']}")
        if n["made"] and not sw["real_checked"]:
            out.append("   ⏳ Биринчи фактура SAP'да. Бухгалтерия текширгач, ✅ босинг, кейин давом этади")
    else:
        out.append("🧾 Ҳақиқий фактура: ⏸ ҳар бир қораламани бухгалтер ўзи киритади")
    return out


async def counts() -> dict[str, int]:
    from integrations.common.db import fetch_one

    return dict(await fetch_one(
        "SELECT count(*) FILTER (WHERE f.paid_on IS NOT NULL AND f.made_at >= s.pay_from) AS paid, "
        "count(*) FILTER (WHERE f.state IN ('open', 'sending') AND f.made_at >= s.pay_from) AS open, "
        "count(*) FILTER (WHERE f.state = 'by_hand' AND f.made_at >= s.pay_from) AS by_hand, count(*) FILTER (WHERE f.state = 'failed') AS failed, "
        "count(*) FILTER (WHERE f.made_on IS NOT NULL AND f.made_at >= s.real_from) AS made FROM mg_gate_switch s LEFT JOIN mg_gate_finish f ON TRUE")
        or {"paid": 0, "open": 0, "by_hand": 0, "failed": 0, "made": 0})


ASK = {
    "askpay": ("💵 <b>MG → SAP: тўловлар</b>\n"
               "Шу пайтдан кейинги чекларнинг тўловини дастур SAP'га ўзи киритади: нақд 50210 / 50220, Uzcard 57221, Click 57225 ва ҳоказо.\n\n"
               "• Тўлов фактура SAP'да <b>ҳақиқий</b> бўлгандан кейингина киради (бухгалтер Add босгач, 10 дақиқадан 2 соатгача).\n"
               "• Бухгалтерия бу чекларнинг тўловини қўлда <b>киритмасин</b>. Киритиб қўйган бўлса, дастур иккинчисини қўшмайди.\n"
               "• Қарз, совға карта, кешбэк, алмаштириш ва банк ўтказмаси бухгалтерияда қолади.\n"
               "• Аввал <b>битта</b> тўлов киради ва дастур кутади. Уни SAP'да текшириб, ✅ босасиз.\n\n"
               "Бу ҳақиқий бухгалтерия ёзуви. Бухгалтерия рози бўлса, ёқинг."),
    "askreal": ("🧾 <b>MG → SAP: ҳақиқий фактура</b>\n"
                "Серия ва партия рақами керак бўлмаган товарлар сотилса, қоралама ўзи <b>ҳақиқий фактурага</b> айланади.\n\n"
                "• Уни ҳеч ким олдиндан текширмайди: қолдиқ камаяди, солиқ ҳужжати бўлади. ҚҚС SAP'даги товар картасидан олинади.\n"
                "• Кейин хато чиқса ёки товар қайтса, кредит-нота керак.\n"
                "• Серия ёки партия керак бўлган товарлар қоралама бўлиб қолади.\n"
                "• Аввал <b>битта</b> фактура бўлади ва дастур кутади. Уни SAP'да текшириб, ✅ босасиз.\n\n"
                "Бухгалтерия ёзма рози бўлсагина ёқинг."),
}
SWITCHES = {"pay": ("pay_from", "pay_checked", "paid_on"), "real": ("real_from", "real_checked", "made_on")}
TARGETS = [f"{verb}{what}" for what in SWITCHES for verb in ("", "no", "ok")]  # pay / nopay / okpay / real / noreal / okreal


def ask_buttons(target: str, prefix: str) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Бухгалтерия рози, ёқиш", "callback_data": f"{prefix}:{target.removeprefix('ask')}"}],
                                [{"text": "↩️ Орқага", "callback_data": f"{prefix}:show"}]]}


def buttons(sw: dict[str, Any], n: dict[str, int], prefix: str) -> list[list[dict[str, str]]]:
    out = []
    for what, name, done in (("pay", "💵 Тўловлар", n["paid"]), ("real", "🧾 Ҳақиқий фактура", n["made"])):
        since, checked, _ = SWITCHES[what]
        if not sw[since]:
            out.append([{"text": f"{name}: ▶️ ёқиш", "callback_data": f"{prefix}:ask{what}"}])
            continue
        if done and not sw[checked]:
            out.append([{"text": f"{name}: ✅ биринчиси тўғри, давом", "callback_data": f"{prefix}:ok{what}"}])
        out.append([{"text": f"{name}: ⏸ тўхтатиш", "callback_data": f"{prefix}:no{what}"}])
    return out


async def set_switch(target: str, by: str, run_id: uuid.UUID) -> str:
    """"" or why not (shown to the person). Every switch-on starts from now and with one sale only."""
    from integrations.common.db import execute, fetch_one, log_action
    from integrations.common.timeutil import now_local

    what = next(w for w in SWITCHES if target.endswith(w))
    since, checked, done = SWITCHES[what]
    sw, refused = await fetch_one("SELECT * FROM mg_gate_switch"), ""
    if target == what:
        if not sw or not sw["enabled"]:
            refused = "Аввал дарвозанинг ўзини ёқинг"
        elif sw["program"] < PROGRAM or not sw["seen_at"] or now_local() - sw["seen_at"] > timedelta(minutes=10):
            refused = "Офисда янги mg-sales-gate.mjs ишлаб турмаяпти. Уни алмаштириб ишга туширинг, кейин ёқинг"
        else:
            await execute(f"UPDATE mg_gate_switch SET {since} = now(), {checked} = FALSE, set_by = %s, set_at = now()", (by,))
    elif target.startswith("no"):
        await execute(f"UPDATE mg_gate_switch SET {since} = NULL, {checked} = FALSE, set_by = %s, set_at = now()", (by,))
    elif not await execute(f"UPDATE mg_gate_switch s SET {checked} = TRUE, set_by = %s, set_at = now() "  # an old ✅ in the chat lifts nothing
                           f"WHERE EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.{since} AND {done} IS NOT NULL)", (by,)):
        refused = "Текширадиган биринчиси ҳали йўқ"
    await log_action(agent="mg-sales-gate", action=f"switch_{target}{'_refused' if refused else ''}", target_system="postgres",
                     status="failure" if refused else "success", run_id=run_id, mode="write", payload={}, error_message=refused or None)
    return refused
