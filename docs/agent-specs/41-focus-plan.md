# 41 — Work-focus questions from the Boss's 7-day plan

**2026-12-21.** The Boss gave a printed plan, «EMJIEM · Операцион бошқарув · 7 кунлик режа · Тошкент». It has 13–15
timed rows for each day (time, role, question, check) and tables for watching breaks, YouTube / Instagram, cameras,
work computers and phone logs, plus checks of reports against the systems.

**The owner's decision:** build only the part that helps people focus on their work. Much of the monitoring is
illegal (Constitution art. 31, and the plan itself asks for a legal check and for staff to be told first) and too
harsh, and whoever builds it answers for it.

## What it does (`integrations/org_bot/focus_plan.py`)

**Second version, same day (the owner):** the questions are no longer sent at their times. They are asked **with the
daily report**.

- When a person's report for today is saved (`ops_manager._save_daily_report`), the bot sends ONE message with
  today's question(s) for their role (`questions_for`, max 2 a day for a seller). Each question has the plan's
  «Вазифа ва текширув» line as «Кейинги қадам».
- The questions are word for word from the plan (`PLAN`, 21 rows, 3 a day): customers, orders, service, prices,
  payments, the week's plan. One change: «09:00 гача» was dropped from one step, because reports come after 14:00.
- Asked once a day. If the vague-report follow-up question was asked, the plan's question is skipped (one question at
  a time). When the report was saved quietly (a held draft, a tap), the question follows 2 seconds after the bot's line.
- **The answer** is a reply to that message, or the next plain message within 30 minutes (not a question with «?»,
  not a command). It is added to the same report as «Савол: … / Жавоб: …» (`report_addition`), so whoever reads the
  report sees it. The person gets «раҳмат каттакон, жавобингизни ҳисоботингизга қўшиб қўйдим».
- **Left out on purpose:** breaks, «every 5 minutes», cameras, phones / computers, YouTube / Instagram, report vs
  system checks, blame words.
- **No control:** no KPI, no minus, no «бажарилмади». An unanswered question is simply left. Logs keep counts only.
- The Garmin manager sends no daily report, so the managers' questions (Менежер, Сотув раҳбари, Бўлим бошлиқлари) are
  not asked for now.

## No pictures in the morning (the Boss, 2026-12-21)

`MORNING_PICTURES` (default **false**):

- The Director's 08:00 brief and the Garmin manager's brief go as their text version.
- The report table (`hisobotlar.png`) is left out of the Boss's morning package and the Garmin manager's morning.

`/hisobotlar` on request still draws the table. `MORNING_PICTURES=true` brings the pictures back.

## Switch: Admin Bot `/haftalik`

The command shows the state, today's three questions (with counts sent / answered) and the role table. Buttons:

- 🧪 **Синов (фақат менга)**: only the admin's own report gets the questions, all of today's, each with
  «режада: <role> → <our roles>». This is the experiment the owner asked for.
- ▶️ **Ҳаммага**: to the plan's roles. The Director is told once.
- ⏸ **Тўхтатиш**: off. With no row in `focus_switch`, it is off.

## Plan roles → ours (`ROLE_MAP`; the owner approves before ▶️)

| Plan | Ours |
| ---- | ---- |
| Ҳар бир сотувчи, Сотувчи | Garmin сотув, B2B сотув |
| Чакана сотувчи | Garmin сотув |
| Сотув раҳбари, Менежер, Бўлим бошлиқлари | Garmin менежер |
| Диспетчер | Алоқа маркази |
| Усталар | Техник |
| Молиячи | Молия |
| Нуқта раҳбарлари | Londry |

The Director (`operatsion_direktor`) is never asked.

## Tables

- `focus_switch`: the mode and, for a trial, the employee.
- `focus_sent`: one row per question asked. Columns: `day`, `slot`, `report_id`, `message_id`, `answer`,
  `answered_at`. Unique on (day, slot, employee_id), so a question is asked once a day.

Tests: selfcheck `test_focus_plan_1221`.
