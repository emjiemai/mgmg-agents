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
| **Today** `/uz` | State of all platforms, what needs attention, what the system does next, figures from the system log |
| **Platforms** `/uz/platforms` | Every platform by group, with search and a status filter (`?filter=attention`) |
| **Connections** `/uz/map` | Sources → bridges → hub → products → people, as a diagram or a list |
| **Automations** `/uz/automations` | The day's scheduled jobs on a timeline, repeating jobs, weekly and monthly jobs |
| **Access** `/uz/access` | Who sees which system's data, and how access is granted and closed |
| **Settings** `/uz/settings` | Appearance, language, live-check configuration |

Click any platform to open its inspector: what it does, how it connects, its
live check and the platforms it talks to.

## How it is built

```
catalog/platforms.json   the platform catalog — one file, read by both halves
src/                     the server, in Rust (Axum + Tokio)
web/                     the pages, in Next.js, exported as static files
```

The **Rust server** is the whole backend: it runs the live checks, serves the
API, applies the optional sign-in, sets security headers and serves the pages.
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

Checks are read-only GETs to addresses from the environment, with a 4 s timeout,
a 64 KB answer limit and a 30 s cache. The Hub stores nothing and needs no keys
for other systems.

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
| `HUB_USERNAME`, `HUB_PASSWORD` | Optional HTTP Basic sign-in for the whole Hub (`/api/health` stays open). Set both or neither: the server will not start with only one |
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
| `GET /api/health` | `{ "status": "ok", "service": "emjiem-hub", "version": "…" }` |
