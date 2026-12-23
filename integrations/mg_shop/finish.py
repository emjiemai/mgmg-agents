"""MG → SAP: a draft becomes real, and its payment goes in (2026-12-23, the owner: «it landed to drafts so now it needs to work for
real … 50210 and etc», then «be careful, it is very risky, double or triple check»; spec 42).

Switches on Admin Bot ``/mgsotuv``, each off until pressed, each only for receipts made after that:

  * 💵 **payments**: once the invoice is real in SAP (accounting picked the serial number and pressed Add), the program enters the
    customer's payment into the accounts the company named: 50210, 57221 …;
  * 🧾 **invoices**: a sale whose items need no serial and no batch number becomes a real A/R invoice by itself (the owner's choice;
    13 of the shops' last 60 invoices). SAP wants such a number on the rest and MG has none, so those stay drafts for a person,
    unless one of the next two is on as well (the owner, the same day: «we need to automate it too»; only while 🧾 is on);
  * 📦 **batch items** (cables): the program takes the oldest batch that SAP has in that shop's warehouse;
  * 🔢 **serial number items** (watches): the seller scans the number on the box into MG's note before Pay; the program looks whether
    SAP has exactly that number, for that item, in that shop's warehouse. Missing, unknown or too many: it stays a draft. Never a guess.

Only a plain sale: nothing came back, no credit, gift card or cashback, the money adds up to the goods, and MG's account for each
payment is the one in ``ACCOUNTS`` / ``CASH`` below. Everything else is left to accounting.

A sale is first only looked at: the program reads SAP's item cards and stock and says what the sale needs and whether the numbers are
there (``needs``, ``ready``). It does so while 📦 / 🔢 are off too: /mgsotuv then shows how many would have worked. Only when this server knows what a sale
needs, and that switch allows it, is the sale given out to be made real.

The brakes: one sale at a time; after each switch-on the program does **one** and waits until a person has looked at it in SAP (✅);
the office program tries the first payment of each kind as a payment draft, reads it back and deletes it; everything real is read
back, and the first thing that is not as expected turns every switch here off (``wrong``). VAT stays SAP's own (the item's card):
nothing about it is set or judged here. Admin Bot hears receipt numbers and SAP's words, never a sum.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict
from datetime import timedelta
from html import escape
from typing import Any

PROGRAM = 3                 # the office program that can make invoices and payments
NUMBERS_PROGRAM = 4         # ... and give a draft its batch numbers
SERIAL_PROGRAM = 5          # ... and its serial numbers: SAP leaves their status empty, which 4 took for «not for sale» (seen in the office, 23.12)
KINDS = ("batch", "serial")
NUMBERS_DAYS = 3            # a sale waits this long for SAP to have its number in the shop; then it is a person's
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

# Why a sale that needs a number stays a draft (the office program's codes). FINAL = for good: a receipt's note can't be changed.
NUMBER_WHY = {
    "no_number": "изоҳда серия рақами йўқ ёки сотилган донадан кам",
    "count": "изоҳдаги серия рақамлари сотилган товарга мос эмас (ортиқча ёки бир хил)",
    "unknown_number": "сканер қилинган серия рақами SAP'да бу товарда ёки бу дўкон омборида йўқ (ёки банд қилинган)",
    "places": "серия рақамлари дўконнинг икки хил омборида турибди",
    "no_batch": "SAP'да бу дўкон омборида партия қолдиғи етмайди",
    "no_search": "офисдаги дастур SAP'дан рақамларни ўқий олмаяпти",
    "old_program": "офисда ҳали эски дастур ишлаяпти, у серия рақамини танимайди",  # ours, not the program's
}
FINAL = ("no_number", "count", "places")
MOVES = 5                   # a draft is made again at most this many times because its goods are in another warehouse of the shop
NAMES = {"batch": ("📦", "Партияли товарлар"), "serial": ("🔢", "Серияли товарлар")}

# A scanner types like a keyboard: on a till with a Russian or Uzbek layout «3BL012345» arrives as «3ИД012345».
_KEYS = str.maketrans("ЙЦУКЕНГШЩЗФЫВАПРОЛДЯЧСМИТЬЎҚ", "QWERTYUIOPASDFGHJKLZXCVBNMOS")


def scanned(note: Any) -> list[str]:
    """The parts of MG's note that hold a digit, as plain capital letters and digits. Names and words are not kept, nor a full phone number."""
    parts = [re.sub(r"[^0-9A-Z]", "", part.upper().translate(_KEYS)) for part in re.split(r"[\s,;]+", str(note or ""))]
    return [part[:200] for part in parts if re.search(r"\d", part) and not re.fullmatch(r"998\d{9}", part)][:40]


def serials(note: Any) -> list[str]:
    """What looks like serial numbers in it (letters and digits): for accounting, on SAP's draft."""
    return [part[:60] for part in scanned(note) if len(part) >= 7 and re.search(r"[A-Z]", part) and len(re.findall(r"\d", part)) >= 4][:10]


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
        "INSERT INTO mg_gate_finish (ref, made_at, total, pays, state, error, names, tell, scanned) "
        "SELECT %s::text, %s::timestamptz, %s::bigint, %s::jsonb, %s::text, %s::text, %s::text[], %s::text[], %s::text[] FROM mg_gate_switch s "
        "WHERE %s::timestamptz >= LEAST(s.pay_from, s.real_from) "
        "ON CONFLICT (ref) DO NOTHING",
        (ref, receipt["at"], sum(p["amount"] for p in pays), json.dumps(pays), "by_hand" if why else "open", why, names,
         [why] if why in TOLD else [], [] if why else scanned(receipt.get("comment")), receipt["at"]))


async def halt(conn: Any, ref: str, left: bool) -> None:
    """Goods came back while the sale was no real document yet: its payment is no longer simply what the customer paid. If the office
    program was at work on it just then, a part of the payment may be in SAP already: accounting has to look."""
    await conn.execute("UPDATE mg_gate_finish SET state = %s, error = 'goods', updated_at = now(), "
                       "tell = CASE WHEN state = 'sending' OR payments <> '{}' THEN array_append(tell, 'half') ELSE tell END "
                       "WHERE ref = %s AND state IN ('open', 'sending', 'failed')",
                       ("by_hand" if left else "void", ref))


# What may be done now. «may»: the switch was on when the receipt was made, and either a person has looked at the first one done since
# then (checked), or none has been done, tried or refused yet. A sale that needs a batch or a serial number waits for those switches too.
# Under the lock the caller holds on mg_gate_switch.
DUE = """
WITH s AS (SELECT * FROM mg_gate_switch WHERE enabled AND stop IS DISTINCT FROM 'mg_sap_on'),
may AS (SELECT s.pay_from, s.real_from, s.batch_from, s.serial_from,
    s.pay_checked OR NOT EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.pay_from AND (paid_on IS NOT NULL OR state = 'failed')) AS pay,
    s.real_checked OR NOT EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.real_from AND (made_on IS NOT NULL OR state = 'failed')) AS real,
    s.batch_checked OR NOT EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.batch_from AND 'batch' = ANY(needs) AND (made_on IS NOT NULL OR state = 'failed')) AS batch,
    s.serial_checked OR NOT EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.serial_from AND 'serial' = ANY(needs) AND (made_on IS NOT NULL OR state = 'failed')) AS serial FROM s),
due AS (SELECT f.ref, COALESCE(f.made_at >= may.pay_from AND may.pay, FALSE) AS pay,
    COALESCE(f.made_at >= may.real_from AND may.real AND f.made_on IS NULL AND NOT f.person AND (f.needs IS NULL
        OR (%(numbers)s AND f.made_at > now() - make_interval(days => %(days)s)
            AND ('batch' <> ALL(f.needs) OR COALESCE(f.made_at >= may.batch_from AND may.batch, FALSE))
            AND ('serial' <> ALL(f.needs) OR COALESCE(f.made_at >= may.serial_from AND may.serial, FALSE)))), FALSE) AS real, f.state, f.next_at
    FROM may, mg_gate_finish f JOIN mg_gate g USING (ref)
    WHERE g.state = 'landed' AND NOT g.take_out AND f.made_at > now() - make_interval(days => %(keep)s)
    AND ((f.state = 'open' AND f.next_at <= now()) OR f.state = 'sending')
    AND NOT EXISTS (SELECT 1 FROM mg_gate_finish x WHERE x.state = 'sending' AND x.updated_at > now() - make_interval(mins => %(resend)s)))
SELECT * FROM due WHERE pay OR real ORDER BY state = 'sending' DESC, next_at, ref LIMIT 1
"""


async def hand_out(conn: Any, numbers: bool = False) -> list[dict[str, Any]]:
    """The next sale to finish (one, or none). ``numbers``: this office program can give a draft its batch and serial numbers."""
    await conn.execute("UPDATE mg_gate_finish SET state = 'failed', error = 'SAP: no answer', tell = array_append(tell, 'failed'), updated_at = now() "
                       "WHERE state = 'sending' AND tries >= %s AND updated_at < now() - make_interval(mins => %s)", (MAX_TRIES, RESEND_MINUTES))
    due = await (await conn.execute(DUE, {"numbers": numbers, "days": NUMBERS_DAYS, "keep": KEEP_DAYS, "resend": RESEND_MINUTES})).fetchone()
    if not due:
        return []
    row = await _one(conn, "UPDATE mg_gate_finish f SET state = 'sending', tries = f.tries + 1, real_tried = f.real_tried OR %s, updated_at = now() "
                           "FROM mg_gate g WHERE f.ref = %s AND g.ref = f.ref RETURNING f.ref, f.total, f.pays, f.needs, f.scanned, g.sent AS lines, "
                           "g.body->>'CardCode' AS card, g.shop", due["real"], due["ref"])
    if not row:
        return []
    needs, places = row.pop("needs"), _places(row.pop("shop"))  # needs: allowed to be used, for this one sale; not known yet = it only looks
    return [{**row, "pay": due["pay"], "real": due["real"], "numbers": (needs or []) if due["real"] else [], "places": places}]


def _places(shop: str) -> list[str]:
    """The SAP warehouses of an MG shop, the main one first."""
    from integrations.common.config import settings
    from integrations.mg_shop import sap_drafts

    return list(sap_drafts.parse_warehouses(settings.mg_sap_warehouses).get(shop.strip().lower(), ()))


async def _move(conn: Any, ref: str, move: dict[str, str]) -> bool:
    """The number the seller scanned (or enough of the batches) is in another warehouse of the same shop. SAP's draft names the wrong one:
    ours is taken out, as it is when goods come back (gate.py), and goes in again with the right one. A person's change stops that."""
    row = await _one(conn, "SELECT shop, body FROM mg_gate WHERE ref = %s AND state = 'landed' AND NOT take_out AND found_as IS DISTINCT FROM 'Invoices' "
                           "AND version <= %s FOR UPDATE", ref, MOVES)
    lines = row["body"]["DocumentLines"] if row else []
    if not row or not set(move.values()) <= set(_places(row["shop"])) or not set(move) <= {x["ItemCode"] for x in lines}:
        return False
    body = {**row["body"], "DocumentLines": [{**x, "WarehouseCode": move.get(x["ItemCode"], x.get("WarehouseCode"))} for x in lines]}
    await conn.execute("UPDATE mg_gate SET body = %s::jsonb, version = version + 1, take_out = TRUE, state = 'waiting', tries = 0, error = NULL, "
                       "told = FALSE, updated_at = now() WHERE ref = %s", (json.dumps(body, ensure_ascii=False), ref))
    return True


def good(r: Any) -> bool:
    def texts(key: str, most: int, size: int) -> bool:
        return isinstance(r.get(key) or [], list) and len(r.get(key) or []) <= most and all(isinstance(x, str) and len(x) <= size for x in r.get(key) or [])

    return (isinstance(r, dict) and isinstance(r.get("ref"), str) and r.get("state") in STATES
            and r.get("why") in (None, *(NUMBER_WHY if r["state"] == "waiting" else ("changed", "partly", "rounding", "missing")))
            and all(isinstance(r.get(k, False), bool) for k in ("made", "person", "by_person", "ready")) and isinstance(r.get("payments") or [], list)
            and all(isinstance(n, int) for n in [*(r.get("payments") or []), r.get("invoice") or 0])
            and texts("needs", 2, 10) and set(r.get("needs") or []) <= set(KINDS) and texts("unknown", 20, 60) and texts("chosen", 200, 200)
            and isinstance(r.get("move") or {}, dict) and len(r.get("move") or {}) <= 50
            and all(isinstance(x, str) and len(x) <= 60 for pair in (r.get("move") or {}).items() for x in pair))


async def settle(conn: Any, r: dict[str, Any]) -> str | None:
    """The office program's answer about one sale. What it did in SAP is always kept, even when the sale has changed meanwhile."""
    row = await _one(conn, "SELECT f.*, s.pay_checked, s.real_checked, s.real_from, s.batch_from, s.batch_checked, s.serial_from, s.serial_checked, s.program "
                           "FROM mg_gate_finish f, mg_gate_switch s WHERE f.ref = %s FOR UPDATE OF f", r["ref"])
    if row is None:
        return None
    ref, state, invoice, tell = row["ref"], r["state"], r.get("invoice"), []
    # an invoice where we had tried to make one and heard no answer is ours
    if row["made_on"] is None and invoice and (r.get("made") or (row["real_tried"] and row["tries"] > 1)):
        await conn.execute("UPDATE mg_gate_finish SET made_on = now(), error = NULL, chosen = CASE WHEN %s::text[] = '{}' THEN chosen ELSE %s END WHERE ref = %s",
                           (r.get("chosen") or [], r.get("chosen") or [], ref))
        await conn.execute("UPDATE mg_gate SET found_as = 'Invoices', doc_entry = %s, updated_at = now() WHERE ref = %s AND state = 'landed' AND NOT take_out",
                           (invoice, ref))
        tell += [] if row["real_checked"] else ["first_made"]
        tell += [f"first_{kind}" for kind in row["needs"] or [] if not row[f"{kind}_checked"]]
    paid = list(dict.fromkeys([*(row["payments"] or []), *(r.get("payments") or [])]))
    await conn.execute("UPDATE mg_gate_finish SET invoice = COALESCE(%s, invoice), payments = %s WHERE ref = %s", (invoice, paid, ref))
    if state == "paid":
        ours = not r.get("by_person")
        await conn.execute("UPDATE mg_gate_finish SET state = 'paid', error = NULL, paid_on = COALESCE(paid_on, CASE WHEN %s THEN now() END), updated_at = now() "
                           "WHERE ref = %s", (ours, ref))
        tell += ["first_paid"] if ours and row["paid_on"] is None and not row["pay_checked"] else []
    elif state == "wrong":  # said whatever has happened to the sale meanwhile
        await conn.execute("UPDATE mg_gate_switch SET pay_from = NULL, real_from = NULL, batch_from = NULL, serial_from = NULL")
        await conn.execute("UPDATE mg_gate_finish SET state = 'failed', error = %s, updated_at = now() WHERE ref = %s", (str(r.get("error") or "?")[:300], ref))
        tell.append("wrong")
    elif row["state"] != "sending":
        state = None
    elif state in ("waiting", "real"):  # looked at again: soon at first, less and less often later
        error, why, needs = str(r["error"])[:300] if r.get("error") else None, r.get("why"), sorted(set(r.get("needs") or []))
        why = "old_program" if why == "unknown_number" and row["program"] < SERIAL_PROGRAM else why
        await conn.execute("UPDATE mg_gate_finish SET state = 'open', tries = 0, person = person OR %s, error = COALESCE(%s, error), real_tried = FALSE, updated_at = now(), "
                           "next_at = now() + LEAST(GREATEST((now() - created_at) / 20, interval '10 minutes'), interval '2 hours') WHERE ref = %s",
                           (bool(r.get("person")) or why in FINAL, error, ref))
        if needs:  # it needs a batch / serial number: are they there? If they are, the sale is offered again at once, if its switch allows
            on = row["real_from"] and all(row[f"{kind}_from"] and row["made_at"] >= row[f"{kind}_from"] for kind in needs)
            moved = bool(on and r.get("move")) and await _move(conn, ref, r["move"])
            await conn.execute("UPDATE mg_gate_finish SET needs = %s, ready = %s, error = COALESCE(%s, %s), unknown = %s, chosen = %s, "
                               "next_at = CASE WHEN %s THEN now() ELSE next_at END WHERE ref = %s",
                               (needs, bool(r.get("ready")), error, why, r.get("unknown") or [], r.get("chosen") or [],
                                moved or (bool(r.get("ready")) and needs != row["needs"]), ref))
            if on and why and why != row["error"]:
                tell.append(why)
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
    for kind, (icon, name) in NAMES.items():
        if rows_ := by[f"first_{kind}"]:
            numbers = "; ".join(x for r in rows_ for x in r["chosen"] or [])
            out.append(f"{icon} {name}: биринчи ҳақиқий фактура SAP'да: {_refs(rows_)}" + (f" ({escape(numbers[:300])})" if numbers else "")
                       + ". Бухгалтерия рақамини текширсин; тўғри бўлса, /mgsotuv да ✅ босинг. Унгача кейингиси қилинмайди")
    if by["first_paid"]:
        out.append(f"💵 Биринчи тўлов SAP'да: {_refs(by['first_paid'])}. Бухгалтерия счёт ва суммани текширсин; тўғри бўлса, /mgsotuv да ✅ босинг. "
                   "Унгача кейингиси киритилмайди")
    out += [f"• {r['ref']}: тўлов ёки фактура SAP'га кирмади — {escape(mask_money(r['error'] or '?'))}. /mgsotuv да 🔁 босинг ёки бухгалтерия "
            "уни қўлда киритсин" for r in by["failed"][:8]]
    out += [f"• {r['ref']}: ҳақиқий фактура бўлмади, қоралама қолди, уни бухгалтер киритади — {escape(mask_money(r['error'] or '?'))}" for r in by["refused"][:8]]
    out += number_lines([{**r, "error": code} for code in NUMBER_WHY for r in by[code]])
    if by["half"]:
        out.append(f"• {_refs(by['half'])}: товар айнан тўлов киритилаётган пайтда қайтди. Тўлов SAP'да тўлиқ, қисман ёки умуман йўқ бўлиши мумкин: "
                   "бухгалтерия шу рақамли фактура ва тўловини SAP'да текширсин")
    for code in TOLD:
        if rows_ := by[code]:
            names = sorted({n for r in rows_ for n in r["names"] or []})
            out.append(f"• Тўловини бухгалтерия қўлда киритади — {WHY[code]}: {_refs(rows_)}" + (f" ({escape(', '.join(names))})" if names else ""))
    return out


def number_lines(rows: list[dict[str, Any]]) -> list[str]:
    """Sales that need a batch / serial number and stayed drafts, by reason: receipt numbers, and scanned numbers SAP does not know."""
    out = []
    for code, words in NUMBER_WHY.items():
        if rows_ := [r for r in rows if r["error"] == code]:
            old = code == "old_program"
            unknown = [] if old else sorted({x for r in rows_ for x in r["unknown"] or []})[:8]
            out.append(f"• {words}: {_refs(rows_)}" + (f" ({escape(', '.join(unknown))})" if unknown else "") + (
                ". Қоралама қолди, уни бухгалтер киритади" if code in FINAL else (
                ". Янги mg-sales-gate.mjs қўйилса" if old else ". SAP'да тўғриланса") + f", дастур {NUMBERS_DAYS} кун ичида ўзи давом этади"))
    return out


async def waiting_for_numbers() -> list[dict[str, Any]]:
    from integrations.common.db import fetch_all

    return await fetch_all("SELECT ref, error, unknown FROM mg_gate_finish WHERE state = 'open' AND made_on IS NULL AND error = ANY(%s) "
                           "AND created_at > now() - interval '7 days' ORDER BY created_at DESC LIMIT 60", (list(NUMBER_WHY),))


async def forget() -> None:
    """The scanned parts of MG's note are kept only while they can still be of use."""
    from integrations.common.db import execute

    await execute("UPDATE mg_gate_finish SET scanned = '{}' WHERE scanned <> '{}' AND (state IN ('paid', 'by_hand', 'void') OR person "
                  "OR made_on IS NOT NULL OR made_at < now() - make_interval(days => %s))", (NUMBERS_DAYS + 1,))


async def unheard() -> list[str]:
    """What the admin has not heard yet; taken out of «tell» as it is read."""
    from integrations.common.db import fetch_all

    return news(await fetch_all("WITH t AS (SELECT ref, tell FROM mg_gate_finish WHERE tell <> '{}' ORDER BY ref FOR UPDATE) "
                                "UPDATE mg_gate_finish f SET tell = '{}' FROM t WHERE f.ref = t.ref RETURNING f.ref, t.tell, f.error, f.names, f.unknown, f.chosen"))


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
        out.append(f"🧾 Ҳақиқий фактура: ▶️ {stamp(sw['real_from'])} дан кейинги чеклар · қилинди {n['made']}")
        if n["made"] and not sw["real_checked"]:
            out.append("   ⏳ Биринчи фактура SAP'да. Бухгалтерия текширгач, ✅ босинг, кейин давом этади")
        for kind, (icon, name) in NAMES.items():
            if sw[f"{kind}_from"]:
                out.append(f"{icon} {name}: ▶️ {stamp(sw[f'{kind}_from'])} дан кейинги чеклар · қилинди {n[f'made_{kind}']}")
                if n[f"made_{kind}"] and not sw[f"{kind}_checked"]:
                    out.append("   ⏳ Биринчиси SAP'да. Бухгалтерия текширгач, ✅ босинг, кейин давом этади")
                if kind == "serial" and sw["program"] < SERIAL_PROGRAM:
                    out.append("   ⚠️ Офисда ҳали эски дастур ишлаяпти: соатлар ҳозирча қоралама қолади. Янги mg-sales-gate.mjs ни қўйинг")
            else:
                out.append(f"{icon} {name}: ⏸ қоралама қолади, рақамини бухгалтер танлайди" + (
                    f". Синов (7 кун): {n[f'seen_{kind}']} та сотувдан {n[f'ready_{kind}']} тасининг рақами SAP'да топилди" if n[f"seen_{kind}"] else ""))
        if sw["program"] >= NUMBERS_PROGRAM and not sw["numbers"]:
            out.append(f"   ⚠️ {NO_SEARCH}")
    else:
        out.append("🧾 Ҳақиқий фактура: ⏸ ҳар бир қораламани бухгалтер ўзи киритади")
    return out


NO_SEARCH = "Офисдаги дастур SAP'дан партия ва серия рақамларини ўқий олмаяпти. Уни бир марта --try-numbers билан ишга туширинг"
NONE = {"paid": 0, "open": 0, "by_hand": 0, "failed": 0, "made": 0, **{f"{x}_{k}": 0 for k in KINDS for x in ("made", "seen", "ready")}}


async def counts() -> dict[str, int]:
    from integrations.common.db import fetch_one

    return dict(await fetch_one(
        "SELECT count(*) FILTER (WHERE f.paid_on IS NOT NULL AND f.made_at >= s.pay_from) AS paid, "
        "count(*) FILTER (WHERE f.state IN ('open', 'sending') AND f.made_at >= s.pay_from) AS open, "
        "count(*) FILTER (WHERE f.state = 'by_hand' AND f.made_at >= s.pay_from) AS by_hand, count(*) FILTER (WHERE f.state = 'failed') AS failed, "
        "count(*) FILTER (WHERE f.made_on IS NOT NULL AND f.made_at >= s.real_from) AS made, " + ", ".join(
            f"count(*) FILTER (WHERE f.made_on IS NOT NULL AND '{k}' = ANY(f.needs) AND f.made_at >= s.{k}_from) AS made_{k}, "
            f"count(*) FILTER (WHERE '{k}' = ANY(f.needs) AND f.created_at > now() - interval '7 days') AS seen_{k}, "
            f"count(*) FILTER (WHERE '{k}' = ANY(f.needs) AND f.ready AND f.created_at > now() - interval '7 days') AS ready_{k}" for k in KINDS)
        + " FROM mg_gate_switch s LEFT JOIN mg_gate_finish f ON TRUE") or NONE)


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
                "• Серия ёки партия керак бўлган товарлар қоралама бўлиб қолади (улар учун алоҳида 📦 ва 🔢 тугмалари бор).\n"
                "• Аввал <b>битта</b> фактура бўлади ва дастур кутади. Уни SAP'да текшириб, ✅ босасиз.\n\n"
                "Бухгалтерия ёзма рози бўлсагина ёқинг."),
    "askbatch": ("📦 <b>MG → SAP: партияли товарлар</b> (масалан, кабеллар)\n"
                 "Дастур SAP'дан шу дўкон омборидаги партияларни кўради, <b>энг эскисини</b> ўзи танлайди ва қоралама ҳақиқий фактурага айланади.\n\n"
                 "• Сотувчи ҳеч нарса қилмайди.\n"
                 "• Битта партия етмаса, қолгани кейинги эскисидан олинади.\n"
                 f"• SAP'да бу дўконда қолдиқ етмаса, қоралама қолади ва {NUMBERS_DAYS} кун қайта текширилади.\n"
                 "• Кейин хато чиқса, кредит-нота керак.\n"
                 "• Аввал <b>битта</b> фактура бўлади ва дастур кутади. Уни SAP'да текшириб, ✅ босасиз.\n\n"
                 "Бухгалтерия «энг эски партия» қоидасига ёзма рози бўлсагина ёқинг."),
    "askserial": ("🔢 <b>MG → SAP: серия рақамли товарлар</b> (соатлар)\n"
                  "Сотувчи тўловдан олдин MG'да «Добавить заметку» (Izoh qo‘shish) ни босади, «Комментарий» қаторига қутидаги серия рақамини сканер қилади ва "
                  "«Применить» ни босади. Дастур айнан шу рақам SAP'да, шу товарда ва шу дўкон омборида борлигини текширади. Мос келса, қоралама "
                  "ҳақиқий фактурага айланади.\n\n"
                  "• Рақам ёзилмаган, бошқа товарники ёки SAP'да бу дўконда йўқ бўлса, қоралама қолади. Дастур <b>ҳеч қачон тахмин қилмайди</b>.\n"
                  "• Рақамни қўлда ёзмасдан <b>сканер қилинг</b>: битта рақам хато ёзилса, у дўкондаги бошқа соатники бўлиб чиқиши мумкин.\n"
                  "• Икки соат сотилса, иккаласининг рақами керак.\n"
                  f"• Соат SAP'да ҳали бошқа дўкон ёки марказий омборда бўлса, уни шу дўконга ўтказишса, дастур {NUMBERS_DAYS} кун ичида ўзи давом этади.\n"
                  "• Кейин хато чиқса, кредит-нота керак.\n"
                  "• Аввал <b>битта</b> фактура бўлади ва дастур кутади. Уни SAP'да текшириб, ✅ босасиз.\n\n"
                  "Бухгалтерия ёзма рози бўлсагина ёқинг."),
}
SWITCHES = {"pay": ("pay_from", "pay_checked", "paid_on IS NOT NULL"), "real": ("real_from", "real_checked", "made_on IS NOT NULL"),
            "batch": ("batch_from", "batch_checked", "made_on IS NOT NULL AND 'batch' = ANY(needs)"),
            "serial": ("serial_from", "serial_checked", "made_on IS NOT NULL AND 'serial' = ANY(needs)")}
TARGETS = [f"{verb}{what}" for what in SWITCHES for verb in ("", "no", "ok")]  # pay / nopay / okpay / real / noreal / okreal / batch / ...


def ask_buttons(target: str, prefix: str) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Бухгалтерия рози, ёқиш", "callback_data": f"{prefix}:{target.removeprefix('ask')}"}],
                                [{"text": "↩️ Орқага", "callback_data": f"{prefix}:show"}]]}


def buttons(sw: dict[str, Any], n: dict[str, int], prefix: str) -> list[list[dict[str, str]]]:
    out = []
    more = [(kind, " ".join(NAMES[kind]), n[f"made_{kind}"]) for kind in KINDS] if sw["real_from"] else []
    for what, name, done in (("pay", "💵 Тўловлар", n["paid"]), ("real", "🧾 Ҳақиқий фактура", n["made"]), *more):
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
        elif sw["program"] < {"batch": NUMBERS_PROGRAM, "serial": SERIAL_PROGRAM}.get(what, PROGRAM) or not sw["seen_at"] or now_local() - sw["seen_at"] > timedelta(minutes=10):
            refused = "Офисда янги mg-sales-gate.mjs ишлаб турмаяпти. Уни алмаштириб ишга туширинг, кейин ёқинг"
        elif what in KINDS and not sw["real_from"]:
            refused = "Аввал 🧾 ҳақиқий фактурани ёқинг"
        elif what in KINDS and not sw["numbers"]:
            refused = NO_SEARCH
        else:
            await execute(f"UPDATE mg_gate_switch SET {since} = now(), {checked} = FALSE, set_by = %s, set_at = now()", (by,))
    elif target.startswith("no"):
        both = ", batch_from = NULL, serial_from = NULL" if what == "real" else ""  # they are nothing without it
        await execute(f"UPDATE mg_gate_switch SET {since} = NULL, {checked} = FALSE{both}, set_by = %s, set_at = now()", (by,))
    elif not await execute(f"UPDATE mg_gate_switch s SET {checked} = TRUE, set_by = %s, set_at = now() "  # an old ✅ in the chat lifts nothing
                           f"WHERE EXISTS (SELECT 1 FROM mg_gate_finish WHERE made_at >= s.{since} AND {done})", (by,)):
        refused = "Текширадиган биринчиси ҳали йўқ"
    else:  # those that waited for this ✅ follow at once
        await execute("UPDATE mg_gate_finish SET next_at = now() WHERE state = 'open' AND made_on IS NULL AND NOT person")
    await log_action(agent="mg-sales-gate", action=f"switch_{target}{'_refused' if refused else ''}", target_system="postgres",
                     status="failure" if refused else "success", run_id=run_id, mode="write", payload={}, error_message=refused or None)
    return refused
