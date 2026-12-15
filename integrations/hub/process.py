"""The working process in a person's window (2026-12-15, the owner: «export all the working process to /sahifa»).

One day of work as the bot recorded it — the same reading as the Boss's morning package (``morning_digest.day_actions``),
so the page and the Telegram package never disagree:

  totals     reports, task steps, daily duty cards, complaints, lead answers, explanations, questions to the work AI,
             the AI checker's decisions and the bot's messages;
  schedule   the system's own day: the scheduled runs (08:00 morning, the Boss's package, 09:00 SAP ↔ 1C ↔ Billz,
             16:00 report ask, 17:00 reminder, 22:00 reports closed) — when each ran, or that it hasn't yet;
  people     each person: the report in full (time, late, built from chat, files), task steps, duty cards, complaints
             closed, lead answers, explanation, questions to the AI;
  tasks      the open tasks now — copies of one message are one row («+N»), overdue and P1 first;
  complaints the open complaint tickets now: business, branch, since when (no customer's words or phone).

Who sees it: the Director everyone (``company``); a manager his team (``team``, report_calendar.TEAM_OF) — the same
rule as reading someone's report through the analyst (the Director anyone's, the Garmin manager his team's). Nobody
else gets this window. Counts the whole company shares (the bot's messages, the AI checker) are left out of a team's.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from integrations.common.db import fetch_all
from integrations.common.timeutil import TASHKENT, now_local, to_local

DAYS_BACK = 14          # the day switch offers today and the 13 days before it
REPORT_CHARS = 4000     # a report longer than this is cut (the full one stays in the bot)
TITLE_CHARS = 160
OPEN_TASKS_MAX = 60     # rows shown; the total is always given
WHO_MAX = 3             # names on a shared task's row before «+N»
COMPLAINTS_MAX = 40

# The scheduled runs of a day, in order: key → (the time it is due, where its record is). The page names each key.
SCHEDULE: tuple[tuple[str, time], ...] = (
    ("morning", time(8, 0)),        # job_runs 'morning': the brief and the morning agents
    ("digest", time(8, 0)),         # agent_actions morning-digest / morning_digest_sent: the Boss's package
    ("reconcile", time(9, 0)),      # reconcile_runs: SAP ↔ 1C ↔ Billz, working days (not Sunday)
    ("reports-ask", time(16, 0)),   # job_runs 'reports-ask'
    ("evening", time(17, 0)),       # job_runs 'evening': the reminder, Friday's scorecard
    ("close", time(22, 0)),         # agent_actions report-close / reports_closed
)
URGENCY = {"blocked": 0, "sent": 2, "started": 3, "review": 4}  # a shared task shows its most urgent copy
REPORT_CLOSES = time(22, 0)  # a report not in by then is missed (report_close.py)
STEP_EVENTS = ("created",)   # + morning_digest.PERSON_EVENTS: «got a task» is a step of the person's day too


def choices(today: date) -> list[str]:
    """The days the page can switch to, newest first."""
    return [(today - timedelta(days=n)).isoformat() for n in range(DAYS_BACK)]


def pick_day(asked: str | None, today: date) -> date:
    """The day asked for, if the page offers it; else today."""
    if asked and asked in choices(today):
        return date.fromisoformat(asked)
    return today


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(TASHKENT).isoformat(timespec="minutes")
    return value.isoformat() if isinstance(value, date) else str(value)


def _clean(text: Any, limit: int) -> str:
    value = str(text or "").replace("[чатдан тузилди]", "").strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


# ------------------------------------------------------------------------------------------------ pure assembly

def report_view(row: dict[str, Any] | None, closed: bool) -> dict[str, Any]:
    """One person's report of ``day``: state, time, text, files.

    none      not asked that day (day off, reports off for them, or not a reporting role)
    excused   the day is excused (⬜ Сабабли)
    built     sent — put together at 22:00 from their own messages of the day («[чатдан тузилди]»)
    sent      sent in time (a late one the manager approved counts here, ``lateDecision`` says so)
    late      sent after the day closed, waiting for the manager or declined (``lateDecision``)
    waiting   today before 22:00, not sent yet
    missing   not sent by 22:00 of the day (``closed``: a past day, or today after 22:00)
    """
    if row is None:
        return {"state": "none", "at": None, "text": None, "files": 0, "lateDecision": None}
    status = row.get("status")
    files = int(row.get("media_count") or 0)
    decision = row.get("late_decision")
    if status == "excused":
        return {"state": "excused", "at": None, "text": None, "files": 0, "lateDecision": None}
    if status == "submitted":
        return {"state": "built" if row.get("auto_built") else "sent", "at": _iso(row.get("submitted_at")),
                "text": _clean(row.get("content"), REPORT_CHARS) or None, "files": files, "lateDecision": decision}
    if row.get("late_content"):
        return {"state": "late", "at": _iso(row.get("late_sent_at")), "text": _clean(row.get("late_content"), REPORT_CHARS),
                "files": files, "lateDecision": decision or "waiting"}
    return {"state": "missing" if closed else "waiting", "at": None, "text": None, "files": files, "lateDecision": None}


@dataclass
class Day:
    """One day's records, as read (rows straight from the tables) — the input of ``assemble``."""

    day: date
    today: date
    now: datetime
    staff: list[dict[str, Any]]
    reports: list[dict[str, Any]] = field(default_factory=list)       # daily_reports of the day (+ pid, role, name)
    acts: Any = None                                                  # morning_digest.DayActions
    complaints_day: dict[str, int] = field(default_factory=dict)      # new, resolved — in scope
    open_tasks: list[dict[str, Any]] = field(default_factory=list)
    open_complaints: list[dict[str, Any]] = field(default_factory=list)
    runs: dict[str, dict[str, Any]] = field(default_factory=dict)     # job → {start, end, steps}
    evidence: dict[str, Any] = field(default_factory=dict)            # digest / close / reconcile → when


def schedule_view(d: Day) -> list[dict[str, Any]]:
    """The scheduled runs of the day: done (with when), running, waiting (still ahead today), none (no record), skip."""
    out = []
    for key, due in SCHEDULE:
        start = end = None
        steps = 0
        if key in ("morning", "reports-ask", "evening"):
            run = d.runs.get(key) or {}
            start, end, steps = run.get("start"), run.get("end"), int(run.get("steps") or 0)
        else:
            end = d.evidence.get(key)
        if key == "reconcile" and d.day.weekday() == 6:
            state = "skip"  # Sunday: the discrepancy report doesn't go
        elif end is not None:
            state = "done"
        elif start is not None:
            state = "running"
        elif d.day == d.today and d.now.astimezone(TASHKENT).time() < (datetime.combine(d.day, due) + timedelta(hours=1)).time():
            state = "waiting"
        else:
            state = "none"
        out.append({"key": key, "due": due.strftime("%H:%M"), "state": state, "start": _iso(start), "end": _iso(end),
                    "steps": steps})
    return out


def people_view(d: Day) -> list[dict[str, Any]]:
    """Each person in scope: what the day holds for them. People with something to show first."""
    from integrations.org_bot import greetings, names
    from integrations.org_bot.morning_digest import PERSON_EVENTS
    from integrations.org_bot.roles import ROLE_LABELS

    acts = d.acts
    report_of = {str(r.get("pid")): r for r in d.reports}
    steps_of: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in sorted(acts.events if acts else [], key=lambda e: e["at"]):
        if e.get("event") in PERSON_EVENTS or e.get("event") in STEP_EVENTS:
            steps_of[str(e.get("pid"))].append({"t": f"{to_local(e['at']):%H:%M}", "code": e.get("code") or "",
                                                "event": e.get("event")})
    duties_of = {str(x["pid"]): x for x in (acts.duties if acts else [])}
    explained = {str(x["pid"]) for x in (acts.explained if acts else [])}
    ai_of = {int(x["telegram_user_id"]): int(x["n"]) for x in (acts.ai_questions if acts else [])}
    leads_of: dict[int, dict[str, int]] = defaultdict(dict)
    for x in acts.leads if acts else []:
        leads_of[int(x["telegram_user_id"])][str(x["status"])] = int(x["n"])
    resolved_of: dict[str, int] = defaultdict(int)
    for c in acts.resolved if acts else []:
        who = greetings.match(str(c.get("resolved_by") or ""), d.staff)
        if who is not None:
            resolved_of[str(who["id"])] += 1

    closed = d.day < d.today or d.now.astimezone(TASHKENT).time() >= REPORT_CLOSES
    rows = []
    for e in d.staff:
        pid, tg = str(e["id"]), int(e.get("telegram_user_id") or 0)
        duty = duties_of.get(pid)
        row = {
            "id": pid, "name": names.person_name(e), "role": ROLE_LABELS.get(e.get("role") or "", e.get("role") or ""),
            "report": report_view(report_of.get(pid), closed),
            "steps": steps_of.get(pid, []),
            "duties": None if duty is None else {"done": int(duty.get("done") or 0), "notDone": int(duty.get("not_done") or 0),
                                                 "missed": int(duty.get("missed") or 0), "useless": int(duty.get("useless") or 0)},
            "resolved": resolved_of.get(pid, 0),
            "leads": leads_of.get(tg, {}),
            "explained": pid in explained,
            "ai": ai_of.get(tg, 0),
        }
        row["active"] = bool(row["report"]["state"] in ("sent", "built", "late") or row["steps"] or row["duties"]
                             or row["resolved"] or row["leads"] or row["explained"] or row["ai"])
        rows.append(row)
    rows.sort(key=lambda r: (not r["active"], r["role"], r["name"]))
    return rows


def totals_view(d: Day, people: list[dict[str, Any]], team: bool) -> dict[str, Any]:
    """The day in numbers — the people's own counted from ``people`` (so a team's are its own)."""
    states = [p["report"]["state"] for p in people]
    steps = [s["event"] for p in people for s in p["steps"]]
    duties = [p["duties"] for p in people if p["duties"]]
    acts = d.acts
    out: dict[str, Any] = {
        "reports": {"asked": sum(s not in ("none", "excused") for s in states),
                    "sent": sum(s in ("sent", "built") for s in states), "built": states.count("built"),
                    "late": states.count("late"), "missing": states.count("missing"),
                    "waiting": states.count("waiting"), "excused": states.count("excused")},
        "tasks": {"given": steps.count("created") if team else int(getattr(acts, "tasks_given", 0) or 0),
                  "accepted": steps.count("accepted"), "submitted": steps.count("submitted"),
                  "closed": steps.count("closed"), "blocked": steps.count("blocked"), "returned": steps.count("returned"),
                  "deadline": steps.count("reschedule_asked")},
        "duties": {k: sum(x[k] for x in duties) for k in ("done", "notDone", "missed", "useless")},
        "complaints": {"new": int(d.complaints_day.get("new", 0)), "resolved": int(d.complaints_day.get("resolved", 0)),
                       "open": len(d.open_complaints)},
        "leads": sum(sum(p["leads"].values()) for p in people),
        "explanations": sum(p["explained"] for p in people),
        "aiQuestions": sum(p["ai"] for p in people),
        "checker": None, "messages": None,
    }
    if not team and acts is not None:
        out["checker"] = {"approve": int(acts.checker.get("approve", 0)), "reject": int(acts.checker.get("reject", 0)),
                          "unsure": int(acts.checker.get("unsure", 0))}
        out["messages"] = {"sent": int(acts.messages.get("sent", 0)), "people": int(acts.messages.get("people", 0))}
    return out


def tasks_view(rows: list[dict[str, Any]], staff: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """The open tasks now: copies of one message (same source message) are one row, its most urgent copy's state."""
    from integrations.org_bot import names

    name_of = {str(e["id"]): names.person_name(e) for e in staff}
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        pid = str(r.get("pid") or "")
        if pid not in name_of:
            continue
        key = (r.get("director_telegram_user_id"), r.get("source_message_id")) if r.get("source_message_id") else (r.get("code"),)
        groups[key].append(r)

    def overdue(r: dict[str, Any]) -> bool:
        return isinstance(r.get("due_date"), date) and r["due_date"] < today

    out = []
    for copies in groups.values():
        copies.sort(key=lambda r: (not overdue(r), URGENCY.get(r.get("status") or "", 9), int(r.get("priority") or 2)))
        top = copies[0]
        who = sorted({name_of[str(r["pid"])] for r in copies})
        due = min((r["due_date"] for r in copies if isinstance(r.get("due_date"), date)), default=None)
        out.append({"code": top.get("code") or "", "title": _clean(" ".join(str(top.get("task_summary") or "").split()), TITLE_CHARS),
                    "who": who[:WHO_MAX], "more": max(0, len(who) - WHO_MAX), "status": top.get("status") or "sent",
                    "awaiting": top.get("awaiting"), "due": due.isoformat() if due else None,
                    "overdue": any(overdue(r) for r in copies), "priority": min(int(r.get("priority") or 2) for r in copies)})
    out.sort(key=lambda t: (not t["overdue"], t["priority"], URGENCY.get(t["status"], 9), t["due"] or "9999", t["code"]))
    counts = {"open": len(out), "overdue": sum(t["overdue"] for t in out), "blocked": sum(t["status"] == "blocked" for t in out),
              "review": sum(t["status"] == "review" for t in out), "p1": sum(t["priority"] == 1 for t in out)}
    return {"counts": counts, "rows": out[:OPEN_TASKS_MAX]}


def complaints_view(rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The open complaint tickets: business, branch and since when — never the customer's words or phone."""
    from integrations.org_bot.feedback import BRANCHES, PLACES

    out = []
    for r in rows[:COMPLAINTS_MAX]:
        place = r.get("place") or ""
        created = to_local(r["created_at"]) if r.get("created_at") else None
        out.append({"code": r.get("code") or "", "place": PLACES.get(place, ""),
                    "branch": BRANCHES.get(place, {}).get(r.get("branch") or "", ""),
                    "at": _iso(created), "days": (today - created.date()).days if created else None})
    return out


def assemble(d: Day, team: bool) -> dict[str, Any]:
    people = people_view(d)
    return {
        "day": d.day.isoformat(), "today": d.today.isoformat(), "choices": choices(d.today),
        "scope": "team" if team else "company",
        "totals": totals_view(d, people, team),
        "schedule": [] if team else schedule_view(d),
        "people": people,
        "tasks": tasks_view(d.open_tasks, d.staff, d.today),
        "complaints": complaints_view(d.open_complaints, d.today),
    }


# ------------------------------------------------------------------------------------------------ reading

async def _reports(day: date, ids: list[str]) -> list[dict[str, Any]]:
    return await fetch_all(
        """SELECT employee_id::text AS pid, report_date, status, content, submitted_at, auto_built, media_count,
                  late_content, late_sent_at, late_decision
           FROM daily_reports WHERE report_date = %s AND employee_id::text = ANY(%s)""", (day, ids))


async def _open_tasks() -> list[dict[str, Any]]:
    return await fetch_all(
        """SELECT code, task_summary, status, awaiting, due_date, priority, source_message_id, director_telegram_user_id,
                  assigned_employee_id::text AS pid
           FROM tasks WHERE status IN ('sent', 'started', 'blocked', 'review') AND assigned_employee_id IS NOT NULL
           ORDER BY created_at""")


async def _complaints(day: date, place: str | None) -> tuple[dict[str, int], list[dict[str, Any]]]:
    local = "AT TIME ZONE 'Asia/Tashkent')::date = %(day)s"
    only = "AND place = %(place)s" if place else ""
    counts, open_rows = await asyncio.gather(
        fetch_all(f"""SELECT count(*) FILTER (WHERE (created_at {local}) AS new,
                             count(*) FILTER (WHERE (resolved_at {local}) AS resolved
                      FROM client_feedback WHERE kind = 'complaint' {only}""", {"day": day, "place": place}),
        fetch_all(f"""SELECT code, place, branch, created_at FROM client_feedback
                      WHERE kind = 'complaint' AND ticket_status = 'open' {only} ORDER BY created_at""",
                  {"day": day, "place": place}))
    row = counts[0] if counts else {}
    return {"new": int(row.get("new") or 0), "resolved": int(row.get("resolved") or 0)}, open_rows


async def _runs(day: date) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    from integrations.org_bot.morning_digest import AGENT as DIGEST
    from integrations.org_bot.report_close import AGENT as CLOSE

    local = "(occurred_at AT TIME ZONE 'Asia/Tashkent')::date = %s"
    jobs, steps, digest, close, reconcile = await asyncio.gather(
        fetch_all("SELECT job, started_at, finished_at FROM job_runs WHERE day = %s AND job IN ('morning', 'reports-ask', 'evening')",
                  (day,)),
        fetch_all("SELECT split_part(job, ':', 1) AS job, count(*) AS n FROM job_runs WHERE day = %s AND job LIKE '%%:%%' "
                  "GROUP BY 1", (day,)),
        fetch_all(f"SELECT max(occurred_at) AS at FROM agent_actions WHERE agent = %s AND action = 'morning_digest_sent' "
                  f"AND status = 'success' AND {local}", (DIGEST, day)),
        fetch_all(f"SELECT max(occurred_at) AS at FROM agent_actions WHERE agent = %s AND action = 'reports_closed' "
                  f"AND status = 'success' AND {local}", (CLOSE, day)),
        fetch_all("SELECT sent_at FROM reconcile_runs WHERE day = %s", (day,)),
    )
    count = {r["job"]: int(r["n"]) for r in steps}
    runs = {r["job"]: {"start": r["started_at"], "end": r["finished_at"], "steps": count.get(r["job"], 0)} for r in jobs}
    evidence = {"digest": (digest or [{}])[0].get("at"), "close": (close or [{}])[0].get("at"),
                "reconcile": (reconcile or [{}])[0].get("sent_at")}
    return runs, evidence


async def build(employee: dict[str, Any], asked_day: str | None = None, now: datetime | None = None) -> dict[str, Any] | None:
    """The process window for this person — None for a role without one (only the Director and a team's manager)."""
    from integrations.org_bot import store
    from integrations.org_bot.morning_digest import day_actions
    from integrations.org_bot.report_calendar import TEAM_OF
    from integrations.org_bot.roles import DIRECTOR_ROLE

    role = employee.get("role") or ""
    if role != DIRECTOR_ROLE and role not in TEAM_OF:
        return None
    team = role != DIRECTOR_ROLE
    now = now or now_local()
    today = now.astimezone(TASHKENT).date()
    day = pick_day(asked_day, today)
    staff = [e for e in await store.list_active_employees() if e.get("role") != DIRECTOR_ROLE]
    if team:
        staff = [e for e in staff if e.get("role") in TEAM_OF[role]]
    ids = [str(e["id"]) for e in staff]
    reports, acts, (complaints_day, open_complaints), open_tasks, (runs, evidence) = await asyncio.gather(
        _reports(day, ids), day_actions(day), _complaints(day, "garmin" if team else None), _open_tasks(), _runs(day))
    return assemble(Day(day=day, today=today, now=now, staff=staff, reports=reports, acts=acts,
                        complaints_day=complaints_day, open_tasks=open_tasks, open_complaints=open_complaints,
                        runs=runs, evidence=evidence), team)
