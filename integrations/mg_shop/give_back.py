"""Goods that come back become real in SAP by themselves (2026-12-23, the owner: «can we make it possible to return automatically … faqat Murod
aka otmen qila olar ekan MGdan, qolganlar faqat kirita olarkan»; spec 42). Its own switch on ``/mgsotuv``, off until ↩️.

    a return, a cancelled sale:  draft credit memo → real, then the money goes back out of the account MG names
    an exchange:                 the same for the old goods (paid back in cash), then the new ones as any sale (that cash + the difference)

Only while 💵 and 🧾 are on and checked, only for a receipt made after ↩️, only by the people ticked here (MG says who made each receipt),
only once the sale itself is real and paid in SAP. A batch or serial number is the one the program gave that sale (``chosen``; SAP doesn't show it
on an invoice); not clear which → the draft stays for a person. The first return and the first exchange each wait for ✅. What is due and what
came of it is in ``finish.py``.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from html import escape
from typing import Any, Callable

from integrations.mg_shop import finish
from integrations.mg_shop.client import MgShopClient, MgShopError

TARGETS = ("back", "noback", "okback", "okswap")
WHO = "who:"               # mgg:who:<MG user id>
NAME = "↩️ Қайтариш ва алмаштириш"

ASK = ("↩️ <b>MG → SAP: қайтариш ва алмаштириш</b>\n"
       "Шу пайтдан кейин MG'да товар қайтса, сотув бекор қилинса ёки алмаштирилса, SAP'га ўзи киради.\n\n"
       "• <b>Қайтариш, бекор қилиш:</b> кредит-нота ҳақиқий бўлади, товар омборга қайтади, пул MG'да танланган счётдан чиқади.\n"
       "• <b>Алмаштириш:</b> касса чекидагидек иккита ҳужжат бўлади. Эски товар нақд қайтади, янгиси ўша нақд ва фарқи билан тўланади. "
       "Нақд счётида эски товар суммаси бир марта чиқим, бир марта кирим бўлиб кўринади.\n"
       "• Фақат сотувнинг ўзи SAP'да ҳақиқий ва тўланган бўлса. Эски фактурага тегилмайди.\n"
       "• Партия ва серия рақами сотилган пайтдагиси бўлади. Қайсилиги аниқ бўлмаса, қоралама қолади.\n"
       "• Қарз, совға карта, кешбэк ва банк ўтказмаси бухгалтерияда қолади.\n"
       "• Биринчи қайтариш ва биринчи алмаштиришдан кейин дастур кутади. SAP'да текшириб, ✅ босасиз.\n\n"
       "<b>Ким қайтара олади?</b> Фақат белгиланган одамнинг қайтариши ўзи киради, бошқаларники қоралама бўлиб қолади ва сизга айтилади.\n\n"
       "Бу ҳақиқий солиқ ҳужжати. Бухгалтерия рози бўлса, ёқинг.")


async def people(prefix: str, client: Callable[[], Any] = MgShopClient) -> tuple[str, dict[str, Any]]:
    """The question and its buttons: MG's people, the allowed ones ticked."""
    from integrations.common.db import fetch_one
    from integrations.common.translit import name_to_cyrillic

    sw = await fetch_one("SELECT back_from, back_by FROM mg_gate_switch") or {"back_from": None, "back_by": []}
    try:
        async with client() as mg:
            users = [u for u in (await mg.boot()).get("users") or [] if u.get("active") or str(u.get("id")) in sw["back_by"]]
    except (MgShopError, OSError) as exc:
        return f"❗️ MG жавоб бермаяпти, одамлар рўйхати олинмади ({escape(type(exc).__name__)}). Бироздан кейин қайта босинг.", {
            "inline_keyboard": [[{"text": "↩️ Орқага", "callback_data": f"{prefix}:show"}]]}
    rows = [[{"text": f"{'✅' if str(u['id']) in sw['back_by'] else '⬜️'} {name_to_cyrillic(str(u['name']))}", "callback_data": f"{prefix}:{WHO}{u['id']}"}]
            for u in users[:40] if len(str(u["id"])) <= 40]
    if sw["back_by"] and not sw["back_from"]:
        rows.append([{"text": "▶️ Бухгалтерия рози, ёқиш", "callback_data": f"{prefix}:back"}])
    return ASK, {"inline_keyboard": [*rows, [{"text": "↩️ Орқага", "callback_data": f"{prefix}:show"}]]}


async def tick_person(user_id: str, by: str, run_id: uuid.UUID, client: Callable[[], Any] = MgShopClient) -> str:
    """One person on or off the list; "" or why not. Taking the last one off closes the switch."""
    from integrations.common.db import execute, fetch_one, log_action

    if not re.fullmatch(r"[\w-]{1,40}", user_id):
        return "Бундай одам йўқ"
    sw = await fetch_one("SELECT back_by, back_names FROM mg_gate_switch")
    if not sw:
        return "Аввал дарвозанинг ўзини ёқинг"
    who = dict(zip(sw["back_by"], sw["back_names"]))
    if user_id in who:
        del who[user_id]
    else:
        try:
            async with client() as mg:
                name = next((str(u["name"]) for u in (await mg.boot()).get("users") or [] if str(u.get("id")) == user_id), None)
        except (MgShopError, OSError):
            return "MG жавоб бермаяпти"
        if name is None:
            return "MG'да бундай одам йўқ"
        who[user_id] = name[:80]
    await execute("UPDATE mg_gate_switch SET back_by = %s, back_names = %s, back_from = CASE WHEN %s THEN back_from END, set_by = %s, set_at = now()",
                  (list(who), list(who.values()), bool(who), by))
    await log_action(agent="mg-sales-gate", action="return_people", target_system="postgres", status="success", run_id=run_id, mode="write", payload={"people": len(who)})
    return ""


async def set_switch(target: str, by: str, run_id: uuid.UUID) -> str:
    """"" or why not (shown to the person). Switched on, it starts from now, with one return and one exchange only."""
    from integrations.common.db import execute, fetch_one, log_action
    from integrations.common.timeutil import now_local

    sw, refused = await fetch_one("SELECT * FROM mg_gate_switch"), ""
    if target == "back":
        if not sw or not sw["enabled"]:
            refused = "Аввал дарвозанинг ўзини ёқинг"
        elif sw["program"] < finish.BACK_PROGRAM or not sw["seen_at"] or now_local() - sw["seen_at"] > timedelta(minutes=10):
            refused = "Офисда янги mg-sales-gate.mjs ишлаб турмаяпти. Уни алмаштириб ишга туширинг, кейин ёқинг"
        elif not (sw["pay_from"] and sw["pay_checked"] and sw["real_from"] and sw["real_checked"]):
            refused = "Аввал 💵 тўловлар ва 🧾 ҳақиқий фактура ёқилган ва биринчиси ✅ тасдиқланган бўлсин"
        elif not sw["back_by"]:
            refused = "Аввал ким қайтара олишини белгиланг"
        else:
            await execute("UPDATE mg_gate_switch SET back_from = now(), back_checked = FALSE, swap_checked = FALSE, set_by = %s, set_at = now()", (by,))
    elif target == "noback":
        await execute("UPDATE mg_gate_switch SET back_from = NULL, set_by = %s, set_at = now()", (by,))
    else:
        swap = target == "okswap"
        if not await execute(f"UPDATE mg_gate_switch s SET {'swap' if swap else 'back'}_checked = TRUE, set_by = %s, set_at = now() "  # an old ✅ in the chat lifts nothing
                             f"WHERE EXISTS (SELECT 1 FROM mg_gate_finish f WHERE f.made_at >= s.back_from AND f.original IS NOT NULL AND f.swap = %s AND {finish.OURS})", (by, swap)):
            refused = "Текширадиган биринчиси ҳали йўқ"
        else:
            await execute("UPDATE mg_gate_finish SET next_at = now() WHERE state = 'open' AND original IS NOT NULL")
    await log_action(agent="mg-sales-gate", action=f"switch_{target}{'_refused' if refused else ''}", target_system="postgres",
                     status="failure" if refused else "success", run_id=run_id, mode="write", payload={}, error_message=refused or None)
    return refused


def news(by: dict[str, list[dict[str, Any]]]) -> list[str]:
    """What the admin hears once about returns; ``by``: the rows of each code. Receipt numbers and names only."""
    from integrations.common.translit import name_to_cyrillic

    out = []
    if rows := by["first_back"]:
        out.append(f"↩️ Биринчи қайтариш SAP'да: {finish._refs(rows)}. Кредит-нота ҳақиқий, пули чиқди. Бухгалтерия товар, счёт ва суммани текширсин; тўғри бўлса, "
                   "/mgsotuv да ✅ босинг. Унгача кейингиси қилинмайди")
    if rows := by["first_swap"]:
        out.append(f"🔄 Биринчи алмаштириш SAP'да: {finish._refs(rows)}. Эски товар кредит-нотаси ва янги товар фактураси ҳақиқий, иккиси ҳам ёпилди. Бухгалтерия текширсин; "
                   "тўғри бўлса, /mgsotuv да ✅ босинг. Унгача кейингиси қилинмайди")
    if rows := by[finish.WHICH]:
        out.append(f"• {finish._refs(rows)}: қайтган товарнинг партия ёки серия рақами аниқ эмас. Кредит-нота қоралама қолди: рақамини бухгалтер танлаб, Add босади, "
                   "пулини кейин дастур ўзи чиқаради")
    if rows := by["swap_left"]:
        out.append(f"• {finish._refs(rows)}: алмаштиришнинг қайтган томони бухгалтерияда қолди, шунинг учун янги товарнинг фактураси ва тўловини ҳам бухгалтерия киритади")
    for code in finish.TOLD_BACK:
        if rows := [r for r in by[code] if r["ref"].endswith("-R")]:
            names = sorted({name_to_cyrillic(n) if code == "who" else n for r in rows for n in r["names"] or []})  # a person; else ways of paying
            out.append(f"• Қайтаришни бухгалтерия қўлда киритади — {finish.WHY[code]}: {finish._refs(rows)}" + (f" ({escape(', '.join(names))})" if names else ""))
    return out


def status_lines(sw: dict[str, Any], n: dict[str, int], stamp: Any) -> list[str]:
    if not sw["back_from"]:
        return [f"{NAME}: ⏸ кредит-нота қоралама тушади, уни ва пулини бухгалтер киритади"] if sw["real_from"] else []
    from integrations.common.translit import name_to_cyrillic

    out = [f"{NAME}: ▶️ {stamp(sw['back_from'])} дан кейинги чеклар · қилинди {n['back']} · кутмоқда {n['back_open']} · бухгалтерия қўлда {n['back_hand']}",
           f"   Рухсат: {escape(', '.join(name_to_cyrillic(x) for x in sw['back_names']))}"]
    if sw["program"] < finish.BACK_PROGRAM:
        out.append("   ⚠️ Офисда ҳали эски дастур ишлаяпти: қайтариш ва алмаштириш ҳозирча қоралама қолади. Янги mg-sales-gate.mjs қўйилса, ўзи давом этади")
    if n["back_made"] and not sw["back_checked"]:
        out.append("   ⏳ Биринчи қайтариш SAP'да. Бухгалтерия текширгач, ✅ босинг, кейин давом этади")
    if n["swap_made"] and not sw["swap_checked"]:
        out.append("   ⏳ Биринчи алмаштириш SAP'да. Бухгалтерия текширгач, ✅ босинг, кейин давом этади")
    return out


def buttons(sw: dict[str, Any], n: dict[str, int], prefix: str) -> list[list[dict[str, str]]]:
    if not sw["real_from"]:
        return []
    if not sw["back_from"]:
        return [[{"text": f"{NAME}: ▶️ ёқиш", "callback_data": f"{prefix}:askback"}]]
    out = [[{"text": f"{name}: ✅ биринчиси тўғри, давом", "callback_data": f"{prefix}:ok{what}"}]
           for what, name in (("back", "↩️ Қайтариш"), ("swap", "🔄 Алмаштириш")) if n[f"{what}_made"] and not sw[f"{what}_checked"]]
    return [*out, [{"text": f"{NAME}: ⏸ тўхтатиш", "callback_data": f"{prefix}:noback"}], [{"text": "👤 Ким қайтара олади", "callback_data": f"{prefix}:askback"}]]
