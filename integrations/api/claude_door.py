"""The Boss's own Claude reads the company's data here: a remote MCP server, ``POST /mcp`` (2026-12-24, spec 43).

The Boss builds a dashboard (an artifact) in their own Claude account and wants it fed from our server: «it needs to shows anything we
have in our database. so his Claude has read only access that's it». They add this address in Claude → Settings → Connectors, with a key.

**One key**, ``BOSS_CLAUDE_KEY``, made by Render (render.yaml) and copied by hand once. No key set = the address doesn't exist (404); a
wrong one = 401. Whoever has it sees the company's figures, so it is for the Boss alone; to close the door, change the key in Render.

**Read only, four times over:** no tool here writes; SQL must be one SELECT (``sql_guard``, wide rules); it runs in a READ ONLY transaction
that is always rolled back; as the database role ``mgmg_boss_claude``, which may SELECT and nothing else.

**Not in it** (``PRIVATE``): employees' own talks with the work AI and messages they decided not to send (the bot promises them that these go
to nobody), and the one-time sign-in links of the Hub.

IT sees no figures (the Director's order of 07.10): what is logged is the tool's name, its time and a row count; never SQL, data or an answer.

The protocol (JSON-RPC over HTTP, stateless, plain JSON answers) is spoken in both of today's ways: with ``initialize`` (2025-11-25 and
before), and the 2026-07-28 one, where every request carries its version in ``_meta`` and ``server/discover`` replaces the handshake.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from integrations.common.config import settings
from integrations.common.logging_setup import setup_logging

log = setup_logging("claude_door")
router = APIRouter()

AGENT = "boss-claude"
ROLE = "mgmg_boss_claude"
PRIVATE = frozenset({"ai_chat_turns", "pending_relays", "hub_links_used"})
SCHEMAS = ("analyst", "public", "mg_primus")   # a bare table name is looked for in this order
OLD = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
NEW = "2026-07-28"
META = "io.modelcontextprotocol/"
INFO = {"name": "mgmg", "title": "EMJIEM: компания маълумотлари", "version": "1.0.0"}
ROWS_MAX = 1000
CHARS_MAX = 100_000          # Claude takes about 150 000 in one answer
SQL_SECONDS = "10s"
WAIT_SECONDS = 60            # for a free slot
KEEP_SECONDS = 3600
_slots: dict[int, asyncio.Semaphore] = {}
_tables: dict[str, Any] = {"at": 0.0, "rows": None}

INSTRUCTIONS = """\
Read-only data of ЭМЖИЕМ (MGMG), Tashkent: GARMIN (watch shops), PRIMUS (laundry equipment, B2B), LONDRY (self-service laundries). \
Call `tables` first: it says what exists and what each thing means. `query` runs one SELECT. `dashboard` gives ready figures for a \
dashboard page. The other tools read 1C, BILLZ, Verifix and SAP. Nothing here can change anything. Say which source and which day a \
figure is from; never add so'm and dollars; if something isn't in the data, say so. The owner reads Uzbek in Cyrillic."""

NOTES = """\
HOW TO READ THIS DATA
- `query` takes one PostgreSQL SELECT (WITH and UNION are fine; no comments, no recursion, no functions of the server). At most 1000 rows
  come back, so aggregate in SQL. Times are stored in UTC: use (created_at AT TIME ZONE 'Asia/Tashkent')::date for a local day.
- For SAP use the analyst.* views: typed, one row per document or line, the latest push (about every 30 minutes; captured_at says when).
  The unit is in the column's name: _usd dollars, _som so'm, _doc the document's own currency. Never add them to each other.
  Windows: sales documents and lines 14 days, payments about 45 days, sales_month complete from 01.11.2026, stock history from 16.11.2026.
  In supplier balances a negative number means the company owes the supplier.
- Columns ending in _tiyin hold 1/100 of a so'm (or of a dollar, see the currency column): divide by 100.
- Two sources of sales: BILLZ is the shop's tills, SAP the books. The same Garmin sale can be in both: never add them.
- MG is the company's own till: mg_gate holds its receipts on the way to SAP (Garmin in public, Primus in mg_primus).
- 1C balances, BILLZ sales and attendance are not stored here: use onec_balances, onec_turnovers, billz_sales, attendance (live, slower).
- Names in SAP are written in different alphabets: name_key LIKE '%' || analyst.name_key('Хилтон') || '%' finds all of them.
"""

ABOUT = {
    "agent_actions": "what the bot did: every run and step with its time, status and duration",
    "ai_decisions": "what the AI checker decided about explanations, late reports and task proofs",
    "alerts": "warnings the bot raised", "announcements": "messages sent to everybody",
    "ar_aging_snapshots": "customers' open invoices by day (tiyin); v_ar_aging_latest = the newest day",
    "attendance_flexible": "people with a free schedule: never late or absent", "attendance_starts": "people's own start times",
    "billz_sap_checks": "shop receipts against SAP, by day", "cheques": "receipts the Director photographed, for accounting",
    "client_feedback": "customers' complaints: branch, text, state, who solved it and when",
    "conversation_turns": "questions asked to the analyst in Telegram and its answers",
    "crawl_items": "news and channel posts the lead search reads", "daily_briefs": "the Director's 08:00 briefs",
    "daily_reports": "employees' daily reports: status, text, when sent", "days_off": "holidays",
    "didox_documents": "e-invoices and acts exchanged through Didox (owner 1 = sent by us, 0 = received); analyst.didox_documents reads easier",
    "didox_state": "when Didox was last read; read_at empty = not connected yet",
    "duties": "the register of duties per person", "duty_tasks": "duties by day or week: done or not, plan and fact",
    "employees": "people of the bot: name, role, whether active", "excused_days": "days excused by a manager",
    "explanations": "why somebody was absent or sent no report", "garmin_competitor_offers": "other sellers' Garmin prices",
    "garmin_competitor_shops": "other shops that sell Garmin", "garmin_leads": "customers from the Garmin AI bot",
    "job_runs": "scheduled jobs: started and finished", "kpi_goals": "monthly goals per person", "kpi_ratings": "monthly ratings",
    "lead_assignments": "who was given which B2B lead, and the result", "lead_checkins": "the daily question about a lead and its answer",
    "leads": "B2B leads found by the Lead Agent", "mg_gate": "MG receipts on the way to SAP: body = the SAP document's lines, state 'landed' = it is there",
    "mg_gate_finish": "MG receipts: the real invoice and payment in SAP", "mg_stock_in": "SAP goods movements put into MG",
    "mg_price": "SAP prices and what they became in MG (Primus)", "monthly_plans": "sales plan by direction, dollars a month",
    "permission_requests": "requests for a payment or a permission", "sales_facts": "SAP sale lines by day, for plan and fact",
    "sap_gateway_snapshots": "SAP rows as they came (tool = kind of data, raw = the row); prefer analyst.*",
    "stock_history": "stock by item and warehouse, one picture a day", "stock_moves": "goods movements between warehouses and receipts",
    "task_events": "history of every task", "tasks": "tasks given by the Director: text, who, deadline, status, proof",
}
_LIVE = ("data_sources", "sap_receivables", "sap_records", "onec_balances", "onec_turnovers", "billz_sales", "attendance",
         "supplier_debt_compare", "didox_documents", "billz_sap_check", "old_stock", "garmin_stock_list", "garmin_sap", "garmin_data", "employee_report",
         "company_data")
_TITLES = {"data_sources": "Манбалар ҳолати", "sap_receivables": "Мижозлар қарзи (SAP)", "sap_records": "SAP ёзувлари",
           "onec_balances": "1C қолдиқлари", "onec_turnovers": "1C айланмаси", "billz_sales": "BILLZ савдоси", "attendance": "Давомат (Verifix)",
           "supplier_debt_compare": "Етказиб берувчилар қарзи: 1C ва SAP", "billz_sap_check": "BILLZ чеклари SAP'да",
           "didox_documents": "Didox ҳужжатлари (ЭСФ, актлар)", "old_stock": "Эски товарлар",
           "garmin_stock_list": "Garmin қолдиғи", "garmin_sap": "Garmin (SAP)", "garmin_data": "Garmin маълумотлари",
           "employee_report": "Ходим ҳисоботи", "company_data": "Компания маълумотлари"}
_DESCRIPTIONS = {  # these three offer files in Telegram; there are none here
    "supplier_debt_compare": "Supplier debt compared supplier by supplier: 1C against SAP. Both totals, how many agree or differ, and the "
                             "biggest differences. Reads 1C live, about 20 seconds.",
    "garmin_stock_list": "The whole Garmin stock: every product left, pieces per warehouse and in total (faulty goods left out).",
    "employee_report": "One employee's daily reports: the text, when it was sent, or that it wasn't. A date, or a period of up to 14 days."}


# ------------------------------------------------------------------------------------------------ the tools

def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_plain)


async def known() -> list[dict[str, Any]]:
    """Every table and view the role may read, with its columns: asked of the database itself, so a new table shows up by itself."""
    if _tables["rows"] is None or time.monotonic() - _tables["at"] > KEEP_SECONDS:
        from integrations.common.db import fetch_read_only

        _tables["rows"] = await fetch_read_only(
            """SELECT n.nspname AS schema, c.relname AS name, c.relkind = 'v' AS is_view, GREATEST(c.reltuples, 0)::bigint AS about_rows,
                      (SELECT json_agg(json_build_array(a.attname, format_type(a.atttypid, a.atttypmod)) ORDER BY a.attnum)
                       FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped) AS columns
               FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = ANY(%(schemas)s) AND c.relkind IN ('r', 'v') AND c.relname NOT LIKE 'pg\\_%%'
                 AND NOT c.relname = ANY(%(private)s) AND has_table_privilege(%(role)s, c.oid, 'SELECT')
               ORDER BY array_position(%(schemas)s, n.nspname::text), c.relname""",
            {"schemas": list(SCHEMAS), "private": sorted(PRIVATE), "role": ROLE})
        _tables["at"] = time.monotonic()
    return _tables["rows"]


async def tables(args: dict[str, Any]) -> tuple[str, int]:
    from integrations.org_bot.sql_catalog import CATALOG

    wanted = str(args.get("name") or "").strip().lower()
    rows = [r for r in await known() if not wanted or wanted in (r["name"], f"{r['schema']}.{r['name']}")]
    if wanted and not rows:
        raise Refused(f"No table «{wanted}». Call `tables` without a name for the list.")
    out = [] if wanted else [NOTES]
    for r in rows:
        about, meaning = ABOUT.get(r["name"], ""), {}
        if r["schema"] == "analyst" and r["name"] in CATALOG:
            _, about, described = CATALOG[r["name"]]
            meaning = dict(described)
        columns = ", ".join(f"{c} {t}" + (f" ({meaning[c]})" if meaning.get(c) else "") if wanted or meaning else c for c, t in r["columns"] or [])
        size = "" if r["is_view"] or not r["about_rows"] else f" [≈{r['about_rows']} rows]"
        out.append(f"{r['schema']}.{r['name']}{size}" + (f": {about}" if about else "") + f"\n  {columns}")
    return "\n".join(out), len(rows)


async def query(args: dict[str, Any]) -> tuple[str, int]:
    import psycopg

    from integrations.common.db import fetch_analyst
    from integrations.org_bot import sql_guard

    allowed = frozenset(f"{r['schema']}.{r['name']}" for r in await known())
    try:
        checked = sql_guard.validate(str(args.get("sql") or ""), allowed, home=SCHEMAS)
        names, rows, more = await fetch_analyst(checked.sql, ROLE, SQL_SECONDS, ROWS_MAX)
    except sql_guard.SqlRejected as exc:
        raise Refused(f"Not run: {exc}") from None
    except psycopg.errors.QueryCanceled:
        raise Refused(f"Not finished in {SQL_SECONDS}: ask for less, or aggregate in SQL.") from None
    except psycopg.Error as exc:
        diag = exc.diag
        raise Refused(f"PostgreSQL: {diag.message_primary or type(exc).__name__}" + (f" (hint: {diag.message_hint})" if diag.message_hint else "")) from None
    kept, size = [], 0
    for row in rows:
        line = _json(row)
        size += len(line) + 1
        if size > CHARS_MAX:
            more = True
            break
        kept.append(line)
    return f'{{"columns":{_json(names)},"rows":[{",".join(kept)}],"more":{_json(more)}}}', len(kept)


async def dashboard(args: dict[str, Any]) -> tuple[str, int]:
    from integrations.api import hub_feed
    from integrations.hub import questions
    from integrations.pulse import data

    days = args.get("days") if args.get("days") in data.RANGES else 30
    feed = await hub_feed.cached()
    overview, five = await asyncio.gather(data.overview(days, None), questions.build(feed))
    return _json({"days": days, "overview": overview, "questions": five}), 1


async def live(name: str, args: dict[str, Any]) -> tuple[str, int]:
    from integrations.org_bot import analyst

    text = await analyst.run_tool(name, {k: v for k, v in args.items() if k not in ("excel", "file")}, set(_LIVE))
    return text.replace(" — sent after your answer", " — in the Telegram bot").replace("The whole list as Excel: /qoldiq (or ask for the file).", "").rstrip(), 1


class Refused(Exception):
    """The answer is a reason, for Claude to act on."""


OWN = {"tables": tables, "query": query, "dashboard": dashboard}


def tool_list() -> list[dict[str, Any]]:
    from integrations.org_bot.analyst import TOOLS
    from integrations.pulse.data import RANGES

    def tool(name: str, title: str, about: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
        if required:
            schema["required"] = required
        return {"name": name, "title": title, "description": about, "inputSchema": schema,
                "annotations": {"title": title, "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}}

    out = [
        tool("tables", "Жадваллар рўйхати", "What data there is: every table and view with its columns, what it means, and how to read it. Call this "
             "first. With a name: that one table with its column types.", {"name": {"type": "string", "description": "one table, optional"}}, []),
        tool("query", "SQL сўров (фақат ўқиш)", 'Run one read-only PostgreSQL SELECT over any table from `tables`. The answer is JSON text: '
             '{"columns": [...], "rows": [[...], ...], "more": true if rows were cut}. At most 1000 rows and 10 seconds.',
             {"sql": {"type": "string", "description": "one SELECT"}}, ["sql"]),
        tool("dashboard", "Дашборд рақамлари", "Ready figures for a dashboard, as JSON text: overview = the company's PULSE (sales by day in so'm, reports, "
             "attendance, tasks, complaints, people's scores), questions = sales yesterday, debts, old stock, people, plan, each with its source and "
             "day. Kept for ten minutes.", {"days": {"type": "integer", "enum": list(RANGES), "description": "period, default 30"}}, []),
    ]
    offered = {t["function"]["name"]: t["function"] for t in TOOLS}
    for name in _LIVE:
        params = offered[name]["parameters"]
        out.append(tool(name, _TITLES[name], _DESCRIPTIONS.get(name, offered[name]["description"]),
                        {k: v for k, v in params["properties"].items() if k not in ("excel", "file")}, params["required"]))
    return out


async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """One tool call → MCP's result. Two at a time: the service has five database connections for everything."""
    from integrations.common.db import log_action

    started, status, count = time.monotonic(), "success", 0
    slot = _slots.setdefault(id(asyncio.get_running_loop()), asyncio.Semaphore(2))
    try:
        await asyncio.wait_for(slot.acquire(), WAIT_SECONDS)
        try:
            text, count = await (OWN[name](args) if name in OWN else live(name, args))
        finally:
            slot.release()
    except Refused as exc:
        text, status = str(exc), "skipped"
    except Exception as exc:  # noqa: BLE001 — Claude is told, the log keeps the kind of error only
        log.error("{} failed: {}", name, type(exc).__name__)
        text, status = f"{name} could not be read right now ({type(exc).__name__}). Try again in a minute.", "failed"
    if len(text) > CHARS_MAX + 2000:
        text, status = "The answer is too long: ask for fewer rows or columns.", "skipped"
    took = int((time.monotonic() - started) * 1000)
    log.info("{} {} in {} ms", name, status, took)
    await log_action(agent=AGENT, action=name, target_system="postgres" if name in OWN else "platforms", status=status, run_id=uuid.uuid4(),
                     mode="read", duration_ms=took, payload={"rows": count})
    return {"content": [{"type": "text", "text": text}], "isError": status != "success"}


# ------------------------------------------------------------------------------------------------ the protocol

class Bad(Exception):
    def __init__(self, code: int, message: str, status: int = 200, data: Any = None) -> None:
        super().__init__(message)
        self.code, self.status, self.data = code, status, data


def authorized(headers: Any) -> bool:
    """The key as Claude's form sends it: ``Authorization: Bearer <key>``, the bare key, or ``X-API-Key``."""
    expected = settings.boss_claude_key.get_secret_value().strip()
    given = (headers.get("authorization") or headers.get("x-api-key") or "").strip()
    if given[:7].lower() == "bearer ":
        given = given[7:].strip()
    return bool(expected and given) and secrets.compare_digest(given.encode(), expected.encode())


def _modern(message: dict[str, Any], headers: Any) -> bool:
    """True for a 2026-07-28 request; its rules are checked here."""
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    version = meta.get(META + "protocolVersion")
    if version is None:
        if headers.get("mcp-protocol-version") == NEW:
            raise Bad(-32602, "_meta with the protocol version is missing", 400)
        return False
    if version != NEW:
        raise Bad(-32022, "Unsupported protocol version", 400, {"supported": [NEW, *OLD], "requested": version})
    name = params.get("name") if message.get("method") == "tools/call" else None
    for header, value in (("mcp-protocol-version", version), ("mcp-method", message.get("method")), ("mcp-name", name)):
        if value is not None and headers.get(header) != value:
            raise Bad(-32020, f"The {header} header does not match the request", 400)
    if not isinstance(meta.get(META + "clientCapabilities"), dict):
        raise Bad(-32602, "_meta clientCapabilities is missing", 400)
    return True


async def handle(message: Any, headers: Any) -> dict[str, Any] | None:
    """One JSON-RPC message → its result; None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        raise Bad(-32600, "Invalid request", 400)
    if "id" not in message:
        return None
    method, params = message["method"], message.get("params") if isinstance(message.get("params"), dict) else {}
    modern = _modern(message, headers)
    done = {"resultType": "complete"} if modern else {}
    kept = {"ttlMs": 300_000, "cacheScope": "private"} if modern else {}
    if method == "server/discover" and modern:
        return {**done, **kept, "supportedVersions": [NEW, *OLD], "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS,
                "_meta": {META + "serverInfo": INFO}}
    if method == "initialize" and not modern:
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in OLD else OLD[0], "capabilities": {"tools": {}}, "serverInfo": INFO, "instructions": INSTRUCTIONS}
    if method == "ping" and not modern:
        return {}
    if method == "tools/list":
        return {**done, **kept, "tools": tool_list()}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments")
        if name not in OWN and name not in _LIVE:
            raise Bad(-32602, "Unknown tool")
        return {**done, **await call(name, args if isinstance(args, dict) else {})}
    raise Bad(-32601, "Method not found", 404 if modern else 200)


@router.post("/mcp")
async def mcp(request: Request) -> Response:
    if not settings.boss_claude_key.get_secret_value().strip():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    quiet = {"Cache-Control": "no-store"}
    if not authorized(request.headers):
        log.warning("a request without the right key was refused")
        return JSONResponse({"detail": "unauthorized"}, status_code=401, headers=quiet)
    message: Any = None
    try:
        body = await request.body()
        if len(body) > 200_000:
            raise Bad(-32600, "Request too large", 413)
        try:
            message = json.loads(body)
        except ValueError:
            raise Bad(-32700, "Not JSON", 400) from None
        result = await handle(message, request.headers)
    except Bad as exc:
        error = {"code": exc.code, "message": str(exc), **({"data": exc.data} if exc.data is not None else {})}
        return JSONResponse({"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None, "error": error},
                            status_code=exc.status, headers=quiet)
    if result is None:
        return Response(status_code=202, headers=quiet)
    return Response(_json({"jsonrpc": "2.0", "id": message["id"], "result": result}), media_type="application/json", headers=quiet)
