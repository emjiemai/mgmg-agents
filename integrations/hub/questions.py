"""The Boss's five questions in his window (2026-12-15): the five a vendor's deck put on its slide 3, answered from our
own data — each with where its number comes from and how fresh that is.

  sales   Кеча қанча сотдик?          yesterday: the shops' Billz cheques (live) and SAP invoices (the push; when it has
                                       stopped, its last day with sales, dated)
  debts   Ким қанча қарздор?          the open invoices (SAP's AR snapshot): total and overdue as written on the invoices,
                                       the five customers owing most
  stock   Омборда нима қотиб қолди?   goods a year or more since their last purchase, and those within a month of it
                                       (old_stock.py, the Monday list) — the five worth most
  people  Ким ишга келмади?           yesterday: who was asked why they were absent (Verifix, explanations.py) and who
                                       sent no report; Verifix's own state when it isn't delivering
  plan    Режа бажариладими?          the month's plans against SAP (plan_facts.py); a month-end forecast only while the
                                       SAP push is fresh — never from old data

Rules write every number (the same readers as PULSE, /reja, /eski and the morning package, so they agree); a question
whose source fails is answered «not read now», never guessed. The Director's window only. Kept 10 minutes: the page
asks every two minutes, the data moves at most every half hour.
"""

from __future__ import annotations

import asyncio
import time as clock
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from integrations.common.db import fetch_all
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import TASHKENT, now_local, to_local

log = setup_logging("hub-questions")

KEYS = ("sales", "debts", "stock", "people", "plan")
CACHE_SECONDS = 600
TOP = 5                     # rows under a question
FRESH_HOURS = 24            # a pushed source older than this is «stale»: its figures are dated, nothing is projected
FORECAST_FROM = 0.1         # no month-end forecast before a tenth of the month is gone
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(TASHKENT).isoformat(timespec="minutes")
    return value.isoformat() if isinstance(value, date) else str(value)


def source_age(feed: dict[str, Any] | None, source_id: str, now: datetime) -> tuple[bool, str | None]:
    """(fresh, last good delivery) of a source in /hub/feed — fresh = delivered within ``FRESH_HOURS``."""
    for s in (feed or {}).get("sources") or []:
        if s.get("id") != source_id:
            continue
        last = s.get("lastOkAt")
        try:
            at = datetime.fromisoformat(last) if last else None
        except ValueError:
            at = None
        return (at is not None and now - at <= timedelta(hours=FRESH_HOURS)), last
    return False, None


def _money(value: float, currency: str) -> dict[str, Any]:
    return {"value": round(value, 2), "unit": "som" if currency.upper() in ("UZS", "SUM", "SOM") else "usd"}


# ------------------------------------------------------------------------------------------------ pure answers

def sales_answer(day: date, billz: dict[date, float] | None, sap: dict[date, float] | None, sap_fresh: bool,
                 sap_since: str | None) -> dict[str, Any]:
    """Yesterday's sales: Billz (the shops) and SAP (invoices) side by side — never added up (a shop's cheque is entered
    into SAP too). With the push stopped, SAP's figure is its last day with sales, and says which day."""
    figures = []
    if billz is not None:
        figures.append({"label": "billz", "value": round(billz.get(day, 0.0)), "unit": "som", "day": day.isoformat(), "stale": False})
    if sap is not None:
        if sap_fresh:
            figures.append({"label": "sap", "value": round(sap.get(day, 0.0)), "unit": "som", "day": day.isoformat(), "stale": False})
        else:
            last = max((d for d, v in sap.items() if v), default=None)
            if last is not None:
                figures.append({"label": "sap", "value": round(sap[last]), "unit": "som", "day": last.isoformat(), "stale": True})
    state = "empty" if not figures else "stale" if not sap_fresh else "ok"
    return {"key": "sales", "state": state, "day": day.isoformat(), "since": None if sap_fresh else sap_since,
            "figures": figures, "rows": []}


def debts_answer(rows: list[dict[str, Any]], sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    """The open invoices: totals and overdue as written on the invoices (so'm stays so'm), the customers owing most."""
    from integrations.sap.models import doc_balance

    if not rows:
        return {"key": "debts", "state": "empty", "asOf": None, "since": sap_since, "figures": [], "rows": []}
    total: dict[str, float] = defaultdict(float)
    overdue: dict[str, float] = defaultdict(float)
    people: dict[str, dict[str, Any]] = {}
    for r in rows:
        written = doc_balance(r.get("doc_total_fc_tiyin"), r.get("paid_fc_tiyin"))
        if r.get("doc_currency") and written and written > 0:
            amount, currency = written / 100, str(r["doc_currency"])
        else:
            amount, currency = int(r.get("balance_due_tiyin") or 0) / 100, str(r.get("currency") or "USD")
        if amount <= 0:
            continue
        total[currency] += amount
        days = int(r.get("days_overdue") or 0)
        if days > 0:
            overdue[currency] += amount
        who = people.setdefault(str(r.get("card_code") or r.get("card_name")),
                                {"name": str(r.get("card_name") or "—"), "by": defaultdict(float), "local": 0, "days": 0})
        who["by"][currency] += amount
        who["local"] += int(r.get("balance_due_tiyin") or 0)  # SAP's own local amount: one scale to rank by
        who["days"] = max(who["days"], days)
    figures = [{"label": "open", **_money(v, c)} for c, v in sorted(total.items())]
    figures += [{"label": "overdue", **_money(v, c)} for c, v in sorted(overdue.items())]
    figures.append({"label": "customers", "value": len(people), "unit": "count"})
    top = sorted(people.values(), key=lambda p: -p["local"])[:TOP]
    out_rows = [{"name": p["name"], "amounts": [_money(v, c) for c, v in sorted(p["by"].items())], "days": p["days"]} for p in top]
    return {"key": "debts", "state": "ok" if sap_fresh else "stale", "asOf": _iso(rows[0].get("snapshot_date")),
            "since": None if sap_fresh else sap_since, "figures": figures, "rows": out_rows}


def stock_answer(old: list[Any], soon: list[Any], at: Any, sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    """Goods a year or more since their last purchase (and those within a month of it): count, value, the five worth
    most — what to act on is old AND not selling (sold in 90 days is shown)."""
    figures = [{"label": "old", "value": len(old), "unit": "count"},
               {"label": "oldValue", "value": round(sum(r.value for r in old), 2), "unit": "usd"},
               {"label": "soon", "value": len(soon), "unit": "count"},
               {"label": "soonValue", "value": round(sum(r.value for r in soon), 2), "unit": "usd"}]
    top = sorted(old, key=lambda r: -r.value)[:TOP]
    rows = [{"name": r.name or r.code, "where": r.whs_name or r.whs, "qty": r.qty, "value": round(r.value, 2), "unit": "usd",
             "days": r.days, "sold90": r.sold90} for r in top]
    state = "empty" if at is None else "ok" if sap_fresh else "stale"
    return {"key": "stock", "state": state, "asOf": _iso(to_local(at) if isinstance(at, datetime) else at),
            "since": None if sap_fresh else sap_since, "figures": figures, "rows": rows}


def people_answer(day: date, staff: list[dict[str, Any]], absent: list[dict[str, Any]], reports: list[dict[str, Any]],
                  verifix_fresh: bool, verifix_since: str | None) -> dict[str, Any]:
    """Yesterday: who was absent (the 08:00 «why?» ask — Verifix, «free schedule» and excused days already left out),
    who sent no report and whose came late. Without Verifix the absent list is «not known», never «nobody»."""
    from integrations.org_bot import names
    from integrations.org_bot.roles import ROLE_LABELS

    by_id = {str(e["id"]): e for e in staff}

    def person(pid: str) -> dict[str, Any] | None:
        e = by_id.get(pid)
        return None if e is None else {"name": names.person_name(e), "role": ROLE_LABELS.get(e.get("role") or "", "")}

    away = []
    for x in absent:
        p = person(str(x.get("pid")))
        if p:
            away.append({**p, "days": len(x.get("days") or []) or 1, "answered": x.get("answered_at") is not None})
    missing = [p for r in reports if r.get("status") == "asked" and not r.get("late_content")
               if (p := person(str(r.get("pid"))))]
    late = [p for r in reports if r.get("status") == "asked" and r.get("late_content") if (p := person(str(r.get("pid"))))]
    asked = sum(1 for r in reports if r.get("status") != "excused" and str(r.get("pid")) in by_id)
    figures = [{"label": "absent", "value": len(away) if verifix_fresh else None, "unit": "count"},
               {"label": "noReport", "value": len(missing), "unit": "count"},
               {"label": "late", "value": len(late), "unit": "count"},
               {"label": "asked", "value": asked, "unit": "count"}]
    return {"key": "people", "state": "ok" if verifix_fresh else "partial", "day": day.isoformat(),
            "since": None if verifix_fresh else verifix_since, "figures": figures,
            "absent": sorted(away, key=lambda p: p["name"]), "noReport": sorted(missing, key=lambda p: p["name"]),
            "lateReport": sorted(late, key=lambda p: p["name"]), "rows": []}


def plan_answer(plans: dict[str, Any], today: date, sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    """The month's plans against SAP. A forecast (the month's pace so far, carried to its end) only while SAP is fresh
    and a tenth of the month is gone; with the push stopped before this month began there is no fact at all."""
    pace = float(plans.get("pace") or 0)
    month_start = today.replace(day=1)
    try:
        since_day = datetime.fromisoformat(sap_since).astimezone(TASHKENT).date() if sap_since else None
    except ValueError:
        since_day = None
    no_fact = not sap_fresh and (since_day is None or since_day < month_start)
    rows = []
    for r in plans.get("rows") or []:
        fact = None if no_fact else r.get("fact")
        share = None if no_fact else r.get("share")
        forecast = None
        if sap_fresh and fact is not None and pace >= FORECAST_FROM:
            forecast = round(fact / pace)
        rows.append({"direction": r.get("direction") or "", "plan": r.get("plan"), "fact": fact, "share": share,
                     "forecast": forecast, "forecastShare": (forecast / r["plan"]) if forecast is not None and r.get("plan") else None,
                     "unit": "usd"})
    state = "empty" if not rows else "ok" if sap_fresh else "stale"
    return {"key": "plan", "state": state, "month": plans.get("month"), "pace": pace, "noFact": no_fact,
            "since": None if sap_fresh else sap_since, "figures": [], "rows": rows}


# ------------------------------------------------------------------------------------------------ reading

async def _sales(day: date, sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    from integrations.pulse import data as pulse_data

    start = day - timedelta(days=30)
    billz, sap = await asyncio.gather(pulse_data._billz(day, day, uuid.uuid4()), pulse_data._sap_sales(start, day, False))
    return sales_answer(day, billz, sap, sap_fresh, sap_since)


async def _debts(sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    rows = await fetch_all(
        "SELECT snapshot_date, card_code, card_name, days_overdue, currency, balance_due_tiyin, doc_currency, "
        "doc_total_fc_tiyin, paid_fc_tiyin FROM v_ar_aging_latest")
    return debts_answer(rows, sap_fresh, sap_since)


async def _stock(sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    from integrations.org_bot import old_stock

    old, soon, at = await old_stock.load()
    return stock_answer(old, soon, at, sap_fresh, sap_since)


async def _people(day: date, verifix_fresh: bool, verifix_since: str | None) -> dict[str, Any]:
    from integrations.org_bot import store
    from integrations.org_bot.roles import DIRECTOR_ROLE

    staff = [e for e in await store.list_active_employees() if e.get("role") != DIRECTOR_ROLE]
    absent, reports = await asyncio.gather(
        fetch_all("SELECT employee_id::text AS pid, days, answered_at FROM explanations WHERE kind = 'absent' AND asked_for = %s",
                  (day,)),
        fetch_all("SELECT employee_id::text AS pid, status, late_content FROM daily_reports WHERE report_date = %s", (day,)))
    return people_answer(day, staff, absent, reports, verifix_fresh, verifix_since)


async def _plan(today: date, sap_fresh: bool, sap_since: str | None) -> dict[str, Any]:
    from integrations.pulse import data as pulse_data

    return plan_answer(await pulse_data.plans(today), today, sap_fresh, sap_since)


async def build(feed: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    """The five answers; one that fails is {"key", "state": "error"} — the others still show."""
    now = now or now_local()
    today = now.astimezone(TASHKENT).date()
    kept = _cache.get(today.isoformat())
    if kept is not None and clock.monotonic() - kept[0] < CACHE_SECONDS:
        return kept[1]
    sap_fresh, sap_since = source_age(feed, "sap", now)
    verifix_fresh, verifix_since = source_age(feed, "verifix", now)
    yesterday = today - timedelta(days=1)
    jobs = {"sales": _sales(yesterday, sap_fresh, sap_since), "debts": _debts(sap_fresh, sap_since),
            "stock": _stock(sap_fresh, sap_since), "people": _people(yesterday, verifix_fresh, verifix_since),
            "plan": _plan(today, sap_fresh, sap_since)}
    done = await asyncio.gather(*jobs.values(), return_exceptions=True)
    items = []
    for key, result in zip(jobs, done):
        if isinstance(result, BaseException):
            log.error("Five questions: {} not read ({})", key, type(result).__name__)
            items.append({"key": key, "state": "error", "figures": [], "rows": []})
        else:
            items.append(result)
    answer = {"at": now.isoformat(timespec="minutes"), "items": items}
    if all(i["state"] != "error" for i in items):
        _cache.clear()
        _cache[today.isoformat()] = (clock.monotonic(), answer)
    return answer
