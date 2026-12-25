# 43. The Boss's own Claude reads the company's data (`POST /mcp`)

2026-12-24, the owner: the Boss made a dashboard (an artifact) in their own Claude account (plan Max) and wants it fed from our server:
«it needs to shows anything we have in our database. so his Claude has read only access that's it», «just write instructions and keys and i
will give it to him». Code: `integrations/api/claude_door.py`.

## How it is connected

* Address `https://mgmg-api-eeky.onrender.com/mcp`: a remote MCP server on mgmg-api (JSON-RPC over HTTP, stateless, plain JSON).
* Key `BOSS_CLAUDE_KEY`: **Render generates it** (`render.yaml`, `generateValue`). Copy it from Render → mgmg-api → Environment and give it to the
  Boss alone. No key = the address doesn't exist (404); a wrong one = 401. **To close the door: change the value in Render.**
* The Boss: Claude → Settings → Connectors → Add custom connector → the address, sign-in «API key» (`Authorization: Bearer`). One page for them:
  `docs/boss-claude/claude-ulash.pdf`; the message that makes their Claude wire the dashboard: `docs/boss-claude/topshiriq.txt`.
* The key goes into the connector's settings, never into the artifact or a chat. An artifact uses the connector of whoever looks at it, so a
  link opened by somebody else shows no figures.

## What it offers (19 tools, all read-only; `didox_documents` since 25.12, empty until Didox is connected)

| Tool | What |
| --- | --- |
| `tables` | every table and view with its columns, what it means, how to read the data; asked of the database, so a new table shows up by itself |
| `query` | one SELECT over any of them: JSON `{columns, rows, more}`, ≤ 1000 rows, 10 s |
| `dashboard` | ready figures: PULSE (sales by day, reports, attendance, tasks, people) and the five questions of `/sahifa` |
| `onec_balances`, `onec_turnovers`, `billz_sales`, `attendance`, `sap_records` … | the analyst's own tools (spec 19), live; without files, screens or buttons |

## Read only

1. No tool writes, and nothing here sends a message.
2. `sql_guard.validate(…, home=…)`: exactly one SELECT; functions from a list (JSON and calendars added to the analyst's); no system tables.
   The Telegram analyst's own rules are unchanged.
3. `db.fetch_analyst`: a READ ONLY transaction, always rolled back, a prepared statement, time and row limits.
4. The database role `mgmg_boss_claude` (end of `schema.sql`): SELECT and nothing else.

**Not given** (`PRIVATE`; not granted to the role either): `ai_chat_turns` and `pending_relays`, employees' talks with the work AI and messages
they decided not to send (the bot tells them these go to nobody), and `hub_links_used` (sign-in links).

**IT sees no figures** (07.10): `agent_actions` (agent `boss-claude`) and the log keep the tool's name, time and row count; never SQL, rows or text.
But whoever holds the key sees everything, and IT copies it once from Render: tell the Boss so.

**Where the data goes:** what Claude asks for is sent to Anthropic, outside Uzbekistan. The open decision about personal data (`docs/it-instruction-2026-10.md`)
covers this too.

## Protocol

Both of today's: `initialize` / `ping` (2025-11-25 and older) and 2026-07-28 (`server/discover`, the version in `_meta`, matching `Mcp-*` headers).
Tried 24.12 with the official Python clients 1.30.0 and 2.4.1 against a test database under a login without superuser rights, as on Render: 16 queries that
must work, 33 that must not. **Not yet tried from the Boss's Claude.**

## Adding things

A new table: nothing to do, add a line to `ABOUT`. A new tool of the analyst: add its name to `_LIVE` and `_TITLES`. Something private: `PRIVATE` and the two
lists at the end of `schema.sql` (selfcheck compares them).
