"""Admin Bot — deterministic employee-access approval, no AI involved.

Onboarding takes two admin decisions, both on this bot:

1. **Access** — someone new messages OPS Manager Bot; the admin gets an
   Accept/Reject card for the person.
2. **Role** — once accepted, they pick a role in OPS Manager Bot; the admin
   gets a second Accept/Reject card for that specific role. Only this second
   Accept registers them. Without it, anyone past step 1 could pick
   Operatsion Direktor and receive every report and give the bot orders.

Admin Bot is admin-only: it is never messaged by employees directly (see the
module docstring in ``ops_manager.py`` for why — Telegram cannot be
cold-messaged, so everything employee-facing, including the role picker, goes
through OPS Manager Bot, the chat the requester already started).
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, Literal

from integrations.common.config import settings
from integrations.common.db import log_action
from integrations.common.logging_setup import setup_logging
from integrations.common.timeutil import now_local, today_local
from integrations.org_bot import data_access, kpi, omai_access, store
from integrations.org_bot.roles import DIRECTOR_ROLE, ROLE_LABELS, ROLE_SLUGS, ROLES
from integrations.telegram import menus
from integrations.telegram.bot import TelegramBot, TelegramError, escape

AGENT = "admin-bot"
log = setup_logging(AGENT)

EMPLOYEE_LIST_COMMANDS = ("/employees", "/users", "/list", "/xodimlar")
# Sends the name question to every employee who hasn't given one (names.py).
ASK_NAMES_COMMANDS = ("/ismlar", "/names")
# Runs the weekly data-quality report (B4) now.
DATA_QUALITY_COMMANDS = ("/sifat", "/quality")
# "/qr" -> the printable feedback QR card (one for the whole company).
QR_COMMAND = "/qr"
# "/qr sharh" -> the Google review cards (/r), one per branch that has its link.
REVIEW_QR_WORDS = ("sharh", "шарҳ", "review", "google")
# "/verifix" -> is Verifix connected, can today and yesterday be read (no names or times).
VERIFIX_COMMAND = "/verifix"
# "/billz" -> is BILLZ connected, and could yesterday be read (no figures).
BILLZ_COMMAND = "/billz"
# "/1c" -> is 1C (Clobus, OData) readable: what's published, are balances readable (no amounts).
ONEC_COMMANDS = ("/1c", "/1с")
# "/didox" -> is Didox (e-invoices) connected, when it was read, how many documents (no amounts, no names), 🔁 read now.
DIDOX_COMMANDS = ("/didox", "/дидокс")
# "/dam" -> the next two weeks; tap a day to make it a day off (or a working day again).
DAY_OFF_COMMANDS = ("/dam", "/damolish", "/dayoff")
# "/grafik" -> who is on "эркин график" (never late/absent in Verifix's reports)
FLEXIBLE_COMMANDS = ("/grafik", "/erkin")
# Verifix people seen in this many days are listed on /grafik.
FLEXIBLE_LOOKBACK_DAYS = 30
DAY_OFF_DAYS = 14
# "/texnik" -> IT's technical report now (tech_report.py; also every morning).
TECH_REPORT_COMMANDS = ("/texnik", "/tech")
# "/aicheck" -> the AI checker on what waits for the Boss; "/aicheck sinov" -> a live test on fixed samples (16.11)
AI_CHECK_COMMANDS = ("/aicheck",)
# "/baza" -> the bot's own tables checked now: stale, test, duplicate rows (db_review.py, 2026-10-17).
DB_REVIEW_COMMANDS = ("/baza", "/база")
# "/lidlar" -> the B2B lead tracker on / off (2026-10-28, the Boss: stop / start) — no figures for IT.
LEADS_COMMANDS = ("/lidlar", "/лидлар")
# "/vazifalar" -> read the duties register now; counts and rows to fix, no targets (2026-11-02)
DUTIES_COMMANDS = ("/vazifalar", "/вазифалар")
# "/elon" (+ text) -> one message to every employee, after a confirm tap.
ANNOUNCE_COMMAND = "/elon"
# What /elon sends when no text is given: the "something went wrong" notice.
TECH_ERROR_TEXT = "кечирасиз, техник хатолик юз берди, бугунги хабарларни инобатга олманг, тез орада тузатамиз"
WEEKDAYS_UZ = ("душанба", "сешанба", "чоршанба", "пайшанба", "жума", "шанба", "якшанба")


def _person_line(request: dict[str, Any]) -> str:
    """Clickable name plus @username, for an admin card."""
    name = request.get("display_name") or str(request["telegram_user_id"])
    username = request.get("telegram_username")
    username_line = f" (@{escape(username)})" if username else ""
    return f'<a href="tg://user?id={request["telegram_user_id"]}">{escape(name)}</a>{username_line}'


async def request_access(
    *,
    telegram_user_id: int,
    telegram_username: str | None,
    display_name: str,
    run_id: uuid.UUID,
) -> Literal["created", "already_pending"]:
    """Create a join request (if none is already pending) and notify the admin.

    Args:
        telegram_user_id: The requester's Telegram numeric id.
        telegram_username: Their @username, if set.
        display_name: Full name for the admin's card.
        run_id: UUID grouping this webhook call's audit rows.

    Returns:
        'created' if a new request was made and the admin notified,
        'already_pending' if the user already has one outstanding — callers
        should not notify the admin again in that case.
    """
    row = await store.create_access_request(
        telegram_user_id=telegram_user_id,
        telegram_username=telegram_username,
        display_name=display_name,
    )
    if row is None:
        return "already_pending"

    text = f"🆕 <b>Кириш сўрови</b>\n\n{_person_line(row)} OPS Manager Bot'га қўшилмоқчи."
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "✅ Қабул қилиш", "callback_data": f"access_approve:{row['id']}"},
                {"text": "❌ Рад этиш", "callback_data": f"access_reject:{row['id']}"},
            ]
        ]
    }

    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        message_ids = await bot.send_message(text, reply_markup=keyboard)

    if message_ids:
        await store.set_access_request_message_id(str(row["id"]), message_ids[0])

    log.info("Access request {} created for telegram_user_id={}", str(row["id"])[:8], telegram_user_id)
    return "created"


def role_decision_keyboard(request_id: str) -> dict[str, Any]:
    """Accept/Reject buttons for a role request card.

    Args:
        request_id: ``access_requests.id``.

    Returns:
        A Telegram ``reply_markup`` dict.
    """
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Қабул қилиш", "callback_data": f"role_approve:{request_id}"},
                {"text": "❌ Рад этиш", "callback_data": f"role_reject:{request_id}"},
            ]
        ]
    }


async def request_role_approval(access_request: dict[str, Any], run_id: uuid.UUID) -> None:
    """Send the admin a card asking to confirm the role someone just picked.

    Args:
        access_request: The ``access_requests`` row, with ``requested_role`` set.
        run_id: UUID grouping this webhook call's audit rows.
    """
    role_slug = access_request["requested_role"]
    role = ROLE_LABELS.get(role_slug, role_slug)
    text = f"🧩 <b>Роль сўрови</b>\n\n{_person_line(access_request)} сўраган роль: <b>{escape(role)}</b>"
    if role_slug == DIRECTOR_ROLE:
        text += (
            "\n\n⚠️ <b>Директор роли</b> — ходимларга топшириқ беради, ҳисобот юбормаганлар рўйхатини, "
            "ходимларнинг хабарларини ва ёзма рухсат сўровларини олади."
        )

    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        message_ids = await bot.send_message(text, reply_markup=role_decision_keyboard(str(access_request["id"])))

    if message_ids:
        await store.set_role_admin_message_id(str(access_request["id"]), message_ids[0])
    log.info("Role request {} ({}) sent to the admin", str(access_request["id"])[:8], role_slug)


async def handle_admin_message(message: dict[str, Any], run_id: uuid.UUID) -> str:
    """Handle a text command sent to Admin Bot by the admin.

    Currently just the employee list/removal tool ("i need this because i am
    testing now, i will give it to them later" — the business owner's own
    words) — gated by ``ADMIN_BOT_ADMIN_USER_ID`` the same way callback
    decisions already are, when it's set.

    Args:
        message: The ``message`` object from a Telegram update.
        run_id: UUID grouping this webhook call's audit rows.

    Returns:
        A short outcome string.
    """
    sender = message.get("from", {})
    admin_id = settings.admin_bot_admin_user_id
    if admin_id and sender.get("id") != admin_id:
        log.warning("Admin command attempted by non-admin telegram_user_id={}", sender.get("id"))
        # Counted in the technical report's security line (tech_report.py).
        await log_action(agent=AGENT, action="unauthorized_admin_command", target_system="telegram",
                         status="skipped", run_id=run_id, target_ref=str(sender.get("id")), mode="read")
        return "unauthorized"

    raw = (message.get("text") or "").strip()
    text = raw.lower()
    if text in DAY_OFF_COMMANDS:
        return await _show_days_off(run_id)
    if text.split()[:1] == [ANNOUNCE_COMMAND]:
        return await _draft_announcement(raw[len(ANNOUNCE_COMMAND):].strip(), sender, run_id)
    if text in EMPLOYEE_LIST_COMMANDS:
        return await _list_employees(run_id)
    if text in ASK_NAMES_COMMANDS:
        return await _ask_names(run_id)
    if text.split()[:1] == [QR_COMMAND]:
        if text.split()[1:2] and text.split()[1] in REVIEW_QR_WORDS:
            return await _send_review_qr(run_id)
        return await _send_qr(run_id)
    if text in DATA_QUALITY_COMMANDS:
        from integrations.common.agent_loader import load_agent  # the agent lives in a hyphenated folder

        return await load_agent("data-quality").check_now(run_id)
    if text == VERIFIX_COMMAND:
        return await _check_verifix(run_id)
    if text in FLEXIBLE_COMMANDS:
        return await _show_flexible(run_id)
    if text == BILLZ_COMMAND:
        return await _check_billz(run_id)
    if text in ONEC_COMMANDS:
        return await _check_onec(run_id)
    if text in DIDOX_COMMANDS:  # e-invoices: connected or not, counts only (didox/sync.py, 2026-12-25)
        return await _show_didox(run_id)
    if text in DB_REVIEW_COMMANDS:  # the bot's own tables checked now (db_review.py)
        from integrations.org_bot import db_review

        return await db_review.send(run_id)
    if text.split()[:1] == ["/lidlar"] and text.split()[1:2] == ["arxiv"]:  # the leads sheet: archive the old (03.11)
        from integrations.org_bot import lead_sheet

        try:
            n = await lead_sheet.preview(run_id)
        except Exception as exc:  # noqa: BLE001
            await tell_admin(f"Лидлар жадвалини ўқиб бўлмади: {escape(str(exc)[:200])}", run_id)
            return "lead_sheet_unreadable"
        text_ = (f"🗂 <b>Лидлар жадвали</b> — {n['rows']} та лид\n"
                 f"• {lead_sheet.CUTOFF:%d.%m} дан олдин қўшилган: <b>{n['old']}</b> та → «{lead_sheet.ARCHIVE_TAB}» варағига кўчирилади "
                 f"(ўчирилмайди) ва B2B'га берилмайди\n• Қолади: {n['keep']} та — янгиси тепада, ҳар бирида № рақами\n"
                 f"• B2B'га берилганлар яшил рангда: {n['given']} та")
        async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
                               default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
            await bot.send_message(text_, reply_markup={"inline_keyboard": [[
                {"text": "✅ Бажариш", "callback_data": f"{lead_sheet.PREFIX}:go"},
                {"text": "❌ Бекор", "callback_data": f"{lead_sheet.PREFIX}:no"}]]})
        return "lead_sheet_preview"
    if text in LEADS_COMMANDS:
        return await _show_lead_switch(run_id)
    if text.split()[:1] == ["/vazifalar"] and text.split()[1:2] == ["sinov"]:  # today's card to me only (03.11)
        from integrations.org_bot import duty_tasks

        me = await store.get_employee_by_telegram_id(sender.get("id"))
        if not me or me.get("status") != "active":
            await tell_admin("🧪 Синов учун OPS Manager ботида ходим сифатида рўйхатдан ўтган бўлишингиз керак.", run_id)
            return "duty_test_no_employee"
        outcome = await duty_tasks.test_send(me, run_id)
        if outcome == "duty_test_nothing":
            await tell_admin("🧪 Бугун сизга реестрдан вазифа тушмади (реестрда вазифангиз йўқ ёки бугун иш куни эмас).", run_id)
        return outcome
    if text.split()[:1] and text.split()[0] in ("/haftalik", "/ҳафталик"):  # 7-day plan's focus questions (21.12)
        return await _show_focus_plan(run_id)
    if text.split()[:1] == ["/mgsap"]:  # MG receipts → SAP document drafts, never sent (mg_shop, 21.12)
        return await _show_mg_sap(text, run_id)
    if text.split()[:1] and text.split()[0] in ("/mgkirim", "/мгкирим"):  # goods SAP received → MG (stock_in.py, 22.12)
        return await _show_mg_stock_in(run_id)
    if text.split()[:1] and text.split()[0] in ("/mgkirim_primus", "/мгкирим_примус", "/mgsotuv_primus", "/мгсотув_примус"):  # the same two for Primus (24.12)
        from integrations.mg_shop import division

        with division.use(division.PRIMUS):
            return await (_show_mg_gate if text.split()[0] in ("/mgsotuv_primus", "/мгсотув_примус") else _show_mg_stock_in)(run_id)
    if text.split()[:1] and text.split()[0] in ("/mgsotuv", "/мгсотув"):  # MG sales → SAP drafts (gate.py, 22.12)
        return await _show_mg_gate(run_id)
    if text in DUTIES_COMMANDS:
        from integrations.org_bot import duties, duty_tasks

        async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
                               default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
            from integrations.common.timeutil import today_local
            from integrations.org_bot import rollout

            await bot.send_message(duties.admin_text(await duties.sync(run_id)) + "\n\n"
                                   + rollout.status_text(await rollout.status(today_local())),
                                   reply_markup={"inline_keyboard": [[duty_tasks.switch_button(await duty_tasks.is_on())]]})
        return "duties_synced"
    if text.split()[:1] and text.split()[0] in AI_CHECK_COMMANDS:  # the AI checker (16.11): «sinov» = live test on samples; else the waiting ones
        import asyncio

        test = text.split()[1:2] == ["sinov"]
        await tell_admin("🧪 Синов бошланди, натижа 1 дақиқа ичида келади." if test
                         else "🤖 Кутилаётган ишлар AI текширувчига юборилди, натижа бир неча дақиқада келади.", run_id)
        task = asyncio.get_running_loop().create_task(_ai_check(test, run_id))
        _AI_CHECK_TASKS.add(task)
        task.add_done_callback(_AI_CHECK_TASKS.discard)
        return "ai_check_started"
    if text in TECH_REPORT_COMMANDS:
        from integrations.org_bot import tech_report

        return "tech_report_" + await tech_report.send(run_id)

    return "ignored"


_AI_CHECK_TASKS: set = set()


async def _ai_check(test: bool, run_id: uuid.UUID) -> None:
    """/aicheck in the background (a dozen AI calls outlast Telegram's webhook wait): counts only to IT."""
    from integrations.org_bot import ai_checker

    try:
        if test:
            results = await ai_checker.self_test(run_id)
            good = sum(1 for _, want, got in results if want == got)
            lines = [f"{'✅' if want == got else '⚠️'} {kind}: кутилган {want}, AI {got}" for kind, want, got in results]
            await tell_admin(f"🧪 AI текширувчи синови: {good}/{len(results)} тўғри\n" + "\n".join(lines), run_id)
            return
        counts = await ai_checker.run_backlog(run_id)
        await tell_admin(f"🤖 AI текширувчи кутилаётган ишларни кўрди: тасдиқлади {counts.get('approve', 0)}, рад этди "
                         f"{counts.get('reject', 0)}, аниқ эмас (раҳбарга қолди) {counts.get('unsure', 0)}, ўтказиб "
                         f"юборилди {counts.get('skipped', 0)}. Номлар ва матнлар сизга кўрсатилмайди.", run_id)
    except Exception as exc:  # noqa: BLE001
        log.error("/aicheck failed: {}", type(exc).__name__)
        await tell_admin(f"⚠️ AI текширувчи ишламади: {type(exc).__name__}", run_id)


async def _show_lead_switch(run_id: uuid.UUID) -> str:
    """/lidlar: whether the B2B lead tracker runs, with ⏸ / ▶️ (on or off only — no leads or sums)."""
    from integrations.org_bot import lead_tracker

    text, keyboard = lead_tracker.admin_view(await store.lead_switch())
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text, reply_markup=keyboard)
    return "lead_switch_shown"


async def _toggle_leads(enabled: bool, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID) -> str:
    """⏸ / ▶️ on /lidlar: the tracker off or on; the Director is told."""
    from integrations.org_bot import lead_tracker

    await lead_tracker.set_switch(enabled, decided_by, True, run_id)
    await _answer(query_id, "▶️ Ёқилди" if enabled else "⏸ Тўхтатилди")
    text, keyboard = lead_tracker.admin_view(await store.lead_switch())
    await _edit(callback, text, keyboard, run_id)
    return "lead_tracker_on" if enabled else "lead_tracker_off"


async def _send_review_qr(run_id: uuid.UUID) -> str:
    """Send the admin the printable Google review cards — one per branch with a review link."""
    import tempfile
    from pathlib import Path

    from integrations.api import review_page
    from integrations.org_bot import qr_card  # local import: Pillow only when needed

    links = review_page.review_urls()
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        if not settings.public_url:
            await bot.send_message("Сервер манзили номаълум — Render'да PUBLIC_BASE_URL ни белгиланг.")
            return "review_qr_no_url"
        if not links:
            await bot.send_message(
                "⭐ <b>Google шарҳ ҳаволалари киритилмаган.</b>\nRender → mgmg-shared: GOOGLE_REVIEW_URLS = "
                "<code>yunusobod=…;vuzgorodok=…;abay=…;minor=…</code> — ҳар бир филиалнинг Google Business "
                "профилидан «Get more reviews» ҳаволаси."
            )
            return "review_qr_no_links"
        folder = Path(tempfile.mkdtemp(prefix="mgmg-review-qr-"))
        for branch in links:
            place = review_page.BRANCH_PLACE[branch]
            url = f"{settings.public_url}{review_page.PAGES[place]}?branch={branch}"
            path = folder / f"qr-google-sharh-{branch}.png"
            path.write_bytes(qr_card.card_png(url, place, stars=True))
            await bot.send_document(
                str(path), chat_id=settings.admin_bot_telegram_chat_id,
                caption=f"⭐ Google шарҳ — {escape(review_page.BRANCH_LABELS['uz_cyrl'][branch])}: {escape(url)}",
            )
        missing = [review_page.BRANCH_LABELS["uz_cyrl"][b] for b in review_page.BRANCH_PLACE if b not in links]
        if missing:
            await bot.send_message("Ҳаволаси йўқ филиаллар (карта чиқмади): " + escape(", ".join(missing)))
    return "review_qr_sent"


async def _send_qr(run_id: uuid.UUID) -> str:
    """Send the admin the printable complaints QR cards — Londry's and Garmin's."""
    import tempfile
    from pathlib import Path

    from integrations.api.feedback_page import BRANCH_PAGES, PAGES
    from integrations.org_bot import qr_card  # local import: Pillow only when needed
    from integrations.org_bot.feedback import BRANCHES, PLACES

    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        if not settings.public_url:
            await bot.send_message("Сервер манзили номаълум — Render'да PUBLIC_BASE_URL ни белгиланг.")
            return "qr_no_url"
        folder = Path(tempfile.mkdtemp(prefix="mgmg-qr-"))
        cards = [(place, f"{business} {BRANCHES[place][branch]}", BRANCH_PAGES[branch], f"{business}-{branch}")
                 for place, business in PLACES.items() if place == "laundry" for branch in BRANCH_PAGES]
        cards += [(place, business, PAGES[place], business) for place, business in PLACES.items() if place != "laundry"]
        for place, label, page, name in cards:  # Londry: a card per branch (2026-11-05); Garmin: one
            url = f"{settings.public_url}{page}"
            path = folder / f"qr-shikoyat-{name.lower()}.png"
            path.write_bytes(qr_card.card_png(url, place))
            await bot.send_document(
                str(path), chat_id=settings.admin_bot_telegram_chat_id, caption=f"{label}: {escape(url)}"
            )
    return "qr_sent"


VERIFIX_DAYS = 7  # /verifix lists this many days, today first


def verifix_days_keyboard(today: date, marked: set[date]) -> dict[str, Any]:
    """A button per day: ⛔ = marked «Verifix ишламади» (tap to take it off), ✅ = judged as usual."""
    days = [today - timedelta(days=i) for i in range(VERIFIX_DAYS)]
    buttons = [{"text": f"{'⛔' if d in marked else '✅'} {d:%d.%m}", "callback_data": f"vbad:{d.isoformat()}"} for d in days]
    return {"inline_keyboard": [buttons[i:i + 4] for i in range(0, len(buttons), 4)]}


def verifix_days_view(stats: dict[date, tuple[int, int]], auto: set[date], today: date,
                      marked: set[date]) -> tuple[str, dict[str, Any]]:
    """/verifix's days (2026-10-24): per day how many of those judged have an arrival mark — counts only, never who."""
    lines = ["🕘 <b>Verifix: кириш белгилари</b> (келганлар / иш куни бўлганлар — фақат сони)"]
    for d in (today - timedelta(days=i) for i in range(VERIFIX_DAYS)):
        judged, came = stats.get(d, (0, 0))
        head = f"{d:%d.%m} {WEEKDAYS_UZ[d.weekday()][:2]}"
        auto_note = " — ⚠️ жуда кам: «маълумот йўқ» деб олинди" if d in auto else ""
        lines.append(f"{head}: {came} / {judged}{auto_note}" if judged else f"{head}: иш куни йўқ")
    lines.append("\n<i>Қурилма ишламаган кунни ✅ → ⛔ қилинг: ўша кун ҳеч ким «келмади» ёки «кечикди» бўлмайди, «нега "
                 "келмадингиз» деб хато сўралганлардан узр сўралади, Директорга хабар берилади. ⛔ ни яна босинг — қайтади.</i>")
    return "\n".join(lines), verifix_days_keyboard(today, marked)


async def _toggle_verifix_day(target: str, query_id: str, decided_by: str, callback: dict[str, Any],
                              run_id: uuid.UUID) -> str:
    """⛔ on /verifix's days: the day the terminals didn't record — or not (2026-10-24)."""
    from integrations.org_bot import excused, names
    from integrations.org_bot.tone import casual

    try:
        day = date.fromisoformat(target)
    except ValueError:
        await _answer(query_id, "Номаълум кун")
        return "unrecognized"
    today = today_local()
    if not today - timedelta(days=VERIFIX_DAYS - 1) <= day <= today:
        await _answer(query_id, "Рўйхат эскирган — /verifix ни қайта очинг")
        return "unrecognized"
    marked = await store.toggle_verifix_bad_day(day, decided_by)
    sorry = 0
    async with TelegramBot(agent=AGENT, run_id=run_id,
                           bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()) as ops:
        if marked:
            for row in await store.withdraw_absent_asks(day):
                name = escape(names.call_name(row))
                try:
                    await ops.send_message(casual(
                        f"{name}, кечирасиз, {day:%d.%m} куни Verifix қурилмаси келишларни ёзмаган экан, шунинг учун "
                        "«ишга келмадингиз» деган савол хато юборилди, жавоб бериш шарт эмас, раҳмат",
                        keep=[name, "Verifix"]), chat_id=str(row["telegram_user_id"]))
                    sorry += 1
                except TelegramError as exc:
                    log.error("Apology not sent: {}", type(exc).__name__)
        note = (f"⛔ Verifix {day:%d.%m} куни келишларни ёзмаган (IT белгилади): ўша кун ҳеч ким «келмади» ёки «кечикди» "
                "деб ҳисобланмайди" + (f"; «келмадингиз» деб хато сўралган {sorry} кишидан узр сўралди" if sorry else "")
                if marked else f"✅ Verifix {day:%d.%m}: «ишламади» белгиси олиб ташланди — ўша кун давомати яна ҳисобланади")
        for boss in await store.active_employees_by_role(DIRECTOR_ROLE):
            try:
                await ops.send_message(note, chat_id=str(boss["telegram_user_id"]))
            except TelegramError as exc:
                log.error("Director not told of a Verifix day: {}", type(exc).__name__)
    excused._forget_pulse()  # noqa: SLF001
    await log_action(agent=AGENT, action="verifix_day_marked" if marked else "verifix_day_cleared", target_system="postgres",
                     status="success", run_id=run_id, mode="write",
                     payload={"by": decided_by, "day": day.isoformat(), "apologised": sorry})
    message = callback.get("message") or {}
    if message.get("message_id") and (message.get("chat") or {}).get("id"):
        async with TelegramBot(agent=AGENT, run_id=run_id,
                               bot_token=settings.admin_bot_telegram_bot_token.get_secret_value()) as bot:
            await bot._call("editMessageReplyMarkup", {  # noqa: SLF001 — only the buttons change
                "chat_id": str(message["chat"]["id"]), "message_id": message["message_id"],
                "reply_markup": verifix_days_keyboard(today, await store.verifix_bad_days(
                    today - timedelta(days=VERIFIX_DAYS - 1), today))}, mode="write", target_ref=str(message["chat"]["id"]))
    await _answer(query_id, f"{day:%d.%m} — {'Verifix ишламади' if marked else 'одатдагидек'}"
                  + (f", {sorry} кишидан узр сўралди" if sorry else ""))
    return "verifix_day_marked" if marked else "verifix_day_cleared"


async def _check_verifix(run_id: uuid.UUID) -> str:
    """Admin Bot /verifix: can we read Verifix — today and the brief's yesterday (no names or times)."""
    from integrations.verifix import attendance
    from integrations.verifix.client import VerifixClient

    if not settings.verifix_configured:
        text, outcome = (
            "🕘 <b>Verifix уланмаган.</b>\n"
            "Render → mgmg-shared, икки йўлдан бири:\n"
            "• VERIFIX_LOGIN (масалан admins@emjiem), VERIFIX_PASSWORD ва VERIFIX_FILIAL_ID (ташкилот ID);\n"
            "• ёки VERIFIX_CLIENT_ID ва VERIFIX_CLIENT_SECRET (Verifix: Внешние системы → "
            "«Клиенты OAuth2 для сервера для компании»).",
            "verifix_not_configured",
        )
    else:
        today = today_local()
        try:
            async with VerifixClient(agent=AGENT, run_id=run_id) as client:
                organisation = (await client.organisation()).get("filial_name") or "—"
                raw_kinds = await client.time_kinds()
                rows = await client.timesheet(today, today)
        except Exception as exc:  # noqa: BLE001 — the admin needs the reason, not a stack trace
            log.error("Verifix check failed: {}", exc)
            text, outcome = f"❌ <b>Verifix'га уланиб бўлмади.</b>\n{escape(str(exc)[:300])}{_verifix_hint(exc)}", "verifix_failed"
        else:
            # Connection only (the Director's order of 07.10.2026: IT doesn't
            # see other people's attendance) — counts of rows, never names or times.
            text, outcome = (
                f"✅ <b>Verifix уланди.</b> Ташкилот: {escape(organisation)}\n"
                f"Бугунги табел ўқилди: {len(rows)} қатор. Вақт турлари: {len(raw_kinds)} та.\n"
                f"Кечикиш чегараси: {settings.verifix_late_grace_minutes} дақиқа.",
                "verifix_ok",
            )
            # The path the 08:00 brief takes: yesterday, the whole day.
            yesterday = today - timedelta(days=1)
            try:
                await attendance.load(yesterday, yesterday, run_id=run_id, agent=AGENT)
            except Exception as exc:  # noqa: BLE001 — show the reason the brief would hit
                log.error("Verifix yesterday (brief path) failed: {!r}", exc)
                text += f"\n\n⚠️ <b>Кечаги давомат (брифинг йўли) олинмади:</b>\n{escape(_error_text(exc))}"
                outcome = "verifix_yesterday_failed"
            else:
                text += "\nКечаги давомат (брифинг йўли) ўқилди ✅"
            text += "\n\n<i>Давомат тафсилотлари фақат Директорга кўринади.</i>"
    days_view = None
    if outcome in ("verifix_ok", "verifix_yesterday_failed"):
        # The last days' arrival marks — counts only (2026-10-24): a day the terminals didn't record is marked here.
        today = today_local()
        try:
            first = today - timedelta(days=VERIFIX_DAYS - 1)
            recs = await attendance.load(first, today, run_id=run_id, agent=AGENT, now=now_local().replace(tzinfo=None))
            days_view = verifix_days_view(attendance.day_stats(recs), attendance.broken_days(recs, today), today,
                                          await store.verifix_bad_days(first, today))
        except Exception as exc:  # noqa: BLE001 — the connection check above still goes
            log.error("Verifix days not read: {}", type(exc).__name__)
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text)
        if days_view is not None:
            await bot.send_message(days_view[0], reply_markup=days_view[1])
    return outcome


async def _check_billz(run_id: uuid.UUID) -> str:
    """Admin Bot /billz: can we read BILLZ, and could yesterday be read (no sales figures)."""
    from datetime import timedelta

    from integrations.billz.client import BillzClient

    if not settings.billz_configured:
        text, outcome = (
            "🛍 <b>Billz уланмаган.</b>\nRender → mgmg-shared: BILLZ_SECRET_TOKEN ни киритинг "
            "(Billz: Настройки → Компания → Ключи интеграции).",
            "billz_not_configured",
        )
    else:
        yesterday = today_local() - timedelta(days=1)
        try:
            async with BillzClient(agent=AGENT, run_id=run_id) as client:
                shops = await client.shops()
                rows = await client.shop_days(yesterday, yesterday)
        except Exception as exc:  # noqa: BLE001 — the admin needs the reason
            log.error("BILLZ check failed: {}", exc)
            hint = ""
            if "HTTP 403" in str(exc) or "HTTP 401" in str(exc):
                hint = "\n\nКалит нотўғри ёки ўчирилган — Billz'да янги калит яратиб, Render'га қайта киритинг."
            text, outcome = f"❌ <b>Billz'га уланиб бўлмади.</b>\n{escape(str(exc)[:300])}{hint}", "billz_failed"
        else:
            # Connection only (the Director's order of 07.10.2026): no sales figures for IT.
            text, outcome = (
                f"✅ <b>Billz уланди.</b> Дўконлар: {len(shops)} та.\n"
                f"Кечаги ҳисобот ўқилди: {len(rows)} қатор.\n\n"
                "<i>Савдо рақамлари фақат Директорга кўринади (брифинг ва бот).</i>",
                "billz_ok",
            )
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text)
    return outcome


async def _show_didox(run_id: uuid.UUID) -> str:
    from integrations.didox import sync as didox

    text, keyboard = await didox.screen()
    async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
                           default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
        await bot.send_message(text, reply_markup=keyboard)
    return "didox_shown"


async def _read_didox(callback: dict[str, Any], run_id: uuid.UUID) -> None:
    """🔁 on /didox, in the background: the first reading of a year outlasts Telegram's wait."""
    from integrations.didox import sync as didox

    try:
        await didox.read_now(run_id, by_hand=True)
    except Exception as exc:  # noqa: BLE001 — the screen says what is known
        log.error("Didox not read: {}", type(exc).__name__)
    await _edit(callback, *await didox.screen(), run_id)


async def _check_onec(run_id: uuid.UUID) -> str:
    """Admin Bot /1c: log in to 1C over OData and report what the bot can see."""
    from integrations.onec import discover
    from integrations.onec.client import OneCClient

    if not settings.onec_configured:
        text, outcome = (
            "📒 <b>1C уланмаган.</b>\nRender → mgmg-shared: ONEC_ODATA_URL "
            "(https://clobus.uz/a/acc313/61458/odata/standard.odata/), ONEC_LOGIN (mgmg_bot_odata) "
            "ва ONEC_PASSWORD ни киритинг.",
            "onec_not_configured",
        )
    else:
        try:
            async with OneCClient(agent=AGENT, run_id=run_id) as client:
                report = await discover.run(client, now_local().replace(tzinfo=None))
        except Exception as exc:  # noqa: BLE001
            log.error("1C check failed: {!r}", exc)
            report = {"sets": [], "accounts": [], "fields": [], "balances": {}, "errors": [_error_text(exc)]}
        text, outcome = _onec_text(report), ("onec_ok" if report["sets"] else "onec_failed")
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text)
    return outcome


def _onec_text(report: dict) -> str:
    """The /1c report: what's published, money accounts, balance fields, problems."""
    from integrations.onec import discover

    if not report["sets"]:
        reason = escape("; ".join(report["errors"])[:500]) or "жавоб йўқ"
        hint = ""
        if "401" in reason:
            hint = "\n\nЛогин ёки парол нотўғри (ONEC_LOGIN / ONEC_PASSWORD)."
        elif "404" in reason:
            hint = "\n\nМанзил нотўғри: ONEC_ODATA_URL …/odata/standard.odata/ билан тугасин."
        return f"❌ <b>1C'га уланиб бўлмади.</b>\n{reason}{hint}"
    lines = [f"✅ <b>1C уланди.</b> Очиқ объектлар: {len(report['sets'])} та."]
    risky = discover.sensitive(report["sets"])
    if risky:
        lines.append(
            f"⚠️ Иш ҳақи ва шахсий маълумотлар ҳам очиқ ({len(risky)} та, масалан: "
            f"{escape(', '.join(risky[:4]))}). Ботга керак эмас — OData созламаларидаги «Состав»дан олиб ташланг."
        )
    # Accounts and whether their balances are readable — never the amounts
    # (the Director's order of 07.10.2026: IT doesn't see the company's money).
    accounts = report["accounts"]
    readable = sum(1 for a in accounts if a["code"] in report["balances"])
    lines.append(f"\n💰 Пул ҳисобварақлари (5000-синф): {len(accounts)} та, қолдиғи ўқилди: {readable} та")
    lines.append(
        f"\nҚолдиқ майдонлари: {escape(', '.join(report['fields'][:8]) or 'топилмади')}"
        + (f" (ҳисобда: {escape(report['amount_field'])})" if report.get("amount_field") else "")
    )
    if report["errors"]:
        lines.append("\n<i>" + escape("; ".join(report["errors"])[:600]) + "</i>")
    lines.append("\n<i>Қолдиқ суммалари фақат Директорга кўринади (брифинг «Касса» ва бот).</i>")
    return "\n".join(lines)


def _error_text(exc: Exception) -> str:
    """The error's type and message — a timeout's message is often empty, so the type matters."""
    message = str(exc).strip()
    return f"{type(exc).__name__}: {message[:300]}" if message else type(exc).__name__


def _verifix_hint(exc: Exception) -> str:
    """What to fix, for the errors people actually hit."""
    message = str(exc)
    if settings.verifix_auth == "basic" and ("HTTP 401" in message or "HTTP 403" in message):
        return ("\n\nЛогин, парол ёки VERIFIX_FILIAL_ID нотўғри. Логин «фойдаланувчи@компания» "
                "кўринишида бўлсин (масалан admins@emjiem).")
    if "HTTP 401" in message or "invalid_client" in message or ("HTTP 400" in message and "token" in message):
        return "\n\nclient_id ёки client_secret нотўғри — Verifix'даги қийматларни қайта нусхаланг."
    if "HTTP 403" in message:
        return ("\n\nРолда рухсат етишмайди: «Отчет по посещениям» ва «Виды времени» "
                "формаларини ролга бириктиринг.")
    return ""


async def _ask_names(run_id: uuid.UUID) -> str:
    """Ask every employee without a name for it now, and tell the admin how many."""
    from integrations.org_bot import names  # local import: names -> store is fine, keeps admin light

    asked = await names.ask_missing_names(run_id)
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        if asked:
            await bot.send_message(f"👤 {asked} та ходимдан исм ва фамилияси сўралди.")
        else:
            await bot.send_message("👤 Сўрайдиган ходим қолмади — ҳамма исмини ёзган ёки аллақачон сўралган.")
    return "names_asked"


def employee_list_view(employees: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """The /xodimlar list: every active employee, one button each to open their card."""
    if not employees:
        return "Рўйхатдан ўтган ходимлар йўқ.", {"inline_keyboard": []}
    lines = ["<b>Рўйхатдан ўтган ходимлар</b>\n"]
    buttons = []
    for emp in employees:
        label = ROLE_LABELS.get(emp["role"], emp["role"])
        username = f" (@{escape(emp['telegram_username'])})" if emp.get("telegram_username") else ""
        full_name = (emp.get("full_name") or "").strip()
        name = escape(full_name) if full_name else f"{escape(emp['display_name'])} <i>(исм ёзилмаган)</i>"
        weekend = [d for d, on in (("шанба", emp.get("works_saturday")), ("якшанба", emp.get("works_sunday"))) if on]
        if emp.get("work_days"):
            schedule = f" <i>({escape(workdays_text(emp))})</i>"
        else:
            schedule = f" <i>(+ {', '.join(weekend)})</i>" if weekend else ""
        lines.append(f"• {name}{username} — {label}{schedule}")
        buttons.append([{"text": f"👤 {full_name or emp['display_name']} ({label})", "callback_data": f"emp:{emp['id']}"}])
    lines.append(
        "\n<i>Ходимни танланг: исм, роль ёки ўчириш. "
        "Исм ёзмаганлардан сўраш: /ismlar · Маълумот сифати: /sifat · QR код: /qr · Давомат: /verifix · "
        "Эркин график: /grafik</i>"
    )
    return "\n".join(lines), {"inline_keyboard": buttons}


def employee_card(emp: dict[str, Any], note: str = "") -> tuple[str, dict[str, Any]]:
    """One employee's card: who they are, and what the admin can change."""
    full_name = (emp.get("full_name") or "").strip()
    role = ROLE_LABELS.get(emp["role"], emp["role"])
    username = f" (@{escape(emp['telegram_username'])})" if emp.get("telegram_username") else ""
    lines = [
        f"👤 <b>{escape(full_name)}</b>" if full_name else "👤 <i>исм ёзилмаган</i>",
        f"Роль: {escape(role)}",
        f"Телеграм: {escape(emp['display_name'])}{username}",
    ]
    if emp["role"] == DIRECTOR_ROLE:
        lines.append("<i>Директорга савол юборилмайди: исми кейинги ёзма рухсат қарорида сўралади.</i>")
    else:
        if kpi.asked_for_reports(emp):  # the days matter only for report asks
            lines.append(f"Иш кунлари: {workdays_text(emp)}")
        lines.append(f"Мурожаат: {escape(address_text(emp))}")
        lines.append(f"AI ёрдамчи: {'ўчирилган' if emp.get('ai_chat_off') else 'ёқилган'}")
        if kpi.asked_for_reports(emp):
            lines.append(f"Кунлик ҳисобот (16:00): {'ўчирилган' if emp.get('reports_off') else 'ёқилган'}")
        else:
            lines.append("Кунлик ҳисобот: сўралмайди (жамоасининг ҳисоботларини /hisobotlar да кўради)")
        lines.append(f"Вазифалари: {'юкланган' if (emp.get('responsibilities') or '').strip() else 'ҳали юкланмаган'}")
        lines.append(f"AI жавоб тили: {data_access.lang_label(emp)}")
        lines.append(data_access.card_line(emp))
        if is_team_manager(emp):  # 12.11: who gets the escalation ladder's step when he isn't at work
            lines.append(f"Ўринбосар: {escape(emp.get('deputy_name') or ('белгиланган' if emp.get('deputy_employee_id') else 'йўқ'))}")
    lines.append(omai_access.card_line(emp))  # the warehouse manager's own bot (2026-12-02)
    if note:
        lines += ["", note]
    employee_id = emp["id"]
    rows = [
        [{"text": "✏️ Исмни қайта сўраш", "callback_data": f"rename:{employee_id}"}],
        [{"text": "🔁 Ролни ўзгартириш", "callback_data": f"rerole:{employee_id}"}],
    ]
    if emp["role"] in kpi.OWN_SCHEDULE_ROLES:
        # Shift workers (Garmin shops, 2026-10-17): their own week, seven days — asked for a report only on ✅ days.
        week = kpi.week_of(emp)
        day_buttons = [{"text": f"{'✅' if week[i] == '1' else '☐'} {kpi.WEEK_SHORT[i]}", "callback_data": f"wd{i}:{employee_id}"}
                       for i in range(7)]
        rows += [day_buttons[:4], day_buttons[4:]]
    elif kpi.asked_for_reports(emp):  # the Director and the Garmin manager aren't asked for daily reports
        rows.append(
            [
                {"text": f"{'✅' if emp.get('works_saturday') else '☐'} Шанба", "callback_data": f"wsat:{employee_id}"},
                {"text": f"{'✅' if emp.get('works_sunday') else '☐'} Якшанба", "callback_data": f"wsun:{employee_id}"},
            ]
        )
    # Everyone but the Director (2026-10-24: since 17.10 the Garmin shop staff's card showed only their week —
    # these sat under the «elif» above by mistake).
    if emp["role"] != DIRECTOR_ROLE:
        # The month's report squares, green / red / grey by the admin (report_sheet.py, 2026-10-24).
        if kpi.asked_for_reports(emp):
            rows.append([{"text": "📊 Ҳисобот варағи (ой)", "callback_data": f"rsh:{employee_id}"}])
        # How friendly messages (report asks) address them; only the
        # admin sets ака/опа — it's never guessed from the name.
        rows.append([{"text": "🗣 Мурожаат: исм → ака → опа", "callback_data": f"addr:{employee_id}"}])
        # The work AI answers their messages (ai_chat.py); off = the bot only takes reports, tasks, leads.
        rows.append([{"text": f"🤖 AI ёрдамчи: {'⛔ ўчирилган' if emp.get('ai_chat_off') else '✅ ёқилган'}",
                      "callback_data": f"aich:{employee_id}"}])
        # Daily reports off for this person: no 16:00 ask, no 17:00 reminder, never counted as missed.
        if kpi.asked_for_reports(emp):
            rows.append([{"text": f"📝 Кунлик ҳисобот: {'⛔ ўчирилган' if emp.get('reports_off') else '✅ ёқилган'}",
                          "callback_data": f"rpof:{employee_id}"}])
        # The AI answers in Uzbek, or Russian for someone who reads it better (2026-10-10).
        rows.append([{"text": f"🌐 AI тили: {data_access.lang_label(emp)}", "callback_data": f"lng:{employee_id}"}])
        # Company data through the bot — Бухгалтерия and Молия only; the Director is told (data_access.py).
        access_buttons = data_access.card_buttons(emp)
        if access_buttons:
            rows.append(access_buttons)
        # A department manager's deputy (2026-11-12): one of his team; the Director is told of each change.
        if is_team_manager(emp):
            rows.append([{"text": "👥 Ўринбосар", "callback_data": f"dep:{employee_id}"}])
    # OMAI, the warehouse manager (separate service, own bot): the person's role there (omai_access.py, 2026-12-02).
    rows.append([omai_access.card_button(emp)])
    rows += [
        [{"text": "🗑 Ўчириш", "callback_data": f"rmask:{employee_id}"}],
        [{"text": "← Рўйхат", "callback_data": "emplist:all"}],
    ]
    return "\n".join(lines), {"inline_keyboard": rows}


def is_team_manager(emp: dict[str, Any]) -> bool:
    """A department manager with a team (report_calendar.TEAM_OF) — the only role that can have a deputy."""
    from integrations.org_bot.report_calendar import TEAM_OF

    return emp.get("role") in TEAM_OF


def _person_name(emp: dict[str, Any] | None) -> str:
    if not emp:
        return "—"
    return (emp.get("full_name") or "").strip() or emp.get("display_name") or "—"


def deputy_picker_view(manager: dict[str, Any], candidates: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Pick a manager's deputy from his team. A button carries the first 8 characters of the person's id (≤ 64 bytes),
    matched again against the team on the tap."""
    text = (f"👥 <b>{escape(_person_name(manager))}</b> учун ўринбосар:\n"
            "<i>У ишда бўлмаган куни муддати ўтган ва тўсиқда турган топшириқлар ўринбосарга боради. "
            "Директорга хабар берилади.</i>")
    current = str(manager.get("deputy_employee_id") or "")
    rows = [[{"text": f"{'✅ ' if str(p['id']) == current else ''}{_person_name(p)}",
              "callback_data": f"dps:{str(p['id'])[:8]}:{manager['id']}"}] for p in candidates[:30]]
    if not candidates:
        text += "\n\n<i>Жамоасида фаол ходим йўқ.</i>"
    if current:
        rows.append([{"text": "❌ Ўринбосарсиз", "callback_data": f"dps:x:{manager['id']}"}])
    rows.append([{"text": "← Орқага", "callback_data": f"emp:{manager['id']}"}])
    return text, {"inline_keyboard": rows}


def deputy_director_text(manager: dict[str, Any], deputy: dict[str, Any] | None, by: str, reason: str = "") -> str:
    """What the Director is told when a manager's deputy changes (names only)."""
    head = (f"👥 <b>{escape(_person_name(manager))}</b> ўринбосари: <b>{escape(_person_name(deputy))}</b>"
            if deputy else f"👥 <b>{escape(_person_name(manager))}</b> ўринбосари олиб ташланди")
    return head + (f"\n<i>{escape(reason)}</i>" if reason else "") + f"\n<i>Ўзгартирди: {escape(by)}</i>"


async def _with_deputy(emp: dict[str, Any]) -> dict[str, Any]:
    """The card row with the deputy's name (only a manager has one)."""
    if not emp or not emp.get("deputy_employee_id"):
        return emp
    deputy = await store.get_employee(str(emp["deputy_employee_id"]))
    return {**emp, "deputy_name": _person_name(deputy)} if deputy else emp


async def _tell_director_text(text: str, run_id: uuid.UUID, keyboard: dict[str, Any] | None = None) -> None:
    """A notice to every active Director in OPS Manager Bot (with buttons when given); never fatal."""
    try:
        directors = await store.active_employees_by_role(DIRECTOR_ROLE)
        async with TelegramBot(
            agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()
        ) as bot:
            for director in directors:
                try:
                    await bot.send_message(text, chat_id=str(director["telegram_user_id"]), reply_markup=keyboard)
                except TelegramError as exc:
                    log.warning("Could not tell the Director: {}", type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 — the change itself already happened
        log.error("Director notice failed: {}", type(exc).__name__)


async def _tell_deputies_cleared(managers: list[dict[str, Any]] | None, by: str, reason: str, run_id: uuid.UUID) -> None:
    """Someone left / changed role and a deputy link went with it: the Director hears of each manager's change."""
    for manager in managers or []:
        await _tell_director_text(deputy_director_text(manager, None, by, reason), run_id)


def address_text(emp: dict[str, Any]) -> str:
    """How the bot addresses this person in friendly messages, e.g. "алишер ака"."""
    from integrations.org_bot import names  # local import keeps admin light

    return (names.call_name(emp) or "—").lower()


def workdays_text(emp: dict[str, Any]) -> str:
    """"Душанба–Жума + шанба", or their own week "Ду, Се, Жу, Ша, Як" — the days they are asked for a report."""
    if emp.get("work_days") or emp.get("role") in kpi.OWN_SCHEDULE_ROLES:
        days = [d for d, on in zip(kpi.WEEK_SHORT, kpi.week_of(emp)) if on == "1"]
        return ", ".join(days) if days else "йўқ (ҳисобот сўралмайди)"
    extra = [day for day, on in (("шанба", emp.get("works_saturday")), ("якшанба", emp.get("works_sunday"))) if on]
    return "Душанба–Жума" + (" + " + ", ".join(extra) if extra else "")


def role_picker_view(emp: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Pick someone's new role (their current one isn't offered)."""
    name = (emp.get("full_name") or "").strip() or emp["display_name"]
    text = (
        f"🔁 <b>{escape(name)}</b> учун янги роль:\n"
        "<i>Операцион директор роли — топшириқ беради, ҳисобот юбормаганлар ва ёзма рухсатларни олади.</i>"
    )
    rows = [
        [{"text": role.label, "callback_data": f"cr:{role.slug}:{emp['id']}"}]
        for role in ROLES
        if role.slug != emp["role"]
    ]
    rows.append([{"text": "← Орқага", "callback_data": f"emp:{emp['id']}"}])
    return text, {"inline_keyboard": rows}


def confirm_remove_view(emp: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """One more tap before someone is removed."""
    name = (emp.get("full_name") or "").strip() or emp["display_name"]
    text = f"🗑 <b>{escape(name)}</b> ўчирилсинми?\n<i>Кейин ботдан фойдаланиш учун қайта рўйхатдан ўтиши керак бўлади.</i>"
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "🗑 Ҳа, ўчириш", "callback_data": f"removeuser:{emp['id']}"},
                {"text": "← Бекор", "callback_data": f"emp:{emp['id']}"},
            ]
        ]
    }
    return text, keyboard


def name_request_view(emp: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The card the admin gets when an employee asks (/ism) to change their name."""
    name = (emp.get("full_name") or "").strip() or emp["display_name"]
    role = ROLE_LABELS.get(emp["role"], emp["role"])
    text = f"✏️ <b>Исм ўзгартириш сўрови</b>\n\n{escape(name)} ({escape(role)}) исмини ўзгартирмоқчи."
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "✅ Рухсат бериш", "callback_data": f"nameok:{emp['id']}"},
                {"text": "❌ Рад этиш", "callback_data": f"nameno:{emp['id']}"},
            ]
        ]
    }
    return text, keyboard


def days_off_view(today: date, off: set[date]) -> tuple[str, dict[str, Any]]:
    """The next two weeks as buttons; a day off is marked ✅."""
    days = [today + timedelta(days=i) for i in range(DAY_OFF_DAYS)]
    buttons = [
        {"text": f"{'✅ ' if d in off else ''}{d:%d.%m} {WEEKDAYS_UZ[d.weekday()]}", "callback_data": f"doff:{d.isoformat()}"}
        for d in days
    ]
    marked = ", ".join(f"{d:%d.%m} {WEEKDAYS_UZ[d.weekday()]}" for d in sorted(off) if d >= today)
    text = (
        "📅 <b>Дам олиш кунлари</b>\n\n"
        "Кунни босинг — у дам олиш куни бўлади (✅), яна босинг — иш куни.\n"
        "Дам олиш кунида ходимларга ҳисобот сўрови, кайфият хабарлари, лидлар ва топшириқ эслатмалари "
        "юборилмайди; ҳисобот бермаган деб ҳисобланмайди.\n\n"
        f"Белгиланган: {marked or 'йўқ'}"
    )
    return text, {"inline_keyboard": [buttons[i:i + 2] for i in range(0, len(buttons), 2)]}


async def _show_days_off(run_id: uuid.UUID) -> str:
    today = today_local()
    text, keyboard = days_off_view(today, await store.days_off_between(today, today + timedelta(days=DAY_OFF_DAYS)))
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text, reply_markup=keyboard)
    return "days_off_shown"


# A person's own start time on /grafik (2026-10-22): a tap goes to the next; "Verifix" = the schedule's own start.
START_CHOICES: tuple[str | None, ...] = (None, "08:00", "09:00", "10:00", "11:00")


def next_start(current: str | None) -> str | None:
    """The start time after ``current`` in START_CHOICES (a time not in the list goes back to Verifix's)."""
    if current not in START_CHOICES:
        return None
    return START_CHOICES[(START_CHOICES.index(current) + 1) % len(START_CHOICES)]


def flexible_view(people: dict[str, str], flexible: set[str],
                  starts: dict[str, str] | None = None) -> tuple[str, dict[str, Any]]:
    """/grafik: everyone Verifix knows — a tap on the name marks or unmarks "эркин график", a tap on 🕘 sets
    the person's own start time (2026-10-22).

    Args:
        people: Verifix id -> name (Cyrillic).
        flexible: The ids marked now.
        starts: Verifix id -> "HH:MM", the ones with their own start time.
    """
    starts = starts or {}
    marked = sum(1 for pid in people if pid in flexible)
    text = (
        "🕘 <b>Эркин график ва келиш вақти</b>\n"
        "Эркин графикдагилар брифингда «кечикди» ёки «келмади» деб чиқмайди — фақат сони кўрсатилади.\n"
        "🕘 — шахсий келиш вақти (масалан 10:00): кечикиш шу вақтдан ҳисобланади; «Verifix» — Verifix графиги.\n"
        f"<i>Эркин график: {marked} / {len(people)}. Исмни босинг — белги; 🕘 ни босинг — "
        "Verifix → 08:00 → 09:00 → 10:00 → 11:00.</i>"
    )
    rows = [
        [{"text": f"{'✅' if pid in flexible else '⬜'} {name}", "callback_data": f"flex:{pid}"},
         {"text": f"🕘 {starts.get(pid) or 'Verifix'}", "callback_data": f"fstart:{pid}"}]
        for pid, name in sorted(people.items(), key=lambda kv: kv[1])
    ]
    return text, {"inline_keyboard": rows}


async def _starts_text() -> dict[str, str]:
    return {pid: t.strftime("%H:%M") for pid, t in (await store.attendance_start_times()).items()}


def people_on_keyboard(keyboard: dict[str, Any] | None) -> dict[str, str]:
    """Verifix id -> name, read back from a /grafik keyboard (no Verifix call on a tap)."""
    people: dict[str, str] = {}
    for row in (keyboard or {}).get("inline_keyboard") or []:
        for button in row:
            data = str(button.get("callback_data") or "")
            if data.startswith("flex:"):
                people[data[len("flex:"):]] = str(button.get("text") or "").split(" ", 1)[-1]
    return people


async def _show_flexible(run_id: uuid.UUID) -> str:
    """/grafik: list the people Verifix knows, with their "эркин график" marks."""
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        if not settings.verifix_configured:
            await bot.send_message("🕘 Verifix уланмаган — аввал /verifix.")
            return "flexible_no_verifix"
        from integrations.common.translit import name_to_cyrillic
        from integrations.verifix.client import VerifixClient

        today = today_local()
        try:
            async with VerifixClient(agent=AGENT, run_id=run_id) as client:
                rows = await client.timesheet(today - timedelta(days=FLEXIBLE_LOOKBACK_DAYS), today)
        except Exception as exc:  # noqa: BLE001 — the admin needs the reason
            log.error("Verifix list for /grafik failed: {}", exc)
            await bot.send_message(f"❌ Verifix'дан рўйхат олинмади.\n{escape(str(exc)[:300])}")
            return "flexible_failed"
        people = {
            str(r["employee_id"]): name_to_cyrillic(str(r.get("employee_name") or "")) or f"#{r['employee_id']}"
            for r in rows if r.get("employee_id") is not None
        }
        if not people:
            await bot.send_message("🕘 Verifix'да сўнгги 30 кунда ҳеч ким йўқ.")
            return "flexible_empty"
        text, keyboard = flexible_view(people, await store.flexible_schedule_ids(), await _starts_text())
        await bot.send_message(text, reply_markup=keyboard)
    return "flexible_shown"


async def _toggle_flexible(
    verifix_id: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID
) -> str:
    people = people_on_keyboard((callback.get("message") or {}).get("reply_markup"))
    if verifix_id not in people:
        await _answer(query_id, "Рўйхат эскирган — /grafik ни қайта очинг")
        return "unrecognized"
    name = people[verifix_id]
    now_flexible = await store.toggle_flexible_schedule(verifix_id, name, decided_by)
    await log_action(
        agent=AGENT, action="flexible_set" if now_flexible else "flexible_cleared", target_system="postgres",
        status="success", run_id=run_id, target_ref=verifix_id, mode="write", payload={"by": decided_by, "name": name},
    )
    text, keyboard = flexible_view(people, await store.flexible_schedule_ids(), await _starts_text())
    await _edit(callback, text, keyboard, run_id)
    await _answer(query_id, f"{name} — {'эркин график' if now_flexible else 'одатдаги график'}")
    return "flexible_set" if now_flexible else "flexible_cleared"


async def _cycle_start(
    verifix_id: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID
) -> str:
    """🕘 on /grafik: the person's own start time goes to the next choice (2026-10-22)."""
    from datetime import time as dtime

    people = people_on_keyboard((callback.get("message") or {}).get("reply_markup"))
    if verifix_id not in people:
        await _answer(query_id, "Рўйхат эскирган — /grafik ни қайта очинг")
        return "unrecognized"
    name = people[verifix_id]
    chosen = next_start((await _starts_text()).get(verifix_id))
    await store.set_attendance_start(verifix_id, name, dtime.fromisoformat(chosen) if chosen else None, decided_by)
    await log_action(agent=AGENT, action="start_time_set", target_system="postgres", status="success", run_id=run_id,
                     target_ref=verifix_id, mode="write", payload={"by": decided_by, "start": chosen or "verifix"})
    text, keyboard = flexible_view(people, await store.flexible_schedule_ids(), await _starts_text())
    await _edit(callback, text, keyboard, run_id)
    await _answer(query_id, f"{name} — {chosen or 'Verifix графиги'}")
    return "start_time_set"


async def _report_sheet_action(
    action: str, target: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID
) -> str:
    """📊 Ҳисобот варағи: open a month, move a day green / red / grey, finish (the Director told) — report_sheet.py."""
    from datetime import datetime

    from integrations.org_bot import excused, report_sheet

    if action == "rsx":  # a weekday label or a padding square
        await _answer(query_id, "")
        return "noop"
    employee_id, _, value = target.partition(":")
    employee = await store.get_employee(employee_id)
    if employee is None or employee["status"] != "active" or not kpi.asked_for_reports(employee):
        await _answer(query_id, "Ходим топилмади")
        return "not_found"
    if action == "rsok":
        told = await report_sheet.tell_director(run_id)
        note = "📊 Ҳисобот варағи сақланди" + (" — ўзгаришлар Директорга маълум қилинди." if told else ".")
        text, keyboard = employee_card(employee, note)
        await _edit(callback, text, keyboard, run_id)
        await _answer(query_id, "✅")
        return "report_sheet_done"
    now = now_local()
    month, said = now.date(), ""
    try:
        if action == "rsm":
            month = min(datetime.strptime(value, "%Y%m").date(), now.date())
        elif action == "rsd":
            day = datetime.strptime(value, "%Y%m%d").date()
            rows = await store.report_day_rows(employee_id, day, day)
            before = report_sheet.state(rows[0] if rows else None, bool(await store.excused_days_of(employee_id, day, day)),
                                        day, now)
            if day > now.date():
                goal = "clear" if before == "excused" else "excused"
            else:
                goal = report_sheet.next_target(before)
            await report_sheet.apply(employee, day, goal, int((callback.get("from") or {}).get("id") or 0), now)
            rows = await store.report_day_rows(employee_id, day, day)
            after = report_sheet.state(rows[0] if rows else None, bool(await store.excused_days_of(employee_id, day, day)),
                                       day, now)
            await store.record_cell_edit(employee_id, day, before, after, decided_by)
            excused._forget_pulse()  # noqa: SLF001 — PULSE shows the change at once
            await log_action(agent=AGENT, action="report_cell_set", target_system="postgres", status="success",
                             run_id=run_id, target_ref=employee_id, mode="write",
                             payload={"by": decided_by, "day": day.isoformat(), "from": before, "to": after})
            month, said = day, f"{day:%d.%m} → {report_sheet.WORDS.get(after, after)}"
    except ValueError:
        await _answer(query_id, "Номаълум кун")
        return "unrecognized"
    days = report_sheet.month_days(report_sheet.month_start(month))
    first, last = days[0], days[-1]
    text, keyboard = report_sheet.sheet_view(employee, month, await store.report_day_rows(employee_id, first, last),
                                             await store.excused_days_of(employee_id, first, last), now)
    await _edit(callback, text, keyboard, run_id)
    await _answer(query_id, said)
    return "report_cell_set" if action == "rsd" else "report_sheet_shown"


async def _toggle_day_off(target: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID) -> str:
    try:
        day = date.fromisoformat(target)
    except ValueError:
        await _answer(query_id, "Номаълум сана")
        return "unrecognized"
    now_off = await store.toggle_day_off(day, decided_by)
    await log_action(
        agent=AGENT, action="day_off_set" if now_off else "day_off_cleared", target_system="postgres",
        status="success", run_id=run_id, target_ref=day.isoformat(), mode="write", payload={"by": decided_by},
    )
    today = today_local()
    text, keyboard = days_off_view(today, await store.days_off_between(today, today + timedelta(days=DAY_OFF_DAYS)))
    await _edit(callback, text, keyboard, run_id)
    await _answer(query_id, f"{day:%d.%m} — {'дам олиш куни' if now_off else 'иш куни'}")
    return "day_off_set" if now_off else "day_off_cleared"


def announcement_view(announcement: dict[str, Any], recipients: int) -> tuple[str, dict[str, Any]]:
    """The preview the admin confirms before anything goes out."""
    text = (
        f"📣 <b>Эълон — {recipients} ходимга</b>\n\n{escape(announcement['text'])}\n\n"
        "<i>Барча фаол ходимларга OPS Manager Bot орқали юборилади.</i>"
    )
    keyboard = {"inline_keyboard": [[
        {"text": "✅ Юбориш", "callback_data": f"ann:{announcement['id']}"},
        {"text": "❌ Бекор", "callback_data": f"annx:{announcement['id']}"},
    ]]}
    return text, keyboard


async def _draft_announcement(text: str, sender: dict[str, Any], run_id: uuid.UUID) -> str:
    """/elon [text]: keep it and show the admin a preview with Send/Cancel. No text = the tech-error notice."""
    from integrations.org_bot.tone import casual  # local import keeps admin light

    body = text or casual(TECH_ERROR_TEXT)
    announcement = await store.create_announcement(body, sender.get("username") or str(sender.get("id", "")))
    recipients = len(await store.list_active_employees())
    preview, keyboard = announcement_view(announcement, recipients)
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(preview, reply_markup=keyboard)
    return "announcement_drafted"


async def _send_announcement(target: str, send: bool, query_id: str, callback: dict[str, Any], run_id: uuid.UUID) -> str:
    """Send a confirmed announcement to every active employee, once."""
    if not target.isdigit():
        await _answer(query_id, "Номаълум амал")
        return "unrecognized"
    announcement = await store.claim_announcement(int(target))
    if announcement is None:
        await _answer(query_id, "Аллақачон ҳал қилинган")
        return "announcement_already_handled"
    if not send:
        await store.finish_announcement(announcement["id"], 0)
        await _edit(callback, f"❌ Бекор қилинди\n\n{escape(announcement['text'])}", {"inline_keyboard": []}, run_id)
        await _answer(query_id, "Бекор қилинди")
        return "announcement_cancelled"

    employees = await store.list_active_employees()
    sent = 0
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        for employee in employees:
            try:
                await bot.send_message(escape(announcement["text"]), chat_id=str(employee["telegram_user_id"]))
                sent += 1
            except TelegramError as exc:
                log.error("Announcement {} not delivered to {}: {}", announcement["id"], employee["display_name"], exc)
    await store.finish_announcement(announcement["id"], sent)
    await _edit(callback, f"✅ Юборилди — {sent}/{len(employees)} ходимга\n\n{escape(announcement['text'])}",
                {"inline_keyboard": []}, run_id)
    await _answer(query_id, f"Юборилди: {sent}")
    return "announcement_sent"


async def _list_employees(run_id: uuid.UUID) -> str:
    """Send the admin every active employee, each opening their own card."""
    text, keyboard = employee_list_view(await store.list_active_employees())
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text, reply_markup=keyboard)
    return "listed"


async def request_name_change(employee: dict[str, Any], run_id: uuid.UUID) -> None:
    """Send the admin an employee's own request (/ism) to change their name."""
    text, keyboard = name_request_view(employee)
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        await bot.send_message(text, reply_markup=keyboard)


async def _edit(callback: dict[str, Any], text: str, keyboard: dict[str, Any], run_id: uuid.UUID) -> None:
    """Replace the tapped Admin Bot message with a new view."""
    message = callback.get("message") or {}
    if not (message.get("message_id") and message.get("chat", {}).get("id")):
        return
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        await bot._edit_message(  # noqa: SLF001 — same-package reuse of a generic edit helper
            chat_id=str(message["chat"]["id"]), message_id=message["message_id"], text=text, reply_markup=keyboard
        )


async def _show_mg_sap(text: str, run_id: uuid.UUID) -> str:
    """/mgsap [days ≤ 31]: MG receipts of yesterday and today (or the last N days) → SAP drafts, counts only."""
    from datetime import timedelta

    from integrations.common.timeutil import today_local
    from integrations.mg_shop import client, sap_drafts

    parts = text.split()
    days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() and 1 <= int(parts[1]) <= 31 else 2
    if not client.configured():
        await tell_admin("🧾 MG → SAP: уланмаган. Render'да MG_SHOP_URL, MG_SHOP_LOGIN, MG_SHOP_PASSWORD керак (MG'да фақат "
                         "«View all sales» + «View catalog» ҳуқуқли фойдаланувчи). SAP'га ҳеч нарса юборилмайди — "
                         "фақат қоралама.", run_id)
        return "mg_sap_not_configured"
    day_to = today_local()
    day_from = day_to - timedelta(days=days - 1)
    try:
        drafts, receipts, mode = await sap_drafts.run(day_from, day_to)
    except client.MgShopError as exc:
        log.warning("mg sap drafts failed: {}", exc)
        await tell_admin(f"🧾 MG → SAP: MG ўқилмади — {escape(str(exc))}", run_id)
        return "mg_sap_failed"
    await tell_admin(sap_drafts.summary_text(drafts, receipts, day_from, day_to, mode), run_id)
    return "mg_sap_shown"


def _mg_words(text: str, keyboard: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """An MG screen as the division being worked on says it (mg_shop/division.py, 2026-12-24); Garmin's as it is."""
    from integrations.mg_shop import division

    return division.now().message(text), division.now().keys(keyboard)


async def _show_mg_stock_in(run_id: uuid.UUID) -> str:
    """/mgkirim: goods SAP received at the shops' warehouses → MG imports: state, checks, what waits; ▶️ / ⏸ / 🔁."""
    from integrations.mg_shop import stock_in

    text, keyboard = _mg_words(*await stock_in.screen())
    async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
                           default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
        await bot.send_message(text, reply_markup=keyboard)
    return "mg_stock_in_shown"


async def _show_mg_gate(run_id: uuid.UUID) -> str:
    """/mgsotuv: MG sales → SAP document drafts: state, what waits and why; ▶️ (asked first) / ⏸ / 🔁."""
    from integrations.mg_shop import gate

    text, keyboard = _mg_words(*await gate.screen())
    async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
                           default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
        await bot.send_message(text, reply_markup=keyboard)
    return "mg_gate_shown"


async def _set_mg_gate(target: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID) -> str:
    from integrations.mg_shop import division, finish, gate, give_back

    if target == "askback" or target.startswith(give_back.WHO):  # returns: who may make them, then ▶️
        refused = await give_back.tick_person(target.removeprefix(give_back.WHO), decided_by, run_id) if target != "askback" else ""
        await _answer(query_id, division.now().words(refused))
        await _edit(callback, *_mg_words(*await give_back.people(gate.SWITCH_PREFIX)), run_id)
        return "mg_gate_return_people"
    if target in finish.ASK:  # real invoices / payments: each has its own question
        await _answer(query_id, "")
        await _edit(callback, *_mg_words(finish.ASK[target], finish.ask_buttons(target, gate.SWITCH_PREFIX)), run_id)
        return f"mg_gate_{target}"
    if target == "ask":
        await _answer(query_id, "")
        await _edit(callback, *_mg_words(gate.ASK, gate.ask_buttons()), run_id)
        return "mg_gate_asked"
    own = (*finish.TARGETS, *give_back.TARGETS)
    if target in ("new", "on", "off", "retry", *own):
        refused = await (finish if target in finish.TARGETS else give_back if target in own else gate).set_switch(target, decided_by, run_id)
        await _answer(query_id, division.now().words(refused or "") or ("🔁 Навбатга қайтди" if target == "retry" else "⏸ Тўхтатилди" if target == "off" or target.startswith("no")
                                            else "✅ Давом этади" if target.startswith("ok") else "▶️ Ёқилди"))
        if refused:  # on the screen, not only in the pop-up
            text, keyboard = await gate.screen()
            why = f"❗️ {refused}\n\n" if target in own else gate.NOT_ON
            await _edit(callback, *_mg_words(why + text, keyboard), run_id)
            return "mg_gate_refused"
    elif target == "show":
        await _answer(query_id, "")
    else:
        return "mg_gate_unknown"
    await _edit(callback, *_mg_words(*await gate.screen()), run_id)
    return f"mg_gate_{target}"


async def _load_mg_opening(by: str, run_id: uuid.UUID) -> None:  # a task: it keeps the division it was started in
    from integrations.mg_shop import division, opening

    try:
        text = opening.report(await opening.load(by, run_id))
    except Exception as exc:  # noqa: BLE001 — a background task: say it, don't lose it
        log.error("MG opening stock failed: {}", type(exc).__name__)
        text = f"📥 Бошланғич қолдиқ: хато ({type(exc).__name__}). {opening.NOTHING_LOST}"
    await tell_admin(division.now().message(text), run_id)


async def _set_mg_stock_in(target: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID) -> str:
    from integrations.mg_shop import division, stock_in

    if target == "open":  # the opening stock, also of a warehouse added later: asked first (mg_shop/opening.py, 2026-12-22)
        from integrations.mg_shop import opening

        await _answer(query_id, "")
        await _edit(callback, *_mg_words(await opening.question(), opening.ask_buttons()), run_id)
        return "mg_opening_asked"
    if target == "open2":
        import asyncio

        await _answer(query_id, "📥 Бошланди…")
        await _edit(callback, *_mg_words("📥 Бошланғич қолдиқ киритилмоқда, натижа бир-икки дақиқада келади.", {"inline_keyboard": []}), run_id)
        task = asyncio.get_running_loop().create_task(_load_mg_opening(decided_by, run_id))
        _AI_CHECK_TASKS.add(task)
        task.add_done_callback(_AI_CHECK_TASKS.discard)
        return "mg_opening_started"
    if target == "show":
        await _answer(query_id, "")
    elif target == "now":
        await _answer(query_id, "🔁 Текширилмоқда…")
        res = await stock_in.run(run_id, force=True)
        text = stock_in.notice(res)
        if text:
            await tell_admin(division.now().message(text), run_id)
    elif target in ("new", "on", "off"):
        refused = await stock_in.set_switch(target, decided_by, run_id)
        if refused:
            await _answer(query_id, division.now().words(stock_in.REFUSED[refused]))
            return f"mg_stock_in_{refused}"
        await _answer(query_id, "⏸ Тўхтатилди" if target == "off" else "▶️ Ёқилди")
    elif target in ("price_on", "price_off", "price_now") and division.now().price_list is not None:  # SAP's prices → MG (prices.py, 24.12)
        from integrations.mg_shop import prices

        await _answer(query_id, {"price_on": "💲 Ёқилди", "price_off": "⏸ Тўхтатилди", "price_now": "💲 Янгиланмоқда…"}[target])
        if target == "price_now":
            await prices.again()
            text = prices.notice(await prices.run(run_id), None)
            if text:
                await tell_admin(division.now().message(text), run_id)
        else:
            await prices.set_switch(target == "price_on", decided_by, run_id)
    else:
        return "mg_stock_in_unknown"
    await _edit(callback, *_mg_words(*await stock_in.screen()), run_id)
    return f"mg_stock_in_{target}"


async def _show_focus_plan(run_id: uuid.UUID) -> str:
    """/haftalik: state, today's three questions, the plan's roles → ours, and 🧪 / ▶️ / ⏸ (no answers, no names)."""
    from integrations.common.timeutil import today_local
    from integrations.org_bot import focus_plan

    sw = await focus_plan.switch()
    mode = sw["mode"] if sw else None
    day = today_local()
    text = focus_plan.overview(mode, day, await focus_plan.today_counts(day))
    async with TelegramBot(agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
                           default_chat_id=settings.admin_bot_telegram_chat_id) as bot:
        await bot.send_message(text, reply_markup=focus_plan.switch_buttons(mode))
    return "focus_plan_shown"


async def _set_focus_plan(target: str, clicker: dict[str, Any], query_id: str, decided_by: str,
                          callback: dict[str, Any], run_id: uuid.UUID) -> str:
    """🧪 trial = only the admin's own OPS Manager account; ▶️ live = the plan's roles; ⏸ off."""
    from integrations.org_bot import focus_plan

    me = None
    if target == "trial":
        me = await store.get_employee_by_telegram_id(clicker.get("id"))
        if not me or me.get("status") != "active":
            await _answer(query_id, "Аввал OPS Manager ботида рўйхатдан ўтинг")
            return "focus_trial_no_employee"
    mode = target if target in ("trial", "live") else None
    await focus_plan.set_switch(mode, me["id"] if me else None, decided_by, run_id)
    await _answer(query_id, {"trial": "🧪 Синов ёқилди", "live": "▶️ Ёқилди"}.get(target, "⏸ Тўхтатилди"))
    from integrations.common.timeutil import today_local

    day = today_local()
    await _edit(callback, focus_plan.overview(mode, day, await focus_plan.today_counts(day)),
                focus_plan.switch_buttons(mode), run_id)
    return f"focus_{target}"


async def tell_admin(text: str, run_id: uuid.UUID) -> None:
    """A short notice to the admin in Admin Bot (no figures)."""
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        try:
            await bot.send_message(text)
        except TelegramError as exc:
            log.warning("Could not message the admin: {}", exc)


async def _tell_director_data_access(employee: dict[str, Any], by: str, run_id: uuid.UUID) -> None:
    """Every data-access change goes to the Director in OPS Manager Bot, with ⛔ to close it (data_access.py)."""
    text, keyboard = data_access.director_notice(employee, by)
    directors = await store.active_employees_by_role(DIRECTOR_ROLE)
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        for director in directors:
            try:
                await bot.send_message(text, chat_id=str(director["telegram_user_id"]), reply_markup=keyboard)
            except TelegramError as exc:
                log.warning("Could not tell the Director about data access: {}", exc)


async def _tell_employee(telegram_user_id: int, text: str, run_id: uuid.UUID) -> None:
    """Message an employee on OPS Manager Bot — the chat they already use."""
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.ops_manager_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        try:
            await bot.send_message(text, chat_id=str(telegram_user_id))
        except TelegramError as exc:
            log.warning("Could not message employee {}: {}", telegram_user_id, exc)


EMPLOYEE_ACTIONS = (
    "emp", "emplist", "rename", "rerole", "cr", "rmask", "nameok", "nameno", "wsat", "wsun", "addr", "aich", "chof",
    "rpof", "lng", "dacc", "dep", "dps", "wd0", "wd1", "wd2", "wd3", "wd4", "wd5", "wd6",
    "omai", "omr", "oml",
)


async def _handle_employee_action(
    action: str, target: str, query_id: str, decided_by: str, callback: dict[str, Any], run_id: uuid.UUID
) -> str:
    """The /xodimlar card buttons and the answer to an employee's /ism request.

    A new person on an account, a corrected name, or a move to another
    department: the admin re-asks the name or changes the role here, and each
    change is logged in ``employee_changes``.
    """
    if action == "emplist":
        text, keyboard = employee_list_view(await store.list_active_employees())
        await _edit(callback, text, keyboard, run_id)
        await _answer(query_id, "OK")
        return "employee_list"

    role_slug = None
    system = None
    employee_id = target
    if action == "cr":
        role_slug, _, employee_id = target.partition(":")
        if role_slug not in ROLE_SLUGS:
            await _answer(query_id, "Номаълум роль")
            return "unrecognized"
    deputy_key = None
    if action == "dps":  # 👥 picked: "<first 8 of the deputy's id | x>:<manager id>"
        deputy_key, _, employee_id = target.partition(":")
    if action == "dacc":
        system, _, employee_id = target.partition(":")
        if system not in data_access.SYSTEMS:
            await _answer(query_id, "Номаълум тизим")
            return "unrecognized"
    omai_role: str | None = None
    omai_whs: str | None = None
    if action in ("omr", "oml"):  # "<short>:<id>" / "<short>:<SAP warehouse>:<id>" (omai_access.py)
        short, _, rest = target.partition(":")
        if short not in omai_access.SHORT:
            await _answer(query_id, "Номаълум роль")
            return "unrecognized"
        omai_role = omai_access.SHORT[short]
        employee_id = rest
        if action == "oml":
            omai_whs, _, employee_id = rest.rpartition(":")

    employee = await store.get_employee(employee_id)
    if employee is None or employee["status"] != "active":
        await _answer(query_id, "Ходим топилмади")
        return "not_found"

    if action == "emp":
        text, keyboard = employee_card(await _with_deputy(employee))
        await _edit(callback, text, keyboard, run_id)
    elif action == "dep":
        if not is_team_manager(employee):
            await _answer(query_id, "Фақат бўлим раҳбари учун")
            return "deputy_refused"
        text, keyboard = deputy_picker_view(employee, await store.deputy_candidates(employee))
        await _edit(callback, text, keyboard, run_id)
    elif action == "dps":
        if not is_team_manager(employee):
            await _answer(query_id, "Фақат бўлим раҳбари учун")
            return "deputy_refused"
        deputy = None
        if deputy_key != "x":
            matches = [p for p in await store.deputy_candidates(employee) if str(p["id"]).startswith(deputy_key or "-")]
            if len(matches) != 1:
                await _answer(query_id, "Ходим жамоада топилмади")
                return "deputy_refused"
            deputy = matches[0]
        updated = await store.set_deputy(employee_id, str(deputy["id"]) if deputy else None, decided_by)
        if updated is None:
            await _answer(query_id, "Ўзгармади")
            return "deputy_unchanged"
        note = (f"👥 Ўринбосар: {escape(_person_name(deputy))}. Директорга хабар берилди." if deputy
                else "👥 Ўринбосар олиб ташланди. Директорга хабар берилди.")
        text, keyboard = employee_card(await _with_deputy(updated), note)
        await _edit(callback, text, keyboard, run_id)
        await _tell_director_text(deputy_director_text(updated, deputy, decided_by), run_id)
        await log_action(
            agent=AGENT, action="deputy_changed", target_system="postgres", status="success", run_id=run_id,
            target_ref=employee_id, mode="write", payload={"by": decided_by, "set": deputy is not None},
        )
    elif action == "rerole":
        text, keyboard = role_picker_view(employee)
        await _edit(callback, text, keyboard, run_id)
    elif action == "rmask":
        text, keyboard = confirm_remove_view(employee)
        await _edit(callback, text, keyboard, run_id)
    elif action in ("rename", "nameok"):
        updated = await store.reset_employee_name(employee_id, decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        from integrations.org_bot import names  # local import keeps admin light

        delivered = await names.ask_to_change(updated, run_id)
        if updated["role"] == DIRECTOR_ROLE:
            note = "✏️ Исм ўчирилди — кейинги ёзма рухсат қарорида сўралади."
        elif delivered:
            note = "✏️ Исм қайта сўралди — ходим жавоб бергунча бошқа хабарлари қабул қилинмайди."
        else:
            note = "⚠️ Исм ўчирилди, лекин саволни етказиб бўлмади — ходимнинг кейинги хабарида сўралади."
        if action == "nameok":
            old = (employee.get("full_name") or "").strip() or employee["display_name"]
            await _edit(callback, f"✅ Рухсат берилди — {escape(old)} исмини янгилайди.\n\n<i>{escape(note)}</i>",
                        {"inline_keyboard": []}, run_id)
        else:
            text, keyboard = employee_card(updated, note)
            await _edit(callback, text, keyboard, run_id)
        await log_action(
            agent=AGENT, action="employee_name_reset", target_system="postgres", status="success", run_id=run_id,
            target_ref=employee_id, mode="write", payload={"by": decided_by, "on_request": action == "nameok"},
        )
    elif action in ("wd0", "wd1", "wd2", "wd3", "wd4", "wd5", "wd6"):
        updated = await store.toggle_work_day(employee_id, int(action[2]), decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        text, keyboard = employee_card(updated, f"📅 Ҳисобот сўраладиган кунлар: {workdays_text(updated)}")
        await _edit(callback, text, keyboard, run_id)
    elif action in ("wsat", "wsun"):
        updated = await store.toggle_weekend_day(employee_id, "saturday" if action == "wsat" else "sunday", decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        text, keyboard = employee_card(updated, f"📅 Иш кунлари: {workdays_text(updated)}")
        await _edit(callback, text, keyboard, run_id)
    elif action == "rpof":
        updated = await store.toggle_reports(employee_id, decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        note = "📝 Кунлик ҳисобот бу ходимдан сўралмайди ва эслатилмайди, топширмаган деб саналмайди." \
            if updated["reports_off"] else "📝 Кунлик ҳисобот яна сўралади (16:00)."
        text, keyboard = employee_card(updated, note)
        await _edit(callback, text, keyboard, run_id)
    elif action == "aich":
        updated = await store.toggle_ai_chat(employee_id, decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        note = "🤖 AI ёрдамчи ўчирилди — бот энди фақат ҳисобот ва топшириқларни қабул қилади." if updated["ai_chat_off"] \
            else "🤖 AI ёрдамчи ёқилди."
        text, keyboard = employee_card(updated, note)
        await _edit(callback, text, keyboard, run_id)
    elif action == "lng":
        updated = await store.toggle_lang(employee_id, decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        text, keyboard = employee_card(updated, f"🌐 AI энди {data_access.lang_label(updated)} жавоб беради.")
        await _edit(callback, text, keyboard, run_id)
    elif action == "dacc":
        updated = await store.toggle_data_access(employee_id, system, decided_by)
        if updated is None:
            await _answer(query_id, "Фақат Бухгалтерия ва Молия учун")
            return "data_access_refused"
        have = data_access.granted(updated)
        note = (f"🔐 Бот орқали маълумот: {data_access.label(have)}. Директорга хабар берилди."
                if have else "🔐 Бот орқали маълумотга кириш ёпилди. Директорга хабар берилди.")
        text, keyboard = employee_card(updated, note)
        await _edit(callback, text, keyboard, run_id)
        await _tell_director_data_access(updated, decided_by, run_id)
        await _tell_employee(updated["telegram_user_id"], data_access.employee_notice(updated), run_id)
        await log_action(
            agent=AGENT, action="data_access_changed", target_system="postgres", status="success", run_id=run_id,
            target_ref=employee_id, mode="write", payload={"by": decided_by, "systems": sorted(have)},
        )
    elif action == "addr":
        updated = await store.cycle_address_form(employee_id, decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        text, keyboard = employee_card(updated, f"🗣 Энди шундай мурожаат қилинади: {escape(address_text(updated))}")
        await _edit(callback, text, keyboard, run_id)
    elif action == "nameno":
        name = (employee.get("full_name") or "").strip() or employee["display_name"]
        await _tell_employee(employee["telegram_user_id"], "❌ Админ исм ўзгартириш сўровингизни рад этди.", run_id)
        await _edit(callback, f"❌ Рад этилди — {escape(name)}", {"inline_keyboard": []}, run_id)
    elif action == "omai":
        text, keyboard = omai_access.picker_view(employee)
        await _edit(callback, text, keyboard, run_id)
    elif action == "omr" and omai_role in omai_access.LOCATION_ROLES:
        text, keyboard = omai_access.location_view(employee, omai_role, await store.sap_warehouses())
        await _edit(callback, text, keyboard, run_id)
    elif action in ("omr", "oml"):
        updated = await store.set_omai(employee_id, omai_role or None, omai_whs, decided_by)
        if updated is None:
            await _answer(query_id, "Ходим топилмади")
            return "not_found"
        notice = omai_access.director_notice(employee, updated, decided_by)
        note = f"🏬 OMAI: {escape(omai_access.label(updated))}." + (" Директорга хабар берилди." if notice else "")
        text, keyboard = employee_card(await _with_deputy(updated), note)
        await _edit(callback, text, keyboard, run_id)
        if notice:
            await _tell_director_text(notice[0], run_id, notice[1])
        if omai_access.effective(employee)[:2] != omai_access.effective(updated)[:2]:
            await _tell_employee(updated["telegram_user_id"], omai_access.employee_notice(updated), run_id)
        await log_action(
            agent=AGENT, action="omai_role_changed", target_system="postgres", status="success", run_id=run_id,
            target_ref=employee_id, mode="write",
            payload={"by": decided_by, "role": omai_access.effective(updated)[0] or "none"},
        )
    elif action == "cr":
        changed = await store.change_employee_role(employee_id, role_slug, decided_by)
        if changed is None:
            await _answer(query_id, "Роль ўзгармади")
            return "role_unchanged"
        before, after = changed
        cancelled = after.pop("tasks_cancelled", 0)  # a clean start in the new role (store.change_employee_role)
        await _resend_reviews(after.pop("reviews_to_resend", None), run_id)  # he no longer checks others' proof
        await _release_dependants(after.pop("cancelled_task_ids", None), run_id)  # tasks that waited for his
        await _tell_deputies_cleared(after.pop("deputies_cleared", None), decided_by, "Ходимнинг роли ўзгарди.", run_id)
        if menus.role_menu(before["role"]) or menus.role_menu(after["role"]):  # the ☰ menu follows the role (menus.py)
            await menus.sync_person(after["telegram_user_id"], after["role"])
        # Data access belongs to Бухгалтерия / Молия, and a role-given one (Garmin manager) to that
        # role as the Director confirmed it: any change involving them clears it (data_access.py).
        scoped = after["role"] in data_access.ROLE_SCOPES or before["role"] in data_access.ROLE_SCOPES
        had = data_access.granted(before)
        if (after["role"] not in data_access.ROLES or scoped) and after.get("data_access"):
            closed = await store.clear_data_access(employee_id, decided_by)
            if closed is not None:
                after = closed
        # One notice to the Director: the new role's confirmation request, or that access closed.
        if after["role"] in data_access.ROLE_SCOPES or had:
            await _tell_director_data_access(after, decided_by, run_id)
        old_label = ROLE_LABELS.get(before["role"], before["role"])
        new_label = ROLE_LABELS.get(after["role"], after["role"])
        await _tell_employee(
            after["telegram_user_id"],
            f"🔁 Ролингиз ўзгартирилди: <b>{escape(old_label)}</b> → <b>{escape(new_label)}</b>."
            + (f" Аввалги ролдаги {cancelled} та очиқ топшириқ ёпилди." if cancelled else ""),
            run_id,
        )
        text, keyboard = employee_card(after, f"🔁 Роль ўзгартирилди: {escape(old_label)} → {escape(new_label)}"
                                       + (f"\nАввалги ролдаги {cancelled} та очиқ топшириқ бекор қилинди." if cancelled else ""))
        await _edit(callback, text, keyboard, run_id)
        await log_action(
            agent=AGENT, action="employee_role_changed", target_system="postgres", status="success", run_id=run_id,
            target_ref=employee_id, mode="write", payload={"by": decided_by, "from": before["role"], "to": after["role"]},
        )

    await _answer(query_id, "OK")
    return f"employee_{action}"


async def handle_admin_callback(callback: dict[str, Any], run_id: uuid.UUID) -> str:
    """Resolve a button press on an Admin Bot card.

    Args:
        callback: The ``callback_query`` object from a Telegram update.
        run_id: UUID grouping this webhook call's audit rows.

    Returns:
        A short outcome string: 'approved', 'rejected', 'role_approved',
        'role_rejected', 'removed', an 'already_*' variant, 'not_found',
        'unauthorized', or 'unrecognized'.
    """
    data = callback.get("data", "")
    query_id = callback.get("id", "")
    clicker = callback.get("from", {})
    decided_by = clicker.get("username") or str(clicker.get("id", "unknown"))

    if ":" not in data:
        await _answer(query_id, "Номаълум амал")
        return "unrecognized"

    action, target_id = data.split(":", 1)

    admin_id = settings.admin_bot_admin_user_id
    if admin_id and clicker.get("id") != admin_id:
        log.warning("Admin action attempted by non-admin telegram_user_id={}", clicker.get("id"))
        await log_action(agent=AGENT, action="unauthorized_admin_callback", target_system="telegram",
                         status="skipped", run_id=run_id, target_ref=str(clicker.get("id")), mode="read")
        await _answer(query_id, "Рухсат йўқ")
        return "unauthorized"

    if action == "removeuser":
        return await _handle_remove_user(target_id, query_id, decided_by, callback, run_id)

    if action == "doff":
        return await _toggle_day_off(target_id, query_id, decided_by, callback, run_id)

    if action == "flex":
        return await _toggle_flexible(target_id, query_id, decided_by, callback, run_id)

    if action == "fstart":
        return await _cycle_start(target_id, query_id, decided_by, callback, run_id)

    if action in ("ann", "annx"):
        return await _send_announcement(target_id, action == "ann", query_id, callback, run_id)

    if action in EMPLOYEE_ACTIONS:
        return await _handle_employee_action(action, target_id, query_id, decided_by, callback, run_id)

    if action in ("rsh", "rsm", "rsd", "rsok", "rsx"):  # 📊 the report sheet (report_sheet.py, 2026-10-24)
        return await _report_sheet_action(action, target_id, query_id, decided_by, callback, run_id)

    if action == "lsa":  # /lidlar arxiv: ✅ / ❌ (lead_sheet.py, 2026-11-03)
        from integrations.org_bot import lead_sheet

        if target_id != "go":
            await _answer(query_id, "Бекор қилинди")
            await _edit(callback, "🗂 Лидлар жадвали — ўзгартирилмади.", {"inline_keyboard": []}, run_id)
            return "lead_sheet_cancelled"
        await _answer(query_id, "Бажарилмоқда…")
        await _edit(callback, "🗂 Лидлар жадвали тартибланмоқда…", {"inline_keyboard": []}, run_id)  # a second tap finds no button
        try:
            done = await lead_sheet.archive(run_id)
        except Exception as exc:  # noqa: BLE001
            await _edit(callback, f"🗂 Бажариб бўлмади: {escape(str(exc)[:200])}", {"inline_keyboard": []}, run_id)
            return "lead_sheet_failed"
        await _edit(callback, f"🗂 <b>Лидлар жадвали тартибланди</b>\n• «{lead_sheet.ARCHIVE_TAB}» варағига кўчирилди: {done['archived']} та\n"
                    f"• Қолди: {done['rows']} та, янгиси тепада, № рақамлари билан\n• B2B'га берилганлар яшил: {done['marked']} та",
                    {"inline_keyboard": []}, run_id)
        return "lead_sheet_archived"

    if action == "fqs":  # /haftalik: the 7-day plan's focus questions 🧪 / ▶️ / ⏸ (focus_plan.py, 2026-12-21)
        return await _set_focus_plan(target_id, clicker, query_id, decided_by, callback, run_id)

    if action == "mgi":  # /mgkirim: goods SAP received → MG ▶️ / ⏸ / 🔁 (mg_shop/stock_in.py, 2026-12-22)
        return await _set_mg_stock_in(target_id, query_id, decided_by, callback, run_id)

    if action == "mgg":  # /mgsotuv: MG sales → SAP drafts ▶️ / ⏸ / 🔁 (mg_shop/gate.py, 2026-12-22)
        return await _set_mg_gate(target_id, query_id, decided_by, callback, run_id)

    if action in ("mggp", "mgip"):  # the same two screens for MG's Primus division (mg_shop/division.py, 2026-12-24)
        from integrations.mg_shop import division

        with division.use(division.PRIMUS):
            return await (_set_mg_gate if action == "mggp" else _set_mg_stock_in)(target_id, query_id, decided_by, callback, run_id)

    if action == "ddx":  # /didox: 🔁 read now — also the only way back after a refused sign-in (didox/sync.py, 2026-12-25)
        import asyncio

        await _answer(query_id, "Ўқияпман, натижа шу хабарда чиқади")
        task = asyncio.get_running_loop().create_task(_read_didox(callback, run_id))
        _AI_CHECK_TASKS.add(task)
        task.add_done_callback(_AI_CHECK_TASKS.discard)
        return "didox_reading"

    if action == "dsw":  # /vazifalar: the daily cards from the register ⏸ / ▶️ (duty_tasks.py, 2026-11-02)
        from integrations.org_bot import duty_tasks

        await duty_tasks.set_switch(target_id == "on", decided_by, True, run_id)
        await _answer(query_id, "▶️ Ёқилди" if target_id == "on" else "⏸ Тўхтатилди")
        await _edit(callback, (callback.get("message") or {}).get("text") or "📋",
                    {"inline_keyboard": [[duty_tasks.switch_button(target_id == "on")]]}, run_id)
        return "duty_switch_on" if target_id == "on" else "duty_switch_off"

    if action == "lsw":  # /lidlar: the B2B lead tracker ⏸ / ▶️ (lead_tracker.py, 2026-10-28)
        return await _toggle_leads(target_id == "on", query_id, decided_by, callback, run_id)

    if action in ("vbad", "vbadx"):  # /verifix: a day the terminals didn't record (2026-10-24)
        return await _toggle_verifix_day(target_id, query_id, decided_by, callback, run_id)

    if action in ("role_approve", "role_reject"):
        return await _handle_role_decision(target_id, action == "role_approve", query_id, decided_by, run_id)

    if action not in ("access_approve", "access_reject"):
        await _answer(query_id, "Номаълум амал")
        return "unrecognized"

    request_id = target_id
    request = await store.get_access_request(request_id)
    if request is None:
        await _answer(query_id, "Сўров топилмади")
        return "not_found"

    if request["status"] != "pending":
        await _answer(query_id, f"Аллақачон ҳал қилинган ({request['status']})")
        return f"already_{request['status']}"

    decision: Literal["approved", "rejected"] = "approved" if action == "access_approve" else "rejected"
    changed = await store.decide_access_request(request_id, decision, decided_by)
    if not changed:
        # Lost a race to a concurrent tap -- report the outcome, don't error.
        current = await store.get_access_request(request_id)
        status = current["status"] if current else decision
        await _answer(query_id, f"Аллақачон ҳал қилинган ({status})")
        return f"already_{status}"

    marker = "✅ Қабул қилинди" if decision == "approved" else "❌ Рад этилди"
    name = request.get("display_name") or str(request["telegram_user_id"])
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        if request.get("admin_message_id"):
            await bot._edit_message(  # noqa: SLF001 — same-package reuse of a generic edit helper
                chat_id=settings.admin_bot_telegram_chat_id,
                message_id=request["admin_message_id"],
                text=f"{marker} — {escape(name)}\n\n<i>@{escape(decided_by)}</i>",
            )
        await bot._answer_callback(query_id, marker)  # noqa: SLF001 — reuse the already-open bot, not a new one

    await log_action(
        agent=AGENT,
        action="access_decision",
        target_system="telegram",
        status="success",
        run_id=run_id,
        target_ref=str(request_id),
        mode="write",
        payload={"decision": decision, "decided_by": decided_by, "telegram_user_id": request["telegram_user_id"]},
    )

    if decision == "approved":
        from integrations.org_bot import ops_manager  # local import breaks the admin<->ops_manager cycle

        await ops_manager.send_role_picker(request, run_id)

    log.info("Access request {} {} by {}", str(request_id)[:8], decision, decided_by)
    return decision


async def _handle_role_decision(
    request_id: str, approve: bool, query_id: str, decided_by: str, run_id: uuid.UUID
) -> str:
    """Resolve the admin's Accept/Reject on a role request card.

    Accept registers the employee with that role. Reject sends them the role
    picker again — the admin turned down the role, not the person, who was
    already accepted at the first step.
    """
    decision: Literal["approved", "rejected"] = "approved" if approve else "rejected"
    request = await store.decide_role_request(request_id, decision, decided_by)
    if request is None:
        current = await store.get_access_request(request_id)
        if current is None:
            await _answer(query_id, "Сўров топилмади")
            return "not_found"
        status = current.get("role_status") or "сўралмаган"
        await _answer(query_id, f"Аллақачон ҳал қилинган ({status})")
        return f"already_{status}"

    role = ROLE_LABELS.get(request["requested_role"], request["requested_role"])
    name = request.get("display_name") or str(request["telegram_user_id"])
    marker = "✅ Роль тасдиқланди" if approve else "❌ Роль рад этилди"
    async with TelegramBot(
        agent=AGENT,
        run_id=run_id,
        bot_token=settings.admin_bot_telegram_bot_token.get_secret_value(),
        default_chat_id=settings.admin_bot_telegram_chat_id,
    ) as bot:
        if request.get("role_admin_message_id"):
            await bot._edit_message(  # noqa: SLF001 — same-package reuse of a generic edit helper
                chat_id=settings.admin_bot_telegram_chat_id,
                message_id=request["role_admin_message_id"],
                text=f"{marker} — {escape(name)}: <b>{escape(role)}</b>\n\n<i>@{escape(decided_by)}</i>",
            )
        await bot._answer_callback(query_id, marker)  # noqa: SLF001

    from integrations.org_bot import ops_manager  # local import breaks the admin<->ops_manager cycle

    if approve:
        employee = await store.create_employee(
            telegram_user_id=request["telegram_user_id"],
            telegram_username=request.get("telegram_username"),
            display_name=name,
            role=request["requested_role"],
            approved_by=decided_by,
        )
        await ops_manager.send_registration_confirmed(request, run_id, employee)
        if menus.role_menu(employee.get("role")):  # a role's own ☰ menu (menus.py)
            await menus.sync_person(employee["telegram_user_id"], employee["role"])
        if employee.get("role") in data_access.ROLE_SCOPES:  # a role that opens company data: the Director is told
            await _tell_director_data_access(employee, decided_by, run_id)
        target_ref, action = str(employee["id"]), "employee_registered"
    else:
        await ops_manager.send_role_picker(request, run_id, retry=True)
        target_ref, action = str(request_id), "role_rejected"

    await log_action(
        agent=AGENT,
        action=action,
        target_system="telegram",
        status="success",
        run_id=run_id,
        target_ref=target_ref,
        mode="write",
        payload={
            "role": request["requested_role"],
            "decided_by": decided_by,
            "telegram_user_id": request["telegram_user_id"],
        },
    )
    log.info("Role request {} ({}) {} by {}", str(request_id)[:8], request["requested_role"], decision, decided_by)
    return f"role_{decision}"


async def _resend_reviews(task_ids: list[str] | None, run_id: uuid.UUID) -> None:
    """An accepting manager left or changed role (2026-11-12): the review cards waiting for him go to the assigner
    through OPS Manager Bot (``ops_manager.resend_reviews_to_assigner``). Never fatal to the admin's action."""
    if not task_ids:
        return
    from integrations.org_bot import ops_manager  # local import breaks the admin<->ops_manager cycle
    try:
        await ops_manager.resend_reviews_to_assigner(list(task_ids), run_id)
    except Exception as exc:  # noqa: BLE001 — the removal / role change itself already happened
        log.error("Could not re-send reviews to the assigner: {}", type(exc).__name__)


async def _release_dependants(task_ids: list[str] | None, run_id: uuid.UUID) -> None:
    """His open tasks were cancelled (removed / role changed): tasks that waited for them are released — unless a
    colleague's copy of a shared one is still open — through OPS Manager Bot (``ops_manager.release_dependants``,
    2026-11-12). Never fatal to the admin's action."""
    if not task_ids:
        return
    from integrations.org_bot import ops_manager  # local import breaks the admin<->ops_manager cycle
    try:
        await ops_manager.release_dependants(list(task_ids), run_id, by="admin", cancelled=True)
    except Exception as exc:  # noqa: BLE001 — the removal / role change itself already happened
        log.error("Could not release waiting tasks: {}", type(exc).__name__)


async def _handle_remove_user(
    employee_id: str, query_id: str, removed_by: str, callback: dict[str, Any], run_id: uuid.UUID
) -> str:
    """Resolve a 🗑 Remove button press from `/employees`.

    Sets the employee's status to 'revoked' — they'd need to message OPS
    Manager Bot and go through the join flow again to regain access, the
    same as anyone else. Idempotent: a double-tap reports "already removed".
    """
    employee = await store.revoke_employee(employee_id, removed_by)
    if employee is None:
        await _answer(query_id, "Аллақачон ўчирилган")
        return "already_removed"
    # revoke_employee closed everything (data access, AI memory, open tasks); the Director
    # is told when data access was open (data_access.py).
    await _resend_reviews(employee.get("reviews_to_resend"), run_id)  # proofs he was to check → the assigner
    await _release_dependants(employee.get("cancelled_task_ids"), run_id)  # tasks that waited for his
    await _tell_deputies_cleared(employee.get("deputies_cleared"), removed_by, "Ходим ўчирилди.", run_id)
    if employee.get("had_data_access"):
        await _tell_director_data_access({**employee, "data_access": []}, removed_by, run_id)
    if menus.role_menu(employee.get("role")):  # back to the plain ☰ menu (menus.py)
        await menus.sync_person(employee["telegram_user_id"], None)

    message = callback.get("message") or {}
    async with TelegramBot(
        agent=AGENT, run_id=run_id, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        if message.get("message_id") and message.get("chat", {}).get("id"):
            await bot._edit_message(  # noqa: SLF001 — same-package reuse of a generic edit helper
                chat_id=str(message["chat"]["id"]),
                message_id=message["message_id"],
                text=f"🗑 Ўчирилди — {escape((employee.get('full_name') or '').strip() or employee['display_name'])}"
                f"\n\n<i>@{escape(removed_by)}</i>",
            )
        await bot._answer_callback(query_id, "Ўчирилди")  # noqa: SLF001

    await log_action(
        agent=AGENT,
        action="employee_removed",
        target_system="telegram",
        status="success",
        run_id=run_id,
        target_ref=str(employee_id),
        mode="write",
        payload={"removed_by": removed_by, "telegram_user_id": employee["telegram_user_id"]},
    )
    log.info("Employee {} removed by {}", str(employee_id)[:8], removed_by)
    return "removed"


async def _answer(query_id: str, text: str) -> None:
    """Acknowledge a button press on Admin Bot's own token."""
    if not query_id:
        return
    async with TelegramBot(
        agent=AGENT, bot_token=settings.admin_bot_telegram_bot_token.get_secret_value()
    ) as bot:
        await bot._answer_callback(query_id, text)  # noqa: SLF001 — same-package reuse of a generic ack helper
