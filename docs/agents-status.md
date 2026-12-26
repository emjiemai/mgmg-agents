# Agents — what runs, what's left

Status against the owner's plan (*ЭМЖИЕМ AI Агентлар Тизими*, 21 agents).
Everything runs through the same engine: two Telegram bots (OPS Manager Bot
for everyone, Admin Bot for the admin) on the always-on `mgmg-api` service,
plus scheduled jobs at 08:00, 16:00 and 17:00 (started from mgmg-api's own loop since 2026-11-11 — no Render crons). Last updated 2026-10-03. Board for the Director: `docs/board/` (SVG, drag into Figma).

## Working

| Plan | Agent | When it acts | Who gets it | Switch |
| ---- | ----- | ------------ | ----------- | ------ |
| H0 | Hub — API, database, both bots, SAP push receiver | always on | — | — |
| A1 | Daily reports: ask, remind, one follow-up on a vague report | 16:00 ask · 17:00 reminder · **22:00 close: no report = −1 KPI point, told** (from 16.10) (Mon–Fri; Sat/Sun only weekend workers — Admin Bot `/xodimlar`; off per person: /xodimlar → 📝) | employees; non-reporters in the 08:00 brief | `DAILY_REPORTS_ENABLED` (**must be `true`**) |
| A2 | Morning brief — one designed picture (2026-10-05, `18-reports.md`); since 2026-10-16 it opens with vision/mission, the month's goals, the tasks and who didn't report, then sales and payments — **no «Касса»**; stock and customer debt out since 2026-11-04 (still stored for the analyst) | 08:00 daily | Director | `COMPANY_VISION`, `COMPANY_MISSION` (**not set yet**) |
| A3 | Task tracker: deadlines, reminders, overdue notices, weekly scorecard | on each task · 08:00 · Friday 17:00 | employees, Director | `TASK_TRACKER_ENABLED` |
| A4 | Attendance from Verifix: late / didn't come / excused; people on "эркин график" (Admin Bot `/grafik`) are only counted, never late or absent | 08:00 brief (yesterday) · any time: "kim kechikdi?" · `/verifix` check · `/grafik` marks | Director | `VERIFIX_LOGIN` / `VERIFIX_PASSWORD` / `VERIFIX_FILIAL_ID` (set, working since 2026-10-01) |
| B1 | Written permissions (EMJ-SOP-ADM-01) + payment gate by amount | on request ("ruxsat") | requester, approvers | `PERMISSIONS_ENABLED`, limits in `PERMISSION_APPROVAL_TIERS` (**not set yet**) |
| B2 | 30-day cash calendar | Monday 08:00 · any time: "pul kalendari" | Director, accountants | `CASH_CALENDAR_ENABLED` |
| B4 | Data quality check (no amounts since 2026-10-07) | Monday 08:00 · `/sifat` | admin (IT) | `DATA_QUALITY_ENABLED` |
| E1 | KPI per employee — the Director's 15 criteria as 6 parts (goals/OKR, tasks, rating, volume, process, commitment) | `/maqsad` `/kpi` `/natija` `/baho` · 1st: ratings · final by the 5th | Director, HR, each employee (own card) | `MONTHLY_KPI_ENABLED` |
| — | Receivables alert (overdue debt by age) — complete, paid part taken off (gateway `get_open_invoices`, 2026-10-03) | 08:00 daily | Director | — |
| F2 | Lead Agent: tender and lead search (Londry, Garmin/Tanita), to the leads sheet — **own search index since 30.10** (Uzbek news RSS, Telegram channels, Google News; DeepSeek + Exa web search every 3 days; paid APIs weekly backup) | 08:00 daily (resumed 2026-09-30); index every 3 h | Director (summary) + Google leads sheet | `LEAD_AGENT_ENABLED` (**true**) |
| — | Q&A — the Director asks anything about the company; since 2026-10-07 the **analyst** looks it up itself across SAP, 1C (balances, turnovers, by counterparty), BILLZ, Verifix and the bot's records with read-only tools, never asks "which system?" (`19-director-analyst.md`); since 2026-10-10 it knows the company (`knowledge.py`) and, when it doesn't understand, asks one question with the likely meanings as buttons; **since 2026-11-09 schema-first SQL** — typed `analyst.*` views, one read-only SELECT per lookup (`query_db`, locked by sql_guard + a read-only role), the analyst starts while the router decides | on question | Director | `OPS_ANALYST_ENABLED` (true), `ANALYST_SQL_ENABLED` (true) |
| — | IT's technical report — connections (SAP push, 1C, BILLZ, Verifix, AI), brief delivered, runs and errors, DB size, the last backup copy, refused attempts, who blocked the bot (by name, 2026-11-04 — not an error); **no figures** (the Director's order of 07.10.2026) | 08:00 (after the other agents) · `/texnik` | admin (IT) | — |
| — | **Brief vs SAP check** (2026-10-15) — every SAP kind and every brief line checked; causes and the to-do list in `docs/sap-data-check-2026-10-15.md` | — | IT, accounting | — |
| — | **Garmin manager** (2026-10-14) — every Garmin complaint; SAP + Billz + Garmin data through the bot (by role); a Garmin morning brief picture (`23-garmin-manager.md`; four figures, no stock since 19.10, every «Garmin» warehouse) | 08:00 (after the Billz → SAP check) · on question | Garmin manager | role `garmin_manager` |
| — | Company data for accounting and finance (2026-10-10) — 1C, SAP, Billz through OPS Manager Bot for people the admin gives them to (Бухгалтерия, Молия only); the Director is told and can close it; Russian answers if set (`22-data-access.md`); the toggles work since 15.10 (they flipped back and forth before) | on question | accountant, finance | admin: `/xodimlar` → SAP / 1C / Billz |
| — | Database backups (IT-5, 2026-10-10) — encrypted to the owner's key, fetched daily by an office computer + second disk; monthly restore test (`scripts/backup/README.md`) | daily 13:00 (office computer) | owner (key), IT (files) | `BACKUP_SECRET`, `BACKUP_PUBLIC_KEY` (**not set yet**) |
| — | Tasks: the Director ticks who gets each one (the bot's guess pre-ticked), nothing goes out before Юбориш. **Task register** (2026-10-13, spec of 11.10 Day 1): every task has a code (T-2026-10-0147) and a state; ✅ needs proof; the assigner accepts or returns it; ⛔ with the reason; history in `task_events`. **Since 2026-11-04** the proof ask is a new message under the card, a reply to it (or the card) is the proof any time later, the next morning says when it's missing; the brief shows «далил кутилмоқда», not red | on message | employees, Director | — |
| — | **Cheque photos → accounting** (2026-10-14): the Director's photo is read by the AI; a cheque with all eight details (фискал белги, ФМ рақами, чек рақами, сана, RRN, сумма, товар, ИНН) goes to Бухгалтерия with the photo, otherwise the Director is asked; not a cheque → the people list (`23-cheques.md`) | on photo | Бухгалтерия, Director | `CHEQUE_READER_ENABLED` (true), `CHEQUE_RECIPIENT_ROLES` |
| — | Names and roles — every employee's typed name; admin re-asks a name or changes a role | on registration · `/xodimlar` · `/ism` | admin, employees | — |
| — | ~~Team cheer~~ — **removed 2026-10-17** (the owner: not effective); code, tests and the cron gone (`12-team-cheer.md` kept as history) | — | — | — |
| — | Days off and announcements: Admin Bot `/dam` stops everything employee-facing on a holiday; `/elon` tells everyone (e.g. a technical error) | on demand | employees | — |
| A2+ | Cash in the brief from 1C (bank + cash desk, change since yesterday); "hisobda qancha pul?" | 08:00 · any time · `/1c` check | Director | `ONEC_ODATA_URL` / `ONEC_LOGIN` / `ONEC_PASSWORD` |
| — | Shop sales from BILLZ: yesterday per shop in the brief; shops, sellers, top products on question | 08:00 · any time: "do'konlarda savdo" · `/billz` check | Director | `BILLZ_SECRET_TOKEN` (set, working since 2026-10-02) |
| B3− | Billz → SAP check: every shop cheque must be in SAP the same day — not entered, wrong amount, entered late, in SAP but not in Billz; asked live: past days from memory, 30 s, then the stored check (2026-11-04) (`docs/agent-specs/17-billz-sap-check.md`) | 08:00 daily (yesterday; missing cheques repeated until entered) | Director (+ `BILLZ_SAP_CHECK_ROLES`) | `BILLZ_SAP_CHECK_ENABLED`; **trial**: to the admin until the first results are confirmed (`BILLZ_SAP_CHECK_TRIAL=false` → Director) |
| — | Work AI: every employee's message about their work and tasks is answered by the AI (honest, no company data); the bot carries no text between people — only files, after "what is it for?" | on message, 60 a day | employees | Admin Bot `/xodimlar` → 🤖 (off for one person) |
| — | Database viewer (read-only) — since 2026-10-07 technical tables only (audit log, access requests, changes, days off…); financial and confidential tables are listed closed | `/db` on the API | admin | `DB_VIEWER_PASSWORD` |
| — | Client complaints via QR codes — Londry `/f`, Garmin `/f/garmin` (anonymous allowed; Uzbek Cyrillic, Russian, English) — since 2026-10-13 a **ticket for the department** (Londry role / Garmin менежер), ✅ + reason code, hourly "ҳал бўлдими?" | when a client scans · `/qr` makes both cards | Londry / Garmin sales (the Boss only if nobody is in the role) | `FEEDBACK_ENABLED` |
| — | Google reviews via their own QR codes — Londry `/r`, Garmin `/r/garmin` (separate from the complaint pages; green, not red): pick the branch → that branch's Google review page; every client gets the same link (no review gating); taps counted (`20-google-reviews.md`) | when a client scans · `/qr sharh` makes the cards | Google (public reviews) | `GOOGLE_REVIEW_URLS` (**not set yet**) |

**10 of the plan's 21** are running (H0, A1, A2, A3, A4, B1, B2, B4, E1, F2). Of these,
only H0 has been running long enough to call proven; the rest are in their
first weeks — the plan asks for each one's И to be measured before the next
is started (A1 and A3 are measured automatically every Friday).

## Planned (2026-11-09)

- The owner documents of 04–07.11 (agents catalogue, AI phone operator, AIPRO procurement, OMAI warehouse; HARI = Шахзод's separate project, own Render Blueprint): order of work and the owner's decisions in `docs/plans/2026-11-09-new-specs-plan.md`.

## Moved to its own service (2026-11-28)

- **AIPRO — procurement agent** now lives in **emjiemai/AIPRO** (own Render service, own bot; reads mgmg-db as `aipro_reader`). Below: how it was when built here.

## Built, switched off (2026-11-24)

- **AIPRO — procurement agent, stages 1–2** (`38-aipro.md`): `/xarid` Excel order → BUY / ADJUST / WAIT / DO NOT ORDER / HOLD workbook, the Director's approval recorded (no PO), open analyses re-checked after every SAP push. `AIPRO_ENABLED` (false). Waiting for: the owner's decision #4 (AIPRO as the exception to «never advise what to buy», who sees it); supplier lead times, MOQ, freight %, supplier-code map, verified deposits (until then conservative defaults, listed in the workbook). Stage 3 (draft POs in SAP, learning) waits for an SAP write path (decision #5).

## Added 2026-11-02

- **SAP ↔ 1C ↔ Billz discrepancy report** for accounting, 09:00 + `/farqlar` (`31-reconcile.md`).
- **Duties register and work profiles** — week 1 of automatic delegation (to 30.11), `/vazifalar` (`32-duties-register.md`).
- **Daily tasks from the register** — week 2: 08:45 card, ✅/⛔/👎, IT check, 17:30, 22:00; ⏸/▶️ (`32-duties-register.md`).
- **System check, plan vs fact, Friday review** — week 3: SAP/Billz facts on dollar duties, `/reja`, Fridays 16:30 (`32-duties-register.md`).
- **Everyone connected, acceptance, PULSE** — week 4: connection status, the ≥ 90 % × 5 days condition, register tasks in PULSE, «Режа ва факт» (`32-duties-register.md`).

## Back on the Boss's design

- **F2+ B2B lead tracker** (2026-10-28; stopped 07.10, back 28.10): numbered leads to B2B Sotuv at 08:00 (the
  Boss gets the list), 15:00 contacted? → sold (what, how much) / not sold (why) / going; the Boss's statistics
  on /lidlar, Mondays, PULSE and a PDF table (lost opportunity = not sold × average sale). **Stop / start:** the
  Director's /lidlar and Admin Bot /lidlar — **stopped until someone presses ▶️** (`14-lead-handout.md`).

The Lead Agent (F2) itself — the tender and lead search into the sheet —
keeps running (paused 2026-09-16, back on 2026-09-30).

## Left — and what each is waiting for

| Plan | Agent | What unblocks it |
| ---- | ----- | ---------------- |
| C3 | Dead-stock sales | A gateway tool for slow-moving stock (OITW + last purchase dates) — `docs/sap-gateway-tools.md`, "Later" |
| D1 | Stock & reorder signal | Gateway tools for item stock, sales lines (`get_sales_by_date`) and open purchase orders |
| C2 | Sales forecast & targets | Sales per sales person over months (`get_sales_by_date` covers 31 days at a time) |
| B3 | Reconciliation bank ↔ SAP ↔ 1C ↔ Didox — **started 2026-10-09**: supplier debt 1C ↔ SAP (`integrations/onec/payables.py`, `21-ap-reconcile.md`): SAP's `supplier_balances` arrive from the gateway; the Director asks OPS Manager Bot (text, and the .xlsx on «солиштир» / «excel», 2026-10-10) | **Didox built 25.12, waits for its partner token (`44-didox.md`)**; bank access |
| C1 | Lead collector (Telegram, WhatsApp, Instagram) — **in progress**: the Garmin AI bot (separate repo emjiemai/Garmin-AI-bot: Instagram Reels → web catalog → AI Telegram bot → manager) is live; since 2026-10-01 its leads are stored in the Command Center (`garmin_leads`, the Director asks "garmin lidlari") — `docs/agent-specs/14-garmin-leads.md` | WhatsApp Business API and Instagram access |
| C4 | Service & contract reminders | Gateway tools for equipment cards (OINS — 1,678 machines in SAP), service calls (OSCL), contracts (OCTR) |
| C5 | Customer win-back | Complete purchase history per customer from SAP (a gateway tool) |
| F1 | Marketing & content plan | Instagram access (a plan-only version could be built without it) |
| G1 | Owner's personal assistant (email) | Outlook access |
| D2 | Documents & certificates | Nothing technical — rare work, the plan puts it later |
| E2 | AI operations manager | The plan says build it last, on top of A1, A2, A3, B1, B2; OPS Manager Bot already covers part of it |

**The cheapest unblock:** more SAP gateway tools of the same kind as the
three added on 2026-10-03 (`docs/sap-gateway-tools.md`, "Later"): equipment
cards + service calls open C4; item stock with last purchase dates opens C3
and D1; open purchase invoices complete B2's money out; longer sales history
opens C2 and C5.

## Keeping this current

Update this file and the tracker (`ЭМЖИЕМ_AI_Агентлар_Трекери`, column
ҲОЛАТ) whenever an agent changes state; each agent's details are in
`docs/agent-specs/`.

**Bot menus (2026-10-16):** both bots show their / commands behind the ☰ button — per role in OPS Manager (`integrations/telegram/menus.py`).

**SAP data (2026-10-16):** every kind the plan needs is a complete gateway tool (`sap-gateway/src/complete.js`, `docs/sap-gateway-tools.md` "Everything the plan needs") — waiting for the gateway computer to be updated.

**Database review (2026-10-17):** every morning the bot's own tables are checked, safe fixes made (UPDATEs only), counts to IT — `24-db-review.md`, Admin Bot `/baza`. **Report calendar:** the Director's `/hisobotlar`.

**Old stock (2026-10-17):** Mondays 08:00, the Director and the Garmin manager — goods a year or more in stock (`25-old-stock.md`), /eski.

**Garmin competitors (2026-10-19):** Thursdays 08:00, the Garmin manager — who else sells Garmin in Uzbekistan (OLX, Google) and for how much against garmin.com.uz (`26-garmin-competitors.md`), /raqobat. Since 2026-10-20 with each shop's name, phones, Instagram, Telegram, site (what the shop publishes; private persons never).

**Explanations (2026-10-22):** 08:00 after the brief — absent yesterday (Verifix) or report not sent → asked why; answers to the Director as cards (`27-explanations.md`). /grafik 🕘 own start times.

**PULSE (2026-10-22):** the Boss's live dashboard at /pulse (OPS Manager Bot /pulse link): index over sales, tickers, today's tape, people ranked, one person's day (`28-pulse.md`). 2026-10-23: new navy look, dark + white themes; loads fast (parallel reads,

**EMJIEM Hub (2026-12-11):** the owner's own platforms dashboard (copied from his repo bookin into `dashboard/`) runs as the web service `emjiem-hub` in this Blueprint: every platform, its live state, the connections, the day's automations and who sees which system — no figures, HTTP sign-in (`emjiem` + the password Render generated). Not one of the 21 plan agents; spec `39-dashboard.md`. **Live since 2026-12-12:** mgmg-api `GET /hub/feed` (`integrations/api/hub_feed.py`, key `HUB_FEED_SECRET` generated by Render and copied into the Hub) — data sources' freshness, the 30-day activity chart, the 30-day run history of every job and agent (`job_runs`), errors of 7 days, what ran today, the change log, people counts; counts and times only. **Personal windows (2026-12-14, spec 40):** OPS Manager Bot `/sahifa` gives each person a one-time link to their own Hub window — «what matters today» (rules write the numbers, the AI adds one checked advice line, never seeing names or amounts), their own day; the Director also the company board and the system, the Garmin manager his team. IT's Hub page gets technical AI advice. Agents `hub-windows`, `hub-insights`. **2026-12-15:** the Director's window opens with «Бешта савол» (sales, debts, old stock, people, plan — each number with its source and day; `hub-questions`) and «Иш жараёни» (one day of everyone's work, any of the last 14 days: reports in full, task steps, duty cards, complaints, leads, explanations, the system's scheduled runs, open tasks and complaints); the Garmin manager gets his team's. The Director's captionless voice messages are written down and routed like his typed text (`DIRECTOR_VOICE_ENABLED`); the SAP push can catch up (`-CatchUpDays`, ≤ 92 days) and run without administrator rights from one zip (`scripts/sap-gateway-push/no-admin/`, a per-user task). **2026-12-16:** Hub 1.4.1 (the stock question's labels); all SAP data deleted from mgmg-db by the owner's decision — SAP parts are empty until the push runs again (`-CatchUpDays 92`).
shared Verifix, kept copy, warm 08–21, gzip, WOFF2 fonts).

**Report bonus (2026-10-22):** 08:00, Garmin сотув — yesterday's report sent → +1 KPI, missed → politely none (spec 06).

**Excused days and late reports (2026-10-23):** ⬜ Сабабли on explanation cards and /sababli turn a day grey; a missed report sent the next day goes to the Director / Garmin manager — approved, green (`29-excused-and-late-reports.md`).

**One morning message (2026-10-24):** `agents/morning-notes/` — the report bonus, the explanation question and task reminders come to each employee as ONE message, at most one question, last (`30-morning-message.md`); the work AI knows what the bot waits for from each person.

**Verifix days without data + admin report sheet (2026-10-24):** a day the terminals didn't record is «no data» (automatic, or ⛔ on Admin `/verifix`) — nobody absent or late, wrong questions withdrawn with an apology (`11-attendance.md`); Admin `/xodimlar` → 📊 the month's report days, tap 🟩 / 🟥 / ⬜, the Director gets a summary (`29-excused-and-late-reports.md`).


**Lead groups (2026-10-26):** Garmin and Primus leads to their own Telegram groups, one message per lead (`lead_groups.py`; specs 04, 14).

**Reports any time from 14:00, the AI decides (2026-10-26):** sure → saved, unsure → asked; after 22:00 → for approval; the work AI never claims a report was accepted (specs 06, 15).

**Garmin stock as quantity (2026-10-27):** one row in the Garmin brief (pieces, models, top warehouses); the analyst answers stock questions in pieces.

**Garmin stock (2026-10-27):** `/qoldiq` and the analyst's `garmin_stock_list` — every product left, pieces per warehouse, Excel; no buying advice.

- 2026-12-26 (3): MG Garmin — the first watch, return and exchange don't wait for ✅ any more (the owner); all three still to be seen on the real SAP.
- 2026-12-26 (2): MG Primus — 💵 🧾 📦 🔢 ↩️ all on since 15:22 without a trial (the owner), returns only by Murod, sale messages to the Garmin manager; no Primus sale yet, the first one is to be looked at in SAP.
- 2026-12-24 (5): the Boss's own Claude reads the data (`api/claude_door.py`, `POST /mcp`, spec 43), read only; waits for the key to be copied into the Boss's connector.
- 2026-12-24 (4): MG Primus — prices from SAP's list × Kapitalbank's rate (`mg_shop/prices.py`, office program 9, spec 42 «Prices from SAP»), 💲 off.
- 2026-12-24 (3): MG ↔ SAP for the Primus division (`mg_shop/division.py`, schema `mg_primus`, `/mgkirim_primus`, `/mgsotuv_primus`, spec 42 «Primus»): opening stock in (251 goods) and sales as drafts on since 24.12 16:42; waits for prices (`mg-sap-look.mjs --prices` looks for them in SAP), the first test sale and the owner's decisions (customer, warehouses 14 / 15).
- 2026-12-24 (2): MG → SAP gate — office program 7: a return takes the batch / serial number from our own record of the sale, SAP's lists don't show them (trial on the real SAP: money back and plain goods right); a trial payment draft can't stay in SAP any more when the line goes down. ↩️ on since 24.12 10:57 (Murod), program 7 in the office since 11:50, `--try-return` READY on the real SAP: live. The first return and the first exchange wait for ✅.
- 2026-12-24: MG → SAP gate — returns, cancelled sales and exchanges by themselves (`give_back.py`, spec 42), ↩️ off; waits for the office program + `--try-return` READY, MG's roles, accounting's yes.
- 2026-12-23 (7): a message for every MG sale / return → the Garmin manager (OPS Manager Bot, `mg_shop/sale_news.py`, spec 42); on from its deploy.
- 2026-12-23 (6): MG → SAP gate — office program 5: serial numbers have no status in SAP (program 4 took that for «not for sale»); 📦 / 🔢 switched on by the owner; program 5 runs, `--try-numbers` READY; waits for the first real cable and watch (spec 42).
- 2026-12-23 (5): MG → SAP gate — batch numbers (oldest first) and scanned serial numbers built (`finish.py`, office program 4), switches 📦 / 🔢 off; waits for the new program + `--try-numbers` in the office and accounting's yes (spec 42).
- 2026-12-23 (4): MG — several SAP warehouses for one shop (spec 42; the owner: G.A._02 Tanita, 10, 06 too): MG_SAP_WAREHOUSES takes a list, /mgkirim 📥 adds their stock once, a sale names the warehouse SAP has the item in. Waits for the setting in Render + 📥.
- 2026-12-23 (3): MG → SAP gate — real invoices and payments built (`finish.py`), both switches off; `--try-payment` RIGHT twice on the real SAP, program 3 runs in the office; accounting said yes, on since 23.12: 💵 12:01, 🧾 12:38 (both ✅ pressed by the owner after the first one, MG-7 at 13:01; MG-8 at 13:06 with two payments).
- 2026-12-23 (2): MG → SAP gate — draft and return proved on the real SAP; batch items found, mg-sap-look.mjs counts them.
- 2026-12-23: MG → SAP gate — bank transfer receipts are left to accounting; mg-sap-look.mjs (read-only) before real invoices + payments, which are chosen but not built (spec 42).
- 2026-12-22 (5): MG → SAP gate, goods that come back (spec 42): a sale still a draft in SAP is replaced by what the customer kept, an added one gets a draft credit memo, one touched by a person is left alone and told. Needs the new mg-sales-gate.mjs on the office computer. Not yet run against the real SAP.
- 2026-12-22 (4): MG → SAP sales gate (spec 42) — MG receipts land in SAP as document drafts through the office program mg-sales-gate.mjs; Admin Bot /mgsotuv, off until ▶️ (needs MG_SAP_CARD_CODE). No VAT, products or payments from us. Not yet run against the real SAP.
- 2026-12-22 (3): MG opening stock (SAP quantities + BILLZ prices, /mgkirim 📥), clean-up script for MG's test data, one-item MG → SAP test script (scripts/mg-setup/).
- 2026-12-22 (2): SAP → MG goods coming in (spec 42) — receipts / transfers into the shops' warehouses become MG imports; Admin Bot /mgkirim, off until ▶️ (needs MG_SHOP_* + MG_SAP_WAREHOUSES and MG's opening stock). MG bc8131f reviewed.
- 2026-12-22: fix — kind `accounts` allowed by sap_gateway_snapshots' CHECK (first push got 500); selfcheck guards every pushed kind.
- 2026-12-21 (4): SAP gateway get_accounts (chart of accounts, no balances) + payments' accounts — to check MG's payment-type accounts; MG's own SAP sender reviewed (spec 42).
- 2026-12-21 (3): MG → SAP drafts (spec 42) — our own shop system's receipts → SAP A/R invoice / credit note drafts, read-only, nothing posted; Admin Bot /mgsap. SAP push back (no-admin zip, 92-day catch-up).
- 2026-12-21 (2): the plan's questions are asked with the daily report (answer added to it); MORNING_PICTURES=false — 08:00 briefs as text, no report table in the morning.
- 2026-12-21: work-focus questions from the Boss's 7-day plan (spec 41) — 3 a day, no monitoring, no KPI; Admin Bot /haftalik 🧪 trial to the owner / ▶️ / ⏸ (off until switched).
- 2026-12-02: OMAI roles on Admin Bot /xodimlar (🏬 OMAI); OMAI reads people via omai_feed.people() — no OMAI logins / web admin.
- 2026-11-12: daily reports — the right day for a report typed while a morning question waits, absence notes as explanation cards (⬜ Сабабли), ↩️ move a late report to today, the work AI never parrots; the report-outside-the-ask crash (since 26.10) fixed.

- 2026-11-13: task register F1 finished — checker manager, expected result, dependencies, escalation ladder + deputies, rework count, reminder gaps; helper and AI proof check built but off.
- 2026-11-20: night fixes — analyst tool / answer deadlines, 2 answers at once (memory), 1C 3 reads at once (429), Verifix licence pause.
- 2026-11-20: 1C chart and name catalogs kept 30 min; a names read past 20 s no longer costs the figures. Test questions: `docs/test-checklist-2026-11-20.md`.
- 2026-11-19: menus PULSE only (Director, Garmin manager — his team screens in words); brief without goals/tasks; the Boss's morning package after it: calendar, sales in detail, reports in full, everyone's actions (spec 37).
- 2026-11-19: Director menu trimmed to 7; the rest asked in words — the analyst opens the same screens (spec 36).
- 2026-11-18: fix — long task cards: buttons updated (Director's text above, card one message; old split cards fixed).
- 2026-11-18: holiday and birthday greetings (T-0052) from the duties sheet's two tabs, 08:00.
- 2026-11-18: AI checker reads task-proof files (Word, Excel, PDF, photos); waiting file proofs re-checked once.
- 2026-11-17: documenter for employees too — the work AI makes documents / charts / diagrams from what they wrote.
- 2026-11-17: AI documenter — analyst makes designed PDF / DOCX / XLSX, Vega-Lite charts, Graphviz diagrams (spec 34).
- 2026-11-17: fix — Telegram rich messages (lists/tables, no `text`) read as plain text; unreadable messages answered, not dropped.
- 2026-11-16: SAP history (F4) — receipts, transfers, goods receipts/issues, open SO lines from the gateway; daily stock picture ~400 days, movements 2 years; analyst views.
- 2026-11-16: AI checker — decides explanations, late reports, task proofs, deadline asks at once; Boss can undo (spec 33).
- 2026-11-14: fix — a task sent to several people closes per person (one accepted proof closed 11 others' copies).
- 2026-11-13: message budget (F5) — per-person daily counter; over 12, buttonless duty/task reminders wait for the next morning message.
