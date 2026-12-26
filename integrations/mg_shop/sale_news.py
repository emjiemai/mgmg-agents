"""«A sale happened» → the Garmin manager, at once (2026-12-23, the owner: «when sale happens OPS Manager needs to send
notification … to Garmin Manager, Murod aka»; spec 42).

One message from OPS Manager Bot for every new MG receipt: a sale, an exchange, a return, a cancelled sale. Read from MG with the
same read-only user as the SAP gate, but a thing of its own: it works while the gate is ⏸ and never touches ``mg_gate`` or SAP.

When: each time the office program asks (every 20 seconds, in the background, so its answer never waits), and in the API loop
(5 min) when that computer is off. Only receipts made after this was first deployed (the row «start»), today's and yesterday's.

Once per receipt: the row in ``mg_sale_news`` is taken before sending, by one process. A send that failed is tried again, ``TRIES``
times in all. The sums go to the people of ``MG_SALE_NEWS_ROLES`` only (empty = off); the table, the logs and IT get none, and
the buyer's name stays in MG. These messages don't count towards the day's message budget (``budget.NOT_COUNTED``): a good day
in the shop must not push the manager's own task reminders to the next morning.

Primus's receipts (2026-12-24, ``division.py``) go to the roles of ``MG_PRIMUS_SALE_NEWS_ROLES``: the Garmin manager too, for now (the owner, 26.12).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable

import httpx

from integrations.common.config import settings
from integrations.common.logging_setup import setup_logging
from integrations.common.translit import name_to_cyrillic
from integrations.mg_shop import division
from integrations.mg_shop.client import MgShopClient, MgShopError, configured
from integrations.telegram.bot import TelegramBot, escape

AGENT = "mg-sale-news"
log = setup_logging(AGENT)

LOOK_SECONDS = 15    # not more often, however many times the office program asks
RETRY_MINUTES = 3
TRIES = 5
LINES = 20           # goods named in one message
PAY_NAMES = {"cash": "Нақд", "cash 999": "Нақд 999", "bank transfer": "Пул ўтказма"}  # MG's own names; Uzcard, Humo … stay as they are


def _sum(value: Any) -> str:
    return f"{round(float(value or 0)):,}".replace(",", " ") + " сўм"


def _pieces(qty: Any) -> str:
    return f"{float(qty or 0):g}".replace(".", ",") + " дона"


def _goods(items: list[dict[str, Any]], sign: str = "•") -> list[str]:
    lines = [f"{sign} {escape(' '.join(str(i.get('name') or '?').split()))} — {_pieces(i.get('qty'))}, {_sum(i.get('total'))}" for i in items[:LINES]]
    return lines + ([f"… ва яна {len(items) - LINES} хил товар"] if len(items) > LINES else [])


def _paid(receipt: dict[str, Any], sign: int) -> str:
    """How the money came in (1) or went back (-1). With a dash: «Нақд 999 200 000» would read as one number."""
    amounts: dict[str, float] = {}
    for p in receipt.get("payments") or []:
        name, amount = " ".join(str(p.get("name") or "?").split()), float(p.get("amount") or 0) * sign
        if amount > 0:
            name = PAY_NAMES.get(name.lower(), name)
            amounts[name] = amounts.get(name, 0) + amount
    return " · ".join(f"{escape(n)} — {_sum(a)}" for n, a in amounts.items())


def text(receipt: dict[str, Any], original: dict[str, Any] | None = None) -> str:
    """One MG receipt as one message. ``original``: the receipt whose goods came back."""
    from integrations.common.timeutil import to_local, today_local

    items = receipt.get("items") or []
    sold, back = ([i for i in items if (i.get("kind") == "return") is r] for r in (False, True))
    sold_sum, back_sum = (sum(float(i.get("total") or 0) for i in x) for x in (sold, back))
    at = to_local(made_at(receipt))
    old = f" (№{original['number']} чекдан)" if original else ""
    head = ("🛍 <b>Янги сотув</b>" if not back else "🔄 <b>Товар алмаштирилди</b>" if sold else
            "❌ <b>Сотув бекор қилинди</b>" if receipt.get("undoes") else "↩️ <b>Товар қайтарилди</b>") + old
    lines = [f"{head}\n{escape(name_to_cyrillic(str(receipt.get('shop') or '?')))} · чек №{receipt['number']} · "
             + at.strftime("%H:%M" if at.date() == today_local() else "%d.%m %H:%M"), ""]
    if back and sold:
        lines += ["Қайтди:", *_goods(back), "Ўрнига берилди:", *_goods(sold), "",
                  f"Қайтган товар {_sum(back_sum)}, янгиси {_sum(sold_sum)}"]
    elif back:
        lines += [*_goods(back), "", f"<b>Жами: {_sum(back_sum)}</b>"]
    else:
        lines += [*_goods(sold), "", f"<b>Жами: {_sum(sold_sum)}</b>"]
    if (off := sum(float(i.get("discount") or 0) for i in sold)) >= 1:
        lines.append(f"Чегирма: {_sum(off)}")
    if paid := _paid(receipt, 1):
        lines.append(f"Тўлов: {paid}")
    if paid := _paid(receipt, -1):
        lines.append(f"Мижозга қайтарилди: {paid}")
    for name, value in (("Қарзга", (receipt.get("debt") or {}).get("amount")), ("Совға карта", receipt.get("gift")),
                        ("Кешбэк", receipt.get("cashback_used"))):
        if value:
            lines.append(f"{name}: {_sum(value)}")
    sellers = list(dict.fromkeys(name_to_cyrillic(str(i["seller"])) for i in sold or back if i.get("seller")))
    if sellers or receipt.get("cashier"):
        lines.append("Сотувчи: " + escape(", ".join(sellers) or name_to_cyrillic(str(receipt["cashier"]))))
    return "\n".join(lines)


def made_at(receipt: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(receipt["at"]).replace("Z", "+00:00"))


async def people() -> list[dict[str, Any]]:
    from integrations.org_bot import store

    roles = [r.strip() for r in division.now().news_roles.split(",") if r.strip()]
    return [e for role in roles for e in await store.active_employees_by_role(role) if e.get("telegram_user_id")]


class SignIn:
    """The same MG session for every look (asking every 20 seconds must not mean signing in every 20 seconds); after any error
    the next look signs in again. Used under ``_ONE``."""

    mg = division.Own(lambda: None)

    async def __aenter__(self) -> MgShopClient:
        if self.mg.here is None:
            mg = MgShopClient()
            await mg.__aenter__()
            self.mg.here = mg
        return self.mg.here

    async def __aexit__(self, exc_type: Any, *exc: Any) -> None:
        if exc_type is not None and self.mg.here is not None:
            mg, self.mg.here = self.mg.here, None
            await mg.__aexit__(None, None, None)


_ONE = division.Own(asyncio.Lock)
_LAST_LOOK = division.Own(lambda: float("-inf"))


async def look(client: Callable[[], Any] = SignIn) -> None:
    """Is there a new receipt in MG, in either division? Whatever goes wrong here, the next look repeats it; nothing else waits for this."""
    await division.each(lambda: _look(client), lambda d, exc: log.error("Sale messages failed ({}): {}", d.key, type(exc).__name__))


async def _look(client: Callable[[], Any]) -> None:
    if _ONE.here.locked() or time.monotonic() - _LAST_LOOK.here < LOOK_SECONDS:
        return
    async with _ONE.here:
        _LAST_LOOK.here = time.monotonic()
        try:
            await tell_new(client)
        except (MgShopError, httpx.HTTPError) as exc:  # MG asleep or restarting: no news
            log.warning("MG not read: {}", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001
            log.error("Sale messages failed: {}", type(exc).__name__)


async def tell_new(client: Callable[[], Any] = SignIn) -> dict[str, int]:
    """New receipts → one message each, oldest first. Returns counts."""
    from integrations.common.db import execute, fetch_all, fetch_one, log_action
    from integrations.common.timeutil import today_local

    counts = {"told": 0, "failed": 0}
    if settings.bots_frozen or not configured() or not (to := await people()):
        return counts
    start = await fetch_one("SELECT created_at FROM mg_sale_news WHERE receipt_id = 'start'")
    run_id, today = uuid.uuid4(), today_local()
    async with client() as mg:
        rows = [r for r in reversed(await mg.receipt_list(today - timedelta(days=1), today)) if made_at(r) >= start["created_at"]]
        done = {r["receipt_id"] for r in await fetch_all("SELECT receipt_id FROM mg_sale_news WHERE told_at IS NOT NULL OR tries >= %s", (TRIES,))}
        for r in rows:
            if (rid := str(r["id"])) in done:
                continue
            receipt = await mg.receipt(rid)  # read first: a receipt is taken only when its message can be written
            original = await mg.receipt(str(receipt["parent_id"])) if receipt.get("parent_id") else None
            message = text(receipt, original)
            if not await fetch_one(
                    "INSERT INTO mg_sale_news (receipt_id, number, tries) VALUES (%s, %s, 1) ON CONFLICT (receipt_id) DO UPDATE SET "
                    "tries = mg_sale_news.tries + 1, tried_at = now() WHERE mg_sale_news.told_at IS NULL AND mg_sale_news.tries < %s "
                    "AND mg_sale_news.tried_at < now() - make_interval(mins => %s) RETURNING receipt_id", (rid, receipt["number"], TRIES, RETRY_MINUTES)):
                continue  # another process has it, or it failed a moment ago
            if await _send(message, to, run_id):
                await execute("UPDATE mg_sale_news SET told_at = now() WHERE receipt_id = %s", (rid,))
                counts["told"] += 1
            else:
                counts["failed"] += 1
    if any(counts.values()):
        await log_action(agent=AGENT, action="sales_told", target_system="telegram", status="failure" if counts["failed"] else "success",
                         run_id=run_id, mode="notify", payload=counts)
    return counts


async def _send(message: str, to: list[dict[str, Any]], run_id: uuid.UUID) -> bool:
    """To each person; True = at least one has it (then it is not sent again, to anyone)."""
    sent = False
    for person in to:
        try:
            async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()) as bot:
                sent = bool(await bot.send_message(message, chat_id=str(person["telegram_user_id"]))) or sent
        except Exception as exc:  # noqa: BLE001 — one person's blocked chat must not keep it from the others
            log.warning("Sale message not sent: {}", type(exc).__name__)
    return sent
