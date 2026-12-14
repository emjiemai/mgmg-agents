# EMJIEM Hub

One website that connects every platform the company runs — the MGMG Command
Center and its bots, PULSE, OMAI, AIPRO, the company systems (SAP Business One,
1C, Billz, Verifix), AI and data services, lead sources, Garmin and the office
computers — and shows what state each one is in and how they connect.

The interface follows Apple's Human Interface Guidelines: a sidebar split view on
large screens and a tab bar on phones, grouped inset lists, an inspector panel /
bottom sheet, a ⌘K search palette, light and dark appearance, reduced motion and
reduced transparency. Uzbek (Cyrillic) is the default language; English and
Russian are one tap away (`/uz/…`, `/en/…`, `/ru/…`). See [DESIGN.md](DESIGN.md) for the design system.

## Pages

| Page | What it shows |
|------|---------------|
| **Today** `/uz` | State of all platforms, what needs attention, what runs next and what already ran today (with its real time), each data source's last delivery, the 30-day activity chart with small charts of the bot's work, the errors of 7 days in plain words, the latest changes, the system's own record — live |
| **Platforms** `/uz/platforms` | Every platform by group, with search and a status filter (`?filter=attention`); the panel shows a source's or bot's 30-day chart |
| **Connections** `/uz/map` | Sources → bridges → hub → products → people, as a diagram or a list |
| **Automations** `/uz/automations` | The day's scheduled jobs on a timeline with today's evidence, the 30-day run history (a cell per day and job), repeating jobs with their last run, weekly and monthly jobs |
| **Access** `/uz/access` | Live counts (staff, on the bot, blocked it, data access, pending, refused), who sees which system's data, and how access is granted and closed |
| **Changes** `/uz/changes` | Every change from the README change log, the running version, the database's size and largest tables |
| **Settings** `/uz/settings` | Appearance, language, live-check configuration |
| **My page** `/uz/me` (14.12) | **Not part of the IT Hub** — a person's own window, opened from OPS Manager Bot's `/sahifa` link (no Hub password): «what matters today» with AI advice, their own day; the Director also the company board and the system, the Garmin manager his team. Content and who sees what come from mgmg-api (`GET /hub/me`), decided by role on every read |

Live parts need `MGMG_API_URL` + `HUB_FEED_SECRET`; without them the pages show the declared catalog and say the
live data is not connected. Counts, times and technical names only — no amounts, names or message text.

Click any platform to open its inspector: what it does, how it connects, its
live check and the platforms it talks to.

## How it is built

```
catalog/platforms.json   the platform catalog — one file, read by both halves
src/                     the server, in Rust (Axum + Tokio)
web/                     the pages, in Next.js, exported as static files
```

The **Rust server** is the whole backend: it runs the live checks, reads the
Command Center's live counts (`src/feed.rs`, mgmg-api `/hub/feed`), serves the
API, applies the optional sign-in, sets security headers and serves the pages.
The charts are plain SVG components (`web/src/components/charts/`), no library.
The pages are built into `web/out` and embedded in the binary, so a deploy is
one executable with no Node.js at run time.

## How status works

`catalog/platforms.json` declares each platform and its known state (as of its
`asOf` date). Live checks (`src/checks.rs`) then adjust it:

- A health check (`GET <url>/health`) can only make a state **worse**, never hide
  a declared problem.
- Authoritative checks decide both ways: OMAI's `/health` reports how fresh the
  SAP, 1C and Billz data is; vendor status pages report Render and GitHub.
- A check that cannot be read changes nothing.
- The live feed's data freshness (mgmg-api `/hub/feed`) decides both ways for a
  platform that has no check of its own — SAP, 1C, Billz, Verifix, AI, Telegram,
  Google Sheets, UZEX, the lead sources: data that stopped arriving is "no answer".

Checks are read-only GETs to addresses from the environment, with a 4 s timeout,
a 64 KB answer limit and a 30 s cache. The Hub stores nothing and needs no key
for another system besides the feed's own `HUB_FEED_SECRET`.

## Configuration

Every variable is optional. Set them in your host's environment (or export
them before `cargo run`).

| Variable | Purpose |
|----------|---------|
| `MGMG_API_URL` | MGMG API base URL — live check, PULSE and QR page links |
| `OMAI_API_URL` | OMAI API base URL — live check and SAP / 1C / Billz freshness |
| `AIPRO_API_URL` | AIPRO API base URL — live check |
| `OPS_BOT_USERNAME`, `ADMIN_BOT_USERNAME`, `OMAI_BOT_USERNAME` | Telegram bot usernames for "Open in Telegram" |
| `GARMIN_BOT_URL` | Garmin AI bot link |
| `HUB_PUBLIC_STATUS` | `off` skips the Render / GitHub status pages |
| `HUB_USERNAME`, `HUB_PASSWORD` | Optional HTTP Basic sign-in for the whole Hub (`/api/health` and the personal window — `/enter`, `/api/me`, `/me` pages and their static files — stay open). Set both or neither: the server will not start with only one |
| `HUB_FEED_SECRET` | Key for mgmg-api's `GET /hub/feed` (live counts, run history, errors, changes). With `MGMG_API_URL` set it turns the live blocks on; the pages read it through `/api/feed`, never the key. On Render it is copied from mgmg-api |
| `PORT`, `HOST` | Where the server listens (default `0.0.0.0:3000`). Hosts set `PORT` themselves |

## Develop

Rust 1.88 or newer, Node 20.9 or newer. Commands run from this folder (`dashboard/`).

Build the pages once, then run the server — it serves everything on
http://localhost:3000:

```bash
./build.sh
```

```bash
cargo run
```

To work on the pages with hot reload, run the server on port 3001 and the
Next.js dev server next to it (it sends `/api` calls to the Rust server):

```bash
PORT=3001 cargo run
```

```bash
cd web && npm run dev
```

Checks:

```bash
cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
```

```bash
cd web && npm run lint && npm run typecheck && npm test
```

## Deploy

The Hub is the **`emjiem-hub`** web service in the Command Center's Render Blueprint (`render.yaml` at the
repository root), next to `mgmg-api`: a Docker image built from this folder (`dashboard/Dockerfile`), health check
on `/api/health`, free plan. Push to `main` and Render rebuilds it — only when something under `dashboard/` changed
(its build filter); `mgmg-api` ignores `dashboard/`, so a change here never restarts the bots.

- **Sign-in** (HTTP Basic, the whole site except `/api/health`): user `emjiem`, password `HUB_PASSWORD`, which Render
  generated when it created the service — read or change it in *Render → emjiem-hub → Environment*. A Blueprint
  sync never regenerates it.
- **Set in Render, not in the repo** (*emjiem-hub → Environment*): `OMAI_API_URL`, `OPS_BOT_USERNAME`,
  `ADMIN_BOT_USERNAME`, `GARMIN_BOT_URL`, and `AIPRO_API_URL` once AIPRO is switched on. `MGMG_API_URL` and
  `OMAI_BOT_USERNAME` come from `render.yaml`.
- **Live data:** `HUB_FEED_SECRET` is generated by Render on `mgmg-api` and copied here by `render.yaml` on each
  Blueprint sync — nothing to fill in. If the live blocks say "not connected", check that both services have it.
- Free services sleep after about 15 minutes without visits; the next visit waits about a minute. The Starter plan
  keeps it awake.
- CI: `.github/workflows/dashboard.yml` runs the checks above and builds the Docker image (with the sign-in on) on
  every push that touches `dashboard/`.

### Anywhere that runs Docker

```bash
docker build -t emjiem-hub .
```

```bash
docker run -p 3000:3000 --env-file .env emjiem-hub
```

## API

| Route | Returns |
|-------|---------|
| `GET /api/status` | Live check results, resolved links, and which connectors are configured (never their values). `?fresh=1` skips the cache (at most once every 5 s) |
| `GET /api/platforms` | The catalog as JSON |
| `GET /api/feed` | mgmg-api's live feed (`/hub/feed`: sources, run history, activity, errors, work, people, database, changes — counts and times only), read with `HUB_FEED_SECRET`, cached a minute: `{ available, reason?, fetchedAt?, stale, feed? }`. `reason` names a failure (`not-configured`, `not-enabled`, `refused`, `timeout`, `unreachable`, `http-error`, `too-large`, `bad-answer`); the last good answer is kept 30 minutes with `stale: true` |
| `GET /enter?t=…` | A bot link: traded at mgmg-api (`POST /hub/session`, key `HUB_FEED_SECRET`) for a 12-hour session kept in an HttpOnly, Secure, SameSite=Lax cookie `hub_me`; then 303 to `/{lang}/me` (a refused link → `/{lang}/me?e=expired|inactive|unavailable`). Open — no Hub sign-in |
| `GET /api/me?days=7\|30\|90&lang=uz\|en\|ru` | The person's windows from mgmg-api (`GET /hub/me` with the session): 200; 401 `no-session` / `expired`; 403 `inactive` (the cookie is cleared); 502 `unavailable`. Open — the session is the key |
| `POST /api/me/logout` | 204, the cookie cleared |
| `GET /api/health` | `{ "status": "ok", "service": "emjiem-hub", "version": "…", "feed": "ok" }` — open (the host's health check), always 200. `feed` is one word about the live feed, never data: `ok`, `partial` (answered, but some sections failed on mgmg-api — the Today page names them), `not-configured`, `not-checked`, `checking` or the last failure's reason. The server fetches the feed once at start (again after 1, 2, 4, 8, 16 minutes while it fails) |
