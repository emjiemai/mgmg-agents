"""EMJIEM Hub's live data — ``GET /hub/feed`` (2026-12-12, spec 39).

The Hub (``dashboard/``, Render web service ``emjiem-hub``) shows how the system is doing and what it did: each data
source's last delivery, the scheduled jobs day by day, every agent's actions and errors per day, the bot's traffic, the
work it did, the database and the latest changes. **Counts, times and technical names only** — the Director's order of
07.10.2026 («Маълумотларга кириш ҳуқуқларини чеклаш»): never an amount, a customer, a person's name, one person's
attendance or a message's text. An error reason is cut short and its tokens, long digit runs and amounts masked before
it leaves (``clean_reason``); ``SQL`` holds every query so the selfcheck can prove no text column is read.

The Hub reads it server-side with ``Authorization: Bearer <HUB_FEED_SECRET>``: Render generates the value on mgmg-api
and copies it into the Hub (render.yaml), so the browser never sees it. No secret set = the route doesn't exist (404).
One build at most every ``FEED_TTL`` seconds whoever asks; every query is READ ONLY with a statement timeout, and a
section that fails is left out (named in ``problems``) instead of failing the answer.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import time as monotonic_clock
from datetime import date, datetime, time, timedelta
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from integrations.common.config import PROJECT_ROOT, settings
from integrations.common.db import fetch_read_only
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import TASHKENT, now_local, now_utc
from integrations.org_bot.tone import mask_money
from integrations.telegram.bot import BLOCKED

log = setup_logging("hub-feed")
router = APIRouter(prefix="/hub", include_in_schema=False)

VERSION = 1
FEED_TTL = 60  # seconds: the Hub asks every minute; the database answers at most once a minute whoever asks
DAYS = 30  # the charts' window
ERROR_DAYS = 7
SOURCE_DAYS = 90  # how far back a source's last delivery is looked for
STARTED_AT = now_utc()  # this process's start: a restart (deploy, out of memory) shows in the Hub
_cache: dict[str, Any] = {"at": 0.0, "body": None}
_lock = asyncio.Lock()
_changes: dict[str, Any] = {"rows": None}

Fetch = Callable[..., Awaitable[list[dict[str, Any]]]]

# Each data source: (id, where its deliveries are logged, stale after N minutes — 0 = no fixed rhythm).
# The Hub maps the ids to its catalog's platforms. SAP: the push runs every 30 min, the brief's own 3-hour rule.
SOURCES: tuple[tuple[str, str, int], ...] = (
    ("sap", "agent:sap-gateway-push", 3 * 60),
    ("1c", "system:1c", 26 * 60),
    ("billz", "system:billz", 26 * 60),
    ("verifix", "system:verifix", 26 * 60),
    ("didox", "system:didox", 26 * 60),   # only once it is connected
    ("openrouter", "system:openrouter", 26 * 60),
    ("telegram", "system:telegram", 26 * 60),
    ("google_sheets", "system:google_sheets", 26 * 60),
    ("uzex", "system:uzex", 26 * 60),
    ("crawler", "table:crawl_runs", 7 * 60),
    ("garmin_leads", "table:garmin_leads", 0),
    ("backup", "agent:backup", 26 * 60),
)
MAIN_JOBS = ("morning", "reports-ask", "evening")  # = integrations/api/scheduler.JOBS
_STEP = re.compile(r"^([\w-]+):agents/([\w-]+)/agent\.py(?:\s+(\S.*))?$")

# Every query, in one place: counts, times and technical names only (selfcheck test_hub_feed_1212 scans these).
NOT_BLOCKED = "coalesce(error_message, '') NOT LIKE %(blocked)s"
SQL: dict[str, str] = {
    "activity": f"""
        SELECT (occurred_at AT TIME ZONE %(tz)s)::date AS day,
               count(*) FILTER (WHERE status = 'success') AS ok,
               count(*) FILTER (WHERE status = 'failure' AND {NOT_BLOCKED}) AS failed,
               count(*) FILTER (WHERE status = 'failure' AND NOT ({NOT_BLOCKED})) AS blocked,
               count(*) FILTER (WHERE target_system = 'telegram' AND status = 'success') AS telegram,
               count(*) FILTER (WHERE target_system = 'openrouter') AS ai,
               count(*) FILTER (WHERE action = 'analyst_answer') AS analyst
        FROM agent_actions WHERE occurred_at >= %(since)s GROUP BY 1""",
    "agents": f"""
        SELECT agent, (occurred_at AT TIME ZONE %(tz)s)::date AS day,
               count(*) FILTER (WHERE status = 'success') AS ok,
               count(*) FILTER (WHERE status = 'failure' AND {NOT_BLOCKED}) AS failed,
               max(occurred_at) AS last_at,
               max(occurred_at) FILTER (WHERE status = 'success') AS last_ok
        FROM agent_actions WHERE occurred_at >= %(since)s GROUP BY 1, 2""",
    "systems": f"""
        SELECT target_system AS system,
               max(occurred_at) FILTER (WHERE status = 'success') AS last_ok,
               max(occurred_at) FILTER (WHERE status = 'failure' AND {NOT_BLOCKED}) AS last_failed,
               count(*) FILTER (WHERE occurred_at >= %(day_ago)s) AS calls_24h,
               count(*) FILTER (WHERE occurred_at >= %(day_ago)s AND status = 'failure' AND {NOT_BLOCKED}) AS failed_24h
        FROM agent_actions WHERE occurred_at >= %(since)s GROUP BY 1""",
    "agent_sources": f"""
        SELECT agent,
               max(occurred_at) FILTER (WHERE status = 'success'
                   AND (agent <> 'backup' OR action = 'backup_fetched')) AS last_ok,
               max(occurred_at) FILTER (WHERE status = 'failure' AND {NOT_BLOCKED}) AS last_failed,
               count(*) FILTER (WHERE occurred_at >= %(day_ago)s) AS calls_24h,
               count(*) FILTER (WHERE occurred_at >= %(day_ago)s AND status = 'failure' AND {NOT_BLOCKED}) AS failed_24h
        FROM agent_actions WHERE agent IN ('sap-gateway-push', 'backup') AND occurred_at >= %(since)s GROUP BY 1""",
    "source_daily": f"""
        SELECT CASE WHEN agent IN ('sap-gateway-push', 'backup') THEN 'agent:' || agent
                    ELSE 'system:' || target_system END AS source,
               (occurred_at AT TIME ZONE %(tz)s)::date AS day,
               count(*) FILTER (WHERE status = 'success') AS ok,
               count(*) FILTER (WHERE status = 'failure' AND {NOT_BLOCKED}) AS failed
        FROM agent_actions WHERE occurred_at >= %(since)s GROUP BY 1, 2""",
    "crawler": """
        SELECT max(started_at) AS last_ok,
               count(*) FILTER (WHERE started_at >= %(day_ago)s) AS calls_24h,
               coalesce(sum(failed) FILTER (WHERE started_at >= %(day_ago)s), 0) AS failed_24h,
               coalesce(sum(new_items) FILTER (WHERE started_at >= %(day_ago)s), 0) AS new_24h
        FROM crawl_runs""",
    "garmin_leads": """
        SELECT max(created_at) AS last_ok, count(*) FILTER (WHERE created_at >= %(day_ago)s) AS calls_24h
        FROM garmin_leads""",
    "job_runs": """
        SELECT job, day, started_at, finished_at FROM job_runs WHERE day >= %(first_day)s ORDER BY day""",
    "reconcile": "SELECT day, sent_at FROM reconcile_runs WHERE day >= %(first_day)s",
    "duty_runs": "SELECT kind, day, at FROM duty_runs WHERE day >= %(first_day)s",
    "days_off": "SELECT day FROM days_off WHERE day >= %(first_day)s",
    "crawl_days": """
        SELECT (started_at AT TIME ZONE %(tz)s)::date AS day, count(*) AS runs,
               coalesce(sum(new_items), 0) AS new_items, coalesce(sum(failed), 0) AS failed
        FROM crawl_runs WHERE started_at >= %(since)s GROUP BY 1""",
    "errors": f"""
        SELECT agent, target_system AS system,
               left(regexp_replace(regexp_replace(coalesce(nullif(error_message, ''), action),
                    '[0-9]{{4,}}', '#', 'g'), '\\s+', ' ', 'g'), 200) AS reason,
               count(*) AS n, max(occurred_at) AS last_at
        FROM agent_actions
        WHERE occurred_at >= %(week)s AND status = 'failure' AND {NOT_BLOCKED}
        GROUP BY 1, 2, 3 ORDER BY n DESC, last_at DESC LIMIT 16""",
    "blocked": f"""
        SELECT count(*) AS n FROM agent_actions
        WHERE occurred_at >= %(week)s AND status = 'failure' AND NOT ({NOT_BLOCKED})""",
    "messages": """
        SELECT day, coalesce(sum(sent), 0) AS sent, coalesce(sum(held), 0) AS held
        FROM message_budget WHERE day >= %(first_day)s GROUP BY day""",
    "ai_answers": """
        SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, count(*) AS n
        FROM ai_chat_turns WHERE role = 'assistant' AND created_at >= %(since)s GROUP BY 1""",
    "reports": """
        SELECT report_date AS day, count(*) FILTER (WHERE status = 'submitted') AS n
        FROM daily_reports WHERE report_date >= %(first_day)s GROUP BY 1""",
    "complaints": """
        SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, count(*) AS n
        FROM client_feedback WHERE created_at >= %(since)s GROUP BY 1""",
    "tasks": """
        SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, count(*) AS n
        FROM tasks WHERE created_at >= %(since)s GROUP BY 1""",
    "work": """
        SELECT (SELECT count(*) FROM agent_actions) AS actions_total,
               (SELECT min(occurred_at) FROM agent_actions) AS actions_since,
               (SELECT count(*) FROM daily_briefs WHERE status = 'sent') AS briefs_sent,
               (SELECT max(sent_at) FROM daily_briefs WHERE status = 'sent') AS brief_last,
               (SELECT count(*) FROM job_runs WHERE job = 'morning' AND finished_at IS NOT NULL) AS morning_done,
               (SELECT min(day) FROM job_runs WHERE job = 'morning') AS morning_first,
               (SELECT count(*) FROM client_feedback) AS complaints,
               (SELECT count(*) FROM client_feedback WHERE ticket_status = 'resolved') AS complaints_solved,
               (SELECT count(*) FROM client_feedback WHERE ticket_status = 'open') AS complaints_open,
               (SELECT count(*) FROM tasks) AS tasks_total,
               (SELECT count(*) FROM tasks WHERE status = 'done') AS tasks_done,
               (SELECT count(*) FROM tasks WHERE status IN ('sent', 'started', 'blocked', 'review')) AS tasks_open,
               (SELECT count(*) FROM daily_reports WHERE status = 'submitted') AS reports_total,
               (SELECT coalesce(sum(sent), 0) FROM message_budget) AS messages_total,
               (SELECT count(*) FROM ai_chat_turns WHERE role = 'assistant') AS ai_answers_total,
               (SELECT count(*) FROM ai_decisions) AS ai_decisions_total,
               (SELECT count(*) FROM lead_assignments) AS leads_given_total,
               (SELECT count(*) FROM garmin_leads) AS garmin_leads_total""",
    "people": """
        SELECT count(*) FILTER (WHERE status = 'active') AS active,
               count(*) FILTER (WHERE status = 'active' AND telegram_user_id IS NOT NULL) AS on_bot,
               count(*) FILTER (WHERE status = 'active' AND bot_blocked_at IS NOT NULL) AS blocked_bot,
               count(*) FILTER (WHERE status = 'active' AND ((role IN ('buxgalteriya', 'moliya')
                   AND cardinality(data_access) > 0) OR role = 'garmin_manager')) AS data_access
        FROM employees""",
    "access": """
        SELECT (SELECT count(*) FROM access_requests WHERE status = 'pending') AS pending,
               (SELECT count(*) FROM agent_actions WHERE occurred_at >= %(day_ago)s
                  AND action IN ('unauthorized_admin_command', 'unauthorized_admin_callback', 'db_viewer_refused'))
                  AS refused_24h""",
    "db_size": "SELECT pg_database_size(current_database()) AS bytes",
    "db_tables": """
        SELECT c.relname AS name, pg_total_relation_size(c.oid) AS bytes,
               greatest(coalesce(s.n_live_tup, 0), c.reltuples, 0)::bigint AS rows  -- both are estimates
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
        WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 2 DESC LIMIT 8""",
}

# Tokens and secrets that may sit inside an exception text: masked before anything else.
_SECRETS = (
    re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}"),       # a Telegram bot token inside an API address
    re.compile(r"\bsk-[A-Za-z0-9_-]{10,}"),          # API keys (OpenRouter and the like)
    re.compile(r"[A-Za-z0-9_\-]{24,}"),              # any other long token or hash
    re.compile(r"(?i)(?<=key )[.…]*[A-Za-z0-9_-]+"),  # a key's tail the OpenRouter client prints («key …e078»)
)
_URL_QUERY = re.compile(r"(https?://[^\s'\"?#]+)[?#][^\s'\"]*")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_DIGITS = re.compile(r"\d{4,}")


def clean_reason(text: str | None, limit: int = 140) -> str:
    """An error text as the Hub may show it: no tokens, query strings, e-mails, long numbers or amounts; short."""
    text = text or ""
    for pattern in _SECRETS:
        text = pattern.sub("…", text)
    text = _URL_QUERY.sub(r"\1", text)
    text = _EMAIL.sub("…", text)
    text = _DIGITS.sub("#", text)
    text = " ".join(mask_money(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _plain(markdown: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", markdown)  # links → their text
    text = text.replace("**", "").replace("`", "").replace("\\|", "|")
    return " ".join(text.split()).strip(" .—–-:;")


def _drop_asides(text: str) -> str:
    """Leading «(the owner: …)» asides out: the change itself is the first sentence after them."""
    text = text.lstrip(" .—–-:;")
    while text.startswith("("):
        depth = 0
        for i, char in enumerate(text):
            depth += (char == "(") - (char == ")")
            if depth == 0:
                text = text[i + 1:].lstrip(" .—–-:;")
                break
        else:
            break
    return text


def _first_sentence(text: str, limit: int = 260) -> str:
    match = re.search(r"(.+?[.!?])(\s|$)", text)
    sentence = match.group(1) if match else text
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"


def parse_changes(readme: str, limit: int = 12) -> list[dict[str, str]]:
    """README §10 Change log, newest first: the date, the entry's title (its first bold part) and its first sentence."""
    marker = "## 10. Change log"
    if marker not in readme:
        return []
    rows: list[dict[str, str]] = []
    for line in readme.split(marker, 1)[1].splitlines():
        if line.startswith("## "):
            break
        found = re.match(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(.+?)\s*\|\s*$", line)
        if not found:
            continue
        day, body = found.groups()
        bold = re.match(r"\s*\*\*(.+?)\*\*", body)
        title = _plain(bold.group(1)) if bold else ""
        rest = _drop_asides(_plain(body[bold.end():]) if bold else _plain(body))
        summary = _first_sentence(rest) if rest else ""
        if not title:
            title, summary = _first_sentence(rest, 140), ""
        rows.append({"date": day, "title": title, "summary": summary})
        if len(rows) >= limit:
            break
    return rows


def changes() -> list[dict[str, str]]:
    """The change log of the code this process runs (README.md is in the image), read once."""
    if _changes["rows"] is None:
        try:
            _changes["rows"] = parse_changes((PROJECT_ROOT / "README.md").read_text(encoding="utf-8"))
        except OSError:
            _changes["rows"] = []
    return _changes["rows"]


def parse_step(job: str) -> dict[str, str] | None:
    """``morning:agents/task-tracker/agent.py --morning`` → {job: morning, agent: task-tracker, flag: --morning}."""
    found = _STEP.match(job.strip())
    if not found:
        return None
    return {"job": found.group(1), "agent": found.group(2), "flag": (found.group(3) or "").strip()}


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.astimezone(TASHKENT).isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _series(rows: list[dict[str, Any]], days: list[str], key: str, day_key: str = "day") -> list[int]:
    by_day = {_iso(r[day_key]): _int(r[key]) for r in rows}
    return [by_day.get(d, 0) for d in days]


class _Builder:
    def __init__(self, fetch: Fetch, now: datetime):
        self.fetch = fetch
        self.now = now.astimezone(TASHKENT)
        self.today = self.now.date()
        self.first_day = self.today - timedelta(days=DAYS - 1)
        self.days = [(self.first_day + timedelta(days=i)).isoformat() for i in range(DAYS)]
        self.params = {
            "tz": settings.tz,
            "blocked": f"%{BLOCKED}%",
            "since": datetime.combine(self.first_day, time.min, TASHKENT),
            "first_day": self.first_day,
            "day_ago": self.now - timedelta(hours=24),
            "week": self.now - timedelta(days=ERROR_DAYS),
        }
        self.problems: list[str] = []
        self.seen: dict[tuple[str, tuple[tuple[str, str], ...]], list[dict[str, Any]]] = {}

    async def q(self, name: str, **extra: Any) -> list[dict[str, Any]]:
        key = (name, tuple(sorted((k, str(v)) for k, v in extra.items())))
        if key not in self.seen:  # the same query twice in one build (crawl days) is asked once
            self.seen[key] = await self.fetch(SQL[name], {**self.params, **extra}, timeout="8s")
        return self.seen[key]

    async def section(self, name: str, make: Callable[[], Awaitable[Any]]) -> Any:
        try:
            return await make()
        except Exception as exc:  # noqa: BLE001 — one section failing must not take the others down
            self.problems.append(name)
            log.error("Hub feed: section {} failed ({})", name, type(exc).__name__)
            return None

    async def activity(self) -> dict[str, list[int]]:
        rows = await self.q("activity")
        return {key: _series(rows, self.days, key) for key in ("ok", "failed", "blocked", "telegram", "ai", "analyst")}

    async def agents(self) -> list[dict[str, Any]]:
        rows = await self.q("agents")
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            entry = out.setdefault(r["agent"], {"id": r["agent"], "ok": [0] * DAYS, "failed": [0] * DAYS,
                                                "lastAt": None, "lastOkAt": None})
            day = _iso(r["day"])
            if day in self.days:
                i = self.days.index(day)
                entry["ok"][i], entry["failed"][i] = _int(r["ok"]), _int(r["failed"])
            for key, column in (("lastAt", "last_at"), ("lastOkAt", "last_ok")):
                value = _iso(r[column])
                if value and (entry[key] is None or value > entry[key]):
                    entry[key] = value
        return sorted(out.values(), key=lambda a: -sum(a["ok"]) - sum(a["failed"]))

    async def sources(self) -> list[dict[str, Any]]:
        systems = {r["system"]: r for r in await self.q("systems", since=self.now - timedelta(days=SOURCE_DAYS))}
        by_agent = {r["agent"]: r for r in await self.q("agent_sources", since=self.now - timedelta(days=SOURCE_DAYS))}
        tables: dict[str, dict[str, Any]] = {}
        for name in ("crawler", "garmin_leads"):
            try:
                rows = await self.q(name)
                tables[name] = rows[0] if rows else {}
            except Exception as exc:  # noqa: BLE001 — a missing table is "no deliveries", not a failed feed
                log.warning("Hub feed: {} not read ({})", name, type(exc).__name__)
                tables[name] = {}
        daily: dict[str, dict[str, list[int]]] = {}
        for r in await self.q("source_daily"):
            entry = daily.setdefault(r["source"], {"ok": [0] * DAYS, "failed": [0] * DAYS})
            day = _iso(r["day"])
            if day in self.days:
                i = self.days.index(day)
                entry["ok"][i], entry["failed"][i] = _int(r["ok"]), _int(r["failed"])
        try:
            crawl = await self.q("crawl_days")
            daily["table:crawl_runs"] = {"ok": _series(crawl, self.days, "runs"),
                                         "failed": _series(crawl, self.days, "failed")}
        except Exception as exc:  # noqa: BLE001
            log.warning("Hub feed: crawl days not read ({})", type(exc).__name__)
        out = []
        for source_id, where, stale in SOURCES:
            kind, _, name = where.partition(":")
            if source_id == "didox" and not settings.didox_configured:
                continue
            row = (systems if kind == "system" else by_agent if kind == "agent" else tables).get(
                name if kind != "table" else source_id, {}) or {}
            entry = {
                "id": source_id,
                "lastOkAt": _iso(row.get("last_ok")),
                "lastFailedAt": _iso(row.get("last_failed")),
                "calls24h": _int(row.get("calls_24h")),
                "failed24h": _int(row.get("failed_24h")),
                "staleAfterMinutes": stale,
                **daily.get(where, {"ok": [0] * DAYS, "failed": [0] * DAYS}),
            }
            if source_id == "crawler":
                entry["new24h"] = _int(row.get("new_24h"))
            if source_id == "backup":
                from integrations.backup import dump as backup_dump

                entry["configured"] = backup_dump.configured()
            out.append(entry)
        return out

    async def schedule(self) -> dict[str, Any]:
        from integrations.api.scheduler import JOBS

        jobs = {job: {"id": job, "from": f"{JOBS[job][0]:%H:%M}", "to": f"{JOBS[job][1]:%H:%M}", "runs": {}}
                for job in MAIN_JOBS if job in JOBS}
        steps: dict[str, dict[str, Any]] = {}
        for r in await self.q("job_runs"):
            day = _iso(r["day"])
            if r["job"] in jobs:
                jobs[r["job"]]["runs"][day] = {"start": _iso(r["started_at"]), "end": _iso(r["finished_at"])}
                continue
            step = parse_step(r["job"])
            if step:
                key = f"{step['agent']} {step['flag']}".strip()
                entry = steps.setdefault(key, {"id": key, "agent": step["agent"], "job": step["job"],
                                               "flag": step["flag"], "starts": {}})
                entry["starts"][day] = _iso(r["started_at"])
        reconcile = {_iso(r["day"]): _iso(r["sent_at"]) for r in await self.q("reconcile")}
        duties: dict[str, dict[str, Any]] = {}
        try:
            for r in await self.q("duty_runs"):
                duties.setdefault(r["kind"], {})[_iso(r["day"])] = _iso(r["at"])
        except Exception as exc:  # noqa: BLE001 — the duties week-2 table may not exist yet
            log.warning("Hub feed: duty_runs not read ({})", type(exc).__name__)
        crawl = {_iso(r["day"]): {"runs": _int(r["runs"]), "newItems": _int(r["new_items"]),
                                  "failed": _int(r["failed"])} for r in await self.q("crawl_days")}
        return {
            "enabled": settings.internal_jobs_enabled,
            "jobs": list(jobs.values()),
            "steps": sorted(steps.values(), key=lambda s: (s["job"], s["id"])),
            "reconcile": reconcile,
            "duties": duties,
            "crawl": crawl,
            "daysOff": [_iso(r["day"]) for r in await self.q("days_off")],
        }

    async def errors(self) -> dict[str, Any]:
        merged: dict[tuple[str, str, str], dict[str, Any]] = {}
        for r in await self.q("errors"):
            reason = clean_reason(r["reason"])
            key = (r["agent"], r["system"] or "", reason)
            entry = merged.setdefault(key, {"agent": r["agent"], "system": r["system"] or "", "reason": reason,
                                            "count": 0, "lastAt": None})
            entry["count"] += _int(r["n"])
            last = _iso(r["last_at"])
            if last and (entry["lastAt"] is None or last > entry["lastAt"]):
                entry["lastAt"] = last
        blocked = await self.q("blocked")
        top = sorted(merged.values(), key=lambda e: (-e["count"], e["agent"]))[:8]
        return {"days": ERROR_DAYS, "top": top, "blocked": _int(blocked[0]["n"]) if blocked else 0}

    async def traffic(self) -> dict[str, list[int]]:
        out: dict[str, list[int]] = {}
        for name, key in (("messages", "sent"), ("ai_answers", "n"), ("reports", "n"), ("complaints", "n"),
                          ("tasks", "n")):
            try:
                rows = await self.q(name)
            except Exception as exc:  # noqa: BLE001 — each series stands alone
                log.warning("Hub feed: {} not read ({})", name, type(exc).__name__)
                self.problems.append(f"traffic.{name}")
                continue
            label = {"messages": "messages", "ai_answers": "aiAnswers"}.get(name, name)
            out[label] = _series(rows, self.days, key)
            if name == "messages":
                out["held"] = _series(rows, self.days, "held")
        return out

    async def work(self) -> dict[str, Any]:
        rows = await self.q("work")
        r = rows[0] if rows else {}
        return {
            "actionsTotal": _int(r.get("actions_total")),
            "actionsSince": _iso(r.get("actions_since")),
            "briefsSent": _int(r.get("briefs_sent")),
            "briefLastAt": _iso(r.get("brief_last")),
            "morningDone": _int(r.get("morning_done")),
            "morningFirst": _iso(r.get("morning_first")),
            "complaints": _int(r.get("complaints")),
            "complaintsSolved": _int(r.get("complaints_solved")),
            "complaintsOpen": _int(r.get("complaints_open")),
            "tasksTotal": _int(r.get("tasks_total")),
            "tasksDone": _int(r.get("tasks_done")),
            "tasksOpen": _int(r.get("tasks_open")),
            "reportsTotal": _int(r.get("reports_total")),
            "messagesTotal": _int(r.get("messages_total")),
            "aiAnswersTotal": _int(r.get("ai_answers_total")),
            "aiDecisionsTotal": _int(r.get("ai_decisions_total")),
            "leadsGivenTotal": _int(r.get("leads_given_total")),
            "garminLeadsTotal": _int(r.get("garmin_leads_total")),
        }

    async def people(self) -> dict[str, int]:
        staff = (await self.q("people") or [{}])[0]
        access = (await self.q("access") or [{}])[0]
        return {
            "active": _int(staff.get("active")),
            "onBot": _int(staff.get("on_bot")),
            "blockedBot": _int(staff.get("blocked_bot")),
            "dataAccess": _int(staff.get("data_access")),
            "pendingAccess": _int(access.get("pending")),
            "refused24h": _int(access.get("refused_24h")),
        }

    async def database(self) -> dict[str, Any]:
        size = await self.q("db_size")
        tables = await self.q("db_tables")
        return {
            "sizeMb": round(_int(size[0]["bytes"]) / 1024 / 1024, 1) if size else None,
            "tables": [{"name": t["name"], "mb": round(_int(t["bytes"]) / 1024 / 1024, 1), "rows": _int(t["rows"])}
                       for t in tables],
        }


async def build(now: datetime | None = None, fetch: Fetch | None = None) -> dict[str, Any]:
    """The whole feed. Sections run one after another (a few small READ ONLY queries — the bots' pool stays free)."""
    b = _Builder(fetch or fetch_read_only, now or now_local())
    feed: dict[str, Any] = {
        "version": VERSION,
        "generatedAt": _iso(b.now),
        "today": b.today.isoformat(),
        "days": b.days,
        "deploy": {
            "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:12],
            "startedAt": _iso(STARTED_AT),
        },
    }
    for name in ("sources", "activity", "agents", "schedule", "errors", "traffic", "work", "people", "database"):
        feed[name] = await b.section(name, getattr(b, name))
    feed["changes"] = changes()
    feed["problems"] = b.problems
    return feed


async def cached() -> dict[str, Any]:
    """The feed, built at most once every ``FEED_TTL`` seconds; callers in between share it."""
    async with _lock:
        body = _cache["body"]
        if body is not None and monotonic_clock.monotonic() - _cache["at"] < FEED_TTL:
            return body
        body = await build()
        _cache.update(at=monotonic_clock.monotonic(), body=body)
        return body


def authorized(header: str | None) -> bool:
    """``Authorization: Bearer <HUB_FEED_SECRET>``, compared in constant time; an unset secret never matches."""
    expected = settings.hub_feed_secret.get_secret_value().strip()
    scheme, _, token = (header or "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not token.strip():
        return False
    return secrets.compare_digest(token.strip().encode(), expected.encode())


@router.get("/feed")
async def feed(request: Request) -> Response:
    if not settings.hub_feed_secret.get_secret_value().strip():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    if not authorized(request.headers.get("authorization")):
        log.warning("Hub feed: a request without the right key was refused")
        return JSONResponse({"detail": "unauthorized"}, status_code=401, headers={"Cache-Control": "no-store"})
    body = await cached()
    try:
        from integrations.hub import insights

        body = {**body, "insights": await insights.for_it(body)}
    except Exception as exc:  # noqa: BLE001 — the feed still answers without IT's notes
        log.error("Hub feed: insights failed ({})", type(exc).__name__)
    return JSONResponse(body, headers={"Cache-Control": "no-store"})
