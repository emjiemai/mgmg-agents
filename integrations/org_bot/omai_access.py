"""Who may use OMAI, the warehouse manager (2026-12-02, the owner: «we have admin panel, we are gonna use it from there»).

OMAI is a separate service (repo emjiemai/OMAI, its own bot and database) that reads mgmg-db through the read-only
``omai_feed`` functions, the people among them (``omai_feed.people()``: Telegram id, name, role, status, ака/опа,
work days, the OMAI role and warehouse below). So OMAI has no logins, PINs or web admin page: a person registers in
OPS Manager Bot as usual, the admin approves them, and on their /xodimlar card (Admin Bot) sets their OMAI role:

- **NULL** (not set) = by their role here: the Director → «раҳбар», Омбор → «омборчи» at warehouse 01, IT → «IT»;
  anyone else has no OMAI access until the admin gives a role;
- an explicit OMAI role (``employees.omai_role``) — and for «омборчи» / «дўкон масъули» the SAP warehouse they work
  at (``employees.omai_location``, SAP's own WhsCode);
- **'none'** = no OMAI access even if their role here would give one.

Roles that approve stock corrections and see values in OMAI (менежер, бухгалтер, раҳбар) are given by the admin, and
the Director is told each time with ⛔ to take it back — the same as data access (``data_access.py``). The person is
told in OPS Manager Bot and pointed to OMAI's bot. Every change goes to ``employee_changes``; removal clears it.
"""

from __future__ import annotations

from typing import Any

from integrations.common.config import settings
from integrations.telegram.bot import escape

# OMAI's role codes (its ``omai.models.Role``) → what people read.
ROLES: dict[str, str] = {
    "staff": "омборчи",
    "custodian": "дўкон масъули",
    "checker": "текширувчи",
    "manager": "менежер",
    "accountant": "бухгалтер",
    "owner": "раҳбар",
    "it": "IT",
}
# Two-letter codes for the picker's buttons (callback data stays short).
SHORT: dict[str, str] = {"st": "staff", "cu": "custodian", "ch": "checker", "ma": "manager", "ac": "accountant",
                         "ow": "owner", "it": "it", "no": "none", "df": ""}
LONG = {v: k for k, v in SHORT.items() if v}
# The OMAI role a person has when the admin hasn't set one — by their role here (the owner's three obvious ones).
DEFAULTS: dict[str, str] = {"operatsion_direktor": "owner", "ombor": "staff", "it": "it"}
DEFAULT_LOCATION: dict[str, str] = {"ombor": "01"}
APPROVERS = frozenset({"manager", "accountant", "owner"})   # approve corrections, see values
LOCATION_ROLES = frozenset({"staff", "custodian"})          # work at one warehouse


def effective(employee: dict[str, Any] | None) -> tuple[str | None, str | None, bool]:
    """(OMAI role or None, warehouse or None, whether it comes from their role here). The same rule OMAI applies to
    ``omai_feed.people()`` (``omai/people.py``)."""
    if not employee or employee.get("status", "active") != "active":
        return None, None, False
    explicit = (employee.get("omai_role") or "").strip()
    if explicit == "none":
        return None, None, False
    if explicit in ROLES:
        loc = (employee.get("omai_location") or "").strip() or None
        return explicit, loc if explicit in LOCATION_ROLES else None, False
    role = DEFAULTS.get(employee.get("role") or "")
    if role is None:
        return None, None, True
    return role, DEFAULT_LOCATION.get(employee.get("role") or "") if role in LOCATION_ROLES else None, True


def label(employee: dict[str, Any]) -> str:
    role, loc, by_default = effective(employee)
    if role is None:
        return "йўқ"
    text = ROLES[role] + (f" · {loc}" if loc else "")
    return f"{text} (ролига кўра)" if by_default else text


def card_line(employee: dict[str, Any]) -> str:
    return f"OMAI (омбор): {label(employee)}"


def card_button(employee: dict[str, Any]) -> dict[str, str]:
    return {"text": f"🏬 OMAI: {label(employee)}", "callback_data": f"omai:{employee['id']}"}


def picker_view(employee: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Role buttons: «омборчи» and «дўкон масъули» go on to the warehouse."""
    name = (employee.get("full_name") or "").strip() or employee.get("display_name") or "—"
    current, _loc, _d = effective(employee)
    rows = [[{"text": f"{'✅ ' if current == code else ''}{text}", "callback_data": f"omr:{LONG[code]}:{employee['id']}"}]
            for code, text in ROLES.items()]
    default = DEFAULTS.get(employee.get("role") or "")
    rows.append([{"text": "↺ Ролига кўра" + (f" ({ROLES[default]})" if default else " (OMAI'сиз)"),
                  "callback_data": f"omr:df:{employee['id']}"}])
    rows.append([{"text": "⛔ OMAI'сиз", "callback_data": f"omr:no:{employee['id']}"}])
    rows.append([{"text": "← Орқага", "callback_data": f"emp:{employee['id']}"}])
    text = (f"🏬 <b>OMAI — {escape(name)}</b>\nҳозир: {escape(label(employee))}\n\n"
            "Омбор ботидаги ролини танланг. Менежер, бухгалтер ва раҳбар омбордаги тузатишларни тасдиқлайди ва "
            "қийматларни кўради — улар берилса Директорга хабар боради.")
    return text, {"inline_keyboard": rows}


def location_view(employee: dict[str, Any], role: str, warehouses: list[tuple[str, str]]) -> tuple[str, dict[str, Any]]:
    """The SAP warehouse an «омборчи» / «дўкон масъули» works at (SAP's own codes)."""
    name = (employee.get("full_name") or "").strip() or employee.get("display_name") or "—"
    short = LONG[role]
    rows = [[{"text": f"{code} — {whs_name}"[:60], "callback_data": f"oml:{short}:{code}:{employee['id']}"}]
            for code, whs_name in warehouses if len(f"oml:{short}:{code}:{employee['id']}") <= 64]
    rows.append([{"text": "← Орқага", "callback_data": f"omai:{employee['id']}"}])
    return (f"🏬 <b>{escape(name)}</b> — {ROLES[role]}.\nҚайси омборда ишлайди?"), {"inline_keyboard": rows}


def person(employee: dict[str, Any]) -> str:
    from integrations.org_bot.roles import ROLE_LABELS

    name = (employee.get("full_name") or "").strip() or employee.get("display_name") or "—"
    return f"{name} ({ROLE_LABELS.get(employee.get('role') or '', employee.get('role') or '')})"


def director_notice(before: dict[str, Any], after: dict[str, Any], by: str) -> tuple[str, dict[str, Any] | None] | None:
    """When an approving role is given or taken: what the Director sees (⛔ takes it back). None otherwise."""
    old, _l, _d = effective(before)
    new, _l2, _d2 = effective(after)
    if old == new or not ({old, new} & APPROVERS):
        return None
    who = escape(person(after))
    if new in APPROVERS:
        text = (f"🏬 <b>OMAI (омбор)</b>\n{who} энди OMAI'да «{ROLES[new]}»: омбордаги тузатишларни тасдиқлайди ва "
                f"қийматларни кўради.\nБерган: админ ({escape(by)}).")
        return text, {"inline_keyboard": [[{"text": "⛔ Олиб ташлаш", "callback_data": f"omx:{after['id']}"}]]}
    now = ROLES[new] if new else "OMAI'сиз"
    return (f"🏬 <b>OMAI (омбор)</b>\n{who} энди OMAI'да тасдиқлай олмайди ({escape(now)}).\n"
            f"Ўзгартирган: админ ({escape(by)})."), None


def employee_notice(employee: dict[str, Any]) -> str:
    """What the person is told in OPS Manager Bot."""
    role, loc, _d = effective(employee)
    bot = settings.omai_bot_username.lstrip("@")
    if role is None:
        return "🏬 OMAI омбор ботидан фойдаланиш имконингиз ёпилди."
    where = f" ({loc} омбор)" if loc else ""
    return (f"🏬 Сизга OMAI омбор ботида «{ROLES[role]}» роли берилди{where}. Ботни очинг: @{escape(bot)} ва "
            "/start юборинг — топшириқлар ва эслатмалар шу ерга келади.")
