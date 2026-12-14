"""Who opens which window, and how (2026-12-14).

Every active employee sends /sahifa to OPS Manager Bot and gets a button with their own link to the Hub
(``{HUB_PUBLIC_URL}/enter?t=…``). The token is signed with PULSE's key (pulse.access — a different kind, so a
PULSE token never opens a window and back), carries only the Telegram id, works ``LINK_MINUTES`` and **once**:
its digest goes into ``hub_links_used`` the first time it is traded. The Hub's server trades it here
(POST /hub/session, with the Hub's own key) for a session token it keeps in an HttpOnly cookie
(``SESSION_HOURS``); every window read (GET /hub/me) checks the person is still active and takes their windows
from their role. The browser never holds a key, and the Hub alone can't make a session.
"""

from __future__ import annotations

import asyncio
import hashlib

import httpx

from integrations.common.config import settings
from integrations.common.db import execute, fetch_one
from integrations.pulse import access as pulse_access

LINK_MINUTES = 15
SESSION_HOURS = 12
LINK = "hub-link"
SESSION = "hub-session"
COMMANDS = ("/sahifa", "/саҳифа")


def hub_url() -> str:
    """The Hub's public address ("" = not set: /sahifa says so)."""
    return (settings.hub_public_url or "").strip().rstrip("/")


def link(telegram_user_id: int) -> str:
    return f"{hub_url()}/enter?t={pulse_access.sign(telegram_user_id, LINK, LINK_MINUTES * 60)}"


def session_token(telegram_user_id: int) -> str:
    return pulse_access.sign(telegram_user_id, SESSION, SESSION_HOURS * 3600)


def session_owner(token: str | None) -> int | None:
    """The Telegram id of a valid, unexpired session token; None otherwise."""
    return pulse_access.verify(token, SESSION)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def redeem(token: str | None) -> int | None:
    """The Telegram id of a valid link traded for the first time; None when forged, expired or used before."""
    telegram_user_id = pulse_access.verify(token, LINK)
    if telegram_user_id is None or not token:
        return None
    first = await fetch_one(
        "INSERT INTO hub_links_used (digest) VALUES (%s) ON CONFLICT (digest) DO NOTHING RETURNING digest",
        (digest(token),))
    if first is None:
        return None
    await execute("DELETE FROM hub_links_used WHERE used_at < now() - interval '2 days'")  # links live 15 minutes
    return telegram_user_id


_wakes: set[asyncio.Task[None]] = set()


async def _ping() -> None:
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
            await client.get(f"{hub_url()}/api/health")
    except httpx.HTTPError:
        pass  # only a wake-up call: the person's tap is the real request


def wake() -> None:
    """The Hub sleeps on the free plan: wake it while the person reads the bot's message (fire and forget)."""
    if hub_url():
        task = asyncio.get_running_loop().create_task(_ping())
        _wakes.add(task)
        task.add_done_callback(_wakes.discard)
