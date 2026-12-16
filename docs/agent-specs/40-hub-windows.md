# 40 — Personal windows in the EMJIEM Hub, with «what matters today» (2026-12-14)

**Why:** the owner (14.12): «add the PULSE dashboard there too, and AI features so it analyses, suggests and shows
what is important» — then: «can we create windows for each employee, so they can see their allowed parts?». The Hub
(spec 39) is IT's page: counts, times and technical names only (the Director's order of 07.10.2026 — IT sees no
company figures). So the figures don't go into the Hub's IT view; instead **every person gets their own window**, and
what a window holds is decided by mgmg-api from the person's role on every read.

## Who sees what

| Role | Windows (in this order) |
|---|---|
| Director (`operatsion_direktor`) | **Five questions** (15.12), **Work process** (everyone's day, 15.12), **Company** (PULSE's board for everyone: index, six tickers, people ranked, businesses), **System** (what the system did this month, each data source in one word), **My day** |
| Garmin manager (and any role in `report_calendar.TEAM_OF`) | **Work process** (his team's day, Garmin complaints only, 15.12), **My team** (PULSE's board for his team only), **My day** |
| Everyone else | **My day** only: today's report (state and window), own open tasks (codes, deadlines, P1), this month (reports sent / missed, tasks done / on time), own daily score line with its three parts, today's own timeline |

Each window starts with **«Бугун муҳим»** (what matters today, up to 6 notes, urgent first). IT's own Hub page gets
the same kind of notes about the system (**«AI маслаҳати: нимани тузатиш керак»**) — technical facts only.

## How a person opens it

1. OPS Manager Bot **`/sahifa`** (or `/саҳифа`; in employees' ☰ menu; the Director and the Garmin manager also get it
   as a second button under **/pulse**, and by asking in words — screen `window`, spec 36). The bot answers with one
   button «Менинг саҳифам»: a signed link (`integrations/hub/access.py`, the same HMAC as PULSE, its own kind
   `hub-link`), **15 minutes, once**.
2. The Hub's `GET /enter?t=…` trades it at mgmg-api **`POST /hub/session`** (Bearer `HUB_FEED_SECRET`): the link's
   digest goes into `hub_links_used` (a second use is refused; rows older than 2 days are cleared); the person must
   be active. The answer is a **12-hour session** token (kind `hub-session`), kept by the Hub in an HttpOnly, Secure,
   SameSite=Lax cookie `hub_me`; the browser goes to `/{the person's language}/me`.
3. The page asks the Hub's `GET /api/me?days=7|30|90&lang=uz|en|ru[&day=YYYY-MM-DD]`; the Hub asks mgmg-api **`GET /hub/me`** with the
   session (`X-Hub-Session`). mgmg-api checks the person is still active **on every read** (removed = 403, the cookie
   is cleared) and builds the windows (`integrations/hub/windows.py`). Polled every 2 minutes while visible.
4. **Чиқиш** clears the cookie (`POST /api/me/logout`). A used or old link while the person still has a session simply
   opens their page; without one the page says the link is old and to send `/sahifa` again.

No passwords; the Hub stores nothing. The window's pages and scripts are served without the Hub's IT sign-in, and they
import nothing of the IT Hub (selfcheck checks), so they carry no platform catalog; the Hub opens **only the files the window's pages name**
(found from the built pages at start, `me::window_files`) — every other script stays behind the sign-in. Logged: `hub_link` (link sent),
`window_entered` (session made), `window_viewed` (at most once per 30 minutes per person) — `target_ref` = employee id,
nothing of the content. The Hub's service sleeps on the free plan, so sending a link also pings the Hub's `/api/health` to wake it.

## «Бешта савол» — the five questions (2026-12-15, Director only)

The five a vendor's deck put on its slide 3 («Yagona boshqaruv tizimi», 14.12), answered from our own data
(`integrations/hub/questions.py`). Every number says **where it comes from and which day it is**; the same readers as
PULSE, `/reja`, `/eski` and the morning package, so they agree:

| Question | Answer |
|---|---|
| Кеча қанча сотдик? | yesterday's Billz cheques (shops, live) and SAP invoices **side by side — never added up** (a shop's cheque is entered into SAP too). SAP stopped (no delivery for 24 h): its **last day with sales**, dated and marked old |
| Ким қанча қарздор? | the open invoices (SAP's AR snapshot): total and overdue **as written on the invoices** (so'm stays so'm), customers count, the five owing most (ranked by SAP's own local amount), each one's worst delay, the snapshot's date |
| Омборда нима қотиб қолди? | goods a year+ since their last purchase and those within a month of it (`old_stock.py`): count, value ($), the five dearest with warehouse, pieces, days, sold in 90 days |
| Ким ишга келмади? | yesterday: who was asked «why absent» (Verifix, «free schedule» and excused days already out), who sent no report, whose came late. Verifix not delivering: absent = «not known», never 0 |
| Режа бажариладими? | the month's plans against SAP (`plan_facts.py`). A month-end **forecast only while SAP is fresh** and a tenth of the month is gone; the push stopped before the month began → no fact at all, said plainly |

A question whose source fails shows «not read now» (`state: error`), the others still answer. Kept 10 minutes (only a
whole answer). Each card ends with the words to ask the bot for more («кечаги сотувни сотувчилар бўйича кўрсат» …).

## «Иш жараёни» — the work process (2026-12-15)

The owner (15.12): «export all the working process to /sahifa». One day of work as the bot recorded it
(`integrations/hub/process.py`) — the same reading as the Boss's morning package (`morning_digest.day_actions`), so the
page and Telegram never disagree. **A day switch: today and the 13 days before** (`?day=YYYY-MM-DD`; the Hub passes it
on only when it is a plain date, mgmg-api only when it is one of those 14 days — anything else is today).

- **Totals:** reports (sent / asked, waiting, late, missing, built from chat), tasks (given, accepted, done, blocked,
  returned, deadline asks), daily duty cards, complaints (new, resolved, open now), lead answers, explanations,
  questions to the work AI; the Director also the AI checker's decisions and the bot's messages (company-wide counts —
  never on a team's page).
- **The system's day** (Director only): 08:00 morning job (with its steps), the Boss's package, 09:00 SAP ↔ 1C ↔ Billz
  (skipped on Sundays), 16:00 report ask, 17:00 reminder, 22:00 reports closed — done (when), running, still ahead, or
  no record (`job_runs`, `agent_actions`, `reconcile_runs`).
- **Who did what:** each person — the report **in full** (time; late and the manager's decision; «built from chat»;
  files counted), task steps with times (got, started, blocked, said done, closed, returned, deadline asked), duty
  cards, complaints closed, lead answers, explanation, questions to the AI. People with nothing that day on one line.
- **Open tasks now:** copies of one message are one row (three names + N), overdue and P1 first, 15 shown then «all».
- **Open complaints now:** business, branch, since when — **never the customer's words or phone**.

Who: the Director everyone (himself excluded); a manager his team (`TEAM_OF`) and his business's complaints — the same
rule as reading someone's report through the analyst. Nobody else gets this window.

## «What matters today»: rules write every number, the AI only advises

`integrations/hub/insights.py`. **Rules find the facts and write each headline** from fixed sentences in Uzbek
Cyrillic / English / Russian (`TEMPLATES`):

- **own day** — today's report open / missed / sent; overdue tasks, due today, P1 (codes only); 2+ reports missed this
  month; yesterday's score 20+ below the 7-day average (with the weakest part) or 90+; «nothing urgent» when nothing
  high or medium is left;
- **company / team** — tasks, reports, attendance below 60 % or ±10 points; SAP / Billz sales ±15 % against the
  previous period (the so'm amount put in on the server); open complaints; the index down 5+; the lowest scores
  (< 50, up to three people) and the best (85+); no attendance data; no sales data;
  **a figure whose data stopped coming is never called a drop** — when the SAP push hasn't delivered for 24 hours
  (`windows.stale_tickers`, the feed's `sap` source; since 27.11), the sales figure gets no «down / up» note, the board
  marks it `stale` and its tile says «27.11 гача» with a plain line why; the team's note says the figure ends there
  (the Director gets the SAP source note instead — one note per cause; likewise his Verifix note replaces «no
  attendance data»). Billz and Verifix are read live, so a
  failed read already shows as missing;
- **sources** — stopped / late / never delivered (the Director sees SAP, Billz, Verifix and 1C only);
- **IT** — sources; the same error 5+ times in 7 days (50+ = urgent); the 08:00 job not finished by 09:30 (days off
  excepted); the system's actions in 7 days below 70 % of the 7 days before.

The AI (`settings.openrouter_model` via OpenRouter, one call for a window's facts) gets the facts **without names and
amounts** (`Fact.public()`: kind, level, counts, technical names, `{p1}` placeholders) plus a company-specific hint per
fact (`HINTS` — e.g. the SAP push task and `install-task.ps1`, the Verifix licence, `GARMIN_LEADS_SECRET`, the
«📅 Муддатни узайтириш» button). It returns the order within a level and **one advice line per fact**. Each line is
checked (`check`) and dropped unless: at most 220 characters, **no number** that isn't in the fact's own hint, no
placeholder but the fact's own people (never an amount), no markdown or brackets, Uzbek and Russian in Cyrillic (system
names and the hint's own words allowed), Uzbek polite (`tone.is_polite`). Names and so'm are put in on the server
(`fill`). Without a usable answer the headlines stand alone (`source: "rules"`) and the page asks once more after 15 s.

**Cost and speed:** advice is reused while the facts stand (`signature` = kind, level, people — a moving number keeps
its advice, a different person doesn't inherit it) for 30 minutes; at most one call per window per 10 minutes; a
window waits for it up to 8 s, IT's notes never wait (the last advice now, new advice next minute); at most 400 calls a
day. The IT notes ride in `GET /hub/feed` as `insights` (all three languages at once).

## Settings

- mgmg-api: **`HUB_PUBLIC_URL`** = `https://emjiem-hub.onrender.com` (in `render.yaml`) — empty: `/sahifa` says the
  page isn't set up yet. `HUB_FEED_SECRET` (spec 39) is also the key of `/hub/session` and `/hub/me`; no key = both 404.
- The Hub: nothing new (`MGMG_API_URL` + `HUB_FEED_SECRET`, as for the feed).

## Code and checks

mgmg-api: `integrations/hub/` (`access.py`, `windows.py`, `insights.py`, `questions.py`, `process.py`),
`integrations/api/hub_windows.py` (routes),
`integrations/api/hub_feed.py` (`insights` in the feed), `ops_manager._send_hub_link`, `menus.EMPLOYEE`, `screens`
(`window`), `database/schema.sql` (`hub_links_used`, a technical table). The Hub: `dashboard/src/me.rs` (`/enter`,
`/api/me`, `/api/me/logout`, the open paths), `dashboard/web/src/app/[lang]/me/`, `components/me/`, `lib/me.ts`; the IT
pages moved into the route group `(hub)` so the window has its own bare layout; `components/me/Questions.tsx`,
`Process.tsx`, `Parts.tsx`, `lib/work.ts` (15.12). Tests: selfcheck `test_hub_windows_1214`, `test_hub_process_1215`;
the Hub's `cargo test` (`a_bot_link_opens_the_persons_own_window_once`, `a_wrong_hub_key_is_unavailable_not_expired`
— now also the `day` parameter) and `web/tests/me.test.ts`, `web/tests/work.test.ts`.

**2026-12-16 — Hub 1.4.1.** Every figure label of the five questions (`questions.py`: `oldValue`, `soonValue`, `asked` were
missing) has its words in `lib/work.ts` `FIGURE_WORDS`; selfcheck `test_hub_figure_words_1216` compares the two.
