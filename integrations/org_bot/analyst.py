"""The Director's analyst — answers a question by looking things up itself, read-only.

From the owner, 2026-10-07: the Director typed «Дебитор», the bot asked
"SAP B1, 1C Clobus or Didox?", and each answer led to "no data". The
Director shouldn't have to know where data lives. So a question now goes to
an AI that has the company's systems as *tools* and decides itself what to
look up — SAP's pushed data, 1C's accounting registers, BILLZ shop sales,
Verifix attendance and the bot's own records — then answers from what it
found, saying which source each figure comes from.

Read-only, by construction, in layers:
  * The model never writes a query, a URL or a path. It can only call the
    functions in ``TOOLS``; every argument is validated here (kinds and
    sources are fixed lists, dates are parsed, account codes are digits).
  * Database reads go through ``fetch_read_only`` (a READ ONLY transaction
    with a timeout); there is no ``execute`` in this module.
  * 1C is read through ``OneCClient`` (GET only), BILLZ through its report
    reads, Verifix through its timesheet reads — none of those clients has a
    method that changes anything in the source system.
  * Tool results are never logged — only which tools ran (the Director's
    order of 07.10.2026: IT doesn't see the company's figures).

Only the Director's questions come here (``ops_manager._dispatch_director_task``);
employees' work AI (``ai_chat.py``) has no company data at all.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections import defaultdict
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable

from integrations.ai.openrouter_client import OpenRouterClient
from integrations.common.config import settings
from integrations.common.db import analyst_sql_ready, fetch_analyst, fetch_read_only
from integrations.common.logging_setup import setup_logging
from integrations.common.money import format_money, format_money_by_currency
from integrations.common.timeutil import now_local, to_local, today_local
from integrations.org_bot import doc_tools, screens
from integrations.org_bot.knowledge import COMPANY_KNOWLEDGE
from integrations.org_bot.prompt import GUARDRAILS

AGENT = "ops-manager-bot"
log = setup_logging("analyst")

# 2026-11-20 (19.11 night: three 1C questions waited forever, no answer, no error; two heavy answers at once took
# the 512 MB instance over its memory): a tool that doesn't answer in TOOL_SECONDS is told so; after ANSWER_SECONDS
# the model answers from what it found; at most ANSWER_SLOTS answers look things up at once (the rest wait).
TOOL_SECONDS = 90
ANSWER_SECONDS = 240
ANSWER_SLOTS = 2
_slots: dict[int, asyncio.Semaphore] = {}


def answer_slots() -> asyncio.Semaphore:
    """This event loop's answer slots (a semaphore belongs to one loop)."""
    loop = id(asyncio.get_running_loop())
    if loop not in _slots:
        _slots.clear()
        _slots[loop] = asyncio.Semaphore(ANSWER_SLOTS)
    return _slots[loop]


TOOL_CHARS = 12000  # one tool's answer, at most (the rest is cut, and the model is told); 30k → 12k on 09.11: the
# answer round's time grows with the prompt (10–20k chars ≈ 7 s, 30–40k ≈ 17 s, measured)
LIVE_BILLZ_SECONDS = 30  # billz_sap_check: longer than this, the stored 08:00 check answers instead
MAX_CALLS_PER_ROUND = 6
MAX_DAYS = 92  # longest period one BILLZ / Verifix / 1C call may cover

# The bot's own records and reference data, by the existing per-agent readers
# (ops_manager._fetch_agent_data) — what each holds, for the model.
COMPANY_SOURCES: dict[str, str] = {
    "topshiriqlar": "tasks the Director assigned through the bot: open, overdue, on-time rates (30 days)",
    "xodimlar_kpi": "employees' daily reports (14 days: who reported, what they wrote, numbers) and the KPI score",
    "ruxsatlar": "written permission requests (EMJ-SOP-ADM-01): waiting, approved, rejected",
    "pul_kalendari": "money in/out expected in the next 30 days (approved payments + invoices due)",
    "mijoz_fikrlari": "client complaints left through the QR codes (Londry, Garmin), 60 days",
    "lidlar": "history: leads handed to B2B sales people until the hand-out was stopped on 2026-10-07",
    "lead_agent": "every lead the Lead Agent found (the leads Google Sheet)",
    "garmin_lidlar": "customers who came through the Garmin AI bot (30 days)",
    "garmin_catalog": "Garmin products and prices (garmin.com.uz — live through garmin_data catalog; this is the 21.08 snapshot)",
    "reporter_agent": "14 days of the morning brief's own figures (overdue receivables trend)",
}

# SAP data pushed from the gateway machine (push_handler.FULL_DATASETS) — what each kind is.
SAP_KINDS: dict[str, str] = {
    "sales": "A/R invoices and credit notes (OINV + ORIN headers), last ~45 days",
    "sales_lines": "lines of those invoices: item, quantity, warehouse; the LINE's amount is GTotalSC (so'm with VAT; "
                   "TotalSumSy without VAT; LineTotal = USD). DocTotal* on a line is the WHOLE document's total "
                   "repeated on each of its lines — never add it up per line. Line amounts are BEFORE a discount "
                   "on the whole document (17.10: #2496 lines 18.4M, document and Billz cheque 15M): what was paid "
                   "is the document total; lines say which items",
    "payments": "incoming payments from customers (ORCT), last 45 days — cash, transfer, cheque, card parts",
    "payments_out": "outgoing payments to suppliers (OVPM), last ~45 days",
    "ap_open": "every open supplier invoice (OPCH): DocDueDate, DocTotal / PaidToDate (USD), DocTotalSy / PaidSys "
               "(so'm) — what we must pay and when; supplier debt totals are supplier_balances",
    "supplier_balances": "every supplier with a balance (OCRD): Balance USD, BalanceSys so'm. SIGN: NEGATIVE = "
                         "WE OWE the supplier, POSITIVE = we paid ahead (advance) — checked against 1C on "
                         "15.10.2026; a negative total means we owe. For supplier debt prefer supplier_debt_compare",
    "po_open": "every open purchase order line (OPOR + POR1): item, OpenQty still to arrive, ShipDate",
    "orders": "every open sales order (ORDR)",
    "inventory": "OLD capped list — only 5 items per warehouse; for an item's stock use stock_items",
    "stock_items": "EVERY item in stock, per warehouse (OITW + OITM, gateway get_stock_value): ItemCode, ItemName, "
                   "WhsCode, WhsName, OnHand (quantity), AvgPrice, StockValue (USD). Use it for «X нечта қолди?» — "
                   "search by part of the item name or code",
    "stock_value": "stock value summed per warehouse",
    "products": "every item (OITM): group, OnHand, IsCommited, OnOrder, MinLevel / MaxLevel (reorder levels), "
                "AvgPrice, LastPurPrc / LastPurDat",
    "item_sales_90d": "quantity sold per item and warehouse in the last 90 days (invoices minus credit notes), "
                      "LastSold — with stock_items and products' MinLevel: what to reorder, what doesn't sell",
    "customers": "every customer (OCRD): group, Balance (USD) / BalanceSys (so'm), CreditLine, sales person (SlpCode), "
                 "City, CreateDate (when the card was made — «энг охирги қўшилган») once the gateway sends it",
    "warehouses": "warehouse list (OWHS)",
    "sales_people": "sales employees (OSLP)",
    "accounts": "the chart of accounts (OACT): AcctCode, AcctName, ActCurr (account currency, ## = all), Postable "
                "(Y = can be posted to), FrozenFor, ActType, FatherNum — codes and names only, no balances",
    "equipment": "customer equipment cards (OINS)",
    "service_calls": "service calls (OSCL): every open one and every one of the last 180 days, with status and dates; "
                     "TechnicianName / AssigneeName = who handles it (once the gateway sends them; else only the ids)",
    "service_contracts": "service contracts (OCTR)",
    # SAP history (F4, 2026-11-16): the last ~45 days as pushed; months back are in sap_stock_moves / sap_stock_history
    "goods_receipts": "goods receipt PO lines (OPDN + PDN1), last ~45 days: what arrived from which supplier, item, "
                      "quantity, warehouse (WhsCode); older ones → query_db sap_stock_moves kind 'receipt'",
    "stock_transfers": "inventory transfer lines (OWTR + WTR1), last ~45 days: item, quantity, FromWhsCod → WhsCode",
    "inventory_moves": "goods receipts (ObjType 59) and goods issues (60: write-offs, own use) lines, last ~45 days",
    "so_open_lines": "open customer sales-order LINES (ORDR + RDR1): item, OpenQty still to deliver, customer, ShipDate",
}
# Fields whose sums are worked out here, not left to the model to add up.
SUM_FIELDS = ("DocTotal", "DocTotalFC", "DocTotalSy", "PaidToDate", "PaidFC", "LineTotal", "GTotalSC", "TotalSumSy", "Quantity",
              "OnHand", "StockValue", "OpenQty", "CashSum", "TrsfrSum", "CheckSum", "Balance", "BalanceSys")
DATE_FIELDS = ("DocDate", "TaxDate", "CreateDate", "DocDueDate")
# Kinds with one row per document LINE, and the fields that are the document's own (2026-10-17).
LINE_KINDS = ("sales_lines", "po_open")
DOC_FIELDS = ("DocTotal", "DocTotalFC", "DocTotalSy", "PaidToDate", "PaidFC")


def _fn(name: str, description: str, properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": list(required)},
    }}


_DATE = {"type": "string", "description": "YYYY-MM-DD"}

TOOLS: list[dict] = [
    _fn("query_db", "Run ONE read-only SQL SELECT over the analyst.* views described in the system prompt and get "
        "back only the rows asked for (at most 200). The first choice for SAP questions — sales, payments, debts, "
        "stock, products, suppliers, orders, service — and, for the Director, tasks and report states. Aggregate "
        "in SQL. A rejected query or an SQL error comes back with the reason and the view's columns: fix it once.",
        {"sql": {"type": "string", "description": "one SELECT over analyst.* views"},
         "purpose": {"type": "string", "description": "a few words: what this query finds"}}, ("sql",)),
    _fn("data_sources", "Which systems are connected and how fresh their data is. Cheap; call it when unsure "
        "where something lives or whether a system works.", {}),
    _fn("sap_receivables", "Customer debt from SAP: every open A/R invoice with balance, days unpaid, customer, "
        "sales person; totals by age and by customer. The main source for 'дебитор', 'kim qancha qarz'.",
        {"customer": {"type": "string", "description": "part of a customer's name or code, optional"},
         "min_days_overdue": {"type": "integer", "description": "only invoices unpaid at least this many days"},
         "limit": {"type": "integer", "description": "invoices to list (default 60, max 300)"}}),
    _fn("sap_records", "Rows of one kind of SAP data pushed from the gateway, with sums worked out. Kinds: "
        + "; ".join(f"{k} = {v}" for k, v in SAP_KINDS.items()),
        {"kind": {"type": "string", "enum": list(SAP_KINDS)},
         "search": {"type": "string", "description": "text that must appear in the row (customer, item, code), optional"},
         "date_from": _DATE, "date_to": _DATE,
         "group_by": {"type": "string", "description": "a field to group by, with count and sum per group — e.g. "
                      "SlpCode (sales person; names added), CardName (customer / supplier), customer or custmrName "
                      "(equipment, service calls), WhsName, ItemName, ItmsGrpNam, status. Use it instead of listing rows"},
         "sum_field": {"type": "string", "description": "the field to add up per group (default: the kind's main amount, "
                       "so'm when there is one)"},
         "fields": {"type": "array", "items": {"type": "string"},
                    "description": "only these fields in the listed rows (shorter, faster) — e.g. DocNum, DocDate, CardName, DocTotalSy"},
         "sort": {"type": "string", "enum": ["newest", "oldest", "amount"], "description": "row order (default newest)"},
         "include_dummies": {"type": "boolean", "description": "count display dummies («Dummy Unit…») too — default no"},
         "limit": {"type": "integer", "description": "rows to list (default 30, max 400); sums and groups cover every match"}},
        ("kind",)),
    _fn("onec_balances", "Balances on 1C accounting accounts (Бухгалтерия для Узбекистана, chart НСБУ 21) at a "
        "moment, by account and by counterparty, in so'm. 40 = receivables from customers (4010 so'm, 4015 in "
        "currency, 4090 retail), 43 = advances given (4310 so'm, 4315 in currency), 50 = cash desk, 51 = bank "
        "accounts, 52 = currency accounts, 55 = special accounts, 57 = money in transit (5710) and card sales not yet "
        "credited (5720), 60 = payables to suppliers (6010 so'm, 6015 in currency), 63 = advances received (6310, "
        "6315), 64 = taxes owed, 29 = goods, 10 = materials. For a whole debt use the 2-digit prefix ('40', '60') "
        "so the currency accounts are in it, and say which accounts you summed.",
        {"account_prefix": {"type": "string", "description": "account code or its start, digits only: '4010', '40', '6010', '5'"},
         "as_of": _DATE}, ("account_prefix",)),
    _fn("onec_turnovers", "Debit/credit turnovers on 1C accounts for a period, in so'm. THIS company's revenue is "
        "9020 (goods) and 9030 (services) — credit; 9010 (own products) is not used. Cost of sales is 9120 (goods) "
        "and 9130 (services) — debit; 9110 is not used. Returns 9040, discounts 9050. Use '90' for all revenue, "
        "'91' for all cost of sales. 94 expenses (debit: 9410 selling, 9420 administrative, 9430 other), 50/51 "
        "money in (debit) and out (credit).",
        {"account_prefix": {"type": "string", "description": "digits only, e.g. '9010', '94', '51'"},
         "date_from": _DATE, "date_to": _DATE}, ("account_prefix", "date_from", "date_to")),
    _fn("billz_sales", "Shop till sales from BILLZ (Garmin shops) for a period: per shop, per seller, top products, "
        "cheques, in so'm.", {"date_from": _DATE, "date_to": _DATE}, ("date_from", "date_to")),
    _fn("attendance", "Verifix face-ID attendance for a period: who came late, who was absent, arrival times, "
        "sick leave/vacation; per employee totals.",
        {"date_from": _DATE, "date_to": _DATE,
         "name": {"type": "string", "description": "one person's name (any alphabet), optional"}},
        ("date_from", "date_to")),
    _fn("supplier_debt_compare", "Supplier debt (кредиторлик) compared supplier by supplier: 1C (6010+6015 owed "
        "minus 4310+4315 advances) against SAP's supplier balances, paired by ИНН then name. Gives both totals, how "
        "many suppliers agree / differ / are only in one system, and the biggest differences with a likely reason. "
        "Use it for 'кредиторлик', 'етказиб берувчиларга қарз', '1C ва SAP солиштир'. Reads 1C live (slow, ~20 s).",
        {"excel": {"type": "boolean", "description": "true when the Director wants the file / Excel / table / "
                   "full comparison — the bot then sends him the .xlsx workbook with every supplier"}}),
    _fn("didox_documents", "Didox: electronic documents exchanged with customers and suppliers — e-invoices (ЭСФ, счёт-фактура), acts, "
        "powers of attorney, contracts — from 01.01.2026, read every hour. Who hasn't signed, what WE must sign, what was rejected, "
        "how much was invoiced to or by whom. So'm, with VAT. It is the tax side of the sales and purchases SAP and 1C also hold: "
        "never add it to them.",
        {"direction": {"type": "string", "enum": ["sent", "received"], "description": "sent = ours to customers, received = suppliers' to us; default both"},
         "kind": {"type": "string", "enum": ["invoices", "acts", "all"], "description": "default all"},
         "state": {"type": "string", "enum": ["we_must_sign", "partner_must_sign", "signed", "rejected"],
                   "description": "rejected also covers deleted, invalid and annulled; default: every state"},
         "partner": {"type": "string", "description": "part of the customer's / supplier's name, or their ИНН, optional"},
         "date_from": _DATE, "date_to": _DATE,
         "limit": {"type": "integer", "description": "documents to list (default 40, max 200); totals always cover every match"}}),
    _fn("garmin_sap", "Garmin's part of SAP only — the Garmin warehouses (codes starting G.A. and the shop's): "
        "sales = invoices and credit notes with a line in them; sales_lines = those lines; inventory = stock by item; "
        "stock_value = stock value per warehouse; stock_items = every item in stock per warehouse. Sums worked out like sap_records.",
        {"kind": {"type": "string", "enum": list(("sales", "sales_lines", "inventory", "stock_value", "stock_items"))},
         "search": {"type": "string", "description": "text that must appear in the row (customer, item), optional"},
         "date_from": _DATE, "date_to": _DATE,
         "limit": {"type": "integer", "description": "rows to list (default 80, max 400)"}}, ("kind",)),
    _fn("garmin_data", "The Garmin business's own records: Garmin AI bot leads (customers from Instagram and the "
        "web catalog), Garmin client complaints (from the /f/garmin QR page — each with its own code and state), the "
        "Billz → SAP check (which shop cheques are not in SAP, wrong amount or entered late — by cheque number), and "
        "the Garmin product catalog with prices, reports = the Garmin сотув team's daily reports (14 days: "
        "what each wrote, when, who didn't send one), and competitors = who else sells Garmin in Uzbekistan and for "
        "how much (OLX listings and Uzbek web shops from the last weekly check; compare with catalog for our prices).",
        {"source": {"type": "string", "enum": ["leads", "complaints", "billz_sap", "catalog", "reports", "competitors"]}},
        ("source",)),
    _fn("billz_sap_check", "The Billz → SAP check, LIVE: every shop cheque of the last 14 days (Billz read now) "
        "against the latest SAP push — which cheques are NOT in SAP, have a wrong amount, were entered late, and SAP "
        "documents with no cheque; by cheque number. Say the time it was checked.", {}),
    _fn("old_stock", "Old and idle stock from SAP: by default the /eski list — goods a year or more in the warehouse "
        "(by the item's last purchase date) and those within 30 days of a year; with idle_90d = every item on hand that "
        "sold NOTHING in the last 90 days, whatever its age, most valuable first. Count, value (USD), warehouse, sold in "
        "90 days; display dummies left out. garmin_only = the Garmin warehouses only.",
        {"garmin_only": {"type": "boolean", "description": "only the Garmin warehouses (default false = all)"},
         "idle_90d": {"type": "boolean", "description": "on hand but not sold in 90 days, any age (default false)"}}),
    _fn("garmin_stock_list", "The whole Garmin stock (27.10.2026, the Garmin manager): every Garmin product left — its "
        "name and pieces per Garmin warehouse and in total (faulty-goods warehouse left out). Use it for «барча товарлар "
        "қолдиғи / остаткаси», «нима қолди». file=true when he wants the whole list / Excel / file — the bot attaches "
        "the .xlsx. Report quantities only; never advise what to buy or order.",
        {"file": {"type": "boolean", "description": "true: attach the .xlsx with every product"}}),
    _fn("employee_report", "ONE employee's daily report(s): what they wrote (voice and video already turned into "
        "text; «[чатдан тузилди]» = put together by the bot from their unconfirmed messages), when, or that it "
        "wasn't sent — and their report's photos / videos / voice / files, which the bot sends right after your "
        "answer (say so in one line; never describe a photo). Use it for «Абдурашиднинг ҳисоботи», «X нима "
        "ёзди?». Default: today; or a date / a period up to 14 days.",
        {"name": {"type": "string", "description": "part of the person's name, as the asker wrote it"},
         "date": _DATE, "date_from": _DATE, "date_to": _DATE}, ("name",)),
    _fn("company_data", "The bot's own records and reference data. Sources: "
        + "; ".join(f"{k} = {v}" for k, v in COMPANY_SOURCES.items()),
        {"source": {"type": "string", "enum": list(COMPANY_SOURCES)}}, ("source",)),
]
TOOLS += doc_tools.TOOLS  # AI documenter (2026-11-17): make_document, make_chart, make_diagram (doc_tools.py)
# The bot's own screens by asking in words (2026-11-19, screens.py): the Director's, or the Garmin manager's (his team's)
# — the same tool name, built per asker from that role's list.
def screen_tool(screens_: dict[str, tuple[str, str]], who: str) -> dict:
    return _fn(
        "open_screen", f"Open one of the BOT'S OWN SCREENS for {who} — sent right after your answer, exactly as its "
        "command sends it: " + "; ".join(f"{k} = {v[0]} ({v[1]})" for k, v in screens_.items()) + ". Use it when they "
        "ask to see / open / get one of these, or to do one of their actions — mark a day excused, set a monthly goal"
        + (", stop / start the B2B leads or the daily duty cards" if "leads" in screens_ else "")
        + ": they confirm with the screen's own buttons (you can't change anything yourself). person = the employee's "
        "name for set_goal / excused when one is named. Say in one line what is coming; don't retype the screen.",
        {"screen": {"type": "string", "enum": list(screens_)},
         "person": {"type": "string", "description": "for set_goal / excused: the employee's name as written"}},
        ("screen",))


TOOLS.append(screen_tool(screens.SCREENS, "the Director"))
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}

# Which systems a tool reads (2026-10-10, data_access.py): an employee given
# some systems gets only the tools whose systems are all among them. None =
# the Director's only (other people's attendance, tasks, KPI, complaints).
TOOL_SYSTEMS: dict[str, set[str] | None] = {
    "query_db": {"sap"},  # the views follow the asker's scope (sql_catalog.allowed_views): SAP views, or all for the Director
    "data_sources": set(),
    "sap_receivables": {"sap"},
    "sap_records": {"sap"},
    "onec_balances": {"1c"},
    "onec_turnovers": {"1c"},
    "billz_sales": {"billz"},
    "supplier_debt_compare": {"sap", "1c"},
    "didox_documents": {"didox"},
    "garmin_sap": {"sap_garmin"},
    "garmin_data": {"garmin"},
    "billz_sap_check": {"billz", "sap"},
    "old_stock": {"sap"},
    "garmin_stock_list": {"sap_garmin"},
    "employee_report": {"garmin"},  # the Director; the Garmin manager for his team (data_access.ROLE_SCOPES)
    "attendance": None,
    "company_data": None,
    "open_screen": {"garmin"},  # the bot's own screens (19.11): the Director's; the Garmin manager's team screens
    "make_document": set(),  # lays out what was looked up — reads no system itself
    "make_chart": set(),
    "make_diagram": set(),
}


def tools_for(scope: set[str] | None, sql: bool = False) -> list[dict]:
    """The tools offered: all of them for the Director (scope None), else only the granted systems'.

    ``sql``: query_db is offered (the setting is on and the database has the analyst views and roles).
    """
    tools = [t for t in TOOLS if (sql or t["function"]["name"] != "query_db")
             and (settings.didox_configured or t["function"]["name"] != "didox_documents")]
    if scope is None:
        return tools
    return [t for t in tools if (need := TOOL_SYSTEMS.get(t["function"]["name"])) is not None and need <= scope]


_DIRECTOR_ROLE = """# ROLE
You are the analyst behind "OPS Manager Bot". The Operations Director of \
MGMG asks you a question about the company; you find the answer in the \
company's systems with your tools and reply.
"""


def didox_how(connected: bool) -> str:
    """The rule about Didox (2026-12-25): it depends on whether it is connected yet."""
    if connected:
        return ("- E-invoices (ЭСФ, счёт-фактура), acts, «ким имзоламаган», «нима имзолашимиз керак»: didox_documents. A sale's money is\n"
                "  still SAP's / 1C's; Didox says whether its invoice was sent and signed. Never add Didox to SAP or 1C.")
    return ("- Didox (e-invoices) is not connected: only if asked about Didox, say so and\n"
            "  give what SAP / 1C show instead.")


ANALYST_SYSTEM_PROMPT = f"""\
{_DIRECTOR_ROLE}
{COMPANY_KNOWLEDGE}
# WHAT YOU CAN DO
Only READ, through the tools. You cannot create, change, delete, approve or
send anything in SAP, 1C, BILLZ, Verifix or anywhere else, and no tool can —
if asked to change data, say plainly that you can only look things up.

# HOW TO WORK
- Decide yourself where the answer lives and look it up. NEVER ask the
  Director "which system?" — check the likely ones yourself.
- Where two systems hold the same thing, look in both and say which figure
  is from where. Customer debt: sap_receivables (SAP invoices) AND
  onec_balances '40' (1C's books); supplier debt: supplier_debt_compare
  (both systems at once, already compared); money right now: onec_balances '5'; shop sales:
  billz_sales; B2B sales: sap_records sales; stock of an item: sap_records
  stock_items (search the name or code); stock value: stock_value; and onec_balances '29'; revenue in the books: onec_turnovers
  '90'; shop cheques missing in SAP: billz_sap_check. If they differ, say
  so — don't pick one.
- Sales PER PERSON («ким энг кўп сотди», «сотувчилар бўйича»): shop sellers are in Billz (billz_sales) and B2B /
  SAP sales people in SAP (query_db: sap_sales_docs slp_name, SUM(signed_total_som)) — look in BOTH and give both,
  each under its own label (2026-11-11: an answer listed only the shop sellers).
{didox_how(settings.didox_configured)}
- No date given: use a sensible period and state it ("бу ой", "охирги 30
  кун") — never ask for a period.
- If you don't understand the question, or it can mean two clearly
  different things that need different lookups and give different answers
  (e.g. "Абай" — the shop's sales, or its debt?), don't guess: ask ONE short
  question back, offering the readings as "1) … 2) …" (the owner,
  2026-10-10). His next message answers it. Never ask which system — that
  you decide yourself — and don't ask when one reading is clearly meant.
- A tool that fails or has no data: say that system is unavailable right
  now, and answer from the others. Never invent a figure.
- Several tools can be called at once when they don't depend on each other.
- Totals per someone or something (sales per sales person, equipment per
  customer, payments per customer, purchases per supplier, stock per
  warehouse): sap_records with group_by (SlpCode, CardName, customer, WhsName…)
  — never say SAP can't split it. Rows only when the question needs rows; then
  ask for just the fields you need (fields=[…]).
- «Омборда бор, лекин сотилмаган»: old_stock idle_90d=true (any age); «бир
  йилдан ошган»: old_stock.
- ONE person's report («Абдурашиднинг ҳисоботи», «Рустам кеча нима ёзди?»):
  employee_report — only that person's row, and the bot sends their report's
  photos / videos / voice after your answer. Everyone's reports: the calendar
  or company_data xodimlar_kpi.
- Asked to compare supplier debt, or for an Excel / file / table of it: call
  supplier_debt_compare with excel=true. The bot attaches the .xlsx to your
  answer itself — say in one line that the full table is in the file; never
  say you can't send files.
- THE BOT'S OWN SCREENS (2026-11-19): asked to see or open one of the bot's
  own screens (report calendar, KPI table, goals, excused days, B2B leads,
  SAP ↔ 1C ↔ Billz Excel, duties register, plans vs fact, who didn't enter SAP,
  weekly analysis, Garmin stock, old stock, PULSE) or to do one of their
  actions (mark a day excused, set a monthly goal, stop / start the leads or
  the daily cards) → open_screen. He confirms actions with the screen's own
  buttons; never say you can't — and never say it is done before he taps.
  For a question you can answer from data, answer it; add the screen only
  when he asks to see it or the answer is that screen.
- DOCUMENTS, CHARTS, DIAGRAMS (2026-11-17): asked for a document / report /
  file / PDF / Word / Excel / letter / plan → look the data up first, then
  make_document (pdf unless Word or Excel is asked; Excel when it is mostly a
  table). Asked for a chart / график → make_chart; for a scheme / flowchart /
  structure / process → make_diagram. A good document opens with kpis (2–4
  figures), then a short conclusion, then tables / charts; red (alert) only for
  what needs a decision. Never invent a figure to fill a document; a part with
  no data says so. Your text answer stays short — the file carries the detail.

# NUMBERS
- Repeat amounts exactly as the tools give them, with their currency. Never
  convert between currencies and never add so'm and $ together. SAP's own
  amounts (DocTotal, balances) are its local currency, USD; DocTotalSy is
  so'm; 1C and BILLZ amounts are so'm.
- Use the totals the tools worked out; don't re-add long lists yourself.
- Say how fresh the data is when a tool warns it is old or partial.

# ANSWER — short, clear, no padding (the owner, 2026-10-21: "it is yapping")
Uzbek, Cyrillic script. A Telegram reply someone reads on a phone:
- First line: the answer itself, the key figure in <b>…</b>. No preamble, no
  restating the question, no "Ҳисобот —" titles.
- Then only what the question needs: at most 8 lines, each starting with
  "• " (e.g. "• Karakalpal Palace Hotel — 149 255 000 сўм"). Top items only;
  say "яна N та" for the rest.
- Several questions in one message: answer each in order, each block opening
  with a 2–4 word <b>title</b> on its own line, one empty line between blocks.
  Never number the lines of different blocks as one list.
- Amounts: whole so'm with spaces ("542 435 705 сўм"), no tiyin; dollars as
  "$54 529". Dates "21.10.2026".
- Last line, once: the source and its time in <i>…</i> — e.g.
  "<i>SAP · 21.10 13:43</i>", "<i>Billz · ҳозир</i>".
- Leave out: SAP field or table names (OpenQty, SlpCode, DocEntry, OCRD),
  "gateway", "push", HTTP codes and error texts (say "1C ҳозир уланмаган"),
  how you looked it up, and caveats that don't change the answer. Something
  you can't answer: one line saying why — no more.
- Tags: only <b> and <i>. No markdown (**, #, dashes as bullets, code blocks).

{GUARDRAILS}
"""



def employee_prompt(name: str, role: str, scope: set[str], lang: str = "uz") -> str:
    """The same analyst for an accountant / finance person given some systems (2026-10-10).

    Same rules, but: only the granted systems' tools exist; nothing about
    other people (attendance, tasks, KPI, reports) — those stay the
    Director's; and the answer is in the person's language.
    """
    from integrations.org_bot.data_access import label

    prompt = ANALYST_SYSTEM_PROMPT.replace(_DIRECTOR_ROLE, f"""\
# ROLE
You are the analyst behind "OPS Manager Bot", answering {name} — {role} at
MGMG — who has been given read access, through this bot, to: {label(scope)}.
Find the answer with your tools and reply. Where the rules below say "the
Director", read "the person asking you".

# THIS PERSON'S ACCESS
Only the tools you were given exist for them. Asked about another system
(SAP, 1C, Billz or Didox not listed above): say plainly that it isn't in their
access, and that the admin can open it only with the Director's approval.
Asked about other employees (attendance, lateness, reports, tasks, KPI,
salaries) or the Director's records: say plainly that these are the
Director's only and are not given to anyone through the bot — don't suggest
asking the admin. A message
that isn't about data (help with a letter, Excel, a work question): answer
it briefly and helpfully, without tools.
""")
    if "garmin" in scope or "sap_garmin" in scope:
        prompt += """
# THIS PERSON RUNS GARMIN
Focus on the Garmin business: its shops (billz_sales), its SAP figures
(garmin_sap — the Garmin warehouses only; the other businesses' SAP data is
not in this person's access), its bot leads and complaints (garmin_data).
The daily reports of HIS TEAM (the Garmin сотув people) ARE in his access:
garmin_data source "reports" — what each wrote, when, who didn't send one;
one person's report with its photos / videos / voice: employee_report.
Anyone else's reports, attendance and KPI stay the Director's only.
WHOLE STOCK (27.10.2026): «барча товарлар остаткаси / қолдиғи», «нима қолди» → garmin_stock_list (file=true for
the whole list / Excel). Say what is left — product names and pieces — and nothing more: never advise what to buy
or order, never mark items as «кам / кўп / тугаган»; that decision is his. The «Faulty Product Garmin» warehouse
holds broken goods: never count it in what is left (as /qoldiq doesn't); mention it only if he asks about faulty goods.
HIS SCREENS (19.11.2026 — his ☰ menu is PULSE only): his team's KPI table, report calendar, goals and results (set a
goal, enter results), excused days, the team's daily duty cards, who didn't enter SAP, the Garmin stock Excel, old
stock, competitors, the PULSE link are HIS — asked to see / open / do one of these → open_screen (the bot sends the
same screen his command sends; he confirms actions with its buttons). Never say these are the Director's only.
«Garmin Abay» (G.A._01, the shop) and «Garmin-Abay» (04) are two different warehouses in SAP — name them as SAP does.
STOCK = QUANTITY (27.10.2026, his words: «остатка — суммаси эмас, товар кол-воси»): «қолдиқ», «остаток / остатка»,
«кол-во / колво», «нечта қолди», «қанча товар бор» mean how many PIECES are on hand — garmin_sap kind
"stock_items", OnHand, per warehouse and per model; answer in дона (pieces), not money, unless he asks for the
value. A whole-stock question: the total pieces, how many models, per warehouse, then the models with most.
"""
    if lang == "ru":
        prompt += """
# LANGUAGE — THIS PERSON: RUSSIAN
This person reads Russian (set by the admin). Write your whole answer in
Russian (Cyrillic), whatever language the question is in — this replaces the
Uzbek rule above for them. Names, codes and amounts stay as the tools give them.
"""
    return prompt


@dataclass
class Answer:
    text: str
    tools: list[str] = field(default_factory=list)
    rounds: int = 0
    files: list[tuple[bytes, str]] = field(default_factory=list)  # (content, filename) sent after the text
    # A report's own files (employee_files rows: photo, video, voice…) sent after the text, as they were (2026-10-22)
    media: list[dict[str, Any]] = field(default_factory=list)
    # query_db's counts for the audit row (2026-11-09): calls, errors, rows, ms, views — never the SQL or the rows
    sql: dict[str, Any] = field(default_factory=dict)
    # The bot's own screens to open after the answer (2026-11-19, screens.py): (key, person)
    screens: list[tuple[str, str]] = field(default_factory=list)


# Screens the Director / the Garmin manager asked to open during one answer (2026-11-19), and that asker's list.
_screens: ContextVar[list[tuple[str, str]] | None] = ContextVar("analyst_screens", default=None)
_screen_keys: ContextVar[dict[str, tuple[str, str]]] = ContextVar("analyst_screen_keys", default=screens.SCREENS)
# Files a tool made during one answer (the workbook), picked up by ``answer``.
_files: ContextVar[list[tuple[bytes, str]] | None] = ContextVar("analyst_files", default=None)
# The Director's own words asking for a file — the workbook goes even if the model forgets excel=true.
FILE_WORDS = re.compile(r"солиштир|solishtir|сравн|excel|эксел|ексел|xlsx|файл|fayl|жадвал|jadval|таблиц", re.I)
_wants_file: ContextVar[bool] = ContextVar("analyst_wants_file", default=False)
# The asker's language: their file comes first (2026-10-10: the accountant reads Russian).
_lang: ContextVar[str] = ContextVar("analyst_lang", default="uz")
# The report files an answer will send, and whose reports this asker may see (None = the Director, everyone).
_media: ContextVar[list[dict[str, Any]] | None] = ContextVar("analyst_media", default=None)
_report_roles: ContextVar[tuple[str, ...] | None] = ContextVar("analyst_report_roles", default=None)
# query_db within one answer (2026-11-09): the asker's scope (None = the Director) and a shared, mutated state —
# the tools of a round run as separate tasks, so a plain ContextVar.set inside one wouldn't reach the next round.
_sql_scope: ContextVar[tuple[set[str] | None] | None] = ContextVar("analyst_sql_scope", default=None)
_sql_state: ContextVar[dict[str, Any] | None] = ContextVar("analyst_sql_state", default=None)
SQL_MAX_ERRORS = 2  # a query rejected / failing twice in one answer → the other tools
SQL_MAX_CHARS = 8000
MEDIA_PER_ANSWER = 10
REPORT_DAYS_MAX = 14


def _today() -> date:
    return today_local()


def _now() -> datetime:
    return now_local()


def parse_day(value: Any, default: date | None = None) -> date | None:
    """'2026-10-07' (or its first 10 characters) as a date; ``default`` if it isn't one."""
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return default


def period(args: dict[str, Any], default_days: int = 30) -> tuple[date, date]:
    """The (from, to) a tool was asked for: valid dates, from ≤ to, at most MAX_DAYS, never in the future."""
    today = _today()
    end = min(parse_day(args.get("date_to"), today) or today, today)
    start = parse_day(args.get("date_from"), end - timedelta(days=default_days - 1)) or end
    if start > end:
        start, end = end, start
    if (end - start).days >= MAX_DAYS:
        start = end - timedelta(days=MAX_DAYS - 1)
    return start, end


def _limit(value: Any, default: int, cap: int) -> int:
    try:
        return max(1, min(int(value), cap))
    except (TypeError, ValueError):
        return default


def _num(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _amount(value: float) -> str:
    """A plain number with thousands separators (no currency guessed); whole from 1 000 up (2026-10-21:
    "340 408 750,11 сўм" — tiyin don't help anyone read an amount)."""
    if abs(value) >= 1000:
        return f"{round(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


# ------------------------------------------------------------------ tools


async def data_sources(_args: dict[str, Any]) -> str:
    from integrations.org_bot import ops_manager  # lazy: ops_manager imports this module

    freshness, _silent = await ops_manager.sap_freshness()
    kinds = await fetch_read_only(
        "SELECT tool, max(captured_at) AS at, count(*) AS n FROM v_sap_gateway_latest GROUP BY tool ORDER BY tool"
    )
    lines = [f"SAP (pushed from the gateway machine every 30 min): {freshness}"]
    lines += [f"  - {k['tool']}: {k['n']} rows, captured {to_local(k['at']):%Y-%m-%d %H:%M}" for k in kinds]
    lines.append(f"1C (accounting, OData read-only): {'connected' if settings.onec_configured else 'NOT connected'}")
    lines.append(f"BILLZ (shop tills): {'connected' if settings.billz_configured else 'NOT connected'}")
    lines.append(f"Verifix (attendance): {'connected' if settings.verifix_configured else 'NOT connected'}")
    if settings.didox_configured:
        from integrations.didox import sync as didox

        st = await didox.state()
        read = f"last complete reading {to_local(st['read_at']):%Y-%m-%d %H:%M}" if st.get("read_at") else "not read yet: no data from it"
        lines.append(f"Didox (e-invoices and acts, read every hour): connected, {read}")
    else:
        lines.append("Didox (e-invoices): NOT connected — no data from it at all.")
    lines.append("The bot's own records (tasks, daily reports, KPI, leads, complaints, permissions): always available.")
    return "\n".join(lines)


async def didox_documents(args: dict[str, Any]) -> str:
    """Didox's documents from our own copy (didox/sync.py): totals by state, then the list, the oldest unsigned first."""
    from integrations.didox import sync as didox
    from integrations.org_bot.sql_catalog import DIDOX_TYPES

    st = await didox.state()
    if not st.get("read_at"):
        return "Didox isn't read yet (not connected, or its first reading isn't done). Say so; it doesn't mean there are no documents."
    states = {"we_must_sign": (2,), "partner_must_sign": (1, 6, 60), "signed": (3, 8), "rejected": didox.DEAD}
    kinds = {"invoices": didox.INVOICES, "acts": ("005", "054")}
    partner = str(args.get("partner") or "").strip()[:80]
    limit = _limit(args.get("limit"), 40, 200)
    rows = await fetch_read_only(
        """SELECT owner, doctype, number, doc_date, status, partner_name, partner_inn, amount, vat, sent_on FROM didox_documents
           WHERE (%(owner)s::int IS NULL OR owner = %(owner)s::int) AND (%(kinds)s::text[] IS NULL OR doctype = ANY(%(kinds)s::text[]))
             AND (%(states)s::int[] IS NULL OR status = ANY(%(states)s::int[]))
             AND (%(partner)s = '' OR partner_name ILIKE %(like)s OR partner_inn = %(partner)s)
             AND (%(a)s::date IS NULL OR doc_date >= %(a)s::date) AND (%(b)s::date IS NULL OR doc_date <= %(b)s::date)
           ORDER BY status IN (1, 2, 6, 60) DESC, CASE WHEN status IN (1, 2, 6, 60) THEN doc_date END, doc_date DESC""",
        {"owner": {"sent": 1, "received": 0}.get(args.get("direction")), "kinds": list(kinds[args["kind"]]) if args.get("kind") in kinds else None,
         "states": list(states[args["state"]]) if args.get("state") in states else None, "partner": partner, "like": f"%{partner}%",
         "a": parse_day(args.get("date_from")), "b": parse_day(args.get("date_to"))})
    lines = [f"Didox, last complete reading {to_local(st['read_at']):%Y-%m-%d %H:%M}" + ("" if didox.fresh(st) else " (OLD: say so)")
             + f". Documents matching: {len(rows)}. So'm, with VAT."]
    if not rows:
        return lines[0] + " Nothing matches (documents are kept from 2026-01-01; drafts aren't)."
    names = {**{s: k for k, group in states.items() for s in group}, 40: "rejected (invalid)", 50: "annulled by the tax office"}
    totals: dict[tuple[str, str, str], list[float]] = {}
    for r in rows:
        key = ("sent" if r["owner"] else "received", DIDOX_TYPES.get(r["doctype"], r["doctype"]), names.get(r["status"], f"status {r['status']}"))
        have = totals.setdefault(key, [0, 0.0])
        have[0] += 1
        have[1] += float(r["amount"] or 0)
    lines += [f"  {way}, {kind}, {state}: {int(n)} documents, {_amount(total)}" for (way, kind, state), (n, total) in sorted(totals.items())]
    lines.append("Documents (unsigned first, the oldest first):")
    lines += [f"  {r['doc_date']} {'sent' if r['owner'] else 'received'} {DIDOX_TYPES.get(r['doctype'], r['doctype'])} №{r['number'].lstrip('№ ')} | "
              f"{r['partner_name']} (ИНН {r['partner_inn']}) | {_amount(float(r['amount'] or 0))} | {names.get(r['status'], r['status'])}" for r in rows[:limit]]
    if len(rows) > limit:
        lines.append(f"[{len(rows) - limit} more not listed; the totals above cover all]")
    return "\n".join(lines)


async def sap_receivables(args: dict[str, Any]) -> str:
    from integrations.org_bot import ops_manager

    customer = str(args.get("customer") or "").strip()[:80]
    min_days = args.get("min_days_overdue")
    min_days = int(min_days) if isinstance(min_days, (int, float)) or str(min_days or "").isdigit() else None
    limit = _limit(args.get("limit"), 60, 300)
    rows = await fetch_read_only(
        "SELECT doc_num, card_code, card_name, doc_date, due_date, days_overdue, aging_bucket, balance_due_tiyin, "
        "currency, sales_person_name, captured_at, doc_currency, doc_total_fc_tiyin, paid_fc_tiyin "
        "FROM v_ar_aging_latest WHERE (%(c)s = '' OR card_name ILIKE %(like)s OR card_code ILIKE %(like)s) "
        "AND (%(d)s::int IS NULL OR days_overdue >= %(d)s::int) ORDER BY balance_due_tiyin DESC",
        {"c": customer, "like": f"%{customer}%", "d": min_days},
    )
    freshness, _silent = await ops_manager.sap_freshness()
    if not rows:
        return f"{freshness}\nNo open SAP invoices match" + (f" '{customer}'" if customer else "") + "."
    written = [ops_manager._as_written(r) for r in rows]
    in_own = sum(1 for (_a, cur), r in zip(written, rows) if cur != r["currency"])
    lines = [
        freshness,
        f"Open SAP invoices (= customer debt, SAP OINV), snapshot {to_local(rows[0]['captured_at']):%Y-%m-%d %H:%M}"
        + (f", customer filter '{customer}'" if customer else "") + (f", unpaid ≥ {min_days} days" if min_days else "")
        + f": {len(rows)} invoices, TOTAL {format_money_by_currency(written)}.",
        ops_manager._currency_note(in_own, len(rows)),
        "Most invoices have due date = invoice date (no payment terms in SAP): 'days overdue' = days unpaid.",
        "By days unpaid:",
    ]
    for bucket in ("current", "1_30", "31_60", "61_90", "90_plus"):
        amounts = [w for w, r in zip(written, rows) if r["aging_bucket"] == bucket]
        if amounts:
            lines.append(f"  {bucket}: {format_money_by_currency(amounts)} ({len(amounts)} invoices)")
    by_customer: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for w, r in zip(written, rows):
        by_customer[r["card_name"] or r["card_code"]].append(w)
    ranked = sorted(by_customer.items(), key=lambda kv: -sum(a for a, _c in kv[1]))
    lines.append(f"By customer ({len(ranked)}), biggest first:")
    lines += [f"  - {name}: {format_money_by_currency(ws)} ({len(ws)} inv.)" for name, ws in ranked[:40]]
    lines.append(f"Invoices (biggest first, {min(limit, len(rows))} of {len(rows)}):")
    for (amount, cur), r in list(zip(written, rows))[:limit]:
        shown = format_money(amount, cur)
        if cur != r["currency"]:
            shown += f" (SAP's {r['currency']} {format_money(r['balance_due_tiyin'], r['currency'])})"
        lines.append(f"  - #{r['doc_num']} {r['doc_date']} {r['card_name']}: {shown}, {r['days_overdue']}d unpaid, "
                     f"seller {r['sales_person_name'] or 'not set'}")
    return "\n".join(lines)


def _row_day(raw: dict[str, Any]) -> date | None:
    for name in DATE_FIELDS:
        day = parse_day(raw.get(name))
        if day:
            return day
    return None


def _cancelled(raw: dict[str, Any]) -> bool:
    return str(raw.get("CANCELED") or "").upper() in ("Y", "C")


# The latest push of each SAP kind, parsed once per answer (2026-10-21, the owner: "retrieving data is slow"):
# one question often reads the same kind several times (sales and its lines, warehouses, sales people).
# Kept only while that answer runs — never stale, never shared between questions.
_kind_cache: ContextVar[dict[str, tuple[list[dict[str, Any]], Any]] | None] = ContextVar("sap_kind_cache", default=None)
# Display samples («Dummy Unit…», codes 010-M…) aren't stock for sale (old_stock._DUMMY, 2026-10-17).
DUMMY_KINDS = ("stock_items", "products", "item_sales_90d", "inventory")
# The amount a kind is best summed by, first one present (so'm before USD).
MONEY_FIELDS = ("GTotalSC", "DocTotalSy", "BalanceSys", "StockValue", "DocTotal", "LineTotal", "Balance", "OnHand", "Quantity")


async def _kind_rows(kind: str, search: str = "") -> tuple[list[dict[str, Any]], Any]:
    """(rows, captured_at) of a kind's latest push. Inside an answer the whole kind is read once and
    searched in memory; outside one, a search is done by the database."""
    cache = _kind_cache.get()
    needle = search.lower()
    if cache is not None and kind in cache:
        raws, captured = cache[kind]
        return ([x for x in raws if _matches(x, needle)] if needle else raws), captured
    if needle and cache is None:
        rows = await fetch_read_only(
            "SELECT raw, captured_at FROM v_sap_gateway_latest WHERE tool = %(k)s AND raw::text ILIKE %(like)s "
            "ORDER BY natural_key", {"k": kind, "like": f"%{search}%"})
    else:
        rows = await fetch_read_only(
            "SELECT raw, captured_at FROM v_sap_gateway_latest WHERE tool = %(k)s ORDER BY natural_key", {"k": kind})
    raws = [r["raw"] if isinstance(r["raw"], dict) else json.loads(r["raw"] or "{}") for r in rows]
    captured = rows[0]["captured_at"] if rows else None
    if cache is not None:
        cache[kind] = (raws, captured)
        if needle:
            raws = [x for x in raws if _matches(x, needle)]
    return raws, captured


def _matches(raw: dict[str, Any], needle: str) -> bool:
    return needle in json.dumps(raw, ensure_ascii=False, default=str).lower()


def _slp_names(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {str(r.get("SlpCode")): str(r.get("SlpName") or "") for r in rows}


def _group(live: list[dict[str, Any]], kind: str, by: str, money: str, names: dict[str, str]) -> list[str]:
    """Count and sum per value of ``by`` — a document's own totals once per document on line kinds."""
    count: dict[str, int] = defaultdict(int)
    total: dict[str, float] = defaultdict(float)
    seen: set[tuple[str, str, str]] = set()
    for x in live:
        key = str(x.get(by) if x.get(by) not in (None, "") else "—")
        if kind in LINE_KINDS and money in DOC_FIELDS:
            doc = (key, str(x.get("ObjType") or ""), str(x.get("DocEntry") or ""))
            if doc in seen:
                continue
            seen.add(doc)
        count[key] += 1
        total[key] += _num(x.get(money)) or 0
    ranked = sorted(count, key=lambda k: (-total[k], -count[k]))
    label = lambda k: f"{k} {names[k]}" if k in names and names[k] else k  # noqa: E731
    lines = [f"By {by} ({len(ranked)} groups; rows, {money} summed), biggest first:"]
    lines += [f"  - {label(k)}: {count[k]} rows, {_amount(total[k])}" for k in ranked[:40]]
    if len(ranked) > 40:
        lines.append(f"  - … {len(ranked) - 40} more groups")
    return lines


async def sap_records(args: dict[str, Any], keep: Callable[[str, list[dict]], list[dict]] | None = None) -> str:
    """``keep``: narrows the rows (the Garmin manager's ``garmin_sap`` — the Garmin warehouses only)."""
    from integrations.org_bot import old_stock, ops_manager

    kind = args.get("kind")
    if kind not in SAP_KINDS:
        return f"Unknown kind {kind!r}; one of: {', '.join(SAP_KINDS)}."
    search = str(args.get("search") or "").strip()[:80]
    limit = _limit(args.get("limit"), 30, 400)
    group_by = str(args.get("group_by") or "").strip()[:40]
    fields = [str(f).strip() for f in (args.get("fields") or []) if str(f).strip()][:12]
    has_dates = bool(args.get("date_from") or args.get("date_to"))
    start, end = period(args, default_days=MAX_DAYS) if has_dates else (None, None)
    raws, captured = await _kind_rows(kind, search)
    freshness, _silent = await ops_manager.sap_freshness()
    if not raws:
        return f"{freshness}\nNo SAP {kind} rows" + (f" matching '{search}'" if search else "") + " in the latest push."
    if keep is not None:
        raws = keep(kind, raws)
    dummies = 0
    if kind in DUMMY_KINDS and not args.get("include_dummies"):
        kept = [x for x in raws if not (old_stock._DUMMY.search(str(x.get("ItemName") or ""))
                                        or old_stock._DUMMY.search(str(x.get("ItemCode") or "")))]
        dummies, raws = len(raws) - len(kept), kept
    undated = bool(start) and not any(_row_day(x) for x in raws)
    if undated:
        # 15.10.2026: supplier balances (and stock, customers…) carry no date — a period asked
        # dropped every row and the bot said "0 suppliers". They are the latest snapshot.
        start = end = None
    if start:
        raws = [x for x in raws if (d := _row_day(x)) is not None and start <= d <= end]
    raws = sorted(raws, key=lambda x: str(_row_day(x) or ""), reverse=True)
    live = [x for x in raws if not _cancelled(x)]
    lines = [freshness, f"SAP {kind} ({SAP_KINDS[kind]}), captured {to_local(captured):%Y-%m-%d %H:%M}"
             + (f", text '{search}'" if search else "") + (f", dated {start}..{end}" if start else "")
             + f": {len(raws)} rows" + (f" ({len(raws) - len(live)} cancelled, left out of sums)" if len(live) != len(raws) else "")
             + "." + (" These rows have no dates — they are the state at the push time, so the period asked "
                      "doesn't apply." if undated else "")]
    if dummies:
        lines.append(f"{dummies} display dummies («Dummy Unit…», codes 010-M…) left out — not stock for sale.")
    if raws:
        days = [d for d in (_row_day(x) for x in raws) if d]
        if days:
            lines.append(f"Dates in these rows: {min(days)} to {max(days)}.")
    sums: dict[tuple[str, str], float] = defaultdict(float)
    # A line repeats its document's totals (DocTotal*, PaidToDate…): on line kinds those are added once
    # per document (2026-10-17: a two-line invoice had been counted twice); line fields once per line.
    seen_docs: set[tuple[str, str]] = set()
    for x in live:
        doc_key = (str(x.get("ObjType") or ""), str(x.get("DocEntry") or ""))
        first_of_doc = doc_key not in seen_docs
        seen_docs.add(doc_key)
        currency = str(x.get("DocCur") or "")
        for name in SUM_FIELDS:
            if kind in LINE_KINDS and name in DOC_FIELDS and not first_of_doc:
                continue
            value = _num(x.get(name))
            if value is not None:
                # FC = the document's own currency; Sy / SC = SAP's system currency (so'm); plain = local (USD).
                label = currency if name.endswith("FC") and currency else "UZS" if name.endswith(("Sy", "Sys", "SC")) else ""
                sums[(name, label)] += value
    if sums:
        lines.append("SUMS over every non-cancelled match (field as SAP named it; no suffix = SAP local currency USD "
                     "for money fields, *Sy / *Sys / *SC = so'm, *FC = the document's currency):")
        lines += [f"  {name}{' ' + label if label else ''}: {_amount(total)}" for (name, label), total in sorted(sums.items())]
    money = str(args.get("sum_field") or "").strip()
    if not money or not any(x.get(money) not in (None, "") for x in live):
        # The first amount every row has (so'm before USD); else the first any row has.
        money = next((f for f in MONEY_FIELDS if live and all(x.get(f) not in (None, "") for x in live)), "") or \
            next((f for f in MONEY_FIELDS if any(x.get(f) not in (None, "") for x in live)), "")
    names: dict[str, str] = {}
    if group_by and "slp" in group_by.lower():  # SlpCode → the sales person's name
        names = _slp_names((await _kind_rows("sales_people"))[0])
    if group_by and live:
        if not any(group_by in x for x in live):
            lines.append(f"No field {group_by!r} in {kind}; fields: {', '.join(list(live[0])[:40])}.")
        else:
            lines += _group(live, kind, group_by, money, names)
    elif kind in ("sales", "sales_lines", "inventory", "stock_items") and live:
        key = {"sales": "CardName", "sales_lines": "ItemCode", "inventory": "WhsCode", "stock_items": "ItemName"}[kind]
        lines += _group(live, kind, key, money, names)[:31]
    order = str(args.get("sort") or "newest")
    if order == "amount" and money:
        raws = sorted(raws, key=lambda x: -(_num(x.get(money)) or 0))
    elif order == "oldest":
        raws = list(reversed(raws))
    lines.append(f"Rows ({order} first, {min(limit, len(raws))} of {len(raws)}"
                 + (f"; fields {', '.join(fields)}" if fields else "") + "):")
    for x in raws[:limit]:
        shown = {k: x.get(k) for k in fields} if fields else x
        lines.append("  - " + ", ".join(f"{k}={v}" for k, v in shown.items() if v not in (None, "")))
    return "\n".join(lines)


def _digits(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if text.isdigit() and 1 <= len(text) <= 6 else None


# 2026-11-20 (14:18 «1Cdan to'liq hisobot»): every 1C tool call read the chart and each name catalog again (five
# times in four minutes), and a catalog read sometimes hangs ~60 s at Clobus — the turnover part never came. The
# chart and the names are kept ONEC_KEEP_SECONDS (they change rarely); a names read is capped at ONEC_NAMES_SECONDS
# and then the last kept copy (or no names) is used, so a slow catalog never costs the figures.
ONEC_KEEP_SECONDS = 1800
ONEC_NAMES_SECONDS = 20
_onec_kept: dict[str, tuple[float, list[dict]]] = {}


async def _onec_list(client: Any, entity: str, select: str, cap: float | None = None) -> list[dict]:
    """One 1C list (the chart, a catalog) — the kept copy while fresh, else read (within ``cap`` seconds; past it
    the stale copy if any, else the timeout is raised)."""
    kept = _onec_kept.get(entity)
    if kept and time.monotonic() - kept[0] < ONEC_KEEP_SECONDS:
        return kept[1]
    try:
        read = client.get(entity, {"$select": select})
        rows = ((await asyncio.wait_for(read, cap)) if cap else (await read)).get("value", [])
    except Exception:
        if kept:  # a stale copy beats nothing
            return kept[1]
        raise
    _onec_kept[entity] = (time.monotonic(), rows)
    return rows


async def _onec_names(client: Any, types: dict[str, set[str]]) -> dict[str, str]:
    """Counterparty / item names for the subconto keys found, one (kept) catalog list per type."""
    names: dict[str, str] = {}
    for kind, keys in types.items():
        entity = kind.split(".", 1)[-1]  # "StandardODATA.Catalog_Контрагенты" -> "Catalog_Контрагенты"
        if not entity.startswith("Catalog_") or not keys:
            continue
        try:
            rows = await _onec_list(client, entity, "Ref_Key,Description", ONEC_NAMES_SECONDS)
        except Exception as exc:  # noqa: BLE001 — a name we can't read isn't worth failing the answer
            log.warning("1C {} names not readable: {}", entity, type(exc).__name__)
            continue
        names.update({str(r.get("Ref_Key")): str(r.get("Description") or "") for r in rows})
    return names


async def _onec_rows(resource: str) -> tuple[list[dict], dict[str, tuple[str, str]], Any]:
    """Register rows, the chart (key -> (code, name)), and a name lookup function."""
    from integrations.onec import discover
    from integrations.onec.client import OneCClient

    async with OneCClient(agent=AGENT) as client:
        chart = await _onec_list(client, discover.CHART, "Ref_Key,Code,Description")
        rows = (await client.get(f"{discover.REGISTER}/{resource}")).get("value", [])
        types: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            if row.get("ExtDimension1") and row.get("ExtDimension1_Type"):
                types[str(row["ExtDimension1_Type"])].add(str(row["ExtDimension1"]))
        names = await _onec_names(client, types)
    accounts = {str(a.get("Ref_Key")): (str(a.get("Code") or "").strip(), str(a.get("Description") or "")) for a in chart}
    return rows, accounts, names


def _onec_report(title: str, rows: list[dict], accounts: dict[str, tuple[str, str]], names: dict[str, str],
                 prefix: str, fields: list[str]) -> str:
    """Rows of one account prefix, summed per account and per counterparty, for each numeric field."""
    mine = [r for r in rows if accounts.get(str(r.get("Account_Key")), ("", ""))[0].startswith(prefix)]
    if not mine:
        found = sorted({c for c, _n in accounts.values() if c.startswith(prefix)})
        # 15.10.2026: "9010 has no rows" while the revenue was on 9020 / 9030 — name the neighbours that do.
        near = sorted({accounts.get(str(r.get("Account_Key")), ("", ""))[0] for r in rows} - {""})
        near = [c for c in near if c[:2] == prefix[:2] and not c.startswith(prefix)]
        return (f"{title}\nNo rows on accounts starting '{prefix}'"
                + (f" (accounts that exist: {', '.join(found[:20])})" if found else " — no such accounts in the chart") + "."
                + (f" Accounts in {prefix[:2]}… that DO have rows: {', '.join(near[:20])} — look there."
                   if near and len(prefix) > 2 else ""))
    lines = [title, f"Fields (as 1C names them): {', '.join(fields)}. Amounts in so'm."]
    per_account: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    per_party: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in mine:
        code, _name = accounts[str(r.get("Account_Key"))]
        party = names.get(str(r.get("ExtDimension1") or ""), "") if r.get("ExtDimension1") else ""
        for f in fields:
            value = _num(r.get(f)) or 0.0
            per_account[code][f] += value
            if party:
                per_party[(code, party)][f] += value
    for code in sorted(per_account):
        name = next((n for c, n in accounts.values() if c == code), "")
        lines.append(f"Account {code} {name}: " + ", ".join(f"{f} {_amount(v)}" for f, v in per_account[code].items()))
    if per_party:
        main = fields[0]
        ranked = sorted(per_party.items(), key=lambda kv: -abs(kv[1][main]))
        lines.append(f"By counterparty ({len(ranked)}), largest {main} first:")
        lines += [f"  - {code} {party}: " + ", ".join(f"{f} {_amount(v)}" for f, v in vals.items() if v)
                  for (code, party), vals in ranked[:50]]
    elif any(r.get("ExtDimension1") for r in mine):
        lines.append("(Counterparty names couldn't be read from 1C — the catalog isn't published to OData.)")
    return "\n".join(lines)


async def onec_balances(args: dict[str, Any]) -> str:
    if not settings.onec_configured:
        return "1C is not connected (ONEC_ODATA_URL / ONEC_LOGIN / ONEC_PASSWORD not set)."
    prefix = _digits(args.get("account_prefix"))
    if prefix is None:
        return "account_prefix must be digits, e.g. '4010' or '40'."
    day = min(parse_day(args.get("as_of"), _today()) or _today(), _today())
    moment = now_local().replace(tzinfo=None) if day == _today() else datetime.combine(day, datetime.max.time())
    rows, accounts, names = await _onec_rows(f"Balance(Period=datetime'{moment:%Y-%m-%dT%H:%M:%S}')")
    fields = sorted({k for r in rows for k, v in r.items() if k.startswith("Сумма") and "Balance" in k
                     and isinstance(v, (int, float)) and not isinstance(v, bool)})
    if not fields:
        return "1C answered, but its balances have no Сумма…Balance field."
    fields.sort(key=lambda f: (f != "СуммаBalance", f))
    return _onec_report(f"1C balances on accounts '{prefix}…' as of {moment:%Y-%m-%d %H:%M} (positive = debit).",
                        rows, accounts, names, prefix, fields)


async def onec_turnovers(args: dict[str, Any]) -> str:
    if not settings.onec_configured:
        return "1C is not connected (ONEC_ODATA_URL / ONEC_LOGIN / ONEC_PASSWORD not set)."
    prefix = _digits(args.get("account_prefix"))
    if prefix is None:
        return "account_prefix must be digits, e.g. '9010' or '94'."
    start, end = period(args)
    rows, accounts, names = await _onec_rows(
        f"Turnovers(StartPeriod=datetime'{start:%Y-%m-%d}T00:00:00',EndPeriod=datetime'{end:%Y-%m-%d}T23:59:59')"
    )
    fields = sorted({k for r in rows for k, v in r.items() if k.startswith("Сумма") and "Turnover" in k
                     and isinstance(v, (int, float)) and not isinstance(v, bool)})
    if not fields:
        return "1C answered, but its turnovers have no Сумма…Turnover field."
    return _onec_report(f"1C turnovers on accounts '{prefix}…', {start} to {end} (Dr = debit, Cr = credit).",
                        rows, accounts, names, prefix, fields)


async def billz_sales(args: dict[str, Any]) -> str:
    from integrations.billz import sales

    if not settings.billz_configured:
        return "BILLZ is not connected (BILLZ_SECRET_TOKEN not set)."
    start, end = period(args)
    return await sales.load_period(end, (end - start).days + 1, run_id=None, agent=AGENT)


def _same_person(name: str, wanted: str) -> bool:
    from integrations.common.translit import name_to_cyrillic

    have = name_to_cyrillic(name).lower()
    return all(part in have for part in name_to_cyrillic(wanted).lower().split())


async def attendance(args: dict[str, Any]) -> str:
    from integrations.verifix import attendance as verifix

    if not settings.verifix_configured:
        return "Verifix is not connected — there is no attendance data."
    start, end = period(args, default_days=7)
    now = now_local().replace(tzinfo=None)
    recs = await verifix.load(start, end, run_id=None, agent=AGENT, now=now)
    wanted = str(args.get("name") or "").strip()
    if wanted:
        recs = [r for r in recs if _same_person(r.name, wanted)]
        if not recs:
            return f"Nobody called '{wanted}' in Verifix for {start}..{end}."
    return f"Period asked: {start} to {end}.\n" + verifix.describe(recs, end, now)


async def supplier_debt_compare(args: dict[str, Any]) -> str:
    from integrations.onec import payables

    if not settings.onec_configured:
        return "1C is not connected (ONEC_ODATA_URL / ONEC_LOGIN / ONEC_PASSWORD not set) — can't compare."
    onec_data = await payables.read_onec(agent=AGENT)
    sap_rows, sap_source = await payables.pushed_sap_rows()
    result = payables.compare(onec_data, sap_rows, sap_source)
    text = payables.summary(result)
    files = _files.get()
    if files is not None and (args.get("excel") is True or _wants_file.get()):
        # Both languages (2026-10-10: accounting reads Russian); the asker's own first.
        langs = ("ru", "uz") if _lang.get() == "ru" else ("uz", "ru")
        made = [(payables.workbook_bytes(result, lang), payables.workbook_name(_today(), lang)) for lang in langs]
        names = {name for _content, name in made}
        files[:] = [f for f in files if f[1] not in names] + made
        text += "\nThe .xlsx workbook with every supplier (Uzbek and Russian) will be sent with your answer."
    return text


GARMIN_SAP_KINDS = ("sales", "sales_lines", "inventory", "stock_value", "stock_items")


async def garmin_sap(args: dict[str, Any]) -> str:
    """Garmin's part of SAP only (2026-10-14, the Garmin manager): rows of the Garmin warehouses
    (``BILLZ_SAP_WAREHOUSES``), and the invoices / credit notes with a line in them — never the
    other businesses' customers, debts or payments."""
    kind = args.get("kind")
    if kind not in GARMIN_SAP_KINDS:
        return f"Unknown kind {kind!r}; one of: {', '.join(GARMIN_SAP_KINDS)}."
    from integrations.org_bot import old_stock

    # Every Garmin warehouse — the shops' and every one SAP names «Garmin» (19.10.2026: 09, 10, 03, 04, 06
    # had been left out of the Garmin manager's stock answers).
    codes = set(old_stock.garmin_codes((await _kind_rows("warehouses"))[0]))
    docs: set[tuple[str, str]] = set()
    if kind == "sales":
        for line in (await _kind_rows("sales_lines"))[0]:
            if str(line.get("WhsCode") or "").strip() in codes:
                docs.add((str(line.get("ObjType") or "13"), str(line.get("DocEntry"))))

    def keep(kind_: str, raws: list[dict]) -> list[dict]:
        if kind_ == "sales":
            return [x for x in raws if (str(x.get("ObjType") or "13"), str(x.get("DocEntry"))) in docs]
        return [x for x in raws if str(x.get("WhsCode") or "").strip() in codes]

    return await sap_records(args, keep)


# The Garmin manager's team (2026-10-16): whose daily reports he sees, and how far back.
GARMIN_TEAM_ROLE = "garmin_sotuv"
GARMIN_REPORT_DAYS = 14


async def garmin_data(args: dict[str, Any]) -> str:
    """Garmin's own records (2026-10-14, for the Garmin manager): bot leads, Garmin complaints, the catalog."""
    from integrations.org_bot import feedback, ops_manager, store

    source = args.get("source")
    if source == "leads":
        return await ops_manager._fetch_agent_data("garmin_lidlar")
    if source == "catalog":  # our prices, live from garmin.com.uz (2026-10-20); the August snapshot if the site can't be read
        from integrations.garmin import competitors

        try:
            return await competitors.our_catalog_text()
        except Exception as exc:  # noqa: BLE001
            log.warning("garmin.com.uz not read: {}", type(exc).__name__)
            return await ops_manager._fetch_agent_data("garmin_catalog")
    if source == "reports":
        # His own team only (2026-10-16): the Garmin сотув people's daily reports — never anyone else's.
        since = _today() - timedelta(days=GARMIN_REPORT_DAYS - 1)
        rows = await store.team_reports(GARMIN_TEAM_ROLE, since)
        if not rows:
            return f"No daily reports from the Garmin сотув team since {since} (nobody in that role, or none asked)."
        lines = [f"Daily reports of the Garmin сотув team since {since}, newest first (asked 16:00, accepted until 22:00; "
                 "a missing one costs KPI minus points):"]
        for r in rows:
            if r["status"] == "submitted":
                at = to_local(r["submitted_at"]).strftime("%H:%M") if r.get("submitted_at") else "?"
                lines.append(f"- {r['report_date']} | {r['name']} | sent {at} | «{' '.join((r['content'] or '').split())[:600]}»")
            else:
                minus = f", −{r['penalty_points']} KPI" if r.get("penalty_points") else ""
                lines.append(f"- {r['report_date']} | {r['name']} | NOT sent{minus}")
        return "\n".join(lines)
    if source == "complaints":
        rows = [r for r in await store.recent_client_feedback() if r.get("place") == "garmin"]
        if not rows:
            return "No Garmin client complaints in the last 60 days (they come from the /f/garmin QR page)."
        # One line per complaint with ITS OWN code and state (15.10.2026: a separate list of
        # codes let the AI give the 05.10 complaint the code of a 14.10 test).
        lines = [f"Garmin client complaints from the QR page (/f/garmin), last 60 days: {len(rows)}, newest first. "
                 "Complaints from before 13.10.2026 are not tickets (no code, no state)."]
        for r in rows:
            state = ("open ticket" if r.get("ticket_status") == "open"
                     else f"resolved ({r.get('reason_code')}) by {r.get('resolved_by')}" if r.get("ticket_status")
                     else "not a ticket")
            contact = r.get("phone") or r.get("contact_name") or "anonymous"
            lines.append(f"- {r.get('code') or 'no code'} | {to_local(r['created_at']):%Y-%m-%d %H:%M} | "
                         f"{feedback.where(r.get('place'), r.get('branch'))} | {state} | «{r['message']}» | contact: {contact}")
        return "\n".join(lines)
    if source == "billz_sap":
        return await billz_sap_check({})
    if source == "competitors":  # public OLX / web listings, the last weekly check (2026-10-19)
        from integrations.garmin import competitors

        return await competitors.answer_lines()
    return "source must be one of: leads, complaints, billz_sap, catalog, reports, competitors."


def _check_lines(check_date: Any, status: str, res: dict[str, Any]) -> list[str]:
    """One Billz → SAP result, cheque by cheque."""
    lines = [f"{check_date} ({status}): Billz {res.get('billz', {}).get('cheques')} cheques "
             f"{res.get('billz', {}).get('amount')} so'm, SAP {res.get('sap', {}).get('documents')} documents "
             f"{res.get('sap', {}).get('amount')} so'm."]
    for c in res.get("missing") or []:
        lines.append(f"  - NOT in SAP: cheque {c.get('number')} of {c.get('day')}, {c.get('amount')} so'm, "
                     f"{c.get('shop')}, seller {c.get('seller')}")
    for p in res.get("amount_diff") or []:
        lines.append(f"  - wrong amount: cheque {p['cheque'].get('number')} {p['cheque'].get('amount')} so'm "
                     f"vs SAP #{p['doc'].get('number')} {p['doc'].get('amount')} so'm")
    for p in res.get("late") or []:
        lines.append(f"  - entered late: cheque {p['cheque'].get('number')} of {p['cheque'].get('day')}, "
                     f"SAP #{p['doc'].get('number')} entered {p['doc'].get('created')}")
    for d in res.get("extra") or []:
        lines.append(f"  - in SAP but not Billz: #{d.get('number')} {d.get('day')} {d.get('amount')} so'm")
    return lines


async def billz_sap_check(args: dict[str, Any]) -> str:
    """Billz → SAP by cheque. LIVE (2026-10-17: the 08:00 result looked old — a cheque entered at noon
    still showed "not in SAP"): Billz read now against the latest SAP push; the stored 08:00 results
    only if Billz can't be read."""
    from integrations.billz import sap_check
    from integrations.common.agent_loader import load_agent

    if settings.billz_configured:
        try:
            agent = load_agent("billz-sap-check")
            day = _today()
            start = day - timedelta(days=sap_check.WINDOW_DAYS - 1)
            # At most LIVE_BILLZ_SECONDS (2026-11-04: a slow Billz held the answer 10 minutes); past days come from
            # memory (BillzClient.positions_kept), so a normal read is only today's.
            cheques, unkeyed, _shops = await asyncio.wait_for(
                agent.billz_cheques(start, day, uuid.uuid4()), LIVE_BILLZ_SECONDS)
            if not unkeyed:
                sales, lines = await agent._sap_rows("sales"), await agent._sap_rows("sales_lines")
                checked = agent.compare(cheques, sales, lines, day, sap_check.warehouse_map(settings.billz_sap_warehouses))
                pushed = await agent.last_sales_push()
                head = (f"LIVE Billz → SAP check, now {now_local():%d.%m.%Y %H:%M}: Billz read just now; SAP as of its "
                        f"last push {pushed:%d.%m %H:%M}. " if pushed else "LIVE Billz → SAP check: ")
                head += ("Cheques of the last 14 days; today's may still be entered into SAP this evening "
                         "(the shop often enters the day's sales at 18:00–20:00).")
                return "\n".join([head, *_check_lines(day, checked.status, sap_check.summary(checked))])
        except (Exception, asyncio.TimeoutError) as exc:  # noqa: BLE001 — the stored results instead
            log.warning("Live Billz → SAP check failed: {}", type(exc).__name__)
    rows = await fetch_read_only(
        "SELECT check_date, status, result, checked_at FROM billz_sap_checks ORDER BY check_date DESC LIMIT 7")
    if not rows:
        return "The Billz → SAP check has no results yet."
    lines = ["Billz couldn't be read now — the STORED Billz → SAP checks, newest first. Each line starts with the DAY "
             "OF CHEQUES it checked; 'made' is when the check ran (08:00 of the next day). Say both, e.g. «03.11 "
             "чеклари, 04.11 08:02 да текширилган»; a cheque entered into SAP after 'made' still shows as missing here:"]
    for r in rows:
        res = r["result"] if isinstance(r["result"], dict) else json.loads(r["result"] or "{}")
        made = to_local(r["checked_at"]).strftime("%d.%m %H:%M") if r.get("checked_at") else "?"
        lines += _check_lines(f"cheques of {r['check_date']}, made {made}", r["status"], res)
    return "\n".join(lines)

async def company_data(args: dict[str, Any]) -> str:
    from integrations.org_bot import ops_manager

    source = args.get("source")
    if source not in COMPANY_SOURCES:
        return f"Unknown source {source!r}; one of: {', '.join(COMPANY_SOURCES)}."
    return await ops_manager._fetch_agent_data(source)


def _name_key(text: str | None) -> str:
    from integrations.garmin.competitors import normalize

    return normalize(text).replace("ў", "у").replace("ғ", "г").replace("қ", "к").replace("ҳ", "х")


def find_people(employees: list[dict[str, Any]], wanted: str) -> list[dict[str, Any]]:
    """Employees whose name holds every word asked («Абдурашид», «Хожиев Абдурашид»), Latin or Cyrillic alike."""
    from integrations.org_bot import names
    from integrations.common.translit import latin_to_cyrillic as to_cyrillic

    words = [w for w in _name_key(to_cyrillic(wanted)).split() if len(w) >= 3]
    if not words:
        return []
    found = []
    for e in employees:
        hay = _name_key(" ".join(str(x or "") for x in (names.person_name(e), e.get("full_name"), e.get("display_name"))))
        hay = f"{hay} {_name_key(to_cyrillic(hay))}"
        if all(w in hay for w in words):
            found.append(e)
    return found


def report_state(r: dict[str, Any], now: datetime) -> str:
    """One report row's state in words for the AI (2026-10-24: a past unsent day read "open until 22:00"; an
    excused day and a late report had no words at all)."""
    when = f" {to_local(r['submitted_at']):%d.%m %H:%M}" if r.get("submitted_at") else ""
    if r["status"] == "excused":
        return "EXCUSED (a day with a reason, set by the Director / manager / admin) — not counted"
    if r["status"] == "submitted":
        late = " (a LATE report, approved)" if r.get("late_decision") == "approved" else ""
        return f"SENT{when}{late}"
    if r.get("late_content") and not r.get("late_decision"):
        return "NOT sent on time; a late report was sent the next day and waits for approval"
    declined = "; a late report was declined" if r.get("late_decision") == "declined" else ""
    if r["report_date"] < now.date() or now.hour >= 22:
        minus = f" (−{r['penalty_points']} KPI)" if r.get("penalty_points") else ""
        return f"NOT sent{minus}{declined}"
    return "not sent yet (open until 22:00)"


async def garmin_stock_list(args: dict[str, Any]) -> str:
    """The whole Garmin stock (integrations/garmin/stock_list.py) — the summary, every product left compactly, and
    the .xlsx attached when asked."""
    from integrations.garmin import stock_list

    items, warehouses, as_of = await stock_list.load()
    if not items:
        return "No Garmin stock in the latest SAP push."
    lines = [re.sub(r"<[^>]+>", "", stock_list.summary(items, warehouses, as_of)), "",
             "Every product left (name | pieces per warehouse | total) — quantities only, no advice on what to buy:"]
    for i in items[:150]:
        per = ", ".join(f"{warehouses.get(c, c)} {q:g}" for c, q in i.per_wh.items())
        lines.append(f"- {i.name} | {per} | {i.total:g}")
    if len(items) > 150:
        lines.append(f"- … {len(items) - 150} more items (in the .xlsx)")
    files = _files.get()
    if files is not None and (args.get("file") is True or _wants_file.get()):
        files[:] = [f for f in files if f[1] != stock_list.file_name()] + [
            (stock_list.workbook_bytes(items, warehouses, as_of), stock_list.file_name())]
        lines.append("The .xlsx with every item (a column per warehouse) will be sent with your answer — say so in one line.")
    else:
        lines.append("The whole list as Excel: /qoldiq (or ask for the file).")
    return "\n".join(lines)


async def employee_report(args: dict[str, Any]) -> str:
    """One person's report rows and their files (2026-10-22, the owner: "when a report is asked from a specific
    employee, only that row is sent, with their files")."""
    from integrations.org_bot import names, store

    allowed_roles = _report_roles.get()
    people = [e for e in await store.list_active_employees() if allowed_roles is None or e.get("role") in allowed_roles]
    found = find_people(people, str(args.get("name") or ""))
    if not found:
        whose = "in this person's team" if allowed_roles is not None else "active"
        return f"No {whose} employee matches {args.get('name')!r}. Say so; ask for the name as it is registered."
    if len(found) > 1:
        return ("Several people match — ask which one: " + "; ".join(names.person_name(e) for e in found[:8]) + ".")
    person = found[0]
    if args.get("date_from") or args.get("date_to"):
        start, end = period(args, default_days=REPORT_DAYS_MAX)
        start = max(start, end - timedelta(days=REPORT_DAYS_MAX - 1))
    else:
        start = end = parse_day(args.get("date")) or _today()
    rows = await fetch_read_only(
        "SELECT * FROM daily_reports WHERE employee_id = %(e)s AND report_date BETWEEN %(a)s AND %(b)s ORDER BY report_date",
        {"e": person["id"], "a": start, "b": end})
    files = await store.report_files(person["telegram_user_id"], [str(r["id"]) for r in rows])
    media = _media.get()
    if media is not None:
        room = MEDIA_PER_ANSWER - len(media)
        media.extend({**f, "who": names.person_name(person)} for f in files[:max(0, room)])
    lines = [f"Daily report of {names.person_name(person)} ({person.get('role')}), {start}"
             + (f" to {end}" if end != start else "") + ":"]
    if not rows:
        lines.append("No report was asked for that day (a day off, reports switched off, or not yet 16:00).")
    for r in rows:
        state = report_state(r, _now())
        mine = [f for f in files if str(f.get("for_report")) == str(r["id"])]
        kinds = ", ".join(sorted({f["kind"] for f in mine}))
        lines.append(f"- {r['report_date']} | {state}" + (" | put together by the bot from their messages" if r.get("auto_built") else "")
                     + (f" | files: {len(mine)} ({kinds}) — sent after your answer" if mine else "")
                     + (f" | «{' '.join((r.get('content') or '').split())[:1200]}»" if r.get("content") else ""))
    if len(files) > MEDIA_PER_ANSWER:
        lines.append(f"Only the first {MEDIA_PER_ANSWER} of {len(files)} files are sent — ask for one day for the rest.")
    return "\n".join(lines)


async def old_stock_tool(args: dict[str, Any]) -> str:
    """Old stock (2026-10-20: the Director asked «Бир йилдан ошган товарлар қанча?» and got "not available")."""
    from integrations.org_bot import old_stock

    codes = await old_stock.garmin_codes_now() if args.get("garmin_only") else None
    where = "the Garmin warehouses" if codes is not None else "all warehouses"
    if args.get("idle_90d"):  # 2026-10-21: «омборда бор, лекин 90 кунда сотилмаган энг қиммат 10 та»
        idle, at = await old_stock.load_idle(codes)
        lines = [f"On hand in {where} but NOT sold in the last 90 days (any age), SAP push of "
                 f"{to_local(at):%Y-%m-%d %H:%M}" if at else f"On hand in {where} but not sold in 90 days",
                 f"{len(idle)} rows, ${sum(r.value for r in idle):,.0f} (SAP value, USD). Most valuable first:"]
        lines += [f"- {r.name} ({r.code}) | {r.whs_name or r.whs} | {r.qty:g} pcs | ${r.value:,.0f} | last bought "
                  f"{r.last_buy or 'unknown'}" for r in idle[:40]]
        return "\n".join(lines)
    old, soon, at = await old_stock.load(codes)
    lines = [f"Old stock in {where}, SAP push of {to_local(at):%Y-%m-%d %H:%M}" if at else f"Old stock in {where}",
             f"A year or more: {len(old)} rows, ${sum(r.value for r in old):,.0f} (SAP value, USD); "
             f"{sum(1 for r in old if r.sold90 <= 0)} of them sold nothing in 90 days.",
             f"Within 30 days of a year: {len(soon)} rows, ${sum(r.value for r in soon):,.0f}.",
             "Age = from the item's last purchase date in SAP; display dummies left out. Biggest value first:"]
    for label, rows in (("A YEAR OR MORE", old), ("APPROACHING", soon)):
        for r in rows[:40]:
            lines.append(f"- {label} | {r.name} ({r.code}) | {r.whs_name or r.whs} | {r.qty:g} pcs | ${r.value:,.0f} | "
                         f"last bought {r.last_buy} | sold in 90 days: {r.sold90:g}")
        if len(rows) > 40:
            lines.append(f"- … {len(rows) - 40} more {label.lower()} rows (the full list: /eski)")
    return "\n".join(lines)


def _cell(value: Any) -> str:
    """One value of query_db's table: numbers without exponents, dates as ISO, empty for NULL."""
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    if hasattr(value, "is_finite"):  # Decimal
        if not value.is_finite():
            return str(value)
        return format(value.normalize(), "f") if value == value.to_integral() else format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ", timespec="minutes") if isinstance(value, datetime) else value.isoformat()
    return str(value).replace("\n", " ").replace("|", "/")


def sql_table(names: list[str], rows: list[tuple[Any, ...]], more: bool, max_chars: int = SQL_MAX_CHARS) -> str:
    """query_db's result for the model: a header and one line per row, cut at ``max_chars`` with a note."""
    if not rows:
        return "0 rows."
    lines = [" | ".join(names)]
    used = len(lines[0])
    shown = 0
    for row in rows:
        line = " | ".join(_cell(v) for v in row)
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
        shown += 1
    if shown < len(rows) or more:
        total = f"more than {len(rows)}" if more else str(len(rows))
        lines.append(f"[{shown} of {total} rows shown — aggregate (GROUP BY / SUM) or filter; never present this part "
                     "as the whole]")
    return "\n".join(lines)


async def query_db(args: dict[str, Any]) -> str:
    """One read-only SELECT over the asker's analyst.* views (2026-11-09, «schema first, then rows»).

    Checked by sql_guard, run by db.fetch_analyst as a role that can read nothing else. A refusal or an SQL error
    goes back to the model with the reason and the view's columns, once; after ``SQL_MAX_ERRORS`` the model is told
    to use the other tools. Logs and the audit row keep counts only — never the SQL (it can hold names the Director
    typed) or the rows (the Director's order of 07.10.2026: IT sees no company figures).
    """
    import psycopg

    from integrations.org_bot import sql_catalog, sql_guard

    holder = _sql_scope.get()
    scope = holder[0] if holder else set()
    state = _sql_state.get()
    if state is None:
        state = {}
    allowed, role = sql_catalog.allowed_views(scope), sql_catalog.role_for(scope)
    if not allowed or role is None:
        return "query_db is not in this person's access — say so; use the tools you have."
    if state.get("errors", 0) >= SQL_MAX_ERRORS:
        return "query_db already failed twice in this question — answer with the other tools now."
    state["calls"] = state.get("calls", 0) + 1
    try:
        checked = sql_guard.validate(str(args.get("sql") or ""), allowed)
    except sql_guard.SqlRejected as exc:
        state["errors"] = state.get("errors", 0) + 1
        state["rejected"] = state.get("rejected", 0) + 1
        return f"REJECTED: {exc}. Fix the query and call query_db again (one retry)."
    started = time.monotonic()
    try:
        names, rows, more = await fetch_analyst(checked.sql, role, settings.analyst_sql_timeout,
                                                settings.analyst_sql_max_rows)
    except psycopg.Error as exc:
        state["errors"] = state.get("errors", 0) + 1
        state["sqlstate"] = exc.sqlstate or type(exc).__name__
        diag = getattr(exc, "diag", None)
        message = (getattr(diag, "message_primary", None) or str(exc)).strip()[:300]
        hint = (getattr(diag, "message_hint", None) or "").strip()[:200]
        cols = "; ".join(f"analyst.{v}: {', '.join(sql_catalog.columns(v))}" for v in checked.views)
        log.warning("query_db failed: {} ({} view(s))", exc.sqlstate or type(exc).__name__, len(checked.views))
        return (f"SQL ERROR {exc.sqlstate or ''}: {message}" + (f" HINT: {hint}" if hint else "")
                + (f"\nColumns — {cols}" if cols else "") + "\nFix the query and call query_db again (one retry).")
    ms = int((time.monotonic() - started) * 1000)
    state["rows"] = state.get("rows", 0) + len(rows)
    state["ms"] = state.get("ms", 0) + ms
    state.setdefault("views", [])
    state["views"] += [v for v in checked.views if v not in state["views"]]
    log.info("query_db ok: {} row(s) in {} ms from {} view(s)", len(rows), ms, len(checked.views))
    return sql_table(names, rows, more)


MAX_FILES_PER_ANSWER = doc_tools.MAX_FILES_PER_ANSWER


async def open_screen(args: dict[str, Any]) -> str:
    """Queue one of the bot's own screens for after the answer (screens.py, 19.11)."""
    key = str(args.get("screen") or "")
    mine = _screen_keys.get()
    if key not in mine:
        return f"No such screen {key!r}; one of: {', '.join(mine)}."
    queued = _screens.get()
    if queued is None:
        return "Screens can't be opened here."
    if len(queued) >= screens.MAX_PER_ANSWER:
        return f"At most {screens.MAX_PER_ANSWER} screens per answer."
    queued.append((key, " ".join(str(args.get("person") or "").split())[:80]))
    return (f"«{mine[key][0]}» will be sent right after your answer ({mine[key][1]}). Say so in one line; don't "
            "retype it.")


async def make_document(args: dict[str, Any]) -> str:
    """The AI documenter (17.11): a designed PDF / DOCX / XLSX from the model's block spec (doc_tools.py)."""
    return await doc_tools.run("make_document", args, _files.get(), _today())


async def make_chart(args: dict[str, Any]) -> str:
    return await doc_tools.run("make_chart", args, _files.get(), _today())


async def make_diagram(args: dict[str, Any]) -> str:
    return await doc_tools.run("make_diagram", args, _files.get(), _today())


HANDLERS: dict[str, Callable[[dict[str, Any]], Awaitable[str]]] = {
    "query_db": query_db,
    "data_sources": data_sources,
    "sap_receivables": sap_receivables,
    "sap_records": sap_records,
    "onec_balances": onec_balances,
    "onec_turnovers": onec_turnovers,
    "billz_sales": billz_sales,
    "attendance": attendance,
    "supplier_debt_compare": supplier_debt_compare,
    "didox_documents": didox_documents,
    "garmin_sap": garmin_sap,
    "garmin_data": garmin_data,
    "billz_sap_check": billz_sap_check,
    "old_stock": old_stock_tool,
    "garmin_stock_list": garmin_stock_list,
    "employee_report": employee_report,
    "company_data": company_data,
    "open_screen": open_screen,
    "make_document": make_document,
    "make_chart": make_chart,
    "make_diagram": make_diagram,
}


async def run_tool(name: str, raw_args: Any, allowed: set[str] | None = None) -> str:
    """One tool call: validated, bounded, never raising (the model gets the reason instead).

    ``allowed``: the tool names this asker was offered (None = the Director,
    all) — a call to any other is refused here too, whatever the model sends.
    """
    if allowed is not None and name not in allowed:
        log.warning("Tool {} refused: not in this person's access", name)
        return f"{name} is not in this person's access — say so; you can't look it up for them."
    handler = HANDLERS.get(name)
    if handler is None:
        return f"No such tool {name!r}."
    try:
        args = raw_args if isinstance(raw_args, dict) else json.loads(raw_args or "{}")
    except (TypeError, ValueError):
        args = {}
    if not isinstance(args, dict):
        args = {}
    started = time.monotonic()
    try:
        text = await asyncio.wait_for(handler(args), TOOL_SECONDS)
    except asyncio.TimeoutError:
        log.warning("Tool {} gave no answer in {}s", name, TOOL_SECONDS)
        return (f"{name} did not answer within {TOOL_SECONDS} seconds (the system is slow or busy). Say this part "
                "couldn't be read now and answer from the rest; suggest asking again in a few minutes.")
    except Exception as exc:  # noqa: BLE001 — a system that's down is an answer, not a crash
        log.warning("Tool {} failed after {:.1f}s: {}", name, time.monotonic() - started, type(exc).__name__)
        return f"{name} could not be read right now ({type(exc).__name__}: {str(exc)[:200]}). Say it's unavailable."
    log.info("Tool {} ok in {:.1f}s ({} chars)", name, time.monotonic() - started, len(text))
    if len(text) > TOOL_CHARS:
        text = text[:TOOL_CHARS] + f"\n[CUT: {len(text) - TOOL_CHARS} more characters not shown — narrow the search]"
    return text


def build_user_message(question: str, history: str, today: date, hint: str | None = None, asker: str = "Director") -> str:
    parts = [f"Today is {today.isoformat()} ({today:%A}), Asia/Tashkent."]
    if history:
        parts.append(f"Recent conversation with the {asker} (for follow-ups; re-check data, don't copy old answers):\n{history}")
    if hint:
        parts.append(f"(The router thought this is about: {hint}. Look wherever the answer really is.)")
    parts.append(f'{asker}\'s question:\n"""\n{question}\n"""')
    return "\n\n".join(parts)


def progress_steps(calls: list[dict]) -> str:
    """The status line for a round's tool calls (progress.steps_text over their names and arguments)."""
    from integrations.org_bot.progress import steps_text

    parsed = []
    for c in calls:
        fn = c.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}") if isinstance(fn.get("arguments"), str) else fn.get("arguments")
        except (TypeError, ValueError):
            args = {}
        parsed.append((str(fn.get("name") or ""), args))
    return steps_text(parsed)


async def _say(progress: Any, text: str) -> None:
    """Show a step on the question's status message, if there is one; never fails the answer."""
    if progress is None:
        return
    try:
        await progress.update(text)
    except Exception:  # noqa: BLE001
        pass


async def _sql_ready(scope: set[str] | None) -> bool:
    """query_db can run for this asker: they have views (Director or SAP access) and the database is set up."""
    from integrations.org_bot import sql_catalog

    if not sql_catalog.allowed_views(scope):
        return False
    try:
        return await analyst_sql_ready()
    except Exception:  # noqa: BLE001 — without it the old tools answer
        return False


async def answer(
    question: str, history: str, run_id: uuid.UUID, hint: str | None = None, *,
    employee: dict[str, Any] | None = None, scope: set[str] | None = None, progress: Any = None,
) -> Answer:
    """``_answer`` in one of the ANSWER_SLOTS (2026-11-20: memory) — a waiting question is told it waits."""
    slots = answer_slots()
    if slots.locked():
        await _say(progress, "Олдинги саволлар жавоб топилмоқда, навбатда турибди…")
    async with slots:
        return await _answer(question, history, run_id, hint, employee=employee, scope=scope, progress=progress)


async def _answer(
    question: str, history: str, run_id: uuid.UUID, hint: str | None = None, *,
    employee: dict[str, Any] | None = None, scope: set[str] | None = None, progress: Any = None,
) -> Answer:
    """Look things up with the tools until the model answers; at most ``ops_analyst_max_rounds`` rounds.

    The Director by default; with ``employee`` and ``scope`` (2026-10-10,
    ``data_access.py``) an accountant / finance person, with only the tools
    of the systems they were given, answered in their language.

    Raises:
        OpenRouterError: when the AI itself couldn't be reached (the caller falls back).
    """
    if employee is not None:
        from integrations.org_bot.roles import ROLE_LABELS

        scope = set(scope or ())
        name = (employee.get("full_name") or "").strip() or employee.get("display_name") or "an employee"
        lang = "ru" if employee.get("lang") == "ru" else "uz"
        system = employee_prompt(name, ROLE_LABELS.get(employee.get("role") or "", employee.get("role") or ""), scope, lang)
        asker = "employee"
    else:
        scope, lang, system, asker = None, "uz", ANALYST_SYSTEM_PROMPT, "Director"
    sql_on = bool(settings.analyst_sql_enabled) and await _sql_ready(scope)
    if sql_on:
        from integrations.org_bot import sql_catalog

        system = system + "\n\n" + sql_catalog.render(scope)  # the same text per asker: the provider caches it
    tools = tools_for(scope, sql=sql_on)
    # The screens tool lists the asker's own screens (2026-11-19): the Garmin manager's are his team's.
    screen_keys = screens.SCREENS if employee is None else screens.for_role(employee.get("role"))
    if employee is not None:
        tools = [t for t in tools if t["function"]["name"] != "open_screen"] + (
            [screen_tool(screen_keys, "this person")] if screen_keys and any(
                t["function"]["name"] == "open_screen" for t in tools) else [])
    allowed = None if scope is None else {t["function"]["name"] for t in tools}
    messages: list[dict] = [
        {"role": "system", "content": system},
        {"role": "user", "content": build_user_message(question, history, _today(), hint, asker)},
    ]
    result = Answer(text="")
    _sql_scope.set((scope,))
    _sql_state.set(result.sql)
    _files.set(result.files)
    _screens.set(result.screens)
    _screen_keys.set(screen_keys)
    _kind_cache.set({})
    _media.set(result.media)
    # Reports: the Director anyone's; the Garmin manager his team's (report_calendar.TEAM_OF); nobody else's.
    from integrations.org_bot.report_calendar import TEAM_OF
    _report_roles.set(None if employee is None else TEAM_OF.get(employee.get("role") or "", ()))
    _wants_file.set(bool(FILE_WORDS.search(question)))
    _lang.set(lang)
    async with OpenRouterClient(
        agent=AGENT, run_id=run_id,
        model_override=settings.ops_manager_bot_model, fallback_override=settings.ops_manager_bot_fallback_models,
    ) as ai:
        deadline = time.monotonic() + ANSWER_SECONDS
        for _round in range(max(1, settings.ops_analyst_max_rounds)):
            if time.monotonic() > deadline:  # looked long enough (2026-11-20) — answer from what was found
                log.warning("Analyst stopped looking after {}s", ANSWER_SECONDS)
                break
            result.rounds += 1
            reply = await ai.chat(messages, tools)
            calls = reply.get("tool_calls") or []
            if not calls:
                result.text = reply.get("content") or ""
                return result
            messages.append(reply)
            # The round's lookups run together, not one after another (2026-10-21: answers took 1–2 minutes);
            # the results go back in the order they were asked.
            ran = calls[:MAX_CALLS_PER_ROUND]
            await _say(progress, progress_steps(ran))  # what it is really looking up now (progress.py, 10.11)
            contents = await asyncio.gather(*(run_tool(str((c.get("function") or {}).get("name") or ""),
                                                       (c.get("function") or {}).get("arguments"), allowed) for c in ran))
            for call, content in zip(ran, contents):
                result.tools.append(str((call.get("function") or {}).get("name") or ""))
                messages.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": content})
            for call in calls[MAX_CALLS_PER_ROUND:]:
                messages.append({"role": "tool", "tool_call_id": call.get("id") or "",
                                 "content": "Skipped: too many lookups at once — ask again for what's still needed."})
            from integrations.org_bot.progress import WRITING

            await _say(progress, WRITING)
        messages.append({"role": "user", "content": "That's enough looking up — answer now from what you found."})
        reply = await ai.chat(messages, None)
        result.text = reply.get("content") or ""
    return result
