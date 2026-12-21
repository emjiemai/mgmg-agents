"""Work-focus questions from the Boss's 7-day plan (2026-12-21, «EMJIEM · Операцион бошқарув · 7 кунлик режа»).

The Boss's document has 13–15 timed rows a day (time, role, question, check) plus tables for watching breaks,
YouTube / Instagram, cameras, work computers and «report vs system» mismatches. **The owner kept only the part that
helps people focus on their work** (21.12: the monitoring is mostly illegal and too harsh — whoever builds it answers
for it): three questions a day about customers, orders, service and the week's plan, taken word for word from the
document. Left out on purpose: breaks, distraction, cameras, phones / computers, «every 5 minutes», «who is on a
break», report-vs-system checks, anything asked after 19:00.

How it works (the API's 5-minute round, ``tick``):
  * Each slot goes at its time (up to 30 minutes late after a restart; later it is skipped, never sent at night).
  * **Trial** (Admin Bot /haftalik → 🧪): every slot goes only to the owner's own OPS Manager account, with a line
    saying whom it would reach. **Live** (▶️): to the active people whose role the plan's role maps to (``ROLE_MAP``,
    approved by the owner) and who work that day. The Director is never asked. No row in ``focus_switch`` = off.
  * One button, «✅ Қилдим»; a reply to the message is kept as the answer (``focus_sent``), answered with thanks.
    **No KPI, no «missed», no minus, nothing sent to the Director or a manager** — an unanswered question is just
    left. Nobody on a day off (/dam), an excused day, outside their working week, or while the bots are frozen.
Polite «сиз», Uzbek Cyrillic; logs keep counts only, never the answer text.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from integrations.common.config import settings
from integrations.common.db import execute, fetch_all, fetch_one, log_action
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import today_local
from integrations.org_bot import kpi
from integrations.telegram.bot import TelegramBot, TelegramError, escape

AGENT = "focus-plan"
log = setup_logging(AGENT)

PREFIX = "fq"          # fq:<focus_sent id>:d — «✅ Қилдим»
SWITCH_PREFIX = "fqs"  # fqs:trial / fqs:live / fqs:off (Admin Bot /haftalik)
COMMANDS = ("/haftalik", "/ҳафталик")
LATE_MINUTES = 30      # a slot missed by a restart still goes this long after its time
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


# Three a day, word for word from the plan (morning, midday, afternoon), all before 19:00.
PLAN: tuple[Slot, ...] = (
    _s(0, "08:15", "Бўлим бошлиқлари", "Ўтган ҳафта қайси режа бажарилмади?",
       "Учта устувор вазифа танланг. Ҳар бирига масъул ва аниқ мақсад белгиланг."),
    _s(0, "08:30", "Ҳар бир сотувчи", "Бугун қайси икки мижоз буюртма бериши мумкин? Қандай ёрдам керак?",
       "09:00 гача сумма, қарор қабул қилувчи шахс ва қўнғироқ вақтини ёзинг."),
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


def due(now: datetime) -> list[Slot]:
    """The slots whose time has come in the last ``LATE_MINUTES`` (the 5-minute round sends each once)."""
    t = now.time().replace(tzinfo=None)
    out = []
    for slot in slots_for(now.date()):
        start = datetime.combine(now.date(), slot.at)
        if start.time() <= t < (start + timedelta(minutes=LATE_MINUTES)).time():
            out.append(slot)
    return out


def role_labels(plan_role: str) -> str:
    from integrations.org_bot.roles import ROLE_LABELS

    return ", ".join(ROLE_LABELS.get(r, r) for r in ROLE_MAP.get(plan_role, ()))


def message(slot: Slot, *, trial: bool) -> str:
    lines = [f"🎯 <b>{WEEKDAYS[slot.weekday]} · {THEMES[slot.weekday]}</b>", "",
             f"<b>{escape(slot.question)}</b>", "", f"Кейинги қадам: {escape(slot.step)}", "",
             "<i>Хоҳласангиз, шу хабарга жавоб (reply) қилиб ёзинг.</i>"]
    if trial:
        lines += ["", f"🧪 Синов · режада: {escape(slot.role)} → {escape(role_labels(slot.role) or '—')}"]
    return "\n".join(lines)


def keyboard(sent_id: Any) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Қилдим", "callback_data": f"{PREFIX}:{sent_id}:d"}]]}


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
    lines = ["🎯 <b>Ишга эътибор саволлари</b> (Раҳбарнинг 7 кунлик режасидан)", f"Ҳолат: {state}", "",
             f"<b>Бугун · {WEEKDAYS[day.weekday()]}</b>"]
    for s in slots_for(day):
        sent, done = answered.get(s.key, (0, 0))
        tail = f" — юборилди {sent}, жавоб {done}" if sent else ""
        lines.append(f"• {s.at:%H:%M} {escape(s.role)}: {escape(s.question)}{tail}")
    lines += ["", "<b>Режадаги лавозим → бизда</b>"]
    lines += [f"• {escape(k)} → {escape(role_labels(k))}" for k in ROLE_MAP]
    lines += ["", "Кунига 3 та савол, 19:00 гача. KPI, жарима, «бажарилмади» йўқ; жавоблар Директорга юборилмайди.",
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
                await _send(boss["telegram_user_id"], "🎯 7 кунлик режадаги ишга оид саволлар (кунига 3 та) ходимларга "
                            "юборила бошлади. Танаффус ва кузатув қисмлари киритилмади.", run_id)
            except TelegramError as exc:
                log.warning("Director not told about focus questions: {}", type(exc).__name__)


async def today_counts(day: date) -> dict[str, tuple[int, int]]:
    rows = await fetch_all("""SELECT slot, count(*) AS sent, count(*) FILTER (WHERE done OR answer IS NOT NULL) AS done
                              FROM focus_sent WHERE day = %s GROUP BY slot""", (day,))
    return {r["slot"]: (r["sent"], r["done"]) for r in rows}


async def recipients(slot: Slot, day: date, sw: dict[str, Any]) -> list[dict[str, Any]]:
    if sw["mode"] == "trial":
        me = await fetch_one("SELECT * FROM employees WHERE id = %s AND status = 'active'", (sw["employee_id"],))
        return [me] if me else []
    roles = list(ROLE_MAP.get(slot.role, ()))
    if not roles:
        return []
    rows = await fetch_all(
        """SELECT e.* FROM employees e WHERE e.status = 'active' AND e.role = ANY(%s) AND e.bot_blocked_at IS NULL
             AND NOT EXISTS (SELECT 1 FROM excused_days x WHERE x.employee_id = e.id AND x.day = %s)""", (roles, day))
    return [e for e in rows if kpi.works_on(e, day)]


# ---------------------------------------------------------------------------------------------------- telegram


def _bot(run_id: uuid.UUID | None) -> TelegramBot:
    return TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value())


async def _send(chat_id: int, text: str, run_id: uuid.UUID, keyboard_: dict[str, Any] | None = None,
                reply_to: int | None = None) -> int | None:
    async with _bot(run_id) as bot:
        ids = await bot.send_message(text, chat_id=str(chat_id), reply_markup=keyboard_, reply_to_message_id=reply_to)
    return ids[-1] if ids else None


async def tick(now: datetime) -> int:
    """The API's 5-minute round: send the slots that are due, each once per person. Returns how many went."""
    if settings.bots_frozen:
        return 0
    sw = await switch()
    if not sw:
        return 0
    from integrations.org_bot import store

    day = now.date()
    if await store.is_day_off(day):
        return 0
    run_id, sent = uuid.uuid4(), 0
    for slot in due(now):
        for person in await recipients(slot, day, sw):
            row = await fetch_one("""INSERT INTO focus_sent (day, slot, employee_id) VALUES (%s, %s, %s)
                                     ON CONFLICT DO NOTHING RETURNING id""", (day, slot.key, person["id"]))
            if row is None:
                continue  # already sent (another round / another instance)
            try:
                message_id = await _send(person["telegram_user_id"], message(slot, trial=sw["mode"] == "trial"),
                                         run_id, keyboard(row["id"]))
            except TelegramError as exc:
                log.warning("Focus question not delivered: {}", type(exc).__name__)
                continue
            await execute("UPDATE focus_sent SET message_id = %s WHERE id = %s", (message_id, row["id"]))
            sent += 1
    if sent:
        await log_action(agent=AGENT, action="questions_sent", target_system="telegram", status="success",
                         run_id=run_id, mode="write", payload={"count": sent})
    return sent


async def handle_callback(prefix: str, rest: str, callback: dict[str, Any], run_id: uuid.UUID) -> str | None:
    """«✅ Қилдим» on a question (OPS Manager Bot)."""
    if prefix != PREFIX:
        return None
    sent_id = rest.split(":", 1)[0]
    clicker = (callback.get("from") or {}).get("id")
    row = await fetch_one("""UPDATE focus_sent f SET done = TRUE, answered_at = coalesce(f.answered_at, now())
                             FROM employees e WHERE f.id::text = %s AND e.id = f.employee_id AND e.telegram_user_id = %s
                             RETURNING f.id""", (sent_id, clicker))
    async with _bot(run_id) as bot:
        await bot._answer_callback(callback.get("id", ""), "Раҳмат!" if row else "Топилмади")  # noqa: SLF001
        msg = callback.get("message") or {}
        if row and msg:
            await bot._edit_message(  # noqa: SLF001 — same-package reuse of a generic edit helper
                chat_id=str(msg["chat"]["id"]), message_id=msg["message_id"],
                text=escape(msg.get("text") or "🎯") + "\n\n✅ Қилдим", reply_markup={"inline_keyboard": []})
    return "focus_done" if row else "focus_unknown"


async def take_message(employee: dict[str, Any], message_: dict[str, Any], run_id: uuid.UUID) -> str | None:
    """A reply to one of today's or yesterday's questions is its answer; anything else goes on to the usual flow."""
    replied = (message_.get("reply_to_message") or {}).get("message_id")
    text = (message_.get("text") or "").strip()
    if not replied or not text or text.startswith("/"):
        return None
    try:
        row = await fetch_one("""UPDATE focus_sent SET answer = %s, answered_at = now()
                                 WHERE employee_id = %s AND message_id = %s AND day >= %s RETURNING id""",
                              (text[:ANSWER_CHARS], employee["id"], replied, today_local() - timedelta(days=1)))
    except Exception as exc:  # noqa: BLE001 — the message goes on to the usual flow
        log.warning("Focus answer not saved: {}", type(exc).__name__)
        return None
    if row is None:
        return None
    await _send(employee["telegram_user_id"], "Раҳмат, ёзиб қўйдим.", run_id, reply_to=message_.get("message_id"))
    await log_action(agent=AGENT, action="answer_saved", target_system="postgres", status="success", run_id=run_id,
                     mode="write", payload={"chars": len(text)})
    return "focus_answer"
