# 41 — Work-focus questions from the Boss's 7-day plan

**2026-12-21.** The Boss gave a printed plan, «EMJIEM · Операцион бошқарув · 7 кунлик режа · Тошкент». It has 13–15
timed rows for each day (time, role, question, check) and tables for watching breaks, YouTube / Instagram, cameras,
work computers and phone logs, plus checks of reports against the systems.

**The owner's decision:** build only the part that helps people focus on their work. Much of the monitoring is
illegal (Constitution art. 31, and the plan itself asks for a legal check and for staff to be told first) and too
harsh, and whoever builds it answers for it.

## What it does (`integrations/org_bot/focus_plan.py`)

- **3 questions a day**, word for word from the plan, between 08:00 and 18:00: customers, orders, service, prices, payments and
  the week's plan (`PLAN`, 21 slots). Each message is the question and the plan's «Вазифа ва текширув» line as
  «Кейинги қадам», with one button **✅ Қилдим**. A reply to the message is kept as the answer (`focus_sent.answer`,
  ≤ 1000 characters) and answered «Раҳмат, ёзиб қўйдим».
- **Sent at its time** by the API's 5-minute round. If a restart delays it, it can still go up to 30 minutes late;
  after that it is skipped. Never at night.
- **Left out on purpose:** breaks, «every 5 minutes», cameras, phones / computers, YouTube / Instagram, report vs
  system checks, blame words, and everything after 19:00.
- **No control:** no KPI, no minus, no «бажарилмади», nothing goes to the Director or a manager. An unanswered
  question is simply left. Logs keep counts only.
- Nobody gets a question on a day off (/dam), an excused day, outside their working week (`kpi.works_on`), when
  they have blocked the bot, or while the bots are frozen.

## Switch: Admin Bot `/haftalik`

The command shows the state, today's three questions (with counts sent / answered) and the role table. Buttons:

- 🧪 **Синов (фақат менга)**: every question goes only to the admin's own OPS Manager account, with a line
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
- `focus_sent`: one row per question per person. Columns: `day`, `slot`, `message_id`, `done`, `answer`,
  `answered_at`. Unique on (day, slot, employee_id), so a slot goes once.

Tests: selfcheck `test_focus_plan_1221`.
