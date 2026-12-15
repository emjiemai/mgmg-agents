"""Personal windows: the two routes only the EMJIEM Hub's server calls (2026-12-14, spec 40, integrations/hub/).

    POST /hub/session  {"token": <the /sahifa link's token>} → {"session", "hours", "lang"} — a link works once
    GET  /hub/me       header X-Hub-Session: <session>, ?days=7|30|90, ?lang=uz|ru|en, ?day=YYYY-MM-DD (the work
                       process's day, one of the last 14; else today) → the person's windows

Both need ``Authorization: Bearer <HUB_FEED_SECRET>`` — the same key as /hub/feed; no key set = 404. The person is
read again on every request: a removed person (or a changed role) gets the new answer at once, not when the session
ends. Each entry is logged (``window_entered``); views at most once per person per ``VIEW_LOG_MINUTES``.
"""

from __future__ import annotations

import time as clock
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from integrations.api.hub_feed import authorized
from integrations.common.config import settings
from integrations.common.db import log_action
from integrations.common.logging_setup import setup_logging
from integrations.hub import access, windows

AGENT = "hub-windows"
log = setup_logging(AGENT)
router = APIRouter(prefix="/hub", include_in_schema=False)
NO_STORE = {"Cache-Control": "no-store"}
VIEW_LOG_MINUTES = 30
_viewed: dict[str, float] = {}


def _refused(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers=NO_STORE)


def _gate(request: Request) -> JSONResponse | None:
    if not settings.hub_feed_secret.get_secret_value().strip():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    if not authorized(request.headers.get("authorization")):
        log.warning("Hub windows: a request without the right key was refused")
        return _refused(401, "unauthorized")
    return None


async def _person(telegram_user_id: int) -> dict[str, Any] | None:
    from integrations.org_bot import store

    employee = await store.get_employee_by_telegram_id(telegram_user_id)
    return employee if employee and employee.get("status") == "active" else None


@router.post("/session")
async def session(request: Request) -> Response:
    refused = _gate(request)
    if refused is not None:
        return refused
    try:
        body = await request.json()
    except ValueError:
        body = None
    token = body.get("token") if isinstance(body, dict) else None
    if not isinstance(token, str) or len(token) > 512:
        return _refused(400, "bad request")
    telegram_user_id = await access.redeem(token)
    if telegram_user_id is None:
        return _refused(401, "expired")  # forged, expired or already used: the page says «ask /sahifa again»
    employee = await _person(telegram_user_id)
    if employee is None:
        return _refused(403, "not active")
    await log_action(agent=AGENT, action="window_entered", target_system="hub", status="success", mode="read",
                     target_ref=str(employee["id"]))
    return JSONResponse({"session": access.session_token(telegram_user_id), "hours": access.SESSION_HOURS,
                         "lang": windows.lang_of(employee)}, headers=NO_STORE)


@router.get("/me")
async def me(request: Request) -> Response:
    refused = _gate(request)
    if refused is not None:
        return refused
    telegram_user_id = access.session_owner(request.headers.get("x-hub-session"))
    if telegram_user_id is None:
        return _refused(401, "expired")
    employee = await _person(telegram_user_id)
    if employee is None:
        return _refused(403, "not active")
    try:
        days = int(request.query_params.get("days") or 30)
    except ValueError:
        days = 30
    day = request.query_params.get("day")
    body = await windows.build(employee, days, request.query_params.get("lang"),
                               asked_day=day if isinstance(day, str) and len(day) == 10 else None)
    key, now = str(employee["id"]), clock.monotonic()
    if now - _viewed.get(key, -1e9) >= VIEW_LOG_MINUTES * 60:
        _viewed[key] = now
        await log_action(agent=AGENT, action="window_viewed", target_system="hub", status="success", mode="read",
                         target_ref=key, payload={"windows": body["windows"], "problems": body["problems"]})
    return JSONResponse(body, headers=NO_STORE)
