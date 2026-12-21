"""Agent — CEO Daily Brief: the five numbers (A2), who didn't report, attendance (A4).

Runs every morning at 08:00 Tashkent time. One short Telegram message, in
Uzbek Cyrillic like every bot message:

    ☀️ CEO кунлик ҳисоботи — 26.09.2026. 08:00 Тошкент

    📊 Рақамлар
    📈 Кечаги сотув: $12,340.00 (8 та буюртма)
    💳 Бугунги тўловлар: 2 та — 15 000 000 сўм

    🔴 Ҳисобот юбормаганлар (25.09.2026): 1 / 5
       • Алишер Каримов (IT)

    🟡 Давомат (25.09.2026): 1 киши кечикди — 14 кишидан
       • Ширин Умматова — 35 дақиқа кечикди (09:35)

The numbers are A2 from the owner's plan (ЭМЖИЕМ AI Агентлар Тизими):
yesterday's sales, stock value, customer debt, today's payments — with the
change since the previous brief where the two days are comparable.

2026-10-16, the owner: «Касса» (money in the bank) is out — the brief leads
with what the company is working towards instead: the vision and mission
(``COMPANY_VISION`` / ``COMPANY_MISSION``, hidden until set), this month's
goals (/maqsad, how far each is against the month's pace), the tasks
(overdue, blocked, waiting for the Director's check, due today) and the
daily reports. Cash stays in 1C and the analyst («пул қолдиғи»).

2026-11-04, the owner: «Захира» (stock) and «Мижоз қарзи» (customer debt) are out of the brief too —
the numbers left are yesterday's sales and today's payments. Both are still read and stored with the
brief (``five_numbers_json``, ``daily_briefs``) for the analyst; the receivables agent keeps the debt.

Honesty rules, because a wrong number here is worse than none:
  * A SAP feed that hit its push row limit gives a lower bound: "камида",
    with a footnote. See integrations/sap/figures.py.
  * Today's payments come from approved written permissions (B1 makes that
    form the single channel for spending). A request whose date can't be read
    is counted as "sana aniq emas", never put on a guessed day.
  * A feed that failed or never arrived reads "маълумот йўқ".
  * Attendance is yesterday's, from Verifix, only once VERIFIX_CLIENT_ID and
    VERIFIX_CLIENT_SECRET are set (integrations/verifix/attendance.py has the
    rules for late / absent / excused).

Run:
    python agents/ceo-daily-brief/agent.py            # send
    python agents/ceo-daily-brief/agent.py --dry-run  # print, send nothing
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

# The folder name contains a hyphen, so this file cannot be imported as a
# package. Put the project root on sys.path and run it as a script instead.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from integrations.common.config import settings
from integrations.common.db import close_pool, execute, fetch_all, fetch_one, log_action
from integrations.common.logging_setup import setup_logging
from integrations.common.money import format_money, format_money_by_currency
from integrations.common.timeutil import fmt_date, now_local, now_utc, to_local, today_local
from integrations.org_bot import permissions
from integrations.org_bot import store as org_store
from integrations.org_bot.notify import notify_directors
from integrations.org_bot.roles import DIRECTOR_ROLE, ROLE_LABELS
from integrations.sap import figures
from integrations.sap.figures import Figure
from integrations.sap.models import ARAging, ARInvoice, doc_balance
from integrations.telegram.bot import escape
from integrations.billz import sales as billz_sales
from integrations.onec import cash as onec_cash
from integrations.reports import brief_parts
from integrations.verifix import attendance

AGENT = "ceo-daily-brief"
log = setup_logging(AGENT)

# Only this bot's token is needed to deliver — other agents' settings (the
# Lead Agent's Google keys, say) must not block the brief if they're unset.
REQUIRED_SETTINGS = {"ops_manager_bot_telegram_bot_token"}

# How many names to list before collapsing into "+N more".
MAX_LINES = 5

# A SAP feed older than this is shown as "not updated since …", not as today's number.
STALE_AFTER_DAYS = 3
# The gateway pushes every 30 minutes, day and night. No push for this long
# means its computer or task has stopped (2026-10-03 14:13 → 06.10: three
# briefs showed Saturday's numbers as today's): every SAP figure then says when
# it is from, the brief opens with a warning, and the admin is told.
SAP_SILENT_HOURS = 3


@dataclass
class PaymentsDue:
    """Approved written payments due on one day."""

    totals: dict[str, int] = field(default_factory=dict)
    count: int = 0
    unclear: int = 0  # approved, with an amount, but no readable date


@dataclass
class BriefData:
    """Everything the brief needs, plus a record of what could not be fetched."""

    aging: ARAging | None = None
    aging_capped: bool = False
    sales: Figure | None = None
    # What "sales" counts: A/R invoices from the full SAP push (2026-10-03),
    # or sales orders from the gateway's capped feed until that push runs.
    sales_unit: str = "буюртма"
    inventory: Figure | None = None
    payments: PaymentsDue | None = None
    # Rows from the last day employees were asked for a daily report (see
    # store.report_results_before); None when that fetch failed.
    report_rows: list[dict[str, Any]] | None = None
    # The previous brief's five numbers, for the "since yesterday" change.
    previous: dict[str, Any] = field(default_factory=dict)
    # When SAP last pushed anything successfully (Tashkent time); None = never / unknown.
    sap_pushed_at: datetime | None = None
    # Yesterday from Verifix; None when Verifix isn't set up (section hidden).
    attendance: attendance.DaySummary | None = None
    attendance_failed: bool = False
    # This month's active goals (/maqsad) and the open tasks; None = the fetch failed.
    goals: list[dict[str, Any]] | None = None
    tasks: list[dict[str, Any]] | None = None
    # Yesterday's shop sales from BILLZ; None when BILLZ isn't set up (hidden).
    shop_sales: billz_sales.DaySales | None = None
    shop_sales_failed: bool = False
    errors: list[dict[str, str]] = field(default_factory=list)

    def note_failure(self, source: str, error: BaseException) -> None:
        """Record that one source could not be read."""
        self.errors.append({"source": source, "error": f"{type(error).__name__}: {error}"[:400]})
        log.error("Source '{}' failed: {}", source, error)


# --------------------------------------------------------------------- collect


async def collect() -> BriefData:
    """Fetch every part of the brief, tolerating individual source failures."""
    data = BriefData()
    today = today_local()
    names = [
        "sap_aging", "sap_invoice_push", "sap_orders", "sap_inventory", "sap_inventory_push", "sap_sales",
        "sap_stock_value", "payments", "daily_reports", "previous", "attendance", "billz", "goals", "tasks",
        "sap_pushed_at",
    ]
    results = await asyncio.gather(
        _fetch_aging(),
        _fetch_push("ar_aging_push"),
        _fetch_gateway("orders"),
        _fetch_gateway("inventory"),
        _fetch_push("gateway_push_inventory"),
        _fetch_gateway("sales"),
        _fetch_gateway("stock_value"),
        _fetch_payments_due(today),
        _fetch_report_results(),
        _fetch_previous(today),
        _fetch_attendance(today),
        _fetch_shop_sales(today),
        org_store.goals_for_months([today.replace(day=1)]),
        org_store.open_tasks_with_names(200),
        _fetch_sap_pushed_at(),
        return_exceptions=True,
    )
    by_name = dict(zip(names, results))
    for name, result in by_name.items():
        if isinstance(result, BaseException):
            data.note_failure(name, result)

    currency = settings.sap_default_currency
    if not isinstance(by_name["sap_pushed_at"], BaseException):
        data.sap_pushed_at = by_name["sap_pushed_at"]
    if not isinstance(by_name["sap_aging"], BaseException):
        data.aging = by_name["sap_aging"]
    if not isinstance(by_name["sap_invoice_push"], BaseException):
        data.aging_capped = figures.push_capped("invoices", by_name["sap_invoice_push"])
    yesterday = today - timedelta(days=1)
    sales_feed = by_name["sap_sales"]
    if not isinstance(sales_feed, BaseException) and sales_feed[1] and _fresh(sales_feed[0]):
        # The full push's invoices (2026-10-03) — what was actually sold.
        data.sales_unit = "ҳисоб-фактура"
        if sales_feed[0] < today:
            # Pushed before today: yesterday hadn't ended yet (or wasn't
            # pushed at all), so "0" would be a guess — 06.10 showed 0 for 05.10.
            data.sales = Figure(status="stale", as_of=sales_feed[0], since=data.sap_pushed_at)
        else:
            data.sales = figures.invoices_on(sales_feed[1], yesterday, currency, as_of=sales_feed[0])
    elif not isinstance(by_name["sap_orders"], BaseException):
        as_of, rows = by_name["sap_orders"]
        data.sales = _dated(figures.documents_on(rows, yesterday, currency, tool="orders", as_of=as_of))
        if as_of is not None and as_of < today and data.sales.ok:
            data.sales = Figure(status="stale", as_of=as_of, since=data.sap_pushed_at)
    stock_feed = by_name["sap_stock_value"]
    if not isinstance(stock_feed, BaseException) and stock_feed[1] and _fresh(stock_feed[0]):
        # get_stock_value: SAP's own stock value summed per warehouse — the whole of it.
        data.inventory = figures.inventory_value(stock_feed[1], currency, as_of=stock_feed[0], complete=True)
    capped_feed = by_name["sap_inventory"]
    if (data.inventory is None or not data.inventory.ok) and not isinstance(capped_feed, BaseException) \
            and (data.inventory is None or capped_feed[1]):
        # No usable summary: the capped item rows ("камида") rather than nothing.
        as_of, rows = by_name["sap_inventory"]
        push = by_name["sap_inventory_push"]
        complete = not isinstance(push, BaseException) and bool((push or {}).get("complete"))
        data.inventory = _dated(figures.inventory_value(rows, currency, as_of=as_of, complete=complete))
    if not isinstance(by_name["payments"], BaseException):
        data.payments = by_name["payments"]
    if not isinstance(by_name["daily_reports"], BaseException):
        data.report_rows = by_name["daily_reports"]
    if not isinstance(by_name["previous"], BaseException):
        data.previous = by_name["previous"]
    if isinstance(by_name["attendance"], BaseException):
        data.attendance_failed = True
    else:
        data.attendance = by_name["attendance"]
    if not isinstance(by_name["goals"], BaseException):
        data.goals = by_name["goals"]
    if not isinstance(by_name["tasks"], BaseException):
        data.tasks = by_name["tasks"]
    if isinstance(by_name["billz"], BaseException):
        data.shop_sales_failed = True
    else:
        data.shop_sales = by_name["billz"]
    return data


async def _fetch_shop_sales(today: date) -> billz_sales.DaySales | None:
    """Yesterday's sales in the shops (BILLZ), or None when BILLZ isn't set up."""
    if not settings.billz_configured:
        return None
    return await billz_sales.load_day(today - timedelta(days=1), run_id=None, agent=AGENT)


async def _fetch_attendance(today: date) -> attendance.DaySummary | None:
    """Yesterday's late arrivals and absences, or None when Verifix isn't set up."""
    if not settings.verifix_configured:
        return None
    yesterday = today - timedelta(days=1)
    recs = await attendance.load(yesterday, yesterday, run_id=None, agent=AGENT)
    return attendance.summarize(recs, yesterday)


async def _fetch_sap_pushed_at() -> datetime | None:
    """When the SAP gateway last pushed anything successfully (Tashkent time)."""
    row = await fetch_one(
        "SELECT max(occurred_at) AS at FROM agent_actions WHERE agent = 'sap-gateway-push' AND status = 'success'"
    )
    return to_local(row["at"]) if row and row["at"] else None


def sap_silent(data: BriefData, now: datetime | None = None) -> bool:
    """SAP has pushed before, but not for SAP_SILENT_HOURS — its numbers are from the past."""
    if data.sap_pushed_at is None:
        return False
    now = now or now_local()
    return now - data.sap_pushed_at > timedelta(hours=SAP_SILENT_HOURS)


def _since(moment: datetime | None) -> str:
    return f"{moment:%d.%m %H:%M}" if moment else ""


def sap_notice(data: BriefData) -> str | None:
    """The warning that opens the brief when SAP has gone quiet."""
    if not sap_silent(data):
        return None
    return (f"SAP {_since(data.sap_pushed_at)} дан бери маълумот юбормаяпти — "
            "сотув, захира ва қарз рақамлари шу вақтга тегишли.")


def _fresh(as_of: date | None) -> bool:
    """Whether a feed pushed on ``as_of`` is recent enough to show as today's number."""
    return as_of is not None and (today_local() - as_of).days <= STALE_AFTER_DAYS


def _dated(figure: Figure) -> Figure:
    """Mark a figure stale when its feed hasn't been pushed for days."""
    if figure.as_of and not _fresh(figure.as_of):
        figure.status = "stale"
    return figure


async def _fetch_aging() -> ARAging:
    """Read the latest AR aging snapshot pushed by the SAP gateway's machine.

    Mirrors ``agents/receivables/agent.py``'s ``collect()`` (same source,
    same model), so both agents agree on what counts as open receivables.

    Raises:
        RuntimeError: if no snapshot has ever been pushed yet.
    """
    rows = await fetch_all(
        "SELECT snapshot_date, doc_entry, doc_num, card_code, card_name, doc_date, due_date, "
        "days_overdue, aging_bucket, currency, doc_total_tiyin, paid_to_date_tiyin, "
        "balance_due_tiyin, sales_person_code, sales_person_name, division, "
        "doc_currency, doc_total_fc_tiyin, paid_fc_tiyin "
        "FROM v_ar_aging_latest ORDER BY balance_due_tiyin DESC"
    )
    if not rows:
        raise RuntimeError(
            "No AR aging snapshot has been pushed yet — the SAP gateway push script "
            "(scripts/sap-gateway-push/) needs to run at least once."
        )

    invoices = [
        ARInvoice(
            doc_entry=r["doc_entry"],
            doc_num=r["doc_num"],
            card_code=r["card_code"],
            card_name=r["card_name"],
            doc_date=r["doc_date"],
            due_date=r["due_date"],
            days_overdue=r["days_overdue"],
            aging_bucket=r["aging_bucket"],
            currency=r["currency"],
            doc_total_tiyin=r["doc_total_tiyin"],
            paid_to_date_tiyin=r["paid_to_date_tiyin"],
            balance_due_tiyin=r["balance_due_tiyin"],
            sales_person_code=r["sales_person_code"],
            sales_person_name=r["sales_person_name"],
            division=r["division"],
            doc_currency=r["doc_currency"],
            doc_balance_tiyin=doc_balance(r["doc_total_fc_tiyin"], r["paid_fc_tiyin"]),
        )
        for r in rows
    ]
    aging = ARAging(snapshot_date=rows[0]["snapshot_date"], invoices=invoices)
    aging.total_open_tiyin = sum(i.balance_due_tiyin for i in invoices)
    aging.total_overdue_tiyin = sum(i.balance_due_tiyin for i in invoices if i.days_overdue > 0)
    for bucket in ("current", "1_30", "31_60", "61_90", "90_plus"):
        in_bucket = [i for i in invoices if i.aging_bucket == bucket]
        aging.bucket_totals_tiyin[bucket] = sum(i.balance_due_tiyin for i in in_bucket)
        aging.bucket_counts[bucket] = len(in_bucket)
    return aging


async def _fetch_push(action: str) -> dict[str, Any] | None:
    """The audit payload of the latest push of one kind: rows received, and
    ``complete`` when it came from a complete gateway tool (docs/sap-gateway-tools.md)."""
    row = await fetch_one(
        "SELECT payload FROM agent_actions WHERE agent = 'sap-gateway-push' AND action = %s "
        "ORDER BY occurred_at DESC LIMIT 1",
        (action,),
    )
    if row is None:
        return None
    return row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"] or "{}")


async def _fetch_gateway(tool: str) -> tuple[date | None, list[dict[str, Any]]]:
    """The latest pushed snapshot of one SAP gateway tool: (its day, raw rows)."""
    day, _arrived, raw = await brief_parts.gateway_snapshot(tool)
    return day, raw


async def _fetch_payments_due(day: date) -> PaymentsDue:
    """Approved written payments due on ``day`` (B1's register)."""
    due = PaymentsDue()
    for request in await org_store.approved_payment_requests(days=120):
        when = permissions.due_day(request)
        if when is None:
            # Only recent ones: an old approval with an unreadable date isn't news.
            decided = request.get("decided_at")
            if decided is not None and (now_utc() - decided).days <= 30:
                due.unclear += 1
            continue
        if when == day:
            currency = request.get("currency") or "UZS"
            due.totals[currency] = due.totals.get(currency, 0) + int(request["amount_tiyin"])
            due.count += 1
    return due


async def _fetch_report_results() -> list[dict[str, Any]]:
    """Who was asked for a daily report on the last asked day, and who answered.

    Empty if nobody has ever been asked, or if daily reports are switched off
    (otherwise it would keep naming the last asked day's non-reporters).
    """
    if not settings.daily_reports_enabled:
        return []
    return await org_store.report_results_before(today_local())


async def _fetch_previous(today: date) -> dict[str, Any]:
    """The five numbers from the last brief actually sent before today."""
    row = await fetch_one(
        "SELECT sections FROM daily_briefs WHERE brief_date < %s AND status = 'sent' "
        "ORDER BY brief_date DESC, generated_at DESC LIMIT 1",
        (today,),
    )
    if row is None:
        return {}
    sections = row["sections"] if isinstance(row["sections"], dict) else json.loads(row["sections"] or "{}")
    return sections.get("a2") or {}


# ---------------------------------------------------------------------- render


def render(data: BriefData) -> str:
    """Format the brief as a Telegram HTML message."""
    day = today_local()
    parts: list[str | None] = [
        f"<b>☀️ CEO кунлик ҳисоботи — {fmt_date(day)}.</b> <i>{now_local().strftime('%H:%M')} Тошкент</i>",
        "",
        f"⚠️ <b>{escape(sap_notice(data))}</b>\n" if sap_notice(data) else None,
        _render_compass(),
        _render_missed_reports(data),
        render_five(data),
        _render_shop_sales(data),
        _render_attendance(data),
    ]
    return "\n".join(p for p in parts if p is not None).rstrip()


def _money(totals: dict[str, int], *, short: bool = False) -> str:
    return format_money_by_currency([(amount, currency) for currency, amount in totals.items()], short=short)


def _change(key: str, totals: dict[str, int], data: BriefData, comparable: bool) -> str:
    """ " (кечагига ▲ $1,200.00)" when yesterday's number is comparable, else ""."""
    previous = data.previous.get(key) or {}
    if not comparable or previous.get("status") != "ok" or previous.get("capped"):
        return ""
    delta = figures.change(totals, previous.get("totals") or {})
    parts = [
        f"{'▲' if amount > 0 else '▼'} {format_money(abs(amount), currency)}"
        for currency, amount in delta.items()
        if amount
    ]
    return f" <i>(кечагига {', '.join(parts)})</i>" if parts else ""


def _figure_value(figure: Figure | None, key: str, data: BriefData, *, what: str) -> tuple[str, bool]:
    """The value text for one SAP figure, and whether it's a lower bound."""
    if figure is None:
        return "<i>маълумот йўқ</i>", False
    if figure.status == "no_data":
        return "<i>SAP'дан маълумот келмаган</i>", False
    if figure.status == "unknown_format":
        return "<i>SAP маълумоти ўқилмади</i>", False
    if figure.status == "stale":
        when = _since(figure.since) or fmt_date(figure.as_of)
        return f"<i>SAP маълумоти {when} дан бери янгиланмаган</i>", False
    if not figure.totals:
        text = f"0 ({what} йўқ)" if not figure.capped else "<i>аниқлаб бўлмади</i>*"
        return text, figure.capped
    value = escape(_money(figure.totals))
    if figure.capped:
        value = f"камида {value}*"
    return value + _change(key, figure.totals, data, comparable=not figure.capped), figure.capped


def render_five(data: BriefData) -> str:
    """The five-number block (A2)."""
    lines = ["📊 <b>Рақамлар</b>"]
    lower_bound = False

    sales, capped = _figure_value(data.sales, "sales", data, what=data.sales_unit)
    if data.sales is not None and data.sales.ok and data.sales.count:
        sales += f" ({data.sales.count} та {data.sales_unit}, 08:00 гача SAP'га киритилгани)"
    lines.append(f"📈 Кечаги сотув: {sales}")
    lower_bound |= capped
    # «Захира» and «Мижоз қарзи» are out (2026-11-04, the owner) — still stored, see five_numbers_json.

    if data.payments is None:
        lines.append("💳 Бугунги тўловлар: <i>маълумот йўқ</i>")
    else:
        pay = data.payments
        text = f"{pay.count} та — {escape(_money(pay.totals))}" if pay.count else "йўқ"
        if pay.unclear:
            text += f" <i>({pay.unclear} та тасдиқланган сўровда сана аниқ эмас)</i>"
        lines.append(f"💳 Бугунги тўловлар: {text}")

    if lower_bound:
        lines.append("<i>* SAP'дан фақат чекланган миқдордаги ёзув келди — рақам тўлиқ эмас.</i>")
    return "\n".join(lines) + "\n"


def _totals_by_currency(invoices: list[ARInvoice], *, overdue_only: bool) -> dict[str, int]:
    """Open balances per currency, each invoice as written (so'm) once SAP sends that."""
    totals: dict[str, int] = {}
    for invoice in invoices:
        if overdue_only and invoice.days_overdue <= 0:
            continue
        amount, currency = invoice.as_written
        totals[currency] = totals.get(currency, 0) + amount
    return totals


def _debt_basis(aging: ARAging) -> str:
    """"invoice" once amounts are the invoices' own (so'm), "local" while they're SAP's USD."""
    return "invoice" if any(i.as_written[1] != i.currency for i in aging.invoices) else "local"


def _render_missed_reports(data: BriefData) -> str | None:
    """Who didn't send OPS Manager Bot their daily report on the last asked day."""
    if data.report_rows is None:
        return "📋 <b>Кунлик ҳисоботлар</b>\n   ⚠️ Маълумот мавжуд эмас\n"
    if not data.report_rows:
        # Said out loud: nobody was asked (daily reports switched off, or no
        # working day yet) — not "everyone reported".
        return "📋 <b>Кунлик ҳисоботлар:</b> кеча ҳеч кимдан сўралмаган\n"

    day_label = fmt_date(data.report_rows[0]["report_date"])
    total = len(data.report_rows)
    missed = [r for r in data.report_rows if r["status"] != "submitted"]
    if not missed:
        return f"🟢 <b>Кунлик ҳисоботлар ({day_label}):</b> ҳаммаси юборди ({total}/{total})\n"

    lines = [f"🔴 <b>Ҳисобот юбормаганлар ({day_label}): {len(missed)} / {total}</b>"]
    for row in missed[:MAX_LINES]:
        role = ROLE_LABELS.get(row["role"], row["role"])
        lines.append(f"   • {escape(row['display_name'])} ({escape(role)})")
    if len(missed) > MAX_LINES:
        lines.append(f"   <i>+яна {len(missed) - MAX_LINES} та</i>")
    return "\n".join(lines) + "\n"


def _render_shop_sales(data: BriefData) -> str | None:
    """Yesterday in the shops (hidden until BILLZ is set up)."""
    if data.shop_sales_failed:
        return "🛍 <b>Дўконлар (Billz)</b>\n   ⚠️ Billz'дан маълумот олиб бўлмади\n"
    if data.shop_sales is None:
        return None
    return billz_sales.render_day(data.shop_sales, MAX_LINES)


def _render_attendance(data: BriefData) -> str | None:
    """Yesterday's late arrivals and absences (hidden until Verifix is set up)."""
    if data.attendance_failed:
        return "🕘 <b>Давомат</b>\n   ⚠️ Verifix'дан маълумот олиб бўлмади\n"
    if data.attendance is None:
        return None
    return attendance.render_day(data.attendance, MAX_LINES)


# ------------------------------------------------------------------ the image
#
# 2026-10-05, the owner: the brief as a long text was overwhelming, so the
# Director gets it as one designed picture (integrations/reports/templates/
# brief.html) whose layout never changes; ``view`` turns BriefData into that
# template's values. The text above stays: it is what's stored, what the
# Director's questions read, and what is sent if the picture can't be drawn.

NBSP = " "


_split = brief_parts.split_value


def _delta(key: str, totals: dict[str, int], data: BriefData, comparable: bool) -> tuple[str, str] | None:
    """The change since the last brief as (text, "up"/"down"), or None."""
    previous = data.previous.get(key) or {}
    if not comparable or previous.get("status") != "ok" or previous.get("capped"):
        return None
    delta = {c: a for c, a in figures.change(totals, previous.get("totals") or {}).items() if a}
    if len(delta) != 1:
        return None
    currency, amount = next(iter(delta.items()))
    return f"{format_money(abs(amount), currency, short=True)} кечагига", "up" if amount > 0 else "down"


def _figure_row(figure: Figure | None, key: str, label: str, icon: str, unit_word: str, data: BriefData) -> dict[str, Any]:
    row = brief_parts.figure_row(label, icon)
    if figure is None:
        return {**row, "tone": "muted", "number": "маълумот йўқ"}
    if figure.status == "no_data":
        return {**row, "tone": "muted", "number": "SAP'дан келмаган"}
    if figure.status == "unknown_format":
        return {**row, "tone": "muted", "number": "SAP маълумоти ўқилмади"}
    if figure.status == "stale":
        when = _since(figure.since) or fmt_date(figure.as_of)
        return {**row, "tone": "muted", "number": f"{when} дан бери янгиланмаган"}
    if not figure.totals:
        if figure.capped:
            return {**row, "tone": "muted", "number": "аниқлаб бўлмади", "lower": True}
        return {**row, "tone": "quiet", "number": "0", "detail": f"{unit_word} йўқ"}
    number, unit = _split(_money(figure.totals))
    row.update(number=number, unit=unit, lower=figure.capped)
    if figure.count and key == "sales":
        # The shop enters a day's sales late (19.10: 2 of 5 by 08:00) — say what this counts.
        row["detail"] = f"{figure.count} та {unit_word} · 08:00 гача SAP'га киритилгани"
    change = _delta(key, figure.totals, data, comparable=not figure.capped)
    if change:
        row["sub"], row["sub_dir"] = change
    return row


_people_block = brief_parts.people_block


FOOT = ("Ҳисоботлар — бот · сотув — SAP · дўконлар — Billz · давомат — Verifix. "
        "Батафсил: OPS Manager'дан сўзда сўранг.")
TASK_TEXT = 42  # a task's words shown in a row


def compass() -> list[dict[str, str]]:
    """The vision and the mission, as the owner wrote them (settings); empty until set — never made up."""
    return [{"label": label, "text": text.strip()} for label, text in
            (("Визион", settings.company_vision), ("Миссия", settings.company_mission)) if text.strip()]


def _short(text: str, limit: int = TASK_TEXT) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _number(value: Any) -> str:
    number = float(value)
    return f"{number:,.0f}".replace(",", " ") if number == int(number) else f"{number:,.1f}".replace(",", " ")


def goal_rows(goals: list[dict[str, Any]], day: date) -> tuple[list[dict[str, Any]], int, int]:
    """Each goal against the month's pace: (rows, behind, average %). Behind first."""
    import calendar

    pace = day.day / calendar.monthrange(day.year, day.month)[1] * 100
    rows: list[tuple[float, dict[str, Any]]] = []
    for g in goals:
        target = float(g.get("target") or 0)
        actual = g.get("actual")
        pct = (float(actual) / target * 100) if (target and actual is not None) else None
        behind = pct is None or pct + 10 < pace
        what = (f"{_short(g.get('title') or '', 30)} — {_number(actual)} / {_number(target)} ({pct:.0f}%)"
                if pct is not None else f"{_short(g.get('title') or '', 30)} — натижа ёзилмаган")
        rows.append((pct if pct is not None else -1.0, {"who": g.get("name") or "", "what": what, "alert": behind}))
    rows.sort(key=lambda item: item[0])
    done = [p for p, _ in rows if p >= 0]
    return [r for _, r in rows], sum(1 for _, r in rows if r["alert"]), round(sum(min(p, 100) for p in done) / len(done)) if done else 0


def goals_block(data: BriefData) -> dict[str, Any]:
    """This month's goals (/maqsad): the furthest behind first."""
    from integrations.org_bot.task_tracker import MONTHS_UZ

    day = today_local()
    month = MONTHS_UZ[day.month - 1].capitalize()
    if data.goals is None:
        return _people_block("Ойлик мақсадлар", "goal", month, "", "warn", [], "маълумот олиб бўлмади")
    if not data.goals:
        return _people_block("Ойлик мақсадлар", "goal", month, "", "plain", [],
                             "бу ой мақсад қўйилмаган — /maqsad билан қўйинг")
    rows, behind, average = goal_rows(data.goals, day)
    summary = f"{len(rows)} та · ўртача {average}%" + (f" · {behind} таси ортда" if behind else "")
    return _people_block("Ойлик мақсадлар", "goal", month, summary, "alert" if behind else "ok", rows)


def shared_tasks(tasks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Copies of one task sent to several people at once, together (2026-11-09: T-0048/0049/0050 were one job — the
    copies of those who didn't send the proof showed red although it was done)."""
    groups: dict[Any, list[dict[str, Any]]] = {}
    for i, t in enumerate(tasks):
        key = ((t.get("director_telegram_user_id"), t["source_message_id"]) if t.get("source_message_id")
               else ("one", t.get("id") or i))
        groups.setdefault(key, []).append(t)
    return list(groups.values())


def task_rows(tasks: list[dict[str, Any]], day: date) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Open tasks that need the Director's eye, most urgent first, and the counts — a task sent to several people once
    («+N»), in the state of its most urgent copy (new deadline asked > blocked > overdue > in review > proof awaited >
    waiting for another task > today; 2026-11-14 — each copy is that person's own task).
    A task waiting for another T- code (2026-11-12) is «кутмоқда T-…», never red: its time hasn't started."""
    groups: dict[str, list[dict[str, Any]]] = {"overdue": [], "blocked": [], "asked": [], "proof": [], "review": [],
                                               "waiting": [], "today": []}
    # Priority first within each group (2026-11-10): P1 («🔴») before the rest.
    shared = sorted(shared_tasks(tasks), key=lambda copies: min(int(c.get("priority") or 2) for c in copies))
    for copies in shared:
        t = copies[0]
        dues = [c["due_date"] for c in copies if c.get("due_date")]
        due = max(dues) if dues else None  # a moved shared deadline counts, whichever copy comes first
        who = (t.get("display_name") or "") + (f" +{len(copies) - 1}" if len(copies) > 1 else "")
        urgent = "🔴 " if any(int(c.get("priority") or 2) == 1 for c in copies) else ""
        text = urgent + _short(t.get("task_summary") or "")
        returned = max(int(c.get("returns") or 0) for c in copies)  # rework (2026-11-12): returned N times
        if returned:
            text += f" · ↩️{returned}"
        asked = next((c.get("proposed_due") for c in copies if c.get("proposed_due") and c.get("awaiting") != "reschedule"
                      and c.get("status") in ("sent", "started", "blocked")), None)
        late = f"{(day - due).days} кун ўтди · " if due is not None and due < day else ""
        if asked:
            # A new deadline is asked and waits for the Director's ✅ / ❌ (2026-11-10).
            groups["asked"].append({"who": who, "what": f"{late}янги муддат сўралди {asked:%d.%m} · {text}", "alert": True})
        # Each copy is the person's own task (2026-11-14): the group shows its most urgent copy — one person's
        # proof in review never hides the others' late or blocked copies.
        elif any(c.get("status") == "blocked" and not c.get("waiting_for") for c in copies):
            groups["blocked"].append({"who": who, "what": f"тўсиқ · {text}", "alert": True})
        elif late_copies := [c for c in copies if c.get("due_date") and c["due_date"] < day
                             and c.get("status") in ("sent", "started") and c.get("awaiting") != "evidence"
                             and not c.get("waiting_for")]:
            worst = min(c["due_date"] for c in late_copies)
            groups["overdue"].append({"who": who, "what": f"{(day - worst).days} кун ўтди · {text}", "alert": True})
        elif any(c.get("status") == "review" for c in copies):
            groups["review"].append({"who": who, "what": f"текширувда · {text}", "alert": False})
        elif any(c.get("awaiting") == "evidence" for c in copies):
            # ✅ Бажардим pressed, the proof not in yet (2026-11-04): the person's step, not red for the Director.
            groups["proof"].append({"who": who, "what": f"далил кутилмоқда · {text}", "alert": False})
        elif all(c.get("waiting_for") for c in copies):
            groups["waiting"].append({"who": who, "what": f"кутмоқда {copies[0]['waiting_for']} · {text}", "alert": False})
        elif due == day:
            groups["today"].append({"who": who, "what": f"бугун · {text}", "alert": False})
    rows = (groups["overdue"] + groups["blocked"] + groups["asked"] + groups["proof"] + groups["review"]
            + groups["waiting"] + groups["today"])
    return rows, {**{k: len(v) for k, v in groups.items()}, "open": len(shared)}


def tasks_block(data: BriefData) -> dict[str, Any]:
    """The tasks: overdue, blocked, waiting for a check, due today."""
    if data.tasks is None:
        return _people_block("Топшириқлар", "task", None, "", "warn", [], "маълумот олиб бўлмади")
    rows, n = task_rows(data.tasks, today_local())
    parts = [f"{n['open']} та очиқ"]
    for key, word in (("overdue", "ўтган"), ("blocked", "тўсиқ"), ("asked", "муддат сўрови"), ("waiting", "кутмоқда")):
        if n[key]:
            parts.append(f"{n[key]} {word}")
    tone = "alert" if (n["overdue"] or n["blocked"] or n["asked"]) else "ok"
    empty = None if rows else ("очиқ топшириқ йўқ" if not data.tasks else "ҳаммаси ўз муддатида")
    return _people_block("Топшириқлар", "task", None, " · ".join(parts) if data.tasks else "", tone, rows, empty)


def _render_compass() -> str | None:
    items = compass()
    return "\n".join(f"🧭 <b>{i['label']}:</b> {escape(i['text'])}" for i in items) + "\n" if items else None


def _render_people(block: dict[str, Any]) -> str:
    head = f"<b>{escape(block['title'])}</b>" + (f" ({escape(block['day'])})" if block.get("day") else "")
    head += f": {escape(block['summary'])}" if block.get("summary") else ""
    lines = [head] + [f"   • {escape(r['who'])} — {escape(r['what'])}" for r in block["rows"]]
    if block.get("more"):
        lines.append(f"   +яна {block['more']} та")
    if not block["rows"] and block.get("empty"):
        lines.append(f"   <i>{escape(block['empty'])}</i>")
    return "\n".join(lines) + "\n"


def _render_goals(data: BriefData) -> str:
    return "🎯 " + _render_people(goals_block(data))


def _render_tasks(data: BriefData) -> str:
    return "📌 " + _render_people(tasks_block(data))


def view(data: BriefData) -> dict[str, Any]:
    """The brief template's values: the five numbers, then shops, reports, attendance."""
    from integrations.org_bot.task_tracker import MONTHS_UZ, WEEKDAYS_UZ

    day, now = today_local(), now_local()
    when = f"{WEEKDAYS_UZ[day.weekday()].capitalize()}, {day.day} {MONTHS_UZ[day.month - 1]} {day.year} · {now:%H:%M}"
    lower_bound = False

    # yesterday's sales (SAP); «Захира» and «Мижоз қарзи» are out (2026-11-04, the owner)
    sales = _figure_row(data.sales, "sales", "Кечаги сотув", "sales", data.sales_unit, data)
    lower_bound |= sales["lower"]

    # payments due today (written permissions)
    pay: dict[str, Any] = {"label": "Бугунги тўловлар", "icon": "payments", "tone": "plain", "detail": None,
                           "number": "", "unit": "", "lower": False, "sub": None, "sub_dir": None, "sub_alert": False}
    if data.payments is None:
        pay.update(tone="muted", number="маълумот йўқ")
    elif data.payments.count:
        number, unit = _split(_money(data.payments.totals))
        pay.update(number=number, unit=unit, detail=f"{data.payments.count} та тасдиқланган тўлов")
    else:
        pay.update(tone="quiet", number="йўқ", detail="тасдиқланган ёзма рухсатлар бўйича")
    if data.payments is not None and data.payments.unclear:
        pay["sub"] = f"{data.payments.unclear} тасида сана аниқ эмас"

    blocks: list[dict[str, Any]] = []
    # «Ойлик мақсадлар» and «Топшириқлар» left the picture (2026-11-19, the owner): the morning package after it
    # (org_bot/morning_digest.py) shows what each person did; overdue tasks still come from the task tracker's list.
    lead: list[dict[str, Any]] = []

    # daily reports
    if data.report_rows is None:
        lead.append(_people_block("Кунлик ҳисоботлар", "report", None, "", "warn", [], "маълумот олиб бўлмади"))
    elif not data.report_rows:
        lead.append(_people_block("Кунлик ҳисоботлар", "report", None, "", "plain", [], "кеча ҳеч кимдан сўралмаган"))
    else:
        rows_all = data.report_rows
        missed = [r for r in rows_all if r["status"] != "submitted"]
        day_label = fmt_date(rows_all[0]["report_date"])
        if missed:
            rows = [{"who": r["display_name"], "what": ROLE_LABELS.get(r["role"], r["role"]), "alert": False} for r in missed]
            lead.append(_people_block("Ҳисобот юбормаганлар", "report", day_label,
                                        f"{len(missed)} / {len(rows_all)}", "alert", rows))
        else:
            lead.append(_people_block("Кунлик ҳисоботлар", "report", day_label,
                                        f"ҳаммаси юборди · {len(rows_all)}", "ok", []))

    # shops (BILLZ)
    if data.shop_sales_failed:
        blocks.append(_people_block("Дўконлар", "shop", None, "", "warn", [], "Billz'дан маълумот олиб бўлмади"))
    elif data.shop_sales is not None:
        s = data.shop_sales
        selling = [x for x in s.shops if x.net_sales or x.orders or x.returns]
        rows = [{"who": x.name, "what": f"{onec_cash.som(x.net_sales).replace(NBSP, ' ')} · {x.orders} та чек"
                 + (f" · {x.returns} қайтариш" if x.returns else ""), "alert": False} for x in selling]
        summary = f"{onec_cash.som(s.net_sales).replace(NBSP, ' ')} · {s.orders} та чек" if selling else "сотув йўқ"
        day_label = fmt_date(s.day)
        if len(selling) == 1:  # one shop: its name beside the day, not a row repeating the total
            day_label, rows = f"{day_label} · {selling[0].name}", []
        blocks.append(_people_block("Дўконлар", "shop", day_label, summary, "plain", rows))

    # attendance (Verifix)
    if data.attendance_failed:
        blocks.append(_people_block("Давомат", "people", None, "", "warn", [], "Verifix'дан маълумот олиб бўлмади"))
    elif data.attendance is not None and (data.attendance.scheduled or data.attendance.flexible or data.attendance.no_data):
        a = data.attendance
        rows = ([{"who": r.name, "what": "келмади", "alert": True} for r in a.absent]
                + [{"who": r.name, "what": "ҳали келмади", "alert": True} for r in a.not_yet]
                + [{"who": r.name, "what": f"{r.late_minutes} дақиқа кечикди · {r.arrived:%H:%M}", "alert": False}
                   for r in a.late]
                + [{"who": r.name, "what": r.excuse or "сабабли", "alert": False} for r in a.excused])
        parts = []
        if a.absent:
            parts.append(f"{len(a.absent)} келмади")
        if a.late:
            parts.append(f"{len(a.late)} кечикди")
        summary = (", ".join(parts) + f" · {a.scheduled} кишидан") if parts else (
            f"ҳамма вақтида · {a.scheduled} киши" if a.scheduled else "")
        if a.flexible:
            summary = (summary + " · " if summary else "") + f"эркин графикда {a.flexible}"
        if a.no_data:  # the terminal didn't record them (2026-10-24): not absent, not late — unknown
            summary = (summary + " · " if summary else "") + f"Verifix ёзмаган {len(a.no_data)} киши — ҳисобланмади"
        tone = "alert" if (a.absent or a.not_yet) else "warn" if (a.late or a.no_data) else "ok"
        blocks.append(_people_block("Давомат", "people", fmt_date(a.day), summary, tone, rows))

    return {"date": fmt_date(day), "when": when, "compass": compass(), "lead": lead,
            "figures": [sales, pay], "blocks": blocks, "lower_bound": lower_bound,
            "notice": sap_notice(data), "foot": FOOT}


async def send_picture_to_directors(picture: bytes, text: str, run_id: uuid.UUID) -> list[int]:
    """The brief image to every active Director, as a Telegram photo (shown inline)."""
    from integrations.telegram.bot import TelegramBot, TelegramError

    if settings.bots_frozen:
        log.info("Bots frozen (BOTS_FROZEN=true) — brief not sent")
        return []
    ids: list[int] = []
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        for director in await org_store.active_employees_by_role(DIRECTOR_ROLE):
            try:
                message_id = await bot.send_file(picture, f"brief-{today_local():%Y-%m-%d}.png",
                                                 str(director["telegram_user_id"]), text, photo=True)
                if message_id:
                    ids.append(message_id)
            except TelegramError as exc:
                log.error("Could not send the brief image to {}: {}", director["telegram_user_id"], exc)
    return ids


def caption(data: BriefData) -> str:
    """The photo's caption: the day, and the numbers a notification can show."""
    v = view(data)
    parts = [f"{f['label']}: {'камида ' if f['lower'] else ''}{f['number']}{(' ' + f['unit']) if f['unit'] else ''}"
             for f in v["figures"] if f["tone"] != "muted" and f["label"] == "Кечаги сотув"]
    notice = f"\n⚠️ {escape(v['notice'])}" if v.get("notice") else ""
    return f"☀️ <b>CEO кунлик ҳисоботи — {v['date']}</b>\n" + escape(" · ".join(parts)) + notice


# ----------------------------------------------------------------------- store


def _figure_json(figure: Figure | None) -> dict[str, Any] | None:
    if figure is None:
        return None
    return {
        "status": figure.status,
        "totals": figure.totals,
        "count": figure.count,
        "capped": figure.capped,
        "as_of": figure.as_of.isoformat() if figure.as_of else None,
    }


def five_numbers_json(data: BriefData) -> dict[str, Any]:
    """The five numbers as stored, so tomorrow's brief can show the change."""
    debt = None
    if data.aging is not None:
        debt = {
            "status": "ok",
            "totals": _totals_by_currency(data.aging.invoices, overdue_only=False),
            "capped": data.aging_capped,
            "basis": _debt_basis(data.aging),
        }
    payments = None
    if data.payments is not None:
        payments = {"status": "ok", "totals": data.payments.totals, "count": data.payments.count}
    return {
        "sales": _figure_json(data.sales),
        "inventory": _figure_json(data.inventory),
        "debt": debt,
        "payments": payments,
    }


async def store(run_id: uuid.UUID, data: BriefData, message: str, message_id: int | None) -> None:
    """Save the brief to ``daily_briefs``."""
    sections = {
        "a2": five_numbers_json(data),
        "ar_buckets": (data.aging.bucket_totals_tiyin if data.aging else {}),
        "missed_daily_reports": [
            r["display_name"] for r in (data.report_rows or []) if r["status"] != "submitted"
        ],
    }
    if data.attendance is not None:
        sections["attendance"] = {
            "day": data.attendance.day.isoformat(),
            "scheduled": data.attendance.scheduled,
            "late": {r.name: r.late_minutes for r in data.attendance.late},
            "absent": [r.name for r in data.attendance.absent],
            "excused": {r.name: r.excuse for r in data.attendance.excused},
        }
    status = "dry_run" if settings.dry_run else ("sent" if message_id else "failed")
    sent_at = now_utc() if message_id else None

    await execute(
        """
        INSERT INTO daily_briefs
            (run_id, brief_date, sent_at, telegram_message_id, chat_id, status,
             ar_overdue_total_tiyin, sections, message_text, source_errors)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(run_id),
            today_local(),
            sent_at,
            message_id,
            # Informational: sent via OPS Manager Bot to whoever holds the
            # Director role (see notify.py), not to one fixed chat.
            "via ops_manager_bot",
            status,
            data.aging.total_overdue_tiyin if data.aging else None,
            json.dumps(sections, ensure_ascii=False, default=str),
            message,
            json.dumps(data.errors, ensure_ascii=False),
        ),
    )


# ------------------------------------------------------------------------ main


async def tell_admin_sap_silent(data: BriefData, run_id: uuid.UUID) -> bool:
    """Admin Bot: the SAP push has stopped — check the gateway's computer. Once per brief."""
    if not sap_silent(data) or settings.dry_run or settings.bots_frozen:
        return False
    token = settings.admin_bot_telegram_bot_token.get_secret_value()
    if not token or not settings.admin_bot_telegram_chat_id:
        return False
    from integrations.telegram.bot import TelegramBot, TelegramError

    hours = int((now_local() - data.sap_pushed_at).total_seconds() // 3600)
    text = (
        f"⚠️ <b>SAP маълумот юбормаяпти</b> — охиргиси {_since(data.sap_pushed_at)} ({hours} соат олдин).\n"
        "SAP шлюзи турган компьютерни текширинг: ёқилганми, интернет борми, Task Scheduler'даги "
        "SAP push вазифаси ишлаяптими (scripts/sap-gateway-push/README.md). Ҳозир брифингда SAP рақамлари "
        "шу вақтга тегишли деб кўрсатилмоқда."
    )
    try:
        async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=token,
                               default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
            await bot.send_message(text)
    except TelegramError as exc:
        log.error("Could not tell the admin SAP is silent: {}", exc)
        return False
    return True


async def run(dry_run: bool = False) -> int:
    """Collect, render, send and store the daily brief.

    Returns:
        Process exit code — 0 on success, 1 if the brief could not be sent,
        2 if config is incomplete.
    """
    if dry_run:
        settings.dry_run = True

    run_id = uuid.uuid4()
    log.info("Daily brief run {} starting (dry_run={})", run_id, settings.dry_run)

    unfilled = REQUIRED_SETTINGS & set(settings.missing_placeholders())
    if unfilled and not settings.dry_run:
        log.error("Refusing to run — unfilled placeholders in .env: {}", ", ".join(sorted(unfilled)))
        return 2

    data = await collect()
    await tell_admin_sap_silent(data, run_id)
    message = render(data)
    if data.errors and all(
        getattr(data, attr) is None for attr in ("aging", "sales", "inventory", "payments", "report_rows")
    ):
        log.error("Every source failed — sending a failure notice instead of a brief")
        message = (
            f"🔴 <b>CEO кунлик ҳисоботи — {fmt_date(today_local())}</b>\n\n"
            "Ҳеч қандай тизимдан маълумот олиб бўлмади. "
            "Сервер ва интеграция логларини текширинг."
        )

    # The picture (2026-10-05): the same brief as one designed image; the
    # text is the fallback when it can't be drawn, and is what's stored.
    picture: bytes | None = None
    if not message.startswith("🔴") and settings.morning_pictures:  # 21.12: text unless MORNING_PICTURES=true
        try:
            from integrations.reports import render as reports

            picture = reports.image("brief.html", **view(data))
        except Exception as exc:  # noqa: BLE001 — never lose the brief over its layout
            log.error("Brief image failed, sending text: {}", exc)

    message_id: int | None = None
    try:
        if settings.dry_run:
            print(message)
            if picture is not None:
                import tempfile

                preview = Path(tempfile.gettempdir()) / "brief-preview.png"
                preview.write_bytes(picture)
                log.info("[dry run] brief image written to {} ({} KB)", preview, len(picture) // 1024)
        elif picture is not None:
            ids = await send_picture_to_directors(picture, caption(data), run_id)
            if not ids and not settings.bots_frozen:
                log.warning("Brief image not delivered — sending the text instead")
                ids = await notify_directors(message, agent=AGENT, run_id=run_id)
            message_id = ids[0] if ids else None
        else:
            ids = await notify_directors(message, agent=AGENT, run_id=run_id)
            message_id = ids[0] if ids else None
    except Exception as exc:  # noqa: BLE001 — must still record the attempt
        log.error("Failed to send the brief: {}", exc)
        await log_action(
            agent=AGENT,
            action="send_brief",
            target_system="telegram",
            status="failure",
            run_id=run_id,
            mode="notify",
            error_message=str(exc),
        )

    await store(run_id, data, message, message_id)
    # Right after the picture (2026-11-19): the report calendar, yesterday's sales in detail, the reports in full and
    # what everyone did — the proof the system works (org_bot/morning_digest.py). Never fails the brief.
    try:
        from integrations.org_bot import morning_digest

        await morning_digest.send(run_id)
    except Exception as exc:  # noqa: BLE001
        log.error("Morning digest failed: {}", type(exc).__name__)
    if settings.dry_run:
        return 0
    return 0 if message_id else 1


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Send the CEO daily brief.")
    parser.add_argument("--dry-run", action="store_true", help="print the brief instead of sending it")
    args = parser.parse_args()

    try:
        exit_code = asyncio.run(_main(args.dry_run))
    except KeyboardInterrupt:
        exit_code = 130
    sys.exit(exit_code)


async def _main(dry_run: bool) -> int:
    """Run the agent and close the database pool."""
    try:
        return await run(dry_run)
    finally:
        await close_pool()


if __name__ == "__main__":
    main()
