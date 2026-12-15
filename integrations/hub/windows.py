"""What each person's window holds (2026-12-14) — built here from their role on every read; never decided by the
browser or by the Hub.

self     every active employee: their own day — PULSE's daily score and its three parts, today's report, their
         open tasks, the month so far.
team     a manager (report_calendar.TEAM_OF — today the Garmin manager): PULSE's board for his team.
company  the Director: PULSE's board for everyone (index, six tickers, people, businesses).
systems  the Director: the system's own state and what it did this month (/hub/feed — counts and times).
questions  the Director: the five questions a vendor's deck asked, answered from our data (questions.py, 15.12).
process  the Director everyone's, a manager his team's: one day of work — reports in full, task steps, duty cards,
         complaints, leads, explanations, the system's scheduled runs, the open tasks (process.py, 15.12); ``day``
         picks one of the last 14 days.
A window the role doesn't have is never built: it is absent from the answer, not hidden on the page.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any

from integrations.common.db import fetch_all
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import TASHKENT, now_local

log = setup_logging("hub-windows")

VERSION = 1
LANGS = ("uz", "en", "ru")
REPORT_OPENS = time(14, 0)  # reports are taken from 14:00 (ops_manager) …
REPORT_CLOSES = time(22, 0)  # … until 22:00 of that day (report_close.py)
SOURCE_WORDS = ("fresh", "late", "stopped", "never", "quiet", "off")


def windows_of(employee: dict[str, Any]) -> list[str]:
    """The windows a role opens, in the order the page shows them."""
    from integrations.org_bot.report_calendar import TEAM_OF
    from integrations.org_bot.roles import DIRECTOR_ROLE

    role = employee.get("role")
    if role == DIRECTOR_ROLE:
        return ["questions", "process", "company", "systems", "self"]
    if role in TEAM_OF:
        return ["process", "team", "self"]
    return ["self"]


def lang_of(employee: dict[str, Any], asked: str | None = None) -> str:
    """The page's language: the one asked for (the Hub's language switch), else the person's own (/xodimlar 🌐)."""
    if asked in LANGS:
        return asked
    return "ru" if employee.get("lang") == "ru" else "uz"


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(TASHKENT).isoformat(timespec="minutes")
    return value.isoformat() if isinstance(value, date) else str(value)


def report_state(employee: dict[str, Any], row: dict[str, Any] | None, now: datetime, works_today: bool) -> str:
    """Today's report in one word: off · dayoff · sent · excused · early (before 14:00) · open (14:00–22:00, not
    sent) · missed (after 22:00, not sent)."""
    from integrations.org_bot.kpi import NO_REPORT_ROLES
    from integrations.org_bot.roles import DIRECTOR_ROLE

    if employee.get("reports_off") or employee.get("role") in NO_REPORT_ROLES or employee.get("role") == DIRECTOR_ROLE:
        return "off"
    if row is not None and row.get("status") == "submitted":
        return "sent"
    if row is not None and row.get("status") == "excused":
        return "excused"
    if row is None and not works_today:
        return "dayoff"
    clock = now.astimezone(TASHKENT).time()
    if clock < REPORT_OPENS:
        return "early"
    return "open" if clock < REPORT_CLOSES else "missed"


def task_view(row: dict[str, Any], today: date) -> dict[str, Any]:
    """One of the person's own open tasks — their own words come back only to themselves."""
    due = row.get("due_date")
    return {
        "code": row.get("code") or "",
        "title": " ".join((row.get("task_summary") or "").split())[:160],
        "status": row.get("status") or "sent",
        "due": due.isoformat() if isinstance(due, date) else None,
        "priority": int(row.get("priority") or 2),
        "overdue": bool(isinstance(due, date) and due < today),
        "dueToday": bool(isinstance(due, date) and due == today),
    }


def month_reports(rows: list[dict[str, Any]], today: date) -> dict[str, int]:
    """This month's own reports: asked (excused left out), sent, missed (asked on a past day, never sent)."""
    counted = [r for r in rows if r.get("status") != "excused"]
    return {
        "asked": len(counted),
        "sent": sum(1 for r in counted if r.get("status") == "submitted"),
        "missed": sum(1 for r in counted if r.get("status") == "asked" and r.get("report_date") and r["report_date"] < today),
    }


async def _self(employee: dict[str, Any], now: datetime, days: int) -> dict[str, Any]:
    from integrations.org_bot import kpi, store
    from integrations.pulse import data as pulse_data

    today = now.date()
    month_start = today.replace(day=1)
    since = datetime.combine(month_start, time(0), tzinfo=TASHKENT)
    eid = employee["id"]
    tasks, done, reports, day_off, score = await asyncio.gather(
        fetch_all(
            """SELECT code, task_summary, status, due_date, priority FROM tasks
               WHERE assigned_employee_id = %s AND status NOT IN ('done', 'cancelled')
               ORDER BY (due_date IS NULL), due_date, priority, created_at LIMIT 30""", (eid,)),
        fetch_all(
            """SELECT count(*) AS done,
                      count(*) FILTER (WHERE due_date IS NULL
                                       OR (completed_at AT TIME ZONE 'Asia/Tashkent')::date <= due_date) AS on_time
               FROM tasks WHERE assigned_employee_id = %s AND status = 'done' AND completed_at >= %s""", (eid, since)),
        fetch_all(
            """SELECT report_date, status, submitted_at FROM daily_reports
               WHERE employee_id = %s AND report_date >= %s ORDER BY report_date""", (eid, month_start)),
        store.is_day_off(today),
        pulse_data.person(str(eid), days, None, None),
    )
    row = next((r for r in reports if r.get("report_date") == today), None)
    works_today = kpi.works_on(employee, today) and not day_off
    own = [task_view(t, today) for t in tasks]
    return {
        "report": {"state": report_state(employee, row, now, works_today),
                   "sentAt": _iso(row.get("submitted_at")) if row else None,
                   "opens": REPORT_OPENS.strftime("%H:%M"), "closes": REPORT_CLOSES.strftime("%H:%M")},
        "tasks": own,
        "counts": {"open": len(own), "overdue": sum(t["overdue"] for t in own),
                   "dueToday": sum(t["dueToday"] for t in own), "p1": sum(t["priority"] == 1 for t in own)},
        "month": {"reports": month_reports(reports, today),
                  "tasksDone": int((done[0] if done else {}).get("done") or 0),
                  "tasksOnTime": int((done[0] if done else {}).get("on_time") or 0)},
        # PULSE's daily score (attendance 40 + report 30 + tasks 30) — None for the Director and the Garmin manager
        "score": {"line": score["line"], "timeline": score["timeline"]} if score else None,
    }


def freshness(source: dict[str, Any], now: datetime) -> str:
    """A data source in one word — the same rule as the Hub's pages (web/src/lib/feed.ts ``freshness``)."""
    if source.get("configured") is False:
        return "off"
    last = source.get("lastOkAt")
    if not last:
        return "never"
    stale = int(source.get("staleAfterMinutes") or 0)
    if stale <= 0:
        return "quiet"
    age = (now - datetime.fromisoformat(last)).total_seconds() / 60
    return "stopped" if age > 3 * stale else "late" if age > stale else "fresh"


def systems_view(feed: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The Director's look at the system itself: each source in one word, and what it did this month."""
    days = feed.get("days") or []
    month = now.date().replace(day=1).isoformat()
    in_month = [i for i, d in enumerate(days) if d >= month]

    def month_sum(series: list[int] | None) -> int:
        return sum(int((series or [])[i] or 0) for i in in_month if i < len(series or []))

    traffic = feed.get("traffic") or {}
    activity = feed.get("activity") or {}
    sources = [{"id": s["id"], "state": freshness(s, now), "lastOkAt": s.get("lastOkAt")} for s in feed.get("sources") or []]
    errors = (feed.get("errors") or {}).get("top") or []
    return {
        "sources": sources,
        "month": {"actions": month_sum(activity.get("ok")), "messages": month_sum(traffic.get("messages")),
                  "aiAnswers": month_sum(traffic.get("aiAnswers")), "reports": month_sum(traffic.get("reports")),
                  "complaints": month_sum(traffic.get("complaints")), "tasks": month_sum(traffic.get("tasks")),
                  "days": len(in_month)},
        "errors7d": sum(int(e.get("count") or 0) for e in errors),
        "feedAt": feed.get("generatedAt"),
    }


# Board figures read from pushed data: when the push stops, the totals fall and look like a drop. Billz and Verifix are
# read live — a failed read already shows as missing (PULSE's ``sources``).
TICKER_SOURCES = {"sales": "sap"}
STALE_AFTER = timedelta(hours=24)


def stale_tickers(feed: dict[str, Any] | None, now: datetime) -> dict[str, dict[str, Any]]:
    """{"sales": {"source": "sap", "since": last good delivery}} for a figure whose data hasn't come for a day."""
    sources = {s.get("id"): s for s in (feed or {}).get("sources") or []}
    out: dict[str, dict[str, Any]] = {}
    for ticker, source_id in TICKER_SOURCES.items():
        source = sources.get(source_id)
        if not source or source.get("configured") is False:
            continue
        last = source.get("lastOkAt")
        try:
            at = datetime.fromisoformat(last) if last else None
        except ValueError:
            at = None
        if at is None or now - at > STALE_AFTER:
            out[ticker] = {"source": source_id, "since": last}
    return out


async def build(employee: dict[str, Any], days: int = 30, asked_lang: str | None = None,
                now: datetime | None = None, asked_day: str | None = None) -> dict[str, Any]:
    """The whole answer for one person. A window that fails is left out and named in ``problems``."""
    from integrations.api import hub_feed
    from integrations.hub import insights, process, questions
    from integrations.org_bot import names
    from integrations.org_bot.report_calendar import TEAM_OF
    from integrations.org_bot.roles import ROLE_LABELS
    from integrations.pulse import data as pulse_data

    now = now or now_local()
    days = days if days in pulse_data.RANGES else 30
    lang = lang_of(employee, asked_lang)
    shown = windows_of(employee)
    out: dict[str, Any] = {
        "version": VERSION, "generatedAt": now.isoformat(timespec="seconds"), "days": days, "lang": lang,
        "person": {"name": names.person_name(employee), "call": names.call_name(employee),
                   "role": employee.get("role"), "roleLabel": ROLE_LABELS.get(employee.get("role") or "", ""),
                   "lang": "ru" if employee.get("lang") == "ru" else "uz"},
        "windows": shown, "problems": [],
    }

    async def part(name: str, make: Any) -> None:
        try:
            out[name] = await make
        except Exception as exc:  # noqa: BLE001 — one window failing must not take the others down
            log.error("Hub window {} failed ({})", name, type(exc).__name__)
            out[name] = None
            out["problems"].append(name)

    jobs = [part("self", _self(employee, now, days))]
    if "team" in shown:
        jobs.append(part("team", pulse_data.overview(days, TEAM_OF.get(employee.get("role") or "", ()))))
    if "company" in shown:
        jobs.append(part("company", pulse_data.overview(days, None)))
    if "systems" in shown:
        async def systems() -> dict[str, Any]:
            return systems_view(await hub_feed.cached(), now)
        jobs.append(part("systems", systems()))
    if "questions" in shown:
        async def five() -> dict[str, Any]:
            return await questions.build(await hub_feed.cached(), now)
        jobs.append(part("questions", five()))
    if "process" in shown:
        jobs.append(part("process", process.build(employee, asked_day, now)))
    await asyncio.gather(*jobs)
    if out.get("company") or out.get("team"):
        try:
            stale = stale_tickers(await hub_feed.cached(), now)
        except Exception as exc:  # noqa: BLE001 — without the feed the figures show as PULSE has them
            log.warning("Hub window: source freshness not read ({})", type(exc).__name__)
            stale = {}
        for key in ("company", "team"):
            if out.get(key):
                out[key] = {**out[key], "stale": stale}  # a copy: PULSE's board is a shared cached object
    try:
        out["insights"] = await insights.for_window(employee, out, lang, now)
    except Exception as exc:  # noqa: BLE001 — the window still shows without the AI's notes
        log.error("Hub insights failed ({})", type(exc).__name__)
        out["insights"] = None
        out["problems"].append("insights")
    return out

