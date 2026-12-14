"""What is important — rules find it and write every number, the AI advises, the server checks (2026-12-14).

1. **Rules** (pure functions below) turn a window into facts: what it is, how much it matters (high / medium /
   good), its numbers. Each fact's headline is a fixed sentence filled from the data — **the AI never writes a
   number**. A person is a placeholder ({p1}), an amount too ({a1}): names and so'm are put in on the server, last.
2. **The AI** (OpenRouter, ``settings.openrouter_model``) gets the facts without names or amounts, puts them in
   order of importance (within their level — a high one is never pushed below a medium one) and writes one line of
   advice for each: what to do next. ``HINTS`` give it this company's real fixes (which script, which setting, who
   to ask) so the advice is concrete.
3. **The check**: advice holds no number (except one from its fact's hint), no name or amount (only the fact's own
   person placeholders), is short, in the page's script, and polite in Uzbek (tone.is_polite). Advice that fails
   is dropped; no key, a failed or slow call, or the day's cap reached → the headlines alone, and the page says so.

Advice is kept per window while the same facts (by kind and person, not by their numbers) stand — ``TTL`` — so a
count that moves keeps its advice under a fresh headline. A window calls the AI at most once per ``MIN_GAP``;
at most ``DAILY_CAP`` calls a day. Personal windows wait up to ``WAIT_SECONDS``; the IT Hub never waits.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time as clock
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from integrations.common.config import settings
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import TASHKENT, now_local

log = setup_logging("hub-insights")

AGENT = "hub-insights"
TTL = 30 * 60
MIN_GAP = 10 * 60  # one AI call per window at most this often; newer facts meanwhile get the fixed sentences
WAIT_SECONDS = 8.0
DAILY_CAP = 400
MAX_NOTES = 6
MAX_CHARS = 220
LEVELS = {"high": 0, "medium": 1, "good": 2, "low": 3}
LANG_NAMES = {"uz": "Uzbek written in Cyrillic script", "ru": "Russian", "en": "English"}


@dataclass
class Fact:
    id: str
    kind: str
    level: str
    window: str
    values: dict[str, Any] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)  # {"p1": "Алишер Каримов"} — filled in after the AI
    amounts: dict[str, float] = field(default_factory=dict)  # {"a1": 1250000000.0} — so'm, filled in after the AI
    ref: str = ""  # where the page shows it

    def public(self) -> dict[str, Any]:
        """What the AI is given: no names, no amounts."""
        return {"id": self.id, "kind": self.kind, "level": self.level, "values": self.values,
                "placeholders": sorted([*self.names, *self.amounts])}


# ------------------------------------------------------------------------------------------------------ words

TICKERS = {
    "tasks": {"uz": "Топшириқлар ўз вақтида", "ru": "Задачи в срок", "en": "Tasks on time"},
    "reports": {"uz": "Ҳисоботлар", "ru": "Отчёты", "en": "Reports"},
    "attendance": {"uz": "Ўз вақтида келиш", "ru": "Приход вовремя", "en": "On-time arrival"},
    "sales": {"uz": "Сотув (SAP)", "ru": "Продажи (SAP)", "en": "Sales (SAP)"},
    "shop": {"uz": "Дўкон (Billz)", "ru": "Магазин (Billz)", "en": "Shop (Billz)"},
}
PARTS = {
    "attendance": {"uz": "давомат", "ru": "посещаемость", "en": "attendance"},
    "report": {"uz": "ҳисобот", "ru": "отчёт", "en": "report"},
    "tasks": {"uz": "топшириқлар", "ru": "задачи", "en": "tasks"},
}
SOURCES = {"sap": "SAP", "1c": "1C", "billz": "Billz", "verifix": "Verifix", "openrouter": "OpenRouter (AI)",
           "telegram": "Telegram", "google_sheets": "Google Sheets", "uzex": "UZEX", "crawler": "Лид қидирув индекси",
           "garmin_leads": "Garmin AI бот лидлари", "backup": "Захира нусха"}

TEMPLATES: dict[str, dict[str, str]] = {
    # ---- self
    "report_open": {
        "uz": "Бугунги ҳисоботингиз ҳали юборилмаган — уни соат {closes} гача ботга ёзинг.",
        "ru": "Сегодняшний отчёт ещё не отправлен — напишите его в бот до {closes}.",
        "en": "Today's report isn't sent yet — write it in the bot before {closes}."},
    "report_missed": {
        "uz": "Бугунги ҳисобот соат {closes} гача юборилмади. Эртага эрталаб бот сабабини сўрайди.",
        "ru": "Сегодняшний отчёт не отправлен до {closes}. Утром бот спросит причину.",
        "en": "Today's report wasn't sent by {closes}. The bot will ask why tomorrow morning."},
    "report_sent": {
        "uz": "Бугунги ҳисобот соат {at} да юборилган — раҳмат.",
        "ru": "Сегодняшний отчёт отправлен в {at} — спасибо.",
        "en": "Today's report was sent at {at} — thank you."},
    "tasks_overdue": {
        "uz": "Муддати ўтган топшириқлар: {codes} ({n} та). Бажаринг ёки карточкада муддатни узайтиришни сўранг.",
        "ru": "Просрочены задачи: {codes} ({n}). Выполните их или попросите продлить срок в карточке.",
        "en": "Past due: {codes} ({n}). Finish them or ask for more time on the task card."},
    "tasks_due_today": {
        "uz": "Бугун муддати тугайди: {codes}.",
        "ru": "Сегодня истекает срок: {codes}.",
        "en": "Due today: {codes}."},
    "tasks_p1": {
        "uz": "Энг муҳим (P1) очиқ топшириқлар: {codes}.",
        "ru": "Самые важные (P1) открытые задачи: {codes}.",
        "en": "Top-priority (P1) open tasks: {codes}."},
    "reports_missed_month": {
        "uz": "Бу ойда {asked} кундан {n} кун ҳисобот юборилмаган — бу KPI'га таъсир қилади.",
        "ru": "В этом месяце не отправлено {n} отчётов из {asked} — это влияет на KPI.",
        "en": "{n} of {asked} reports missed this month — it counts against KPI."},
    "score_drop": {
        "uz": "Кечаги балингиз {yesterday} — 7 кунлик ўртачадан ({average}) паст. Энг заиф қисм: {part}.",
        "ru": "Вчерашний балл {yesterday} — ниже среднего за 7 дней ({average}). Слабее всего: {part}.",
        "en": "Yesterday's score was {yesterday}, below your 7-day average of {average}. Weakest part: {part}."},
    "score_high": {
        "uz": "Кечаги балингиз {yesterday} — зўр натижа.",
        "ru": "Вчерашний балл {yesterday} — отличный результат.",
        "en": "Yesterday's score: {yesterday} — great work."},
    "all_clear": {
        "uz": "Ҳаммаси жойида: шошилинч иш йўқ.",
        "ru": "Всё в порядке: срочного нет.",
        "en": "All clear: nothing urgent."},
    # ---- team / company (PULSE)
    "ticker_low": {
        "uz": "{ticker}: {value}% — паст даража.",
        "ru": "{ticker}: {value}% — низкий уровень.",
        "en": "{ticker}: {value}% — low."},
    "ticker_down": {
        "uz": "{ticker} {delta} пунктга тушди: ҳозир {value}%.",
        "ru": "{ticker} упали на {delta} п.: сейчас {value}%.",
        "en": "{ticker} fell {delta} points, now {value}%."},
    "ticker_up": {
        "uz": "{ticker} {delta} пунктга ўсди: ҳозир {value}%.",
        "ru": "{ticker} выросли на {delta} п.: сейчас {value}%.",
        "en": "{ticker} rose {delta} points, now {value}%."},
    "money_down": {
        "uz": "{ticker}: олдинги {days} кунга нисбатан {delta}% кам ({a1}).",
        "ru": "{ticker}: на {delta}% меньше, чем за прошлые {days} дней ({a1}).",
        "en": "{ticker}: {delta}% lower than the previous {days} days ({a1})."},
    "money_up": {
        "uz": "{ticker}: олдинги {days} кунга нисбатан {delta}% кўп ({a1}).",
        "ru": "{ticker}: на {delta}% больше, чем за прошлые {days} дней ({a1}).",
        "en": "{ticker}: {delta}% higher than the previous {days} days ({a1})."},
    "complaints_open": {
        "uz": "{n} та шикоят ҳали очиқ.",
        "ru": "Открытых жалоб: {n}.",
        "en": "{n} complaints are still open."},
    "index_down": {
        "uz": "Компания индекси {value} — олдинги даврдан {delta} пунктга паст.",
        "ru": "Индекс компании {value} — на {delta} п. ниже прошлого периода.",
        "en": "The company index is {value}, {delta} points below the previous period."},
    "people_low": {
        "uz": "Энг паст баллар: {people}. Улардан нима тўсқинлик қилаётганини сўранг.",
        "ru": "Самые низкие баллы: {people}. Спросите, что им мешает.",
        "en": "Lowest scores: {people}. Ask what is in their way."},
    "people_top": {
        "uz": "Энг яхши натижа: {p1} — {score} балл.",
        "ru": "Лучший результат: {p1} — {score} баллов.",
        "en": "Best result: {p1} — {score} points."},
    "no_attendance": {
        "uz": "Давомат ҳисобланмаяпти: Verifix'дан маълумот келмаяпти.",
        "ru": "Посещаемость не считается: данные из Verifix не приходят.",
        "en": "Attendance isn't counted: no data from Verifix."},
    "no_sales": {
        "uz": "Сотув кўрсатилмаяпти: SAP маълумоти ўқилмади.",
        "ru": "Продажи не показаны: данные SAP не прочитаны.",
        "en": "Sales aren't shown: SAP data couldn't be read."},
    # ---- systems (the Director and IT)
    "figure_stale": {
        "uz": "{ticker} рақами {since} гача: {source} маълумоти шундан бери келмаган — уни олдинги давр билан солиштирманг.",
        "ru": "{ticker}: цифра только до {since} — данные {source} с тех пор не приходят, сравнивать с прошлым периодом нельзя.",
        "en": "{ticker}: the figure runs only to {since} — {source} data hasn't come since, so don't compare it with the last period."},
    "source_stopped": {
        "uz": "{source}: маълумот {since} дан бери келмаяпти ({days} кун).",
        "ru": "{source}: данные не приходят с {since} ({days} дн.).",
        "en": "{source}: no data since {since} ({days} days)."},
    "source_late": {
        "uz": "{source}: охирги маълумот {since} да келган — кечикмоқда.",
        "ru": "{source}: последние данные пришли {since} — опаздывают.",
        "en": "{source}: last data at {since} — running late."},
    "source_never": {
        "uz": "{source}: маълумот ҳали бирор марта келмаган.",
        "ru": "{source}: данные ещё ни разу не приходили.",
        "en": "{source}: no data has arrived yet."},
    "errors_group": {
        "uz": "{agent} · {system}: 7 кунда {count} та хато.",
        "ru": "{agent} · {system}: {count} ошибок за 7 дней.",
        "en": "{agent} · {system}: {count} errors in 7 days."},
    "job_missing": {
        "uz": "Эрталабки иш ({start}) бугун ҳали тугамаган.",
        "ru": "Утренняя работа ({start}) сегодня ещё не завершилась.",
        "en": "The morning job ({start}) hasn't finished today."},
    "activity_drop": {
        "uz": "Тизим фаолияти охирги 7 кунда {pct}% камайган: {now} та амал, олдин {before} та.",
        "ru": "Активность системы за 7 дней упала на {pct}%: {now} действий против {before}.",
        "en": "System activity fell {pct}% in 7 days: {now} actions against {before}."},
}

# What actually fixes each thing here — from CLAUDE.md / the specs — so the AI's advice is this company's, not generic.
HINTS: dict[str, str] = {
    "report_open": "Reports are taken in OPS Manager Bot from 14:00 to 22:00; after 22:00 a missing report costs a KPI point.",
    "tasks_overdue": "On the task card the person can press 📅 to ask the assigner for more days, with a reason.",
    "people_low": "The daily score is attendance 40 + report 30 + tasks 30; ask the person what is in the way.",
    "no_attendance": "Verifix answers 401 'no licence' since 07.11.2026; the licence must be renewed with Verifix.",
    "source_stopped:sap": ("The Windows task 'MGMG SAP push' on the SAP gateway computer stopped on 27.11.2026; reinstall it "
                           "with install-task.ps1 (PowerShell as administrator) — needs the gateway PC's admin access, "
                           "asked from the Boss. Until then sales, the reconcile report and OMAI/AIPRO use old SAP data."),
    "source_stopped:verifix": "The Verifix licence ended (HTTP 401 'Нет лицензии'); renewing it is the owner's / Verifix's step.",
    "source_never:garmin_leads": "The Garmin AI bot must send the same GARMIN_LEADS_SECRET as mgmg-api; check its webhook setting.",
    "errors_group": "Group by cause: 401/licence = account, 403 = access/sharing, 404 = gone address or model, 429 = quota.",
    "figure_stale": ("The sales figure comes from SAP by a push from the gateway computer; while the push is stopped "
                     "the total ends at its last day. IT restores the push; until then compare nothing."),
    "job_missing": "The morning job runs inside mgmg-api's scheduler (08:00); check mgmg-api's log and job_runs.",
}


# ----------------------------------------------------------------------------------------------------- rules

def _dm(iso: str | None) -> str:
    if not iso:
        return ""
    moment = datetime.fromisoformat(iso).astimezone(TASHKENT)
    return moment.strftime("%d.%m")


def facts_self(window: dict[str, Any] | None, now: datetime) -> list[Fact]:
    """A person's own day — only their own things, task codes only."""
    if not window:
        return []
    out: list[Fact] = []
    report = window.get("report") or {}
    state = report.get("state")
    if state == "open":
        out.append(Fact("report_open", "report_open", "high", "self", {"closes": report.get("closes", "22:00")}, ref="self.report"))
    elif state == "missed":
        out.append(Fact("report_missed", "report_missed", "high", "self", {"closes": report.get("closes", "22:00")}, ref="self.report"))
    elif state == "sent" and report.get("sentAt"):
        at = datetime.fromisoformat(report["sentAt"]).astimezone(TASHKENT).strftime("%H:%M")
        out.append(Fact("report_sent", "report_sent", "good", "self", {"at": at}, ref="self.report"))
    tasks = window.get("tasks") or []
    overdue = [t["code"] for t in tasks if t.get("overdue") and t.get("code")]
    if overdue:
        out.append(Fact("tasks_overdue", "tasks_overdue", "high", "self",
                        {"n": len(overdue), "codes": ", ".join(overdue[:4])}, ref="self.tasks"))
    today = [t["code"] for t in tasks if t.get("dueToday") and t.get("code")]
    if today:
        out.append(Fact("tasks_due_today", "tasks_due_today", "medium", "self", {"codes": ", ".join(today[:4])}, ref="self.tasks"))
    p1 = [t["code"] for t in tasks if t.get("priority") == 1 and not t.get("overdue") and not t.get("dueToday") and t.get("code")]
    if p1:
        out.append(Fact("tasks_p1", "tasks_p1", "medium", "self", {"codes": ", ".join(p1[:4])}, ref="self.tasks"))
    month = ((window.get("month") or {}).get("reports")) or {}
    if int(month.get("missed") or 0) >= 2:
        out.append(Fact("reports_missed_month", "reports_missed_month", "medium", "self",
                        {"n": int(month["missed"]), "asked": int(month.get("asked") or 0)}, ref="self.month"))
    line = ((window.get("score") or {}).get("line")) or []
    yesterday = (now.date() - timedelta(days=1)).isoformat()
    point = next((p for p in line if p.get("d") == yesterday), None)
    before = [p["v"] for p in line if p.get("d") and p["d"] < yesterday and p.get("v") is not None][-7:]
    if point and point.get("v") is not None:
        value = int(round(point["v"]))
        average = int(round(sum(before) / len(before))) if before else None
        parts = {k: v for k, v in (point.get("parts") or {}).items() if v is not None}
        if average is not None and average - value >= 20 and parts:
            weak = min(parts, key=lambda k: parts[k])
            out.append(Fact("score_drop", "score_drop", "medium", "self",
                            {"yesterday": value, "average": average, "part": weak}, ref="self.score"))
        elif value >= 90:
            out.append(Fact("score_high", "score_high", "good", "self", {"yesterday": value}, ref="self.score"))
    return out


def facts_board(board: dict[str, Any] | None, window: str) -> list[Fact]:
    """PULSE's board (a team's or the company's): tickers that moved, the lowest and the best scores, gaps."""
    if not board:
        return []
    out: list[Fact] = []
    days = int(board.get("days") or 30)
    stale = board.get("stale") or {}
    for key, info in stale.items():  # the data stopped coming: the figure ends there — never call it a drop
        if info.get("since"):
            out.append(Fact(f"{window}.{key}_stale", "figure_stale", "medium", window,
                            {"ticker": key, "source": SOURCES.get(info.get("source") or "", info.get("source") or ""),
                             "since": _dm(info["since"])}, ref=f"{window}.tickers"))
    for t in board.get("tickers") or []:
        key, value, delta = t.get("key"), t.get("value"), t.get("delta")
        if key in stale:
            continue
        if key in ("tasks", "reports", "attendance") and value is not None:
            shown = int(round(value))
            if shown < 60:
                out.append(Fact(f"{window}.{key}_low", "ticker_low", "high", window, {"ticker": key, "value": shown},
                                ref=f"{window}.tickers"))
            elif delta is not None and delta <= -10:
                out.append(Fact(f"{window}.{key}_down", "ticker_down", "medium", window,
                                {"ticker": key, "value": shown, "delta": int(round(abs(delta)))}, ref=f"{window}.tickers"))
            elif delta is not None and delta >= 10:
                out.append(Fact(f"{window}.{key}_up", "ticker_up", "good", window,
                                {"ticker": key, "value": shown, "delta": int(round(delta))}, ref=f"{window}.tickers"))
        elif key in ("sales", "shop") and value is not None and delta is not None and abs(delta) >= 15:
            out.append(Fact(f"{window}.{key}_{'down' if delta < 0 else 'up'}", "money_down" if delta < 0 else "money_up",
                            "high" if delta < 0 else "good", window,
                            {"ticker": key, "delta": int(round(abs(delta))), "days": days},
                            amounts={"a1": float(value)}, ref=f"{window}.tickers"))
        elif key == "complaints" and int(t.get("open") or 0) > 0:
            out.append(Fact(f"{window}.complaints_open", "complaints_open", "medium", window, {"n": int(t["open"])},
                            ref=f"{window}.tickers"))
    index = board.get("index") or {}
    if index.get("value") is not None and index.get("delta") is not None and index["delta"] <= -5:
        out.append(Fact(f"{window}.index_down", "index_down", "medium", window,
                        {"value": int(index["value"]), "delta": int(round(abs(index["delta"])))}, ref=f"{window}.index"))
    scored = [p for p in board.get("people") or [] if p.get("score") is not None]
    low = sorted((p for p in scored if p["score"] < 50), key=lambda p: p["score"])[:3]
    if low:
        names = {f"p{i + 1}": p["name"] for i, p in enumerate(low)}
        people = ", ".join(f"{{p{i + 1}}} ({int(p['score'])})" for i, p in enumerate(low))
        out.append(Fact(f"{window}.people_low", "people_low", "high", window,
                        {"people": people, "scores": [int(p["score"]) for p in low]}, names=names, ref=f"{window}.people"))
    if scored and scored[0]["score"] >= 85:
        best = scored[0]
        out.append(Fact(f"{window}.people_top", "people_top", "good", window, {"score": int(best["score"])},
                        names={"p1": best["name"]}, ref=f"{window}.people"))
    sources = board.get("sources") or {}
    if sources.get("verifix") is False:
        out.append(Fact(f"{window}.no_attendance", "no_attendance", "medium", window, ref=f"{window}.tickers"))
    if sources.get("sap") is False:
        out.append(Fact(f"{window}.no_sales", "no_sales", "medium", window, ref=f"{window}.tickers"))
    return out


def facts_sources(sources: list[dict[str, Any]], now: datetime, window: str, only: tuple[str, ...] | None = None) -> list[Fact]:
    """Data sources that stopped, run late or never arrived (``state`` from windows.freshness)."""
    out: list[Fact] = []
    for s in sources:
        sid, state = s.get("id"), s.get("state")
        if only is not None and sid not in only:
            continue
        name = SOURCES.get(sid or "", sid or "")
        last = s.get("lastOkAt")
        if state == "stopped" and last:
            days = max(1, (now - datetime.fromisoformat(last)).days)
            out.append(Fact(f"source_stopped:{sid}", "source_stopped", "high", window,
                            {"source": name, "since": _dm(last), "days": days}, ref=f"systems.{sid}"))
        elif state == "late" and last:
            moment = datetime.fromisoformat(last).astimezone(TASHKENT)
            since = moment.strftime("%H:%M") if moment.date() == now.date() else moment.strftime("%d.%m %H:%M")
            out.append(Fact(f"source_late:{sid}", "source_late", "medium", window, {"source": name, "since": since},
                            ref=f"systems.{sid}"))
        elif state == "never":
            out.append(Fact(f"source_never:{sid}", "source_never", "medium", window, {"source": name}, ref=f"systems.{sid}"))
    return out


def facts_it(feed: dict[str, Any], now: datetime) -> list[Fact]:
    """The IT Hub: sources, error groups, today's morning job, the week's activity — counts and technical names."""
    from integrations.hub.windows import freshness

    out = facts_sources([{**s, "state": freshness(s, now)} for s in feed.get("sources") or []], now, "systems")
    for i, e in enumerate(((feed.get("errors") or {}).get("top") or [])[:5]):
        count = int(e.get("count") or 0)
        if count >= 5:
            out.append(Fact(f"errors:{e.get('agent')}:{e.get('system')}:{i}", "errors_group", "high" if count >= 50 else "medium",
                            "systems", {"agent": e.get("agent") or "", "system": e.get("system") or "", "count": count,
                                        "reason": e.get("reason") or ""}, ref="errors"))
    today = now.date().isoformat()
    morning = next((j for j in ((feed.get("schedule") or {}).get("jobs") or []) if j.get("id") == "morning"), None)
    if morning and now.astimezone(TASHKENT).strftime("%H:%M") > "09:30" and (feed.get("schedule") or {}).get("enabled"):
        run = (morning.get("runs") or {}).get(today) or {}
        if not run.get("end") and today not in ((feed.get("schedule") or {}).get("daysOff") or []):
            out.append(Fact("job_missing:morning", "job_missing", "high", "systems",
                            {"start": morning.get("from") or "08:00"}, ref="history"))
    ok = (feed.get("activity") or {}).get("ok") or []
    if len(ok) >= 14:
        recent, before = sum(ok[-7:]), sum(ok[-14:-7])
        if before >= 50 and recent < before * 0.7:
            out.append(Fact("activity_drop", "activity_drop", "medium", "systems",
                            {"now": recent, "before": before, "pct": int(round(100 * (before - recent) / before))},
                            ref="activity"))
    return out


def facts_for(employee: dict[str, Any], window: dict[str, Any], now: datetime) -> list[Fact]:
    """Every fact of one person's window, most important first."""
    facts = [*facts_board(window.get("company"), "company"), *facts_board(window.get("team"), "team")]
    systems = window.get("systems")
    if systems:  # the Director: only what changes his figures — the sources behind sales, shop and attendance
        sources = facts_sources(systems.get("sources") or [], now, "systems", only=("sap", "billz", "verifix", "1c"))
        facts += sources
        told = {f.id.rsplit(":", 1)[-1] for f in sources}  # one note per cause: the source's own says it already
        stale = (window.get("company") or {}).get("stale") or {}

        def cause(fact: Fact) -> str | None:
            if fact.kind == "figure_stale":
                return (stale.get(fact.values.get("ticker")) or {}).get("source")
            return {"no_attendance": "verifix", "no_sales": "sap"}.get(fact.kind)

        facts = [f for f in facts if cause(f) not in told]
    facts += facts_self(window.get("self"), now)
    if not any(f.level in ("high", "medium") for f in facts):
        facts.append(Fact("all_clear", "all_clear", "good", "self"))
    return sorted(facts, key=lambda f: LEVELS.get(f.level, 9))


# ----------------------------------------------------------------------------------------------------- check

_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_PLACEHOLDER = re.compile(r"\{([pa]\d+)\}")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]*")
_LATIN_OK = {"sap", "1c", "billz", "verifix", "pulse", "openrouter", "telegram", "google", "sheets", "uzex", "kpi",
             "ai", "hub", "emjiem", "ops", "manager", "bot", "garmin", "primus", "londry", "olx", "http", "windows",
             "powershell", "excel", "pdf", "p1", "p2", "p3", "p4"}


def hint_for(fact: Fact) -> str:
    return HINTS.get(fact.id) or HINTS.get(fact.id.split(".", 1)[-1]) or HINTS.get(fact.kind, "")


def _latin_allowed(fact: Fact) -> set[str]:
    """Latin words advice may use: system names, and the words of its own fact and hint (an agent's name, a file)."""
    words = set(_LATIN_OK)
    for text in [*map(str, fact.values.values()), hint_for(fact)]:
        words.update(w.lower().rstrip(".-") for w in _LATIN_WORD.findall(text))
    return words


def check(text: Any, fact: Fact, lang: str) -> str | None:
    """The AI's advice when it keeps every rule; None otherwise (dropped — the headline stands alone)."""
    from integrations.org_bot.tone import is_polite

    if not isinstance(text, str):
        return None
    text = " ".join(text.split())
    if not text or len(text) > MAX_CHARS or any(c in text for c in "*#`<>[]"):
        return None
    if not set(_PLACEHOLDER.findall(text)) <= set(fact.names):
        return None  # a person only by its own placeholder; never an amount
    bare = _PLACEHOLDER.sub(" ", text)
    allowed = set(_NUMBER.findall(hint_for(fact)))
    if any(n not in allowed for n in _NUMBER.findall(bare)):
        return None  # numbers are the headline's job
    if lang in ("uz", "ru"):
        known = _latin_allowed(fact)
        stray = [w for w in _LATIN_WORD.findall(bare) if w.lower().rstrip(".-") not in known]
        if sum(len(w) for w in stray) > 3:
            return None
    if lang == "uz" and not is_polite(text):
        return None
    return text


def fixed(fact: Fact, lang: str) -> str:
    """A fact's headline: the fixed sentence with its numbers (placeholders kept; ``fill`` puts names and so'm in)."""
    words = dict(fact.values)
    if "ticker" in words:
        words["ticker"] = TICKERS.get(words["ticker"], {}).get(lang, words["ticker"])
    if "part" in words:
        words["part"] = PARTS.get(words["part"], {}).get(lang, words["part"])
    words.update({k: "{" + k + "}" for k in [*fact.names, *fact.amounts]})
    template = TEMPLATES.get(fact.kind, {}).get(lang) or TEMPLATES.get(fact.kind, {}).get("uz") or fact.kind
    try:
        return template.format(**words)
    except (KeyError, IndexError, ValueError):
        return template


def money(value: float, lang: str) -> str:
    """So'm, short: 1,25 млрд сўм / 350 млн сўм."""
    units = {"uz": ("млрд сўм", "млн сўм", "минг сўм", "сўм"), "ru": ("млрд сум", "млн сум", "тыс. сум", "сум"),
             "en": ("bn so'm", "m so'm", "k so'm", "so'm")}[lang if lang in ("uz", "ru", "en") else "uz"]
    v = abs(value)
    for size, unit in ((1e9, units[0]), (1e6, units[1]), (1e3, units[2])):
        if v >= size:
            text = f"{value / size:.2f}".rstrip("0").rstrip(".")
            return f"{text.replace('.', ',') if lang != 'en' else text} {unit}"
    return f"{round(value)} {units[3]}"


def fill(text: str, fact: Fact, lang: str) -> str:
    """Names and so'm put in — on the server, last."""
    def put(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in fact.names:
            return fact.names[key]
        if key in fact.amounts:
            return money(fact.amounts[key], lang)
        return m.group(0)
    return _PLACEHOLDER.sub(put, text)


# -------------------------------------------------------------------------------------------------------- AI

SYSTEM = """You advise the readers of a company dashboard (EMJIEM Hub). Reader: {audience}.
You get FACTS as JSON — each has an id, a kind, a level (high, medium, good) and values — and HINTS: this company's
real fixes. The reader already sees each fact's own sentence with its numbers; you add what to do about it.
1. Put the facts in order of importance for this reader (list every fact id once).
2. For each, write one short piece of advice — the next step, concrete (who to ask, which button, what to check);
   for a good fact, one short line of acknowledgement. Plain words, no jargon, no emoji, no markdown.
Never write a number unless it appears in that fact's hint, never write a name, an amount or a task code. A person
may be named only by that fact's own placeholder, copied exactly, e.g. {{p1}}.
Language: {language}.{polite}
Reply with JSON only: {{"notes": [{{"fact": "<fact id>", {fields}}}]}}"""

_state: dict[str, Any] = {"day": None, "calls": 0}
_kept: dict[str, dict[str, Any]] = {}  # window key → {"at", "digest", "advice", "order", "ok"}
_running: dict[str, asyncio.Task[Any]] = {}


def _budget() -> bool:
    today = now_local().date()
    if _state["day"] != today:
        _state.update(day=today, calls=0)
    return _state["calls"] < DAILY_CAP


def signature(fact: Fact) -> tuple[Any, ...]:
    """What a fact is, apart from its numbers: advice written for it stays right while this holds."""
    return (fact.kind, fact.level, tuple(sorted(fact.names.items())))


def facts_digest(facts: list[Fact]) -> str:
    """Which facts stand — by kind and person, not by their numbers (a moving count keeps its advice)."""
    shape = sorted((f.id, *signature(f)) for f in facts)
    return hashlib.sha256(json.dumps(shape, ensure_ascii=False).encode()).hexdigest()


async def ask_ai(facts: list[Fact], langs: tuple[str, ...], audience: str) -> dict[str, Any] | None:
    """{"order": [fact ids], "advice": {fact id: {lang: checked advice}}} from one call; None when it can't be asked
    or nothing usable came back."""
    from integrations.ai.openrouter_client import OpenRouterClient

    if not facts or not settings.openrouter_api_key.get_secret_value() or not _budget():
        return None
    _state["calls"] += 1
    by_id = {f.id: f for f in facts}
    hints = {f.id: hint_for(f) for f in facts if hint_for(f)}
    many = len(langs) > 1
    system = SYSTEM.format(
        audience=audience,
        language=" and ".join(LANG_NAMES[x] for x in langs) + (" — one text per language" if many else ""),
        polite=" In Uzbek always the polite «сиз»." if "uz" in langs else "",
        fields=", ".join(f'"{x}": "<advice in {LANG_NAMES[x]}>"' for x in langs) if many else '"advice": "<advice>"')
    user = json.dumps({"facts": [f.public() for f in facts], "hints": hints}, ensure_ascii=False, default=str)
    try:
        async with OpenRouterClient(agent=AGENT, run_id=uuid.uuid4(), model_override=settings.openrouter_model) as ai:
            raw = await ai.complete_json(system, user)
    except Exception as exc:  # noqa: BLE001
        log.warning("Hub insights: AI unavailable ({})", type(exc).__name__)
        return None
    order: list[str] = []
    advice: dict[str, dict[str, str]] = {}
    for note in (raw or {}).get("notes") or []:
        fact = by_id.get(str((note or {}).get("fact") or "")) if isinstance(note, dict) else None
        if fact is None or fact.id in order:
            continue
        order.append(fact.id)
        texts = {x: check(note.get(x) if many else note.get("advice"), fact, x) for x in langs}
        if all(texts.values()):
            advice[fact.id] = {x: t for x, t in texts.items() if t}
    return {"order": order, "advice": advice} if order else None


def assemble(facts: list[Fact], ai: dict[str, Any] | None, langs: tuple[str, ...],
             at: str | None = None) -> dict[str, Any]:
    """The notes: level first (high → good), the AI's order within a level; every headline from the rules,
    advice where the AI's passed the check."""
    order = {fid: i for i, fid in enumerate((ai or {}).get("order") or [])}
    ranked = sorted(facts, key=lambda f: (LEVELS.get(f.level, 9), order.get(f.id, len(order))))
    advice = (ai or {}).get("advice") or {}
    notes = []
    for fact in ranked[:MAX_NOTES]:
        head = {x: fill(fixed(fact, x), fact, x) for x in langs}
        tip = {x: fill(advice[fact.id][x], fact, x) for x in langs} if fact.id in advice else None
        one = len(langs) == 1
        notes.append({"fact": fact.id, "kind": fact.kind, "level": fact.level, "window": fact.window, "ref": fact.ref,
                      "text": head[langs[0]] if one else head,
                      "advice": (tip[langs[0]] if one else tip) if tip else None})
    used = any(n["advice"] for n in notes)
    return {"source": "ai" if used else "rules", "model": settings.openrouter_model if used else None,
            "at": at or now_local().isoformat(timespec="minutes"), "total": len(facts), "notes": notes}


async def _call(key: str, facts: list[Fact], langs: tuple[str, ...], audience: str, digest: str) -> None:
    ai = await ask_ai(facts, langs, audience)
    _kept[key] = {"at": clock.monotonic(), "digest": digest, "ai": ai, "stamp": now_local().isoformat(timespec="minutes"),
                  "sig": {f.id: signature(f) for f in facts}}


def _still_true(kept: dict[str, Any], facts: list[Fact]) -> dict[str, Any] | None:
    """The kept answer, keeping advice only for facts that are still the same (kind, level, people)."""
    ai = kept.get("ai")
    if not ai:
        return None
    same = {f.id for f in facts if kept["sig"].get(f.id) == signature(f)}
    return {"order": ai["order"], "advice": {k: v for k, v in ai["advice"].items() if k in same}}


async def notes(key: str, facts: list[Fact], langs: tuple[str, ...], audience: str, wait: float) -> dict[str, Any]:
    """One window's notes. The same facts reuse their advice for ``TTL``; otherwise one AI call — at most every
    ``MIN_GAP`` per window, waited for up to ``wait`` seconds — while the last advice serves facts still the same."""
    if not facts:
        return assemble([], None, langs)
    digest = facts_digest(facts)
    kept = _kept.get(key)
    age = clock.monotonic() - kept["at"] if kept else None
    life = TTL if kept and kept["ai"] else MIN_GAP  # a failed call is tried again sooner
    fresh = kept is not None and age is not None and kept["digest"] == digest and age < life
    if not fresh and (age is None or age >= MIN_GAP):
        task = _running.get(key)
        if task is None or task.done():
            task = asyncio.get_running_loop().create_task(_call(key, facts, langs, audience, digest))
            _running[key] = task
        if wait > 0:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=wait)
            except asyncio.TimeoutError:
                pass
            kept = _kept.get(key)
    if kept is None:
        return assemble(facts, None, langs)
    return assemble(facts, _still_true(kept, facts), langs, kept.get("stamp"))


async def for_window(employee: dict[str, Any], window: dict[str, Any], lang: str, now: datetime | None = None) -> dict[str, Any]:
    from integrations.org_bot.roles import ROLE_LABELS

    now = now or now_local()
    facts = facts_for(employee, window, now)
    role = ROLE_LABELS.get(employee.get("role") or "", employee.get("role") or "")
    audience = f"one person, role «{role}», reading their own page"
    return await notes(f"me:{employee['id']}:{lang}", facts, (lang,), audience, WAIT_SECONDS)


async def for_it(feed: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """The IT Hub's notes, in all three languages — never waits (the last advice now, new advice in the background)."""
    facts = sorted(facts_it(feed, now or now_local()), key=lambda f: LEVELS.get(f.level, 9))
    return await notes("it", facts, ("uz", "en", "ru"), "the company's IT administrator (technical; no company figures)", 0)
