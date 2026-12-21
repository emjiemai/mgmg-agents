"""Work-focus questions from the Boss's 7-day plan (2026-12-21, «EMJIEM · Операцион бошқарув · 7 кунлик режа»).

The Boss's document has 13–15 timed rows a day (time, role, question, check) plus tables for watching breaks,
YouTube / Instagram, cameras, work computers and «report vs system» mismatches. **The owner kept only the part that
helps people focus on their work** (21.12: the monitoring is mostly illegal and too harsh — whoever builds it answers
for it): three questions a day about customers, orders, service and the week's plan, taken word for word from the
document. Left out on purpose: breaks, distraction, cameras, phones / computers, «every 5 minutes», «who is on a
break», report-vs-system checks, anything asked after 19:00.

How it works (2026-12-21, second version — the owner: «put it in hisobotlar»):
  * **Asked with the daily report.** When a person's report for today is saved, the bot asks today's question(s) for
    their role in ONE message (question + the plan's next step). Their reply — or the next plain message within 30
    minutes — is added to that report («Савол: … / Жавоб: …»), so whoever reads the report sees it. Asked once a day;
    not when the one follow-up question on a vague report is open (one question at a time).
  * **Trial** (Admin Bot /haftalik → 🧪): only the owner's own report gets them — all of today's questions, each with
    the role it is meant for. **Live** (▶️): everyone whose role the plan's role maps to (``ROLE_MAP``, approved by the
    owner). The Director is never asked; the Garmin manager sends no report, so the managers' rows wait. No row in
    ``focus_switch`` = off.
  * **No KPI, no minus, no «missed»**; an unanswered question is just left.
Polite «сиз», Uzbek Cyrillic; logs keep counts only, never the answer text.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any

from integrations.common.config import settings
from integrations.common.db import execute, fetch_all, fetch_one, log_action
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import today_local
from integrations.telegram.bot import TelegramBot, TelegramError, escape

AGENT = "focus-plan"
log = setup_logging(AGENT)

SWITCH_PREFIX = "fqs"  # fqs:trial / fqs:live / fqs:off (Admin Bot /haftalik)
COMMANDS = ("/haftalik", "/ҳафталик")
QUICK_MINUTES = 30     # a plain message this soon after the question is its answer (a reply counts any time today)
ANSWER_CHARS = 1000

WEEKDAYS = ("Душанба", "Сешанба", "Чоршанба", "Пайшанба", "Жума", "Шанба", "Якшанба")
THEMES = ("Ҳафталик режа ва тўсиқлар", "Янги мижозлар ва аввалги таклифлар", "Сервис ва мижозларни сақлаб қолиш",
          "Бозор нархлари ва фойда маржаси", "Буюртмалар ва тўловлар", "Дўкондаги савдо ва хизмат сифати",
          "Ҳафта якуни ва душанбага тайёргарлик")

# The plan's roles → ours (proposed 21.12, the owner approves on /haftalik before ▶️). Never the Director.
SELLERS = ("garmin_sotuv", "b2b_sotuv")
MANAGERS = ("garmin_manager",)  # «Операцион директор» is the Director himself — never asked
ROLE_MAP: dict[str, tuple[str, ...]] = {
    "Ҳар бир сотувчи": SELLERS,
    "Сотувчи": SELLERS,
    "Чакана сотувчи": ("garmin_sotuv",),
    "Сотув раҳбари": MANAGERS,
    "Менежер": MANAGERS,
    "Бўлим бошлиқлари": MANAGERS,
    "Диспетчер": ("aloqa_markazi",),
    "Усталар": ("texnik",),
    "Молиячи": ("moliya",),
    "Нуқта раҳбарлари": ("londry",),
}


@dataclass(frozen=True)
class Slot:
    weekday: int   # 0 = Monday
    at: time
    role: str      # as the plan names it (a ROLE_MAP key)
    question: str
    step: str      # the plan's «Вазифа ва текширув»

    @property
    def key(self) -> str:
        return f"{self.weekday}-{self.at:%H%M}"


def _s(weekday: int, hm: str, role: str, question: str, step: str) -> Slot:
    h, m = hm.split(":")
    return Slot(weekday, time(int(h), int(m)), role, question, step)


# Three a day, word for word from the plan (its times only order them now: they are asked with the report).
PLAN: tuple[Slot, ...] = (
    _s(0, "08:15", "Бўлим бошлиқлари", "Ўтган ҳафта қайси режа бажарилмади?",
       "Учта устувор вазифа танланг. Ҳар бирига масъул ва аниқ мақсад белгиланг."),
    _s(0, "08:30", "Ҳар бир сотувчи", "Бугун қайси икки мижоз буюртма бериши мумкин? Қандай ёрдам керак?",
       "Сумма, қарор қабул қилувчи шахс ва қўнғироқ вақтини ёзинг."),  # plan: «09:00 гача …» — asked after 14:00
    _s(0, "16:30", "Ҳар бир сотувчи", "Икки қўнғироқдан кейин нима ўзгарди?",
       "Мижоз жавобини ёзинг. Иш силжимаса, бирга қўнғироқ қилишни таклиф этинг."),
    _s(1, "08:30", "Ҳар бир сотувчи", "Қайси эски таклифга ҳозир қайтиш керак? Нега?",
       "Икки мижоз танланг. Уларга қайси усулда боғланиш қулайлигини текширинг."),
    _s(1, "10:30", "Чакана сотувчи", "Мижозга Garmin ёки Tanita нима учун керак?",
       "Икки мос моделни кўрсатинг. Қайси бири маъқул бўлганини ёзинг."),
    _s(1, "16:30", "Сотув раҳбари", "Бугунги режага қанча қолди? Кимга ёрдам керак?",
       "Битта қўнғироққа қўшилинг. Қарор санасини келишинг ёки тўсиқни ёзинг."),
    _s(2, "08:00", "Диспетчер", "Қайси ускуна ишламаяпти? Кимга ташриф ваъда қилинган?",
       "Зарар ва ваъда қилинган вақтга қараб навбат тузинг. Ҳар бир аризага масъул белгиланг."),
    _s(2, "08:30", "Усталар", "Қайси қисм, кириш рухсати ёки ёрдам етишмаяпти?",
       "Бориш вақтини тасдиқланг. Тўсиқ бўлса, йўлга чиқишдан олдин диспетчерга айтинг."),
    _s(2, "13:30", "Ҳар бир сотувчи", "Қайси мижозга яна ускуна керак бўлиши мумкин?",
       "Энг банд пайтдаги иш ҳажмини сўранг. Зарур бўлса, жойига боришни келишинг."),
    _s(3, "08:30", "Ҳар бир сотувчи", "Қайси мижоз арзонроқ таклиф олган?",
       "Модел, хизматлар ва шартларни сўранг. Эътирозни ёзинг."),
    _s(3, "14:30", "Сотув раҳбари", "Нархдаги фарқни далил билан тушунтира оламизми?",
       "Ўрнатиш, сервис ва умумий харажатни таққослаб беринг."),
    _s(3, "15:30", "Ҳар бир сотувчи", "Таққослашдан кейин мижоз учун нима муҳим бўлди?",
       "Қарорини сўранг ёки синовни таклиф қилинг. Мижознинг ўз фикрини ёзинг."),
    _s(4, "08:30", "Ҳар бир сотувчи", "Қайси мижоз бугун қарор қабул қилади? Нима етишмаяпти?",
       "Қарор қандай қабул қилинишини аниқланг. Қўнғироқ учун аниқ вақт таклиф қилинг."),
    _s(4, "09:30", "Молиячи", "Ваъда қилинган тўловлардан қайсилари тушди?",
       "Банк кўчирмасини ҳисоблар билан солиштиринг. Қарзлар бўйича масъул белгиланг."),
    _s(4, "17:30", "Менежер", "Ким натижани яхшилади? Қандай қилиб?",
       "Аниқ натижани эътироф этинг. Ходимдан усулини ҳамкасбига ўргатишни сўранг."),
    _s(5, "09:00", "Нуқта раҳбарлари", "Иккала кир ювиш нуқтаси ва савдо жойлари тайёрми?",
       "Касса, намойиш товарлари ва машиналарни текширинг."),
    _s(5, "11:00", "Сотувчи", "Харидор қандай натижага эришмоқчи?",
       "Мос маҳсулотни ишлатиб кўрсатинг. Нима ноаниқ қолганини сўранг."),
    _s(5, "15:00", "Ҳар бир сотувчи", "Қайси намойишдан кейин харид бўлмади? Нега?",
       "Сабабни ёзинг. Мижоз хоҳласа, кейинги алоқани келишинг."),
    _s(6, "10:00", "Ҳар бир сотувчи", "Қайси мурожаатга бугун жавоб бериш керак?",
       "Фаол сўровларга жавоб беринг. Корхоналарга душанба учун учрашув таклиф қилинг."),
    _s(6, "16:00", "Менежер", "Қайси ҳафталик режа бажарилди? Қаерда ортда қолдик?",
       "Натижани режа ва ўтган ҳафта билан таққосланг. Етишмаган маълумотни кўрсатинг."),
    _s(6, "18:00", "Менежер", "Душанба куни энг муҳим учта натижа нима?",
       "Масъул, мақсад ва муддатни белгиланг. Хабарни смена бошланишига режалаштиринг."),
)


# ---------------------------------------------------------------------------------------------------- pure


def slots_for(day: date) -> list[Slot]:
    return sorted((s for s in PLAN if s.weekday == day.weekday()), key=lambda s: s.at)


def questions_for(role: str, day: date, *, trial: bool) -> list[Slot]:
    """Today's questions for a role (trial: all of today's, to see them)."""
    return [x for x in slots_for(day) if trial or role in ROLE_MAP.get(x.role, ())]


def role_labels(plan_role: str) -> str:
    from integrations.org_bot.roles import ROLE_LABELS

    return ", ".join(ROLE_LABELS.get(r, r) for r in ROLE_MAP.get(plan_role, ()))


def message(slots: list[Slot], *, trial: bool) -> str:
    """One message after the report: the question(s), each with the plan's next step."""
    day = slots[0].weekday
    lines = [f"📝 <b>Ҳисоботингизга битта савол</b> · {WEEKDAYS[day]} — {THEMES[day]}" if len(slots) == 1
             else f"📝 <b>Ҳисоботингизга саволлар</b> · {WEEKDAYS[day]} — {THEMES[day]}"]
    for i, x in enumerate(slots, 1):
        number = f"{i}. " if len(slots) > 1 else ""
        lines += ["", f"<b>{number}{escape(x.question)}</b>", f"Кейинги қадам: {escape(x.step)}"]
        if trial:
            lines.append(f"🧪 режада: {escape(x.role)} → {escape(role_labels(x.role) or '—')}")
    lines += ["", "<i>Жавобингизни шу хабарга жавоб қилиб ёзинг — ҳисоботингизга қўшиб қўяман.</i>"]
    return "\n".join(lines)


def report_addition(slots: list[Slot], answer: str) -> str:
    """What is added to the report: the question(s) and the answer."""
    asked = " / ".join(x.question for x in slots)
    return f"\n\nСавол: {asked}\nЖавоб: {answer}"


def switch_buttons(mode: str | None) -> dict[str, Any]:
    row = []
    if mode != "trial":
        row.append({"text": "🧪 Синов (фақат менга)", "callback_data": f"{SWITCH_PREFIX}:trial"})
    if mode != "live":
        row.append({"text": "▶️ Ҳаммага", "callback_data": f"{SWITCH_PREFIX}:live"})
    if mode:
        row.append({"text": "⏸ Тўхтатиш", "callback_data": f"{SWITCH_PREFIX}:off"})
    return {"inline_keyboard": [row]}


def overview(mode: str | None, day: date, answered: dict[str, tuple[int, int]]) -> str:
    """Admin Bot /haftalik: state, today's questions, the role table (no answers, no names)."""
    state = {"trial": "🧪 Синов — фақат сизга", "live": "▶️ Ёқилган — режадаги лавозимларга"}.get(mode or "", "⏸ Ўчиқ")
    lines = ["🎯 <b>Ҳисоботдаги саволлар</b> (Раҳбарнинг 7 кунлик режасидан)", f"Ҳолат: {state}", "",
             f"<b>Бугун · {WEEKDAYS[day.weekday()]}</b>"]
    for s in slots_for(day):
        sent, done = answered.get(s.key, (0, 0))
        tail = f" — сўралди {sent}, жавоб {done}" if sent else ""
        lines.append(f"• {escape(s.role)}: {escape(s.question)}{tail}")
    lines += ["", "<b>Режадаги лавозим → бизда</b>"]
    lines += [f"• {escape(k)} → {escape(role_labels(k))}" for k in ROLE_MAP]
    lines += ["", "Ҳисобот юборилганда сўралади (кунига бир марта), жавоб ўша ҳисоботга қўшилади. KPI, жарима, «бажарилмади» йўқ.",
              "Garmin менежер ҳисобот бермайди — менежер саволлари ҳозирча сўралмайди.",
              "Танаффус, камера, телефон / компьютер кузатуви режадан олиб ташланган."]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------- state


async def switch() -> dict[str, Any] | None:
    return await fetch_one("SELECT mode, employee_id FROM focus_switch")


async def set_switch(mode: str | None, employee_id: Any, by: str, run_id: uuid.UUID) -> None:
    if mode is None:
        await execute("DELETE FROM focus_switch")
    else:
        await execute("""INSERT INTO focus_switch (id, mode, employee_id, set_by) VALUES (TRUE, %s, %s, %s)
                         ON CONFLICT (id) DO UPDATE SET mode = EXCLUDED.mode, employee_id = EXCLUDED.employee_id,
                                                        set_by = EXCLUDED.set_by, set_at = now()""",
                      (mode, employee_id, by))
    await log_action(agent=AGENT, action=f"switch_{mode or 'off'}", target_system="postgres", status="success",
                     run_id=run_id, mode="write", payload={})
    if mode == "live":  # the Director knows when his plan's questions start going out
        from integrations.org_bot import store
        from integrations.org_bot.roles import DIRECTOR_ROLE

        for boss in await store.active_employees_by_role(DIRECTOR_ROLE):
            try:
                await _send(boss["telegram_user_id"], "📝 7 кунлик режадаги ишга оид саволлар энди ходимлардан кунлик ҳисобот "
                            "билан бирга сўралади. Танаффус ва кузатув қисмлари киритилмади.", run_id)
            except TelegramError as exc:
                log.warning("Director not told about focus questions: {}", type(exc).__name__)


async def today_counts(day: date) -> dict[str, tuple[int, int]]:
    rows = await fetch_all("""SELECT slot, count(*) AS sent, count(*) FILTER (WHERE answer IS NOT NULL) AS done
                              FROM focus_sent WHERE day = %s GROUP BY slot""", (day,))
    return {r["slot"]: (r["sent"], r["done"]) for r in rows}


# ---------------------------------------------------------------------------------------------------- telegram


def _bot(run_id: uuid.UUID | None) -> TelegramBot:
    return TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value())


async def _send(chat_id: int, text: str, run_id: uuid.UUID, reply_to: int | None = None) -> int | None:
    async with _bot(run_id) as bot:
        ids = await bot.send_message(text, chat_id=str(chat_id), reply_to_message_id=reply_to)
    return ids[-1] if ids else None


async def ask_after_report(employee: dict[str, Any], report: dict[str, Any], run_id: uuid.UUID) -> str | None:
    """Right after today's report is saved: today's question(s) for the person's role, once a day. None = nothing asked."""
    if settings.bots_frozen:
        return None
    try:
        sw = await switch()
        if not sw:
            return None
        trial = sw["mode"] == "trial"
        if trial and str(sw.get("employee_id")) != str(employee["id"]):
            return None
        day = report.get("report_date") or today_local()
        slots = questions_for(employee.get("role") or "", day, trial=trial)
        if not slots:
            return None
        keys = [x.key for x in slots]
        rows = await fetch_all("""INSERT INTO focus_sent (day, slot, employee_id, report_id)
                                  SELECT %s, k, %s, %s FROM unnest(%s::text[]) AS k
                                  ON CONFLICT DO NOTHING RETURNING id""", (day, employee["id"], report["id"], keys))
        if len(rows) != len(keys):
            return None  # asked already today (another delivery got here first)
        message_id = await _send(employee["telegram_user_id"], message(slots, trial=trial), run_id)
        await execute("UPDATE focus_sent SET message_id = %s WHERE id = ANY(%s)", (message_id, [r["id"] for r in rows]))
    except Exception as exc:  # noqa: BLE001 — the report itself is saved; the question is a bonus
        log.warning("Focus question not asked: {}", type(exc).__name__)
        return None
    await log_action(agent=AGENT, action="asked_with_report", target_system="telegram", status="success",
                     run_id=run_id, mode="notify", payload={"questions": len(slots), "trial": trial})
    return "focus_asked"


async def take_message(employee: dict[str, Any], message_: dict[str, Any], run_id: uuid.UUID) -> str | None:
    """The answer: a reply to today's question, or the next plain message within ``QUICK_MINUTES`` (not a question,
    not a command). It is added to that day's report. None = not an answer; the usual flow goes on."""
    text = (message_.get("text") or "").strip()
    if not text or text.startswith("/"):
        return None
    replied = (message_.get("reply_to_message") or {}).get("message_id")
    try:
        rows = await fetch_all("""SELECT * FROM focus_sent WHERE employee_id = %s AND day = %s AND answer IS NULL
                                    AND message_id IS NOT NULL ORDER BY slot""", (employee["id"], today_local()))
    except Exception as exc:  # noqa: BLE001 — the message goes on to the usual flow
        log.warning("Focus question state not read: {}", type(exc).__name__)
        return None
    if not rows:
        return None
    is_reply = bool(replied) and replied == rows[0]["message_id"]
    if replied and not is_reply:
        return None  # a reply to something else (a task card, the report ask) is that
    quick = (datetime.now(timezone.utc) - rows[0]["sent_at"]).total_seconds() <= QUICK_MINUTES * 60
    if not is_reply and (not quick or "?" in text):
        return None
    by_key = {x.key: x for x in PLAN}
    slots = [by_key[r["slot"]] for r in rows if r["slot"] in by_key]
    answer = text[:ANSWER_CHARS]
    done = await fetch_all("UPDATE focus_sent SET answer = %s, answered_at = now() WHERE id = ANY(%s) AND answer IS NULL "
                           "RETURNING id", (answer, [r["id"] for r in rows]))
    if not done:
        return None
    if rows[0].get("report_id"):
        await execute("UPDATE daily_reports SET content = COALESCE(content, '') || %s WHERE id = %s",
                      (report_addition(slots, answer), rows[0]["report_id"]))
    from integrations.org_bot.tone import casual

    await _send(employee["telegram_user_id"], casual("раҳмат каттакон, жавобингизни ҳисоботингизга қўшиб қўйдим"),
                run_id, reply_to=message_.get("message_id"))
    await log_action(agent=AGENT, action="answer_added", target_system="postgres", status="success", run_id=run_id,
                     mode="write", payload={"chars": len(answer)})
    return "focus_answer"
