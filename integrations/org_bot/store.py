"""Shared query layer for the org_bot package.

The one deliberate departure from this codebase's usual inline-SQL-per-module
style (every existing example inlines its own SQL because each has a single
owning module) — justified here because ``employees`` is read/written by both
``admin.py`` and ``ops_manager.py``, so a shared layer avoids duplicating the
same lookups in two files.

Every guarded UPDATE here checks the affected row count and treats zero as
"already handled" rather than trusting a prior SELECT, so an employee
double-tapping a button on a slow connection can't apply the same change twice.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal

from integrations.common.db import execute, fetch_all, fetch_one
from integrations.common.timeutil import now_local, today_local

# ------------------------------------------------------------------ employees


async def get_employee_by_telegram_id(telegram_user_id: int) -> dict[str, Any] | None:
    """Look up a registered, active-or-revoked employee by Telegram user id.

    Args:
        telegram_user_id: The sender's Telegram numeric id.

    Returns:
        The employee row, or None if never registered.
    """
    return await fetch_one(
        "SELECT * FROM employees WHERE telegram_user_id = %s", (telegram_user_id,)
    )


async def set_employee_full_name(telegram_user_id: int, full_name: str) -> None:
    """Remember the name a person gave for official documents."""
    await execute("UPDATE employees SET full_name = %s WHERE telegram_user_id = %s", (full_name, telegram_user_id))


async def get_employee(employee_id: str) -> dict[str, Any] | None:
    """One employee by ``employees.id``."""
    return await fetch_one("SELECT * FROM employees WHERE id = %s", (employee_id,))


async def log_employee_change(
    employee_id: str, field: str, old_value: str | None, new_value: str | None, changed_by: str
) -> None:
    """Record a name or role change in ``employee_changes``."""
    await execute(
        "INSERT INTO employee_changes (employee_id, field, old_value, new_value, changed_by) VALUES (%s, %s, %s, %s, %s)",
        (employee_id, field, old_value, new_value, changed_by),
    )


async def reset_employee_name(employee_id: str, changed_by: str) -> dict[str, Any] | None:
    """Clear an employee's name so the bot asks for it again.

    The old name goes to ``employee_changes`` first. ``name_asked_at`` is set,
    so their next message is taken as the new name (names.py).

    Returns:
        The updated row, or None if there's no such active employee.
    """
    before = await fetch_one("SELECT * FROM employees WHERE id = %s AND status = 'active'", (employee_id,))
    if before is None:
        return None
    await log_employee_change(employee_id, "full_name", before.get("full_name"), None, changed_by)
    return await fetch_one(
        """
        UPDATE employees SET full_name = NULL, name_asked_at = now(), name_change_requested_at = NULL
        WHERE id = %s AND status = 'active'
        RETURNING *
        """,
        (employee_id,),
    )


async def change_employee_role(employee_id: str, role: str, changed_by: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Move an employee to another role (a new position), logged — a clean start in it (2026-10-17).

    The owner: someone who changes role leaves the old role's work behind, like
    someone removed. So their open tasks are cancelled (each person has their
    own task row — a co-assignee keeps theirs), today's unanswered report ask
    closes without a minus, and the work AI forgets the old chat. KPI counts
    only the new role's reports and tasks (``kpi_month_rows``); history stays.

    Returns:
        ``(before, after)``, or None if there's no such active employee or
        the role is unchanged. ``after["tasks_cancelled"]`` says how many went.
    """
    before = await fetch_one("SELECT * FROM employees WHERE id = %s AND status = 'active'", (employee_id,))
    if before is None or before["role"] == role:
        return None
    after = await fetch_one("UPDATE employees SET role = %s, work_days = NULL WHERE id = %s RETURNING *", (role, employee_id))
    await log_employee_change(employee_id, "role", before["role"], role, changed_by)
    cancelled = await fetch_all(
        """UPDATE tasks SET status = 'cancelled', awaiting = NULL, awaiting_since = NULL, proposed_due = NULL
           WHERE assigned_employee_id = %s AND status IN ('sent', 'started', 'blocked', 'review') RETURNING id""",
        (employee_id,),
    )
    for task in cancelled:
        await log_task_event(str(task["id"]), "cancelled", changed_by, "ходимнинг роли ўзгарди")
    # He no longer checks others' proof as a manager (2026-11-12): back to the assigner; the reviews waiting
    # for him are re-sent to the assigner by admin.py.
    unaccepted = await clear_accepter_of(employee_id, changed_by, "текширувчининг роли ўзгарди")
    deputies = await clear_deputy_links(employee_id, changed_by)  # 12.11: a deputy belongs to a manager's team
    await execute(
        """UPDATE daily_reports SET penalized_at = now(), penalty_points = 0
           WHERE employee_id = %s AND status = 'asked' AND penalized_at IS NULL""",
        (employee_id,),
    )
    await execute("DELETE FROM ai_chat_turns WHERE telegram_user_id = %s", (after["telegram_user_id"],))
    return before, {**after, "tasks_cancelled": len(cancelled),
                    "reviews_to_resend": [str(t["id"]) for t in unaccepted if t.get("status") == "review"],
                    # 2026-11-12: tasks waiting for these are released by admin.py (ops_manager.release_dependants)
                    "cancelled_task_ids": [str(t["id"]) for t in cancelled],
                    "deputies_cleared": deputies}  # the Director is told (admin.py)


async def toggle_weekend_day(employee_id: str, day: str, changed_by: str) -> dict[str, Any] | None:
    """Switch whether an employee works on Saturday or Sunday, logged.

    Args:
        employee_id: ``employees.id``.
        day: "saturday" or "sunday".
        changed_by: Who switched it.

    Returns:
        The updated row, or None if there's no such active employee.
    """
    column = {"saturday": "works_saturday", "sunday": "works_sunday"}[day]
    after = await fetch_one(
        f"UPDATE employees SET {column} = NOT {column} WHERE id = %s AND status = 'active' RETURNING *",
        (employee_id,),
    )
    if after is not None:
        await log_employee_change(employee_id, "workdays", None, f"{day}={'on' if after[column] else 'off'}", changed_by)
    return after


async def toggle_work_day(employee_id: str, weekday: int, changed_by: str) -> dict[str, Any] | None:
    """Flip one day (0 = Monday) of someone's own week; the first tap starts from their current week. Logged."""
    from integrations.org_bot.kpi import WEEK_SHORT, week_of

    before = await fetch_one("SELECT * FROM employees WHERE id = %s AND status = 'active'", (employee_id,))
    if before is None or not 0 <= weekday <= 6:
        return None
    week = list(week_of(before))
    week[weekday] = "0" if week[weekday] == "1" else "1"
    after = await fetch_one("UPDATE employees SET work_days = %s WHERE id = %s RETURNING *", ("".join(week), employee_id))
    await log_employee_change(employee_id, "workdays", None, f"{WEEK_SHORT[weekday]}={'on' if week[weekday] == '1' else 'off'}",
                              changed_by)
    return after


async def cycle_address_form(employee_id: str, changed_by: str) -> dict[str, Any] | None:
    """Step how friendly messages address someone: name alone → ака → опа → name alone, logged.

    Returns:
        The updated row, or None if there's no such active employee.
    """
    after = await fetch_one(
        """
        UPDATE employees
        SET address_form = CASE address_form WHEN 'aka' THEN 'opa' WHEN 'opa' THEN NULL ELSE 'aka' END
        WHERE id = %s AND status = 'active' RETURNING *
        """,
        (employee_id,),
    )
    if after is not None:
        await log_employee_change(employee_id, "address_form", None, after["address_form"] or "name", changed_by)
    return after


async def request_name_change(telegram_user_id: int) -> dict[str, Any] | None:
    """Record an employee's own request to change their name (/ism).

    Returns:
        The employee row, or None if they already asked within the last hour.
    """
    return await fetch_one(
        """
        UPDATE employees SET name_change_requested_at = now()
        WHERE telegram_user_id = %s AND status = 'active'
          AND (name_change_requested_at IS NULL OR name_change_requested_at < now() - interval '1 hour')
        RETURNING *
        """,
        (telegram_user_id,),
    )


async def mark_name_asked(telegram_user_id: int) -> None:
    """Record that the bot asked this employee for their name."""
    await execute(
        "UPDATE employees SET name_asked_at = now() WHERE telegram_user_id = %s AND name_asked_at IS NULL",
        (telegram_user_id,),
    )


async def employees_to_ask_name() -> list[dict[str, Any]]:
    """Active employees (not the Director) with no name who haven't been asked yet."""
    return await fetch_all(
        """
        SELECT * FROM employees
        WHERE status = 'active' AND role <> 'operatsion_direktor'
          AND COALESCE(btrim(full_name), '') = '' AND name_asked_at IS NULL
        ORDER BY created_at
        """
    )


# --------------------------------------------- relays awaiting confirmation


async def create_pending_relay(employee_telegram_user_id: int, text: str, task_id: str | None) -> dict[str, Any]:
    """Hold an employee's message until they confirm it should reach the Director."""
    return await fetch_one(
        """
        INSERT INTO pending_relays (employee_telegram_user_id, message_text, task_id)
        VALUES (%s, %s, %s)
        RETURNING *
        """,
        (employee_telegram_user_id, text, task_id),
    )


async def resolve_pending_relay(relay_id: str, employee_telegram_user_id: int, outcome: str) -> dict[str, Any] | None:
    """Settle a held message, once, and only by the person who wrote it.

    Returns:
        The row if this call settled it, else None (already settled, not
        theirs, or unknown) — a double tap can't send twice.
    """
    return await fetch_one(
        """
        UPDATE pending_relays
        SET resolved_at = now(), outcome = %s
        WHERE id = %s AND employee_telegram_user_id = %s AND resolved_at IS NULL
        RETURNING *
        """,
        (outcome, relay_id, employee_telegram_user_id),
    )


async def expire_held_messages() -> int:
    """22:00: held messages nobody tapped («ҳисобот / савол») close with the day (2026-10-17) —
    before, they stayed open for weeks ("16.10.2026" from a date typed on its own)."""
    return await execute(
        "UPDATE pending_relays SET resolved_at = now(), outcome = 'expired' WHERE resolved_at IS NULL "
        "AND created_at < ((now() AT TIME ZONE 'Asia/Tashkent')::date + time '22:00') AT TIME ZONE 'Asia/Tashkent'"
    )


async def create_employee(
    *,
    telegram_user_id: int,
    telegram_username: str | None,
    display_name: str,
    role: str,
    approved_by: str | None,
) -> dict[str, Any]:
    """Register a newly-approved employee with their chosen role.

    Args:
        telegram_user_id: The employee's Telegram numeric id.
        telegram_username: Their @username, if set.
        display_name: Full name shown in task cards / admin notifications.
        role: One of ``roles.ROLE_SLUGS``.
        approved_by: The deciding admin's identifier, for the audit trail.

    Returns:
        The new employee row.

    Raises:
        psycopg.Error: on a database failure, including a role outside the
            CHECK constraint (should never happen — callers validate against
            ``roles.ROLE_SLUGS`` first).
    """
    row = await fetch_one(
        """
        INSERT INTO employees (telegram_user_id, telegram_username, display_name, role, approved_by)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (telegram_user_id) DO UPDATE
            SET role = EXCLUDED.role, status = 'active', approved_by = EXCLUDED.approved_by,
                telegram_username = EXCLUDED.telegram_username, display_name = EXCLUDED.display_name,
                -- Removed, then registered again (2026-10-14): a fresh start — the account may now be
                -- someone else's (a shared shop phone). Name asked again, every setting back to default.
                full_name = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.full_name END,
                name_asked_at = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.name_asked_at END,
                name_change_requested_at = CASE WHEN employees.status = 'revoked' THEN NULL
                                                ELSE employees.name_change_requested_at END,
                responsibilities = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.responsibilities END,
                address_form = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.address_form END,
                lang = CASE WHEN employees.status = 'revoked' THEN 'uz' ELSE employees.lang END,
                ai_chat_off = employees.ai_chat_off AND employees.status <> 'revoked',
                cheer_off = employees.cheer_off AND employees.status <> 'revoked',
                reports_off = employees.reports_off AND employees.status <> 'revoked',
                works_saturday = employees.works_saturday AND employees.status <> 'revoked',
                works_sunday = employees.works_sunday AND employees.status <> 'revoked',
                work_days = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.work_days END,
                data_access = CASE WHEN employees.status = 'revoked' THEN '{}' ELSE employees.data_access END,
                omai_role = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.omai_role END,
                omai_location = CASE WHEN employees.status = 'revoked' THEN NULL ELSE employees.omai_location END,
                revoked_at = NULL, revoked_by = NULL
        RETURNING *
        """,
        (telegram_user_id, telegram_username, display_name, role, approved_by),
    )
    assert row is not None
    return row


async def active_employees_by_role(role: str) -> list[dict[str, Any]]:
    """List every active employee holding a given role.

    Args:
        role: One of ``roles.ROLE_SLUGS``.

    Returns:
        Matching employee rows (possibly empty — callers must handle "no one
        registered for this role yet" explicitly, not silently).
    """
    return await fetch_all(
        "SELECT * FROM employees WHERE role = %s AND status = 'active'", (role,)
    )


async def list_active_employees() -> list[dict[str, Any]]:
    """List every active employee, for Admin Bot's removal UI.

    Returns:
        All active employee rows, ordered by role then name.
    """
    return await fetch_all("SELECT * FROM employees WHERE status = 'active' ORDER BY role, display_name")


async def revoke_employee(employee_id: str, revoked_by: str) -> dict[str, Any] | None:
    """Revoke an employee's access, idempotently.

    Args:
        employee_id: ``employees.id``.
        revoked_by: The admin's identifier, for the audit trail.

    Returns:
        The updated row if this call actually changed it, else None —
        callers must treat None as "already revoked / not found", not an error.
    """
    before = await fetch_one("SELECT data_access FROM employees WHERE id = %s", (employee_id,))
    row = await fetch_one(
        """
        UPDATE employees
        SET status = 'revoked', revoked_at = now(), revoked_by = %s, data_access = '{}', omai_role = NULL,
            omai_location = NULL
        WHERE id = %s AND status = 'active'
        RETURNING *
        """,
        (revoked_by, employee_id),
    )
    if row is None:
        return None
    # Removed = everything tied to the person ends here (2026-10-14), whoever revokes —
    # so nothing comes back if the Telegram account registers again:
    tg = row["telegram_user_id"]
    await execute("DELETE FROM ai_chat_turns WHERE telegram_user_id = %s", (tg,))  # the work AI's memory and day count
    await execute("UPDATE pending_relays SET resolved_at = now(), outcome = 'cancelled' "
                  "WHERE employee_telegram_user_id = %s AND resolved_at IS NULL", (tg,))
    await execute("UPDATE employee_files SET resolved_at = now(), purpose = 'cancelled' "
                  "WHERE telegram_user_id = %s AND resolved_at IS NULL", (tg,))
    cancelled = await fetch_all(
        """UPDATE tasks SET status = 'cancelled', awaiting = NULL, awaiting_since = NULL, proposed_due = NULL
           WHERE assigned_employee_id = %s AND status IN ('sent', 'started', 'blocked', 'review') RETURNING id""",
        (employee_id,),
    )
    for task in cancelled:
        await log_task_event(str(task["id"]), "cancelled", revoked_by, "ходим ўчирилди")
    unaccepted = await clear_accepter_of(employee_id, revoked_by, "текширувчи ўчирилди")  # back to the assigner
    deputies = await clear_deputy_links(employee_id, revoked_by)  # 12.11: nobody's deputy any more
    if before and before.get("data_access"):
        await log_employee_change(employee_id, "data_access", ",".join(sorted(before["data_access"])), "", revoked_by)
    return {**row, "had_data_access": list((before or {}).get("data_access") or []), "tasks_cancelled": len(cancelled),
            "reviews_to_resend": [str(t["id"]) for t in unaccepted if t.get("status") == "review"],
            "cancelled_task_ids": [str(t["id"]) for t in cancelled],  # dependants released by admin.py (12.11)
            "deputies_cleared": deputies}  # the Director is told (admin.py)


# ------------------------------------------------------------- access requests


async def get_pending_access_request(telegram_user_id: int) -> dict[str, Any] | None:
    """Find an already-pending join request for this user, if any.

    Args:
        telegram_user_id: The requester's Telegram numeric id.

    Returns:
        The pending row, or None.
    """
    return await fetch_one(
        "SELECT * FROM access_requests WHERE telegram_user_id = %s AND status = 'pending'",
        (telegram_user_id,),
    )


async def registration_in_progress(telegram_user_id: int) -> dict[str, Any] | None:
    """This person's latest join request if they're between the admin's two
    approvals: accepted as a person, role not yet picked or not yet confirmed.

    Without this, a message typed in that window (often their name) was
    taken for a brand-new join request and the admin got a duplicate card.
    A role already approved means a finished registration (a removed
    employee writing again starts over), so it isn't returned.
    """
    return await fetch_one(
        """
        SELECT * FROM (
            SELECT * FROM access_requests
            WHERE telegram_user_id = %s AND requested_at > now() - INTERVAL '30 days'
            ORDER BY requested_at DESC
            LIMIT 1
        ) latest
        WHERE status = 'approved' AND (role_status IS NULL OR role_status IN ('pending', 'rejected'))
        """,
        (telegram_user_id,),
    )


async def create_access_request(
    *, telegram_user_id: int, telegram_username: str | None, display_name: str | None
) -> dict[str, Any] | None:
    """Create a pending join request, unless one is already pending.

    Relies on the partial unique index ``uq_access_requests_pending`` rather
    than a select-then-insert check, which would have its own race — a user
    who sends 3 messages while waiting for approval must not spam the admin
    with 3 duplicate Accept/Reject cards.

    Args:
        telegram_user_id: The requester's Telegram numeric id.
        telegram_username: Their @username, if set.
        display_name: Full name for the admin's notification card.

    Returns:
        The new row, or None if a pending request already existed (call
        ``get_pending_access_request`` to fetch the existing one).
    """
    return await fetch_one(
        """
        INSERT INTO access_requests (telegram_user_id, telegram_username, display_name)
        VALUES (%s, %s, %s)
        ON CONFLICT (telegram_user_id) WHERE status = 'pending' DO NOTHING
        RETURNING *
        """,
        (telegram_user_id, telegram_username, display_name),
    )


async def get_access_request(request_id: str) -> dict[str, Any] | None:
    """Fetch one access request by id.

    Args:
        request_id: ``access_requests.id``.

    Returns:
        The row, or None if it doesn't exist.
    """
    return await fetch_one("SELECT * FROM access_requests WHERE id = %s", (request_id,))


async def set_access_request_message_id(request_id: str, message_id: int) -> None:
    """Record the admin card's Telegram message id, for later in-place edits.

    Args:
        request_id: ``access_requests.id``.
        message_id: The message id returned by ``sendMessage``.
    """
    await execute(
        "UPDATE access_requests SET admin_message_id = %s WHERE id = %s", (message_id, request_id)
    )


async def decide_access_request(
    request_id: str, decision: Literal["approved", "rejected"], decided_by: str
) -> bool:
    """Resolve a pending join request, idempotently.

    Args:
        request_id: ``access_requests.id``.
        decision: 'approved' or 'rejected'.
        decided_by: The deciding admin's identifier.

    Returns:
        True if this call actually changed the row (first decision wins);
        False if it was already decided — callers must treat False as
        "already handled", not as an error.
    """
    rows_affected = await execute(
        """
        UPDATE access_requests
        SET status = %s, decided_at = now(), decided_by = %s
        WHERE id = %s AND status = 'pending'
        """,
        (decision, decided_by, request_id),
    )
    return rows_affected > 0


async def request_role(request_id: str, role: str) -> dict[str, Any] | None:
    """Record the role an accepted requester picked, pending the admin's confirmation.

    Only allowed when no role request is outstanding — the first pick, or a
    new pick after the admin rejected the previous one — so a double-tap or a
    second button press can't swap the role under a card the admin is
    already looking at.

    Args:
        request_id: ``access_requests.id``.
        role: One of ``roles.ROLE_SLUGS``.

    Returns:
        The updated row, or None if a role is already pending/approved or the
        person was never accepted — callers must treat None as "already
        handled", not an error.
    """
    return await fetch_one(
        """
        UPDATE access_requests
        SET requested_role = %s, role_status = 'pending',
            role_decided_at = NULL, role_decided_by = NULL
        WHERE id = %s AND status = 'approved'
          AND (role_status IS NULL OR role_status = 'rejected')
        RETURNING *
        """,
        (role, request_id),
    )


async def set_role_admin_message_id(request_id: str, message_id: int) -> None:
    """Record the admin's role-request card message id, for in-place edits.

    Args:
        request_id: ``access_requests.id``.
        message_id: The message id returned by ``sendMessage``.
    """
    await execute(
        "UPDATE access_requests SET role_admin_message_id = %s WHERE id = %s", (message_id, request_id)
    )


async def decide_role_request(
    request_id: str, decision: Literal["approved", "rejected"], decided_by: str
) -> dict[str, Any] | None:
    """Resolve a pending role request, idempotently.

    Args:
        request_id: ``access_requests.id``.
        decision: 'approved' or 'rejected'.
        decided_by: The deciding admin's identifier.

    Returns:
        The updated row if this call made the decision (first tap wins), or
        None if there was no pending role request to decide.
    """
    return await fetch_one(
        """
        UPDATE access_requests
        SET role_status = %s, role_decided_at = now(), role_decided_by = %s
        WHERE id = %s AND role_status = 'pending'
        RETURNING *
        """,
        (decision, decided_by, request_id),
    )


# ------------------------------------------------------------------------ tasks


async def create_task(
    *,
    director_telegram_user_id: int,
    source_message_id: int,
    raw_message: str,
    target_type: Literal["employee", "agent"],
    target_role: str | None,
    target_agent: str | None,
    assigned_employee_id: str | None,
    task_summary: str,
    has_media: bool = False,
    due_date: date | None = None,
    priority: int = 2,
    accepter_employee_id: str | None = None,
    accepter_name: str | None = None,
    expected_result: str | None = None,
    depends_on: str | None = None,
    depends_code: str | None = None,
    helper_for: str | None = None,
) -> dict[str, Any] | None:
    """Create one task-dispatch row (one per recipient employee).

    Args:
        director_telegram_user_id: The Director's Telegram numeric id.
        source_message_id: Telegram message id of the Director's original
            request — part of the dedupe key against duplicate webhook delivery.
        raw_message: The Director's original free-text message (or the
            caption, for a media dispatch).
        target_type: 'employee' or 'agent'.
        target_role: Role slug, when ``target_type == 'employee'``.
        target_agent: Agent slug, when ``target_type == 'agent'``.
        assigned_employee_id: The specific employee this row is for
            (None only for an 'agent'-type row, which isn't expected to be
            written via this function — agent queries don't create tasks).
        task_summary: Short model-written summary shown to the recipient.
        has_media: True if this was delivered via ``copyMessage`` (photo/
            video/audio/voice/document/animation) rather than plain text —
            determines whether later edits use ``editMessageCaption`` instead
            of ``editMessageText``.
        due_date: The deadline the Director stated, if any (A3).
        accepter_employee_id: The TEAM_OF manager who checks the proof instead of the assigner (2026-11-12;
            None = the assigner) — the same on every copy of a shared task; logged as 'accepter_set'.
        expected_result: What must exist when it is done, as the Director confirmed it on the draft (2026-11-12;
            None = he didn't say) — the same text on every copy.
        depends_on: The open task this one waits for (2026-11-12, an explicit T- code the Director kept on the
            draft); logged as 'depends_set' with its code.
        helper_for: The blocked task this one is help for (2026-11-12, ⛔ → 🙋, TASK_HELPER_ENABLED); the parent's
            'helper_asked' event is logged by the caller once, with every helper's name.

    Returns:
        The new row, or None if this exact (director, message, employee)
        combination was already dispatched (duplicate webhook delivery).
    """
    row = await fetch_one(
        """
        INSERT INTO tasks
            (director_telegram_user_id, source_message_id, raw_message,
             target_type, target_role, target_agent, assigned_employee_id, task_summary, has_media, due_date, priority,
             accepter_employee_id, expected_result, depends_on, helper_for, code)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                'T-' || to_char(now() AT TIME ZONE 'Asia/Tashkent', 'YYYY-MM') || '-'
                     || lpad(nextval('task_code_seq')::text, 4, '0'))
        ON CONFLICT ON CONSTRAINT uq_task_dispatch DO NOTHING
        RETURNING *
        """,
        (
            director_telegram_user_id,
            source_message_id,
            raw_message,
            target_type,
            target_role,
            target_agent,
            assigned_employee_id,
            task_summary,
            has_media,
            due_date,
            priority if priority in (1, 2, 3, 4) else 2,
            accepter_employee_id,
            expected_result or None,
            depends_on or None,
            helper_for or None,
        ),
    )
    if row is not None:
        await log_task_event(str(row["id"]), "created", str(director_telegram_user_id))
        if depends_on:
            await log_task_event(str(row["id"]), "depends_set", str(director_telegram_user_id), depends_code)
        if accepter_employee_id:
            await log_task_event(str(row["id"]), "accepter_set", str(director_telegram_user_id), accepter_name)
    return row


# Dependencies (2026-11-12): a task (alias ``t``) waits while the task it depends on — or any copy of that task's
# shared group (one message to several people, source ≠ 0) — is still open, and it hasn't been released yet.
_DEP_GROUP = """SELECT g.id, g.status FROM tasks d JOIN tasks g
                  ON g.id = d.id OR (d.source_message_id <> 0
                                     AND g.director_telegram_user_id = d.director_telegram_user_id
                                     AND g.source_message_id = d.source_message_id)"""
WAITING = f"""(t.depends_on IS NOT NULL AND t.dependency_done_at IS NULL
              AND EXISTS ({_DEP_GROUP} WHERE d.id = t.depends_on
                          AND g.status IN ('sent', 'started', 'blocked', 'review')))"""
WAITING_FOR = f"""CASE WHEN {WAITING} THEN (SELECT w.code FROM tasks w WHERE w.id = t.depends_on) END"""


async def task_by_code(code: str) -> dict[str, Any] | None:
    """An open task by its T- code (2026-11-12, a dependency the Director named); None when unknown or closed."""
    return await fetch_one(
        "SELECT * FROM tasks WHERE code = %s AND status IN ('sent', 'started', 'blocked', 'review') LIMIT 1",
        (code,),
    )


async def dependency_open(task_id: str) -> bool:
    """Whether that task — or any copy of its shared group — is still open (checked again at 📨)."""
    row = await fetch_one(f"""SELECT 1 AS found FROM ({_DEP_GROUP} WHERE d.id = %s) x
                              WHERE x.status IN ('sent', 'started', 'blocked', 'review') LIMIT 1""", (task_id,))
    return row is not None


async def release_dependants(task_ids: list[str], today: date, by: str | None) -> list[dict[str, Any]]:
    """The tasks waiting for these (or for any copy of their shared groups) that may start now — once each.

    Called after an accept (+ ``close_shared_copies``) and after the cancel paths (revoke, role change). A task is
    released only when no copy of what it waited for is still open. Its reminder and overdue flags start again, and a
    deadline of today or already past moves forward by the days it waited (logged 'rescheduled'; waiting for someone
    else is never counted late in the KPI). Each is logged 'depends_done'. Returns them with the person's ids, week
    and name, the old deadline (``old_due``) and what they waited for (``depends_code``, ``depends_status``).
    """
    if not task_ids:
        return []
    rows = await fetch_all(
        f"""
        WITH grp AS ({_DEP_GROUP} WHERE d.id = ANY(%(ids)s::uuid[]))
        UPDATE tasks t
        SET dependency_done_at = now(), reminded_at = NULL, overdue_notified_at = NULL, {ESCALATION_RESET},
            due_date = CASE WHEN t.due_date IS NOT NULL AND t.due_date <= %(today)s
                            THEN GREATEST(t.due_date + (%(today)s::date - (t.created_at AT TIME ZONE 'Asia/Tashkent')::date),
                                          %(today)s::date)
                            ELSE t.due_date END
        FROM employees e
        WHERE t.depends_on IN (SELECT id FROM grp) AND t.dependency_done_at IS NULL
          AND t.status IN ('sent', 'started', 'blocked', 'review') AND e.id = t.assigned_employee_id
          AND NOT EXISTS ({_DEP_GROUP} WHERE d.id = t.depends_on AND g.status IN ('sent', 'started', 'blocked', 'review'))
        RETURNING t.*, (SELECT o.due_date FROM tasks o WHERE o.id = t.id) AS old_due,
                  (SELECT w.code FROM tasks w WHERE w.id = t.depends_on) AS depends_code,
                  (SELECT w.status FROM tasks w WHERE w.id = t.depends_on) AS depends_status,
                  e.telegram_user_id AS employee_telegram_user_id, e.status AS employee_status,
                  COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
                  e.work_days, e.works_saturday, e.works_sunday
        """,
        {"ids": [str(i) for i in task_ids], "today": today},
    )
    for row in rows:
        await log_task_event(str(row["id"]), "depends_done", by, row.get("depends_code"))
        if row.get("due_date") != row.get("old_due") and row.get("old_due") is not None:
            await log_task_event(str(row["id"]), "rescheduled", by,
                                 f"{row['old_due']} → {row['due_date']}: {row.get('depends_code') or ''} кутилди")
    return rows


async def open_tasks_of(employee_id: str) -> list[dict[str, Any]]:
    """One person's tasks not finished yet (sent, started, blocked, in review), newest first."""
    return await fetch_all(
        """SELECT * FROM tasks WHERE assigned_employee_id = %s AND status IN ('sent', 'started', 'blocked', 'review')
           ORDER BY created_at DESC""",
        (employee_id,),
    )


# ------------------------------------------------------ A3: task deadlines


async def set_dispatch_due_date(
    director_telegram_user_id: int, source_message_id: int, due_date: date
) -> list[dict[str, Any]]:
    """Give every still-open task from one Director message the same deadline.

    Only tasks without a deadline yet are touched, so a second tap on the
    choice buttons can't quietly move a deadline already set.

    Returns:
        The updated rows, each with the employee's Telegram id and name.
    """
    return await fetch_all(
        """
        UPDATE tasks t
        SET due_date = %s
        FROM employees e
        WHERE t.director_telegram_user_id = %s AND t.source_message_id = %s
          AND t.due_date IS NULL AND t.status IN ('sent', 'started', 'blocked', 'review')
          AND e.id = t.assigned_employee_id
        RETURNING t.*, e.telegram_user_id AS employee_telegram_user_id,
                  COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name
        """,
        (due_date, director_telegram_user_id, source_message_id),
    )


async def tasks_needing_reminder(today: date, until: date | None = None) -> list[dict[str, Any]]:
    """Open tasks due from ``today`` to ``until`` (default tomorrow) that haven't had their reminder yet, with the
    person's week (``kpi.works_on``). 2026-11-12: on Friday ``until`` reaches over the weekend and /dam days
    (``task_tracker.remind_until``) — never the next working day, whose own morning says «бугун»."""
    return await fetch_all(
        f"""
        SELECT t.*, e.telegram_user_id AS employee_telegram_user_id,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
               e.work_days, e.works_saturday, e.works_sunday
        FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.status IN ('sent', 'started', 'blocked') AND t.reminded_at IS NULL
          AND t.due_date BETWEEN %s AND %s
          AND e.status = 'active'
          AND NOT {WAITING}  -- waits for another task (12.11): no reminder yet
        ORDER BY t.due_date, t.created_at
        """,
        (today, until or today + timedelta(days=1)),
    )


async def mark_task_reminded(task_id: str) -> None:
    """Record that a task's one reminder went out."""
    await execute("UPDATE tasks SET reminded_at = now() WHERE id = %s", (task_id,))


async def tasks_newly_overdue(today: date) -> list[dict[str, Any]]:
    """Open tasks past their deadline whose overdue notice hasn't gone out (with the person's role, for their
    department manager — 2026-11-10; with their week and the assigner's role, for the morning line — 2026-11-12)."""
    return await fetch_all(
        f"""
        SELECT t.*, e.telegram_user_id AS employee_telegram_user_id, e.role AS employee_role,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
               e.work_days, e.works_saturday, e.works_sunday,
               (SELECT a.role FROM employees a WHERE a.telegram_user_id = t.director_telegram_user_id
                ORDER BY (a.status = 'active') DESC LIMIT 1) AS assigner_role
        FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.status IN ('sent', 'started', 'blocked') AND t.overdue_notified_at IS NULL
          AND t.due_date < %s AND e.status = 'active'
          AND NOT {WAITING}  -- waits for another task (12.11): not late for someone else's delay
        ORDER BY t.director_telegram_user_id, t.due_date
        """,
        (today,),
    )


async def mark_task_overdue_notified(task_id: str) -> None:
    """Record that a task's one overdue notice went out."""
    await execute("UPDATE tasks SET overdue_notified_at = now() WHERE id = %s", (task_id,))


# ------------------------------------------------------ escalation ladder (2026-11-12)

# Reset together with reminded_at / overdue_notified_at: a new deadline, a return, a release, an unblock, help done.
ESCALATION_RESET = "escalation_level = 0, escalated_at = NULL"


async def tasks_for_escalation(today: date) -> list[dict[str, Any]]:
    """Open tasks the ladder may lift a step (2026-11-12): overdue with the day-0 notice already out, or blocked —
    below level 2, not waiting for another task, not a copy where ✅ was pressed, and no colleague's copy of a shared
    task in review / waiting for proof (the same sibling clause as the reminders). With the person's role and week,
    the assigner's role, when it was last blocked (``blocked_since``) and whether a help task is open (``has_helper``).
    """
    return await fetch_all(
        f"""
        SELECT t.*, e.telegram_user_id AS employee_telegram_user_id, e.role AS employee_role,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
               e.work_days, e.works_saturday, e.works_sunday,
               (SELECT a.role FROM employees a WHERE a.telegram_user_id = t.director_telegram_user_id
                ORDER BY (a.status = 'active') DESC LIMIT 1) AS assigner_role,
               (SELECT max(ev.at) FROM task_events ev WHERE ev.task_id = t.id AND ev.event IN ('blocked', 'helper_done')) AS blocked_since,
               {HAS_OPEN_HELPER} AS has_helper
        FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.status IN ('sent', 'started', 'blocked') AND e.status = 'active' AND t.escalation_level < 2
          AND ((t.due_date < %s AND t.overdue_notified_at IS NOT NULL) OR t.status = 'blocked')
          AND t.awaiting IS DISTINCT FROM 'evidence'  -- ✅ pressed: the proof line is the news, not the ladder
          AND NOT {WAITING}  -- waits for another task: not late for someone else's delay
        ORDER BY t.director_telegram_user_id, t.due_date NULLS LAST, t.created_at
        """,
        (today,),
    )


async def mark_task_escalated(task_ids: list[str], level: int, by: str, note: str) -> int:
    """A ladder step went out (only after the send): ``escalation_level`` up to ``level`` (never down), logged
    'escalated' with ``note`` ('manager:<name>' / 'director'). Returns how many rows moved."""
    if not task_ids:
        return 0
    rows = await fetch_all(
        """UPDATE tasks SET escalation_level = GREATEST(escalation_level, %s), escalated_at = now()
           WHERE id = ANY(%s::uuid[]) AND escalation_level < %s RETURNING id""",
        (level, [str(i) for i in task_ids], level),
    )
    for row in rows:
        await log_task_event(str(row["id"]), "escalated", by, note)
    return len(rows)


async def deputy_candidates(manager: dict[str, Any]) -> list[dict[str, Any]]:
    """Who may be a manager's deputy (2026-11-12): active people of his TEAM_OF team, sorted by name — re-read on every
    tap (the button carries an index, checked against the name). Empty for any role that isn't a TEAM_OF manager."""
    from integrations.org_bot.report_calendar import TEAM_OF

    team = TEAM_OF.get(manager.get("role") or "")
    if not team:
        return []
    return await fetch_all(
        """SELECT * FROM employees WHERE status = 'active' AND role = ANY(%s) AND id <> %s
           ORDER BY lower(COALESCE(NULLIF(btrim(full_name), ''), display_name)), id""",
        (list(team), str(manager["id"])),
    )


async def set_deputy(manager_id: str, deputy_id: str | None, changed_by: str) -> dict[str, Any] | None:
    """Set (or with None clear) a TEAM_OF manager's deputy, logged as 'deputy'. The deputy must be an active person of
    his team. Returns the manager's updated row, or None when refused (not a manager, not in his team, unchanged)."""
    manager = await fetch_one("SELECT * FROM employees WHERE id = %s AND status = 'active'", (manager_id,))
    if manager is None:
        return None
    if deputy_id is not None and deputy_id not in {str(p["id"]) for p in await deputy_candidates(manager)}:
        return None
    if deputy_id is None and manager.get("deputy_employee_id") is None:
        return None
    if deputy_id is not None and str(manager.get("deputy_employee_id") or "") == deputy_id:
        return None
    after = await fetch_one("UPDATE employees SET deputy_employee_id = %s WHERE id = %s RETURNING *", (deputy_id, manager_id))
    await log_employee_change(manager_id, "deputy", str(manager.get("deputy_employee_id") or "") or None, deputy_id,
                              changed_by)
    return after


async def clear_deputy_links(employee_id: str, changed_by: str) -> list[dict[str, Any]]:
    """Someone left or changed role: his own deputy and every manager who had him as deputy are cleared, logged.
    Returns the managers whose deputy changed (the Director is told — admin.py)."""
    rows = await fetch_all(
        """UPDATE employees SET deputy_employee_id = NULL
           WHERE (id = %s OR deputy_employee_id = %s) AND deputy_employee_id IS NOT NULL
           RETURNING *, (SELECT o.deputy_employee_id FROM employees o WHERE o.id = employees.id) AS old_deputy""",
        (employee_id, employee_id),
    )
    for row in rows:
        await log_employee_change(str(row["id"]), "deputy", str(row.get("old_deputy") or "") or None, None, changed_by)
    return rows


async def tasks_due_between(start: date, end: date) -> list[dict[str, Any]]:
    """Every task whose deadline falls in ``[start, end]``, with the employee's name."""
    return await fetch_all(
        """
        SELECT t.id, t.task_summary, t.status, t.due_date, t.completed_at, t.created_at,
               t.director_telegram_user_id,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name, e.role
        FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.due_date BETWEEN %s AND %s AND e.status = 'active'  -- 30.10: people who left aren't counted
        ORDER BY t.due_date, e.display_name
        """,
        (start, end),
    )


async def open_tasks_with_names(limit: int = 60) -> list[dict[str, Any]]:
    """Every unfinished task, oldest deadline first, for the Director's questions (``waiting_for`` = the T- code it
    still waits for, 12.11)."""
    return await fetch_all(
        f"""
        SELECT t.id, t.code, t.task_summary, t.status, t.due_date, t.created_at, t.blocker, t.awaiting,
               t.director_telegram_user_id, t.source_message_id, t.priority, t.proposed_due, t.returns,
               t.depends_on, {WAITING_FOR} AS waiting_for,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name, e.role
        FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.status IN ('sent', 'started', 'blocked', 'review') AND e.status = 'active'
        ORDER BY t.due_date NULLS LAST, t.created_at
        LIMIT %s
        """,
        (limit,),
    )


async def reports_between(start: date, end: date) -> list[dict[str, Any]]:
    """Every daily report row in ``[start, end]``, with the employee's name (A1's И)."""
    return await fetch_all(
        """
        SELECT r.report_date, r.status, r.submitted_at,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name, e.role
        FROM daily_reports r
        JOIN employees e ON e.id = r.employee_id
        WHERE r.report_date BETWEEN %s AND %s AND r.status <> 'excused'
          AND e.status = 'active'  -- 30.10, the owner: a removed person's days leave the weekly result
        ORDER BY r.report_date, e.display_name
        """,
        (start, end),
    )


async def permission_counts_between(start: date, end: date) -> dict[str, int]:
    """Permission requests submitted in ``[start, end]`` (Tashkent), by status."""
    rows = await fetch_all(
        """
        SELECT status, count(*) AS n FROM permission_requests
        WHERE submitted_at IS NOT NULL
          AND (submitted_at AT TIME ZONE 'Asia/Tashkent')::date BETWEEN %s AND %s
        GROUP BY status
        """,
        (start, end),
    )
    return {row["status"]: int(row["n"]) for row in rows}


async def set_task_raw_above(task_id: str) -> None:
    """The card was too long for one message: the Director's text went just above it (18.11)."""
    await execute("UPDATE tasks SET card_raw_above = true WHERE id = %s", (task_id,))


async def set_task_message_id(task_id: str, message_id: int) -> None:
    """Record a task card's Telegram message id, for later in-place edits.

    Args:
        task_id: ``tasks.id``.
        message_id: The message id returned by ``sendMessage``/``copyMessage``.
    """
    await execute("UPDATE tasks SET telegram_message_id = %s WHERE id = %s", (message_id, task_id))


async def mark_task_started(task_id: str, started_by: str, telegram_user_id: int) -> dict[str, Any] | None:
    """Resolve a task as started, idempotently — only by the person it was given to (2026-11-12).

    Args:
        task_id: ``tasks.id``.
        started_by: The tapping employee's identifier.
        telegram_user_id: The clicker's Telegram id; must be the assignee's.

    Returns:
        The updated row if this call actually changed it (first tap wins,
        and only from 'sent' — tapping Start after Done is a no-op), else
        None — callers must treat None as "already started or done", not an error.
    """
    row = await fetch_one(
        """
        UPDATE tasks t
        SET status = 'started', started_at = now(), started_by = %s
        FROM employees e
        WHERE t.id = %s AND t.status = 'sent' AND e.id = t.assigned_employee_id AND e.telegram_user_id = %s
        RETURNING t.*
        """,
        (started_by, task_id, telegram_user_id),
    )
    if row is not None:
        await log_task_event(task_id, "accepted", started_by)
    return row


async def log_task_event(task_id: str, event: str, actor: str | None, note: str | None = None) -> None:
    """One step in a task's history (``task_events``, append-only)."""
    await execute("INSERT INTO task_events (task_id, event, actor, note) VALUES (%s, %s, %s, %s)",
                  (task_id, event, actor, note))


async def task_events(task_id: str) -> list[dict[str, Any]]:
    return await fetch_all("SELECT event, actor, note, at FROM task_events WHERE task_id = %s ORDER BY at, id", (task_id,))


async def await_task_input(task_id: str, kind: str, telegram_user_id: int) -> dict[str, Any] | None:
    """The employee tapped ✅ or ⛔: their next message is the proof / the blocker. Only their own open task."""
    return await fetch_one(
        """
        UPDATE tasks t SET awaiting = %s, awaiting_since = now(),
                           proposed_due = CASE WHEN t.awaiting = 'reschedule' THEN NULL ELSE t.proposed_due END
        FROM employees e
        WHERE t.id = %s AND e.id = t.assigned_employee_id AND e.telegram_user_id = %s
          AND t.status IN ('sent', 'started', 'blocked')
        RETURNING t.*
        """,
        (kind, task_id, telegram_user_id),
    )


async def ask_reschedule(task_id: str, telegram_user_id: int, new_due: date) -> dict[str, Any] | None:
    """The employee picked a new deadline (2026-11-10): the next message is the reason. Only their own open task with a
    deadline, and not while an earlier ask still waits for the assigner."""
    return await fetch_one(
        """
        UPDATE tasks t SET awaiting = 'reschedule', awaiting_since = now(), proposed_due = %s
        FROM employees e
        WHERE t.id = %s AND e.id = t.assigned_employee_id AND e.telegram_user_id = %s
          AND t.status IN ('sent', 'started', 'blocked') AND t.due_date IS NOT NULL
          AND (t.proposed_due IS NULL OR t.awaiting = 'reschedule')
          AND (t.awaiting IS NULL OR t.awaiting = 'reschedule')
        RETURNING t.*
        """,
        (new_due, task_id, telegram_user_id),
    )


async def submit_reschedule(task_id: str, by: str, reason: str) -> dict[str, Any] | None:
    """The reason came: the ask now waits for the one who assigned it (proposed_due kept, awaiting cleared)."""
    row = await fetch_one(
        """UPDATE tasks SET awaiting = NULL, awaiting_since = NULL
           WHERE id = %s AND awaiting = 'reschedule' AND proposed_due IS NOT NULL RETURNING *""",
        (task_id,),
    )
    if row is not None:
        await log_task_event(task_id, "reschedule_asked", by, f"{row['due_date']} → {row['proposed_due']}: {reason}")
    return row


async def decide_reschedule(task_id: str, assigner_telegram_user_id: int, accept: bool, by: str) -> dict[str, Any] | None:
    """✅ the new deadline is the deadline (reminders and the overdue notice may go again, counted as a move) / ❌ it
    stays. Once, only by the one who assigned it."""
    if accept:
        query = f"""UPDATE tasks t SET due_date = t.proposed_due, proposed_due = NULL, reschedules = t.reschedules + 1,
                                      reminded_at = NULL, overdue_notified_at = NULL, {ESCALATION_RESET}
                   WHERE t.id = %s AND t.director_telegram_user_id = %s AND t.proposed_due IS NOT NULL
                     AND t.awaiting IS DISTINCT FROM 'reschedule' AND t.status IN ('sent', 'started', 'blocked')
                   RETURNING t.*, (SELECT due_date FROM tasks o WHERE o.id = t.id) AS old_due"""
    else:
        query = """UPDATE tasks t SET proposed_due = NULL
                   WHERE t.id = %s AND t.director_telegram_user_id = %s AND t.proposed_due IS NOT NULL
                     AND t.awaiting IS DISTINCT FROM 'reschedule' AND t.status IN ('sent', 'started', 'blocked')
                   RETURNING t.*"""
    row = await fetch_one(query, (task_id, assigner_telegram_user_id))
    if row is not None:
        await log_task_event(task_id, "rescheduled" if accept else "reschedule_refused", by,
                             str(row["due_date"]) if accept else None)
    return row


async def set_task_priority(task_id: str, priority: int) -> None:
    await execute("UPDATE tasks SET priority = %s WHERE id = %s AND status IN ('sent', 'started', 'blocked', 'review')",
                  (priority, task_id))


async def cancel_task_input(task_id: str, telegram_user_id: int) -> dict[str, Any] | None:
    return await fetch_one(
        """
        UPDATE tasks t SET awaiting = NULL, awaiting_since = NULL,
                           proposed_due = CASE WHEN t.awaiting = 'reschedule' THEN NULL ELSE t.proposed_due END
        FROM employees e
        WHERE t.id = %s AND e.id = t.assigned_employee_id AND e.telegram_user_id = %s AND t.awaiting IS NOT NULL
        RETURNING t.*
        """,
        (task_id, telegram_user_id),
    )


async def task_awaiting_input(telegram_user_id: int, minutes: int = 30,
                               replied_to: int | None = None) -> dict[str, Any] | None:
    """The task whose proof / blocker this person's message is.

    ``replied_to``: the message it replies to — the task's card or its «send the proof» message makes it that
    task's, however much later (2026-11-04); a Reply to anything else is no task's. A plain message: the latest
    tap within ``minutes``.
    """
    if replied_to:
        return await fetch_one(
            """
            SELECT t.* FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id
            WHERE e.telegram_user_id = %s AND t.awaiting IS NOT NULL
              AND t.status IN ('sent', 'started', 'blocked')
              AND %s IN (t.telegram_message_id, t.awaiting_message_id)
            ORDER BY t.awaiting_since DESC LIMIT 1
            """,
            (telegram_user_id, replied_to),
        )
    return await fetch_one(
        """
        SELECT t.* FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id
        WHERE e.telegram_user_id = %s AND t.awaiting IS NOT NULL
          AND t.awaiting_since > now() - make_interval(mins => %s)
          AND t.status IN ('sent', 'started', 'blocked')
        ORDER BY t.awaiting_since DESC LIMIT 1
        """,
        (telegram_user_id, minutes),
    )


async def set_task_awaiting_message(task_id: str, message_id: int | None) -> None:
    """The «send the proof / the reason» message sent under the card — a reply to it is that task's."""
    await execute("UPDATE tasks SET awaiting_message_id = %s WHERE id = %s", (message_id, task_id))


async def tasks_awaiting_evidence(telegram_user_id: int) -> list[dict[str, Any]]:
    """This person's tasks where ✅ was pressed and the proof hasn't come — oldest tap first."""
    return await fetch_all(
        """
        SELECT t.id, t.code FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id
        WHERE e.telegram_user_id = %s AND t.awaiting = 'evidence' AND t.status IN ('sent', 'started', 'blocked')
        ORDER BY t.awaiting_since
        """,
        (telegram_user_id,),
    )


async def tasks_proof_missing(today: date) -> list[dict[str, Any]]:
    """✅ pressed before today, still no proof, not yet told since that tap — for the morning message (04.11)."""
    return await fetch_all(
        f"""
        SELECT t.*, e.telegram_user_id AS employee_telegram_user_id,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name
        FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.status IN ('sent', 'started', 'blocked') AND t.awaiting = 'evidence'
          AND (t.awaiting_since AT TIME ZONE 'Asia/Tashkent')::date < %s
          AND (t.proof_reminded_at IS NULL OR t.proof_reminded_at < t.awaiting_since)
          AND e.status = 'active'
          AND NOT {WAITING}  -- waits for another task (12.11)
        ORDER BY t.awaiting_since
        """,
        (today,),
    )


async def mark_proof_reminded(task_id: str) -> None:
    await execute("UPDATE tasks SET proof_reminded_at = now() WHERE id = %s", (task_id,))


async def submit_task(task_id: str, by: str, evidence_text: str, evidence_message_id: int | None,
                      file: Any = None) -> dict[str, Any] | None:
    """Done, with proof: waits for the one who assigned it (status 'review'). Once.

    ``file`` (proof_files.ProofFile, 2026-11-18): the proof's file, kept so the AI checker can read it."""
    row = await fetch_one(
        """
        UPDATE tasks SET status = 'review', completed_at = now(), completed_by = %s, evidence_text = %s, proposed_due = NULL,
                         evidence_message_id = %s, awaiting = NULL, awaiting_since = NULL,
                         evidence_file_id = %s, evidence_file_kind = %s, evidence_file_mime = %s, evidence_file_name = %s
        WHERE id = %s AND status IN ('sent', 'started', 'blocked') AND awaiting = 'evidence'
        RETURNING *
        """,
        (by, evidence_text, evidence_message_id, getattr(file, "file_id", None), getattr(file, "kind", None),
         getattr(file, "mime", None) or None, getattr(file, "name", None) or None, task_id),
    )
    if row is not None:
        await log_task_event(task_id, "submitted", by, evidence_text)
    return row


async def block_task(task_id: str, by: str, reason: str) -> dict[str, Any] | None:
    row = await fetch_one(
        """
        UPDATE tasks SET status = 'blocked', blocker = %s, awaiting = NULL, awaiting_since = NULL,
                         started_at = COALESCE(started_at, now()),
                         escalation_level = 0, escalated_at = NULL  -- the blocked ladder starts fresh (13.11)
        WHERE id = %s AND status IN ('sent', 'started', 'blocked') AND awaiting = 'blocker'
        RETURNING *
        """,
        (reason, task_id),
    )
    if row is not None:
        await log_task_event(task_id, "blocked", by, reason)
    return row


async def unblock_task(task_id: str, telegram_user_id: int, by: str) -> dict[str, Any] | None:
    row = await fetch_one(
        """
        UPDATE tasks t SET status = 'started', blocker = NULL,
               escalation_level = CASE WHEN t.due_date < (now() AT TIME ZONE 'Asia/Tashkent')::date
                                       THEN t.escalation_level ELSE 0 END,
               escalated_at = CASE WHEN t.due_date < (now() AT TIME ZONE 'Asia/Tashkent')::date
                                   THEN t.escalated_at END
        FROM employees e
        WHERE t.id = %s AND e.id = t.assigned_employee_id AND e.telegram_user_id = %s AND t.status = 'blocked'
        RETURNING t.*
        """,
        (task_id, telegram_user_id),
    )
    if row is not None:
        await log_task_event(task_id, "unblocked", by)
    return row


# ⛔ helper (2026-11-12, TASK_HELPER_ENABLED): help tasks the assigner gave for a blocked task (alias ``t``).
_HELP_OPEN = "h.helper_for = t.id AND h.status IN ('sent', 'started', 'blocked', 'review')"
HAS_OPEN_HELPER = f"EXISTS (SELECT 1 FROM tasks h WHERE {_HELP_OPEN})"  # piece 5's blocked ladder skips these
HELPING = f"""(SELECT string_agg(h.code || ' (' || COALESCE(NULLIF(btrim(he.full_name), ''), he.display_name) || ')',
                                ', ' ORDER BY h.code)
              FROM tasks h JOIN employees he ON he.id = h.assigned_employee_id WHERE {_HELP_OPEN})"""


async def helper_pending(parent_id: str) -> bool:
    """A help task is already being given for this blocked task: an open draft of the last day, or an open help
    task — a second 🙋 tap is refused (one source message → a second send would be dropped by uq_task_dispatch)."""
    row = await fetch_one(
        """SELECT EXISTS (SELECT 1 FROM task_drafts d WHERE d.helper_for = %s AND d.status = 'open'
                              AND d.created_at > now() - interval '24 hours')
               OR EXISTS (SELECT 1 FROM tasks h WHERE h.helper_for = %s
                              AND h.status IN ('sent', 'started', 'blocked', 'review')) AS pending""",
        (parent_id, parent_id),
    )
    return bool(row and row["pending"])


async def helper_done(parent_id: str, help_code: str, by: str) -> dict[str, Any] | None:
    """A help task was accepted: the parent (still open) is NOT unblocked here — its one-shot reminder flags are reset
    and 'helper_done' logged; the caller asks its assignee ▶️ / ⛔. Returns the parent with the person's ids, or None
    when it is already closed."""
    row = await fetch_one(
        f"""UPDATE tasks SET reminded_at = NULL, overdue_notified_at = NULL, {ESCALATION_RESET}
           WHERE id = %s AND status IN ('sent', 'started', 'blocked', 'review') RETURNING id""",
        (parent_id,),
    )
    if row is None:
        return None
    await log_task_event(parent_id, "helper_done", by, help_code)
    return await task_with_employee(parent_id)


# Who may ✅ / ↩️ a task in review (2026-11-12): the one who assigned it, or the accepting manager he picked while
# that manager is active — never the assignee himself. Binds the clicker's Telegram id three times.
MAY_VERIFY = """(t.director_telegram_user_id = %s
        OR EXISTS (SELECT 1 FROM employees a WHERE a.id = t.accepter_employee_id AND a.telegram_user_id = %s
                   AND a.status = 'active'))
    AND NOT EXISTS (SELECT 1 FROM employees s WHERE s.id = t.assigned_employee_id AND s.telegram_user_id = %s)"""


async def task_verifier(task_id: str, telegram_user_id: int) -> str | None:
    """What this person is to a task's review: 'assigner', 'accepter', 'accepter_inactive', or None (nobody)."""
    row = await fetch_one(
        """
        SELECT t.director_telegram_user_id = %s AS is_assigner,
               s.telegram_user_id IS NOT DISTINCT FROM %s AS is_assignee,
               a.telegram_user_id IS NOT DISTINCT FROM %s AS is_accepter, a.status AS accepter_status
        FROM tasks t LEFT JOIN employees a ON a.id = t.accepter_employee_id
             LEFT JOIN employees s ON s.id = t.assigned_employee_id
        WHERE t.id = %s
        """,
        (telegram_user_id, telegram_user_id, telegram_user_id, task_id),
    )
    if row is None or row["is_assignee"]:
        return None
    if row["is_assigner"]:
        return "assigner"
    if row["is_accepter"]:
        return "accepter" if row["accepter_status"] == "active" else "accepter_inactive"
    return None


async def review_accepter(task: dict[str, Any]) -> dict[str, Any] | None:
    """The accepting manager a proof goes to, when one is set and can get it: active, with a chat, bot not blocked.
    None = the assigner gets it, as before."""
    if not task.get("accepter_employee_id"):
        return None
    person = await fetch_one(
        """SELECT * FROM employees WHERE id = %s AND status = 'active' AND telegram_user_id IS NOT NULL
           AND bot_blocked_at IS NULL""",
        (str(task["accepter_employee_id"]),),
    )
    return person


async def clear_accepter_of(employee_id: str, by: str, note: str) -> list[dict[str, Any]]:
    """The accepting manager left or changed role: his open tasks go back to the assigner (NULL), logged. Returns
    the cleared tasks; those in review need their review card re-sent to the assigner (ops_manager, admin.py)."""
    rows = await fetch_all(
        """UPDATE tasks SET accepter_employee_id = NULL
           WHERE accepter_employee_id = %s AND status IN ('sent', 'started', 'blocked', 'review') RETURNING *""",
        (employee_id,),
    )
    for row in rows:
        await log_task_event(str(row["id"]), "accepter_set", by, note)
    return rows


async def verify_task(
    task_id: str, verifier_telegram_user_id: int, accept: bool, by: str, reason: str | None = None
) -> dict[str, Any] | None:
    """The one who assigned it — or the accepting manager he picked (2026-11-12, ``MAY_VERIFY``) — accepts (closed)
    or returns it (back to the employee). Once: the first tap wins (status 'review'); never the assignee himself.

    A return (2026-11-12) counts as rework: ``returns + 1`` and the reason label (a code tap, never typed) is the
    'returned' event's note. ``awaiting`` stays NULL — the employee presses ✅ Бажардим again for the new proof, so a
    returned copy is never mistaken for «a colleague already did it» or «✅ pressed, proof missing»."""
    if accept:
        query = f"""UPDATE tasks t SET status = 'done', verified_at = now(), proposed_due = NULL
                    WHERE t.id = %s AND {MAY_VERIFY} AND t.status = 'review' RETURNING t.*"""
    else:
        # Back with the employee: its reminder and overdue notice may go out again.
        query = f"""UPDATE tasks t SET status = 'started', completed_at = NULL, completed_by = NULL,
                                       reminded_at = NULL, overdue_notified_at = NULL, {ESCALATION_RESET},
                                       awaiting = NULL, awaiting_since = NULL, returns = returns + 1
                    WHERE t.id = %s AND {MAY_VERIFY} AND t.status = 'review' RETURNING t.*"""
    v = verifier_telegram_user_id
    row = await fetch_one(query, (task_id, v, v, v))
    if row is not None:
        await log_task_event(task_id, "closed" if accept else "returned", by, None if accept else reason)
    return row


async def returns_between(start: date, end: date) -> list[dict[str, Any]]:
    """Tasks returned for rework (↩️) in ``[start, end]`` (Tashkent days), most returns first — the Friday
    scorecard's «Қайта ишлаш». Only 'returned' events count; a proof that never reached the assigner is
    'resubmit_asked' and stays out."""
    return await fetch_all(
        """
        SELECT t.code, COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
               count(*)::int AS times
        FROM task_events ev
        JOIN tasks t ON t.id = ev.task_id
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE ev.event = 'returned'
          AND (ev.at AT TIME ZONE 'Asia/Tashkent')::date BETWEEN %s AND %s
        GROUP BY t.id, t.code, e.full_name, e.display_name
        ORDER BY times DESC, t.code
        """,
        (start, end),
    )


async def open_shared_copies(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The other people's copies of a task sent to several people at once, still open (2026-11-09: one shared task —
    T-0048 for IT, T-0049 for Шахзод, T-0050 for Зайнабхон from one message of the Boss)."""
    if not task.get("source_message_id") or not task.get("director_telegram_user_id"):
        return []
    return await fetch_all(
        """
        SELECT t.*, e.telegram_user_id AS employee_telegram_user_id,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name
        FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.director_telegram_user_id = %s AND t.source_message_id = %s AND t.id <> %s
          AND t.status IN ('sent', 'started', 'blocked', 'review')
        ORDER BY t.code
        """,
        (task["director_telegram_user_id"], task["source_message_id"], task["id"]),
    )


async def reopen_submission(task_id: str) -> dict[str, Any] | None:
    """The proof couldn't reach the assigner: back to "send the proof again", not stuck in review.

    Logged as its own event ``resubmit_asked`` (2026-11-12) — a delivery failure, never counted as rework
    (``returned`` is only the assigner's ↩️)."""
    row = await fetch_one(
        """
        UPDATE tasks SET status = CASE WHEN started_at IS NULL THEN 'sent' ELSE 'started' END,
                         completed_at = NULL, completed_by = NULL, awaiting = 'evidence', awaiting_since = now()
        WHERE id = %s AND status = 'review' RETURNING *
        """,
        (task_id,),
    )
    if row is not None:
        await log_task_event(str(row["id"]), "resubmit_asked", None, "далил етиб бормади")
    return row


async def set_task_review_message(task_id: str, message_id: int | None) -> None:
    await execute("UPDATE tasks SET review_message_id = %s WHERE id = %s", (message_id, task_id))


async def task_with_employee(task_id: str) -> dict[str, Any] | None:
    """The task with the person's ids and name, ``waiting_for`` (the T- code it still waits for, 12.11) and
    ``helping`` (its open help tasks, «T-… (name)», 12.11)."""
    return await fetch_one(
        f"""
        SELECT t.*, e.telegram_user_id AS employee_telegram_user_id,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
               {WAITING_FOR} AS waiting_for, {HELPING} AS helping
        FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id WHERE t.id = %s
        """,
        (task_id,),
    )


async def get_task(task_id: str) -> dict[str, Any] | None:
    """Fetch one task by id.

    Args:
        task_id: ``tasks.id``.

    Returns:
        The row, or None if it doesn't exist.
    """
    return await fetch_one("SELECT * FROM tasks WHERE id = %s", (task_id,))


# ------------------------------------------------------------- pending dispatches


async def create_pending_dispatch(
    *, director_telegram_user_id: int, source_message_id: int, caption: str | None
) -> dict[str, Any]:
    """Park a media/file dispatch that needs a role picked before it can be sent.

    Args:
        director_telegram_user_id: The Director's Telegram numeric id.
        source_message_id: Telegram message id of the media to later ``copyMessage``.
        caption: The original caption, if any (may be empty/None).

    Returns:
        The new row.
    """
    row = await fetch_one(
        """
        INSERT INTO pending_dispatches (director_telegram_user_id, source_message_id, caption)
        VALUES (%s, %s, %s)
        RETURNING *
        """,
        (director_telegram_user_id, source_message_id, caption),
    )
    assert row is not None
    return row


async def resolve_pending_dispatch(pending_id: str) -> dict[str, Any] | None:
    """Resolve a pending dispatch, idempotently.

    Args:
        pending_id: ``pending_dispatches.id``.

    Returns:
        The row if this call actually resolved it (first tap wins), else
        None — callers must treat None as "already resolved", not an error.
    """
    return await fetch_one(
        """
        UPDATE pending_dispatches
        SET resolved_at = now()
        WHERE id = %s AND resolved_at IS NULL
        RETURNING *
        """,
        (pending_id,),
    )


# --------------------------------------------------------------- task updates


async def create_task_update(
    *,
    task_id: str | None,
    employee_telegram_user_id: int,
    message_text: str,
    director_telegram_user_id: int | None = None,
    director_message_id: int | None = None,
    direction: Literal["employee_to_director", "director_to_employee"] = "employee_to_director",
) -> dict[str, Any]:
    """Record one message in an employee<->Director thread.

    A task progress note when ``task_id`` is set, a general message when
    it's None -- both share this table so a Director sees one continuous
    thread with each employee regardless of whether a task happens to be
    open.

    Args:
        task_id: ``tasks.id`` this relates to, or None for a message not
            tied to any specific task.
        employee_telegram_user_id: The employee's Telegram numeric id (the
            other party in the thread, regardless of ``direction``).
        message_text: The message itself.
        director_telegram_user_id: Which Director this thread is with.
        director_message_id: The Telegram message id of the relay sent to
            the Director's chat, when ``direction == "employee_to_director"``
            -- lets a Director's reply-to-that-message route back to the
            right employee without going through task classification.
        direction: Which way this message went.

    Returns:
        The new row.
    """
    row = await fetch_one(
        """
        INSERT INTO task_updates
            (task_id, employee_telegram_user_id, message_text,
             director_telegram_user_id, director_message_id, direction)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            task_id,
            employee_telegram_user_id,
            message_text,
            director_telegram_user_id,
            director_message_id,
            direction,
        ),
    )
    assert row is not None
    return row


async def find_relay_by_director_message(
    director_telegram_user_id: int, telegram_message_id: int
) -> dict[str, Any] | None:
    """Resolve a Director's reply-to-message into which employee it's about.

    Scoped by both the Director's id and the message id -- Telegram message
    ids are only unique within one chat, so matching on the message id alone
    could, in principle, cross-match a different Director's chat.

    Args:
        director_telegram_user_id: The replying Director's Telegram numeric id.
        telegram_message_id: ``message.reply_to_message.message_id`` from
            their update.

    Returns:
        The most recent matching relay row, or None if this message id
        isn't a known relay in that Director's chat.
    """
    return await fetch_one(
        """
        SELECT * FROM task_updates
        WHERE direction = 'employee_to_director'
          AND director_telegram_user_id = %s
          AND director_message_id = %s
        ORDER BY created_at DESC LIMIT 1
        """,
        (director_telegram_user_id, telegram_message_id),
    )


async def find_task_by_message_id(telegram_message_id: int, employee_telegram_user_id: int) -> dict[str, Any] | None:
    """Find the task a reply-to-message references, scoped to that recipient.

    Scoping by the replying employee (not just the message id) means one
    employee can't attach an update to a task card that was actually sent to
    someone else, even though message ids aren't otherwise employee-specific.

    Args:
        telegram_message_id: ``message.reply_to_message.message_id`` from the update.
        employee_telegram_user_id: The replying employee's Telegram numeric id.

    Returns:
        The matching task, or None.
    """
    return await fetch_one(
        """
        SELECT t.* FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE t.telegram_message_id = %s AND e.telegram_user_id = %s
        """,
        (telegram_message_id, employee_telegram_user_id),
    )


async def open_tasks_for_employee(employee_telegram_user_id: int) -> list[dict[str, Any]]:
    """Every task this employee hasn't finished yet, newest first."""
    return await fetch_all(
        """
        SELECT t.* FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE e.telegram_user_id = %s AND t.status IN ('sent', 'started', 'blocked', 'review')
        ORDER BY t.created_at DESC
        """,
        (employee_telegram_user_id,),
    )


async def find_open_task_for_employee(employee_telegram_user_id: int) -> dict[str, Any] | None:
    """The employee's single open task, if exactly one exists.

    Used as a fallback when a progress-update message isn't a reply to any
    specific task card — if the employee has exactly one task in flight, it's
    unambiguous which one they mean; with zero or multiple, it isn't, and
    callers should ask them to reply directly to the right card instead.

    Args:
        employee_telegram_user_id: The employee's Telegram numeric id.

    Returns:
        The task, or None if there isn't exactly one open task.
    """
    rows = await fetch_all(
        """
        SELECT t.* FROM tasks t
        JOIN employees e ON e.id = t.assigned_employee_id
        WHERE e.telegram_user_id = %s AND t.status IN ('sent', 'started', 'blocked', 'review')
        ORDER BY t.created_at DESC
        """,
        (employee_telegram_user_id,),
    )
    return rows[0] if len(rows) == 1 else None


# ---------------------------------------------------------- conversation memory


async def log_conversation_turn(telegram_user_id: int, role: Literal["director", "bot"], content: str) -> None:
    """Record one turn of OPS Manager Bot's short-term memory.

    Args:
        telegram_user_id: Whose conversation this belongs to (the Director).
        role: 'director' or 'bot'.
        content: The message text.
    """
    await execute(
        "INSERT INTO conversation_turns (telegram_user_id, role, content) VALUES (%s, %s, %s)",
        (telegram_user_id, role, content),
    )


async def recent_conversation(telegram_user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """Fetch recent conversation turns, oldest first (prompt-ready order).

    Args:
        telegram_user_id: Whose conversation to fetch.
        limit: Maximum turns to return — bounded so history can't grow
            unboundedly relevant/irrelevant into every future prompt.

    Returns:
        Up to ``limit`` most recent turns, in chronological order.
    """
    rows = await fetch_all(
        "SELECT role, content, created_at FROM conversation_turns "
        "WHERE telegram_user_id = %s ORDER BY created_at DESC LIMIT %s",
        (telegram_user_id, limit),
    )
    return list(reversed(rows))


# ------------------------------------------------------------- daily reports


async def open_report_request(
    *, employee: dict[str, Any], report_date: date
) -> dict[str, Any] | None:
    """Record that this employee was asked for today's report.

    Idempotent: a second run on the same day returns None rather than asking
    the same person twice, so a retried cron run can't spam anyone.

    Args:
        employee: The employee row being asked.
        report_date: The working day being reported on.

    Returns:
        The new row, or None if this employee was already asked today.
    """
    return await fetch_one(
        """
        INSERT INTO daily_reports (report_date, employee_id, telegram_user_id, role)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (report_date, employee_id) DO NOTHING
        RETURNING *
        """,
        (report_date, str(employee["id"]), employee["telegram_user_id"], employee["role"]),
    )


async def set_report_prompt_message_id(report_id: str, message_id: int) -> None:
    """Record the 16:00 ask's Telegram message id.

    A reply to that exact message is the unambiguous signal that an
    employee's text is their daily report rather than a task update.

    Args:
        report_id: ``daily_reports.id``.
        message_id: Telegram message id of the ask.
    """
    await execute(
        "UPDATE daily_reports SET prompt_message_id = %s WHERE id = %s", (message_id, report_id)
    )


# Daily reports close at 22:00 Tashkent (2026-10-15, the Director; it was midnight).
REPORT_CLOSE_HOUR = 22


def reports_open(day: date, now: datetime | None = None) -> bool:
    """Whether ``day``'s report can still be sent, changed or deleted: that day, before 22:00."""
    now = now or now_local()
    return now.date() == day and now.hour < REPORT_CLOSE_HOUR


async def pending_report(telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """The report this employee was asked for today and hasn't sent yet.

    Reports are accepted until 22:00 of the day they were asked for (the
    Director, 2026-10-15); after that the ask is closed, counts as missed and
    costs KPI points (``report_close.py``).

    Args:
        telegram_user_id: The employee's Telegram numeric id.
        report_date: The working day.

    Returns:
        The awaiting row, or None if they were never asked or already answered.
    """
    return await fetch_one(
        """
        SELECT * FROM daily_reports
        WHERE telegram_user_id = %s AND report_date = %s AND status = 'asked'
          AND now() < ((report_date + make_time(%s, 0, 0)) AT TIME ZONE 'Asia/Tashkent')
        """,
        (telegram_user_id, report_date, REPORT_CLOSE_HOUR),
    )


async def expired_report_for_prompt(telegram_user_id: int, message_id: int) -> dict[str, Any] | None:
    """An earlier day's unanswered ask that this message replies to, if any."""
    return await fetch_one(
        """
        SELECT * FROM daily_reports
        WHERE telegram_user_id = %s AND prompt_message_id = %s AND status = 'asked'
        """,
        (telegram_user_id, message_id),
    )


async def save_report(
    *, report_id: str, content: str, metrics: dict[str, int], tasks_done: int
) -> dict[str, Any] | None:
    """Store an employee's answer, idempotently.

    Args:
        report_id: ``daily_reports.id``.
        content: Their written report.
        metrics: Parsed KPI numbers (may be empty).
        tasks_done: Tasks they completed today, counted from ``tasks``.

    Returns:
        The updated row, or None if it was already submitted — callers must
        treat None as "already answered", not an error.
    """
    return await fetch_one(
        """
        UPDATE daily_reports
        SET status = 'submitted', content = %s, metrics = %s::jsonb,
            tasks_done = %s, submitted_at = now()
        WHERE id = %s AND status = 'asked'
        RETURNING *
        """,
        (content, json.dumps(metrics), tasks_done, report_id),
    )


async def submitted_report_today(telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """Today's already-submitted report for this employee, if any.

    Used for the common follow-up: someone writes their report in words,
    then sends the numbers in a second message a minute later.

    Args:
        telegram_user_id: The employee's Telegram numeric id.
        report_date: The working day.

    Returns:
        The submitted row, or None.
    """
    return await fetch_one(
        """
        SELECT * FROM daily_reports
        WHERE telegram_user_id = %s AND report_date = %s AND status = 'submitted'
        """,
        (telegram_user_id, report_date),
    )


async def mark_report_followup(report_id: str) -> None:
    """Record that a vague report got its one follow-up question."""
    await execute("UPDATE daily_reports SET followup_asked_at = now() WHERE id = %s", (report_id,))


# The follow-up question on a vague report waits this long for an answer,
# and never past 22:00 (reports close then). After that it lapses
# quietly: the report stands as first sent, and a later message (a task
# update, a question) is never glued onto it by mistake.
REPORT_FOLLOWUP_HOURS = 3


async def open_report_followup(telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """Today's report whose follow-up question was asked recently and not answered."""
    return await fetch_one(
        """
        SELECT * FROM daily_reports
        WHERE telegram_user_id = %s AND report_date = %s AND status = 'submitted'
          AND followup_asked_at > now() - make_interval(hours => %s)
          AND followup_answered_at IS NULL
          AND now() < ((report_date + make_time(%s, 0, 0)) AT TIME ZONE 'Asia/Tashkent')
        """,
        (telegram_user_id, report_date, REPORT_FOLLOWUP_HOURS, REPORT_CLOSE_HOUR),
    )


async def answer_report_followup(report_id: str, text: str) -> dict[str, Any] | None:
    """Append the follow-up answer to the report, once.

    Returns:
        The updated row, or None if it was already answered.
    """
    return await fetch_one(
        """
        UPDATE daily_reports
        SET content = COALESCE(content, '') || E'\n' || %s, followup_answered_at = now()
        WHERE id = %s AND followup_answered_at IS NULL
        RETURNING *
        """,
        (text, report_id),
    )


async def merge_report_metrics(report_id: str, metrics: dict[str, int]) -> dict[str, Any] | None:
    """Add late-arriving numbers to an already-submitted report.

    Merges rather than replaces, so a second message carrying one number
    cannot wipe the ones already recorded.

    Args:
        report_id: ``daily_reports.id``.
        metrics: Newly parsed values.

    Returns:
        The updated row, or None if the report no longer exists.
    """
    return await fetch_one(
        """
        UPDATE daily_reports
        SET metrics = metrics || %s::jsonb
        WHERE id = %s
        RETURNING *
        """,
        (json.dumps(metrics), report_id),
    )


async def team_reports(role: str, since: date) -> list[dict[str, Any]]:
    """One role's daily reports since ``since`` (the Garmin manager's team, 2026-10-16), newest first."""
    return await fetch_all(
        """
        SELECT r.report_date, r.status, r.content, r.submitted_at, r.penalty_points,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS name
        FROM daily_reports r JOIN employees e ON e.id = r.employee_id
        WHERE e.role = %s AND e.status = 'active' AND r.report_date >= %s AND r.status <> 'excused'
        ORDER BY r.report_date DESC, name
        """,
        (role, since),
    )


async def run_fix(sql: str) -> int:
    """One of db_review's fixed UPDATEs (never a DELETE); how many rows it settled."""
    if not sql.lstrip().upper().startswith("UPDATE "):
        raise ValueError("db_review fixes are UPDATEs only")
    return await execute(sql)


async def reports_between_rows(start: date, end: date) -> list[dict[str, Any]]:
    """Every daily-report ask in ``[start, end]`` (the report calendar, 2026-10-17)."""
    return await fetch_all(
        """SELECT employee_id, report_date, status, penalty_points FROM daily_reports
           WHERE report_date BETWEEN %s AND %s AND status <> 'excused'""",
        (start, end),
    )


async def settle_report_bonus(day: date, roles: list[str], points: int) -> list[dict[str, Any]]:
    """Once per report: yesterday's report of these roles — sent by the person themselves → ``points``; missed or
    put together from their messages → 0. Returns the rows with the person's name fields and the month's bonus."""
    return await fetch_all(
        """
        WITH done AS (
            UPDATE daily_reports r SET bonus_points = CASE WHEN r.status = 'submitted' AND NOT r.auto_built THEN %(p)s ELSE 0 END,
                                       bonus_at = now()
            FROM employees e
            WHERE e.id = r.employee_id AND e.status = 'active' AND NOT e.reports_off AND e.role = ANY(%(roles)s)
              AND r.report_date = %(d)s AND r.bonus_at IS NULL AND r.status <> 'excused'
            RETURNING r.id, r.employee_id, r.telegram_user_id, r.report_date, r.status, r.auto_built, r.bonus_points,
                      e.full_name, e.display_name, e.address_form
        )
        SELECT d.*, d.bonus_points + COALESCE((
            SELECT sum(o.bonus_points) FROM daily_reports o
            WHERE o.employee_id = d.employee_id AND o.id <> d.id
              AND date_trunc('month', o.report_date) = date_trunc('month', d.report_date::timestamp)), 0) AS month_bonus
        FROM done d
        """,
        {"p": points, "roles": roles, "d": day},
    )


async def delete_missed_on_days_off() -> int:
    """Unsent report asks that fall on the person's day off in their own week (``work_days``) — removed with
    their minus points (2026-10-22, once: asked before the Garmin сотув weeks were set, they showed red)."""
    return await execute(
        """DELETE FROM daily_reports d USING employees e
           WHERE e.id = d.employee_id AND e.work_days IS NOT NULL AND d.status = 'asked'
             AND substring(e.work_days FROM extract(isodow FROM d.report_date)::int FOR 1) = '0'"""
    )


async def close_missed_reports(report_date: date, points: int) -> list[dict[str, Any]]:
    """22:00: every ask of that day still unanswered gets its minus points — once (2026-10-15).

    Only active people who still get report asks; a report switched off or a
    day off was never asked, so it is never here.

    Returns:
        The closed rows with the person's name fields and the month's minus so far.
    """
    return await fetch_all(
        """
        WITH closed AS (
            UPDATE daily_reports r SET penalty_points = %(p)s, penalized_at = now()
            FROM employees e
            WHERE e.id = r.employee_id AND e.status = 'active' AND NOT e.reports_off
              AND e.role NOT IN ('operatsion_direktor', 'garmin_manager')  -- kpi.NO_REPORT_ROLES
              AND r.report_date = %(d)s AND r.status = 'asked' AND r.penalized_at IS NULL
            RETURNING r.id, r.employee_id, r.telegram_user_id, r.report_date, r.penalty_points,
                      e.full_name, e.display_name, e.address_form
        )
        SELECT c.*, c.penalty_points + COALESCE((
            SELECT sum(o.penalty_points) FROM daily_reports o
            WHERE o.employee_id = c.employee_id AND o.id <> c.id
              AND o.report_date BETWEEN date_trunc('month', %(d)s::date)::date AND %(d)s), 0) AS month_points
        FROM closed c
        """,
        {"p": points, "d": report_date},
    )


async def reports_awaiting_reminder(report_date: date) -> list[dict[str, Any]]:
    """Everyone asked today who hasn't answered and hasn't been nudged yet.

    Args:
        report_date: The working day.

    Returns:
        Rows joined with the employee's display name, oldest ask first.
    """
    return await fetch_all(
        """
        SELECT r.*, COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name,
               e.full_name, e.address_form
        FROM daily_reports r
        JOIN employees e ON e.id = r.employee_id
        WHERE r.report_date = %s AND r.status = 'asked' AND r.reminded_at IS NULL
          AND e.status = 'active' AND NOT e.reports_off
          AND r.asked_at < now() - interval '25 minutes'  -- never right after a late ask (2026-11-11 review)
        ORDER BY r.asked_at
        """,
        (report_date,),
    )


async def mark_report_reminded(report_id: str, message_id: int | None = None) -> None:
    """Record that the one reminder for this report has been sent.

    Args:
        report_id: ``daily_reports.id``.
        message_id: The reminder's Telegram message id, so a reply to it
            counts as the report.
    """
    await execute(
        "UPDATE daily_reports SET reminded_at = now(), reminder_message_id = %s WHERE id = %s",
        (message_id, report_id),
    )


async def count_tasks_completed(employee_id: str, day: date) -> int:
    """How many tasks this employee marked done on a given day.

    Counted from ``tasks`` rather than asked for, so the discipline figure
    can't be self-reported.

    Args:
        employee_id: ``employees.id``.
        day: The working day, in Tashkent terms.

    Returns:
        Completed task count.
    """
    row = await fetch_one(
        """
        SELECT count(*) AS done FROM tasks
        WHERE assigned_employee_id = %s AND status IN ('done', 'review')
          AND (completed_at AT TIME ZONE 'Asia/Tashkent')::date = %s
        """,
        (employee_id, day),
    )
    return int(row["done"]) if row else 0


# ------------------------------------------------- written permission requests


# Columns an answer may fill, so a field name can never reach SQL unchecked.
_PERMISSION_TEXT_FIELDS = frozenset(
    {
        "requester_full_name",
        "requester_position",
        "department",
        "subject",
        "reason",
        "execute_by",
        "decision_needed_by",
        "urgency",
        "attachments",
    }
)


async def create_permission_draft(employee: dict[str, Any]) -> dict[str, Any] | None:
    """Open a draft request for this employee.

    Returns:
        The new row, or None if they already have an unfinished draft (one
        per person — the bot fills a request one answer at a time, and two
        drafts would make every answer ambiguous).
    """
    return await fetch_one(
        """
        INSERT INTO permission_requests
            (requester_employee_id, requester_telegram_user_id, requester_name, requester_role)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (requester_telegram_user_id) WHERE status = 'draft' DO NOTHING
        RETURNING *
        """,
        (
            str(employee["id"]),
            employee["telegram_user_id"],
            employee["display_name"],
            employee["role"],
        ),
    )


async def get_permission_draft(telegram_user_id: int) -> dict[str, Any] | None:
    """This person's unfinished draft, if any."""
    return await fetch_one(
        "SELECT * FROM permission_requests WHERE requester_telegram_user_id = %s AND status = 'draft'",
        (telegram_user_id,),
    )


async def set_permission_field(request_id: str, field: str, value: str) -> dict[str, Any] | None:
    """Store one text answer on a draft.

    Args:
        request_id: ``permission_requests.id``.
        field: One of the SOP form's text fields.
        value: The employee's answer.

    Returns:
        The updated row.

    Raises:
        ValueError: if ``field`` isn't a fillable column.
    """
    if field not in _PERMISSION_TEXT_FIELDS:
        raise ValueError(f"not a fillable permission field: {field}")
    return await fetch_one(
        f"UPDATE permission_requests SET {field} = %s WHERE id = %s RETURNING *",  # noqa: S608 — whitelisted above
        (value, request_id),
    )


async def set_permission_amount(
    request_id: str, amount_tiyin: int | None, currency: str, raw: str
) -> dict[str, Any] | None:
    """Store the "Сумма ва валюта" answer.

    Keeps the raw text as well as the parsed figure: an answer the parser
    can't read ("тахминан 2 млн") is still a real answer, and the form shows
    it as typed instead of inventing a number or asking again.
    """
    return await fetch_one(
        """
        UPDATE permission_requests
        SET amount_tiyin = %s, currency = %s, amount_raw = %s
        WHERE id = %s
        RETURNING *
        """,
        (amount_tiyin, currency, raw, request_id),
    )


async def set_permission_pending_field(request_id: str, field: str | None) -> None:
    """Record which answer the bot is waiting for next."""
    await execute("UPDATE permission_requests SET pending_field = %s WHERE id = %s", (field, request_id))


async def submit_permission_request(request_id: str, submitted_to: str) -> dict[str, Any] | None:
    """Assign the request number and hand it to the approvers.

    The number comes from a sequence inside the same statement, so two people
    submitting at once can never share one.

    Returns:
        The submitted row, or None if it wasn't a draft anymore.
    """
    return await fetch_one(
        """
        UPDATE permission_requests
        SET status = 'submitted',
            submitted_at = now(),
            submitted_to = %s,
            pending_field = NULL,
            request_no = 'EMJ-' || to_char(now() AT TIME ZONE 'Asia/Tashkent', 'YYYY') || '-' ||
                         lpad(nextval('permission_request_no_seq')::text, 4, '0')
        WHERE id = %s AND status = 'draft'
        RETURNING *
        """,
        (submitted_to, request_id),
    )


async def get_permission_request(request_id: str) -> dict[str, Any] | None:
    """Fetch one request by id."""
    return await fetch_one("SELECT * FROM permission_requests WHERE id = %s", (request_id,))


async def start_permission_decision(
    request_id: str, decision: str, approver_telegram_user_id: int
) -> dict[str, Any] | None:
    """Park a picked outcome while the approver types their conditions/reason.

    Returns:
        The row if it was still awaiting a decision, else None — so a second
        approver tapping the same card is told it's already handled.
    """
    return await fetch_one(
        """
        UPDATE permission_requests
        SET pending_decision = %s, note_awaited_from = %s
        WHERE id = %s AND status IN ('submitted', 'info_needed')
        RETURNING *
        """,
        (decision, approver_telegram_user_id, request_id),
    )


async def awaiting_permission_note(approver_telegram_user_id: int) -> dict[str, Any] | None:
    """The request whose conditions/reason this approver still owes."""
    return await fetch_one(
        "SELECT * FROM permission_requests WHERE note_awaited_from = %s AND pending_decision IS NOT NULL",
        (approver_telegram_user_id,),
    )


async def decide_permission_request(
    *,
    request_id: str,
    status: str,
    decided_by: str,
    decided_by_telegram_user_id: int,
    approved_terms: str | None,
    decision_note: str | None,
) -> dict[str, Any] | None:
    """Record the approver's decision, idempotently.

    Returns:
        The decided row, or None if it was already decided — callers must
        treat None as "already handled", not an error.
    """
    return await fetch_one(
        """
        UPDATE permission_requests
        SET status = %s, decided_by = %s, decided_by_telegram_user_id = %s,
            approved_terms = %s, decision_note = %s, decided_at = now(),
            pending_decision = NULL, note_awaited_from = NULL
        WHERE id = %s AND status IN ('submitted', 'info_needed')
        RETURNING *
        """,
        (status, decided_by, decided_by_telegram_user_id, approved_terms, decision_note, request_id),
    )


async def cancel_permission_request(request_id: str, telegram_user_id: int) -> dict[str, Any] | None:
    """Let the requester drop their own unfinished draft."""
    return await fetch_one(
        """
        UPDATE permission_requests
        SET status = 'cancelled', pending_field = NULL
        WHERE id = %s AND requester_telegram_user_id = %s AND status = 'draft'
        RETURNING *
        """,
        (request_id, telegram_user_id),
    )


async def add_permission_event(
    *,
    request_id: str,
    actor: str,
    actor_telegram_user_id: int | None,
    action: str,
    detail: str | None = None,
) -> None:
    """Append one line to a request's history (never updated, never deleted)."""
    await execute(
        """
        INSERT INTO permission_request_events
            (request_id, actor, actor_telegram_user_id, action, detail)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (request_id, actor, actor_telegram_user_id, action, detail),
    )


async def permission_registry(days: int = 60) -> list[dict[str, Any]]:
    """The registry the SOP asks the coordinator to keep (§5), newest first.

    Args:
        days: How far back to include.

    Returns:
        Submitted/decided requests — drafts and cancelled ones are left out,
        they were never part of the register.
    """
    return await fetch_all(
        """
        SELECT * FROM permission_requests
        WHERE status <> 'draft' AND status <> 'cancelled'
          AND created_at >= now() - make_interval(days => %s)
        ORDER BY created_at DESC
        """,
        (days,),
    )


async def save_client_feedback(
    *, place: str, branch: str | None = None, kind: str, message: str, contact_name: str | None, phone: str | None,
    lang: str | None = None,
) -> dict[str, Any] | None:
    """Store one client complaint from the QR code (with the page's language, shown on every card)."""
    return await fetch_one(
        """
        INSERT INTO client_feedback (place, branch, kind, message, contact_name, phone, lang)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (place, branch, kind, message, contact_name, phone, lang),
    )


async def open_complaint_ticket(feedback_id: int, routed_to: str) -> dict[str, Any] | None:
    """Make a stored complaint a ticket: a code from the task sequence, status open (feedback.py)."""
    return await fetch_one(
        """
        UPDATE client_feedback SET ticket_status = 'open', routed_to = %s,
               code = 'T-' || to_char(now() AT TIME ZONE 'Asia/Tashkent', 'YYYY-MM') || '-'
                      || lpad(nextval('task_code_seq')::text, 4, '0')
        WHERE id = %s RETURNING *
        """,
        (routed_to, feedback_id),
    )


async def set_complaint_cards(feedback_id: int, cards: list[dict[str, int]]) -> None:
    """The (chat, message) of every card sent for a ticket, so all of them can be updated."""
    await execute("UPDATE client_feedback SET cards = cards || %s::jsonb WHERE id = %s",
                  (json.dumps(cards), feedback_id))


async def get_client_feedback(feedback_id: int) -> dict[str, Any] | None:
    return await fetch_one("SELECT * FROM client_feedback WHERE id = %s", (feedback_id,))


async def resolve_complaint(feedback_id: int, by: str, reason_code: str) -> dict[str, Any] | None:
    """✅ with a reason: closed, once."""
    return await fetch_one(
        """
        UPDATE client_feedback SET ticket_status = 'resolved', resolved_at = now(), resolved_by = %s, reason_code = %s
        WHERE id = %s AND ticket_status = 'open' RETURNING *
        """,
        (by, reason_code, feedback_id),
    )


async def complaint_not_yet(feedback_id: int) -> dict[str, Any] | None:
    """❌ to the status question: still open; asked again an hour after this question."""
    return await fetch_one(
        "UPDATE client_feedback SET not_yet_count = not_yet_count + 1 WHERE id = %s AND ticket_status = 'open' RETURNING *",
        (feedback_id,),
    )


async def complaints_due_status_check(max_asks: int = 3) -> list[dict[str, Any]]:
    """Open tickets whose last question (or creation) was an hour ago — claimed once per run, at most ``max_asks``."""
    return await fetch_all(
        """
        UPDATE client_feedback SET asked_at = now(), asks = asks + 1
        WHERE ticket_status = 'open' AND COALESCE(asked_at, created_at) < now() - interval '1 hour' AND asks < %s
        RETURNING *
        """,
        (max_asks,),
    )


async def mark_client_feedback_sent(feedback_id: int, message_id: int) -> None:
    """Record that a client message reached the Director."""
    await execute("UPDATE client_feedback SET director_message_id = %s WHERE id = %s", (message_id, feedback_id))


async def recent_client_feedback(days: int = 60) -> list[dict[str, Any]]:
    """Client complaints (and older opinions) of the last ``days`` days, newest first."""
    return await fetch_all(
        "SELECT * FROM client_feedback WHERE created_at >= now() - make_interval(days => %s) ORDER BY created_at DESC",
        (days,),
    )


async def approved_payment_requests(days: int = 120) -> list[dict[str, Any]]:
    """Approved written requests that carry an amount, decided in the last ``days`` days.

    The payment gate (B1) makes the written form the single channel for
    spending, so these are the company's approved payments — what the brief
    shows as today's payments and the cash calendar as money going out.
    """
    return await fetch_all(
        """
        SELECT id, request_no, subject, amount_tiyin, currency, amount_raw, execute_by, status,
               submitted_at, decided_at,
               COALESCE(NULLIF(btrim(requester_full_name), ''), requester_name) AS requester
        FROM permission_requests
        WHERE status IN ('approved', 'approved_conditional') AND amount_tiyin > 0
          AND decided_at >= now() - make_interval(days => %s)
        ORDER BY decided_at
        """,
        (days,),
    )


async def permission_drafts() -> list[dict[str, Any]]:
    """Requests started but never sent — unfinished, cancelled-by-nobody drafts.

    Kept visible in the registry answer because a request that was filled in
    but never reached an approver (e.g. refused for having no one else to
    decide it) otherwise vanishes: "do we have requests?" would say none.
    """
    return await fetch_all(
        """
        SELECT requester_name, requester_role, subject, created_at, pending_field
        FROM permission_requests WHERE status = 'draft' ORDER BY created_at DESC
        """
    )


async def report_results_before(day: date) -> list[dict[str, Any]]:
    """Every report row from the most recent day before ``day`` that anyone was asked.

    The most recent *asked* day rather than literally yesterday: on a Monday
    morning yesterday is Sunday, when nobody is asked, and the Director still
    needs Friday's result.

    Args:
        day: Usually today; rows strictly before it are considered.

    Returns:
        That day's rows with each employee's name and role, or an empty list
        if nobody has ever been asked.
    """
    return await fetch_all(
        """
        SELECT r.report_date, r.status,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name, e.role
        FROM daily_reports r
        JOIN employees e ON e.id = r.employee_id
        WHERE r.report_date = (SELECT max(report_date) FROM daily_reports WHERE report_date < %s)
          AND r.status <> 'excused' AND e.status = 'active'
        ORDER BY e.display_name
        """,
        (day,),
    )


async def recent_reports(days: int = 14) -> list[dict[str, Any]]:
    """Every daily report row of the last N days, newest first.

    Args:
        days: How far back to look.

    Returns:
        Rows joined with each employee's name and role.
    """
    return await fetch_all(
        """
        SELECT r.report_date, r.status, r.content, r.metrics, r.tasks_done,
               r.submitted_at, COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS display_name, e.role
        FROM daily_reports r
        JOIN employees e ON e.id = r.employee_id
        WHERE r.report_date >= %s::date - %s::int AND r.status <> 'excused' AND e.status = 'active'
        ORDER BY r.report_date DESC, e.display_name
        """,
        # Tashkent's date, not the database's: in UTC the day turns over five
        # hours late, so current_date was "yesterday" until 05:00 local time.
        (today_local(), days),
    )


# ---------------------------------------------------------------------- KPI
# The Director's criteria (kpi_score.py): goals, 1–5 ratings, month data.

_GOAL_COLUMNS = """g.id, g.employee_id, g.month, g.title, g.target, g.actual, g.status,
       g.awaiting_actual_by, COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS name,
       e.telegram_user_id AS employee_telegram_user_id, e.role AS employee_role"""


async def start_goal_draft(employee_id: str, month: date, director_telegram_id: int) -> dict[str, Any] | None:
    """Begin a goal for ``employee_id``: the Director's next message is its text."""
    await execute(
        "DELETE FROM kpi_goals WHERE status = 'draft' AND set_by_telegram_id = %s", (director_telegram_id,)
    )
    return await fetch_one(
        "INSERT INTO kpi_goals (employee_id, month, set_by_telegram_id) VALUES (%s, %s, %s) RETURNING *",
        (employee_id, month, director_telegram_id),
    )


async def goal_draft(director_telegram_id: int) -> dict[str, Any] | None:
    """The Director's goal being written (started in the last 30 minutes)."""
    return await fetch_one(
        f"""SELECT {_GOAL_COLUMNS} FROM kpi_goals g JOIN employees e ON e.id = g.employee_id
            WHERE g.status = 'draft' AND g.set_by_telegram_id = %s AND g.created_at > now() - interval '30 minutes'
            ORDER BY g.created_at DESC LIMIT 1""",
        (director_telegram_id,),
    )


async def activate_goal(goal_id: str, title: str, target: float) -> dict[str, Any] | None:
    await execute(
        "UPDATE kpi_goals SET title = %s, target = %s, status = 'active' WHERE id = %s AND status = 'draft'",
        (title, target, goal_id),
    )
    return await get_goal(goal_id)


async def cancel_goal(goal_id: str) -> dict[str, Any] | None:
    """Cancel a goal (or a draft); the row stays, marked cancelled."""
    await execute("UPDATE kpi_goals SET status = 'cancelled', awaiting_actual_by = NULL WHERE id = %s", (goal_id,))
    return await get_goal(goal_id)


async def cancel_goal_drafts(director_telegram_id: int) -> int:
    rows = await fetch_all(
        "DELETE FROM kpi_goals WHERE status = 'draft' AND set_by_telegram_id = %s RETURNING id", (director_telegram_id,)
    )
    return len(rows)


async def get_goal(goal_id: str) -> dict[str, Any] | None:
    return await fetch_one(
        f"SELECT {_GOAL_COLUMNS} FROM kpi_goals g JOIN employees e ON e.id = g.employee_id WHERE g.id = %s",
        (goal_id,),
    )


async def goals_for_months(months: list[date], employee_id: str | None = None) -> list[dict[str, Any]]:
    """Active goals of the given months (one person's, or everyone's)."""
    return await fetch_all(
        f"""SELECT {_GOAL_COLUMNS} FROM kpi_goals g JOIN employees e ON e.id = g.employee_id
            WHERE g.status = 'active' AND g.month = ANY(%s) AND (%s::uuid IS NULL OR g.employee_id = %s::uuid)
            ORDER BY g.month, name, g.created_at""",
        (months, employee_id, employee_id),
    )


async def await_goal_actual(goal_id: str, telegram_user_id: int) -> None:
    """The next number ``telegram_user_id`` types is this goal's actual result."""
    await execute(
        "UPDATE kpi_goals SET awaiting_actual_by = NULL WHERE awaiting_actual_by = %s", (telegram_user_id,)
    )
    await execute(
        "UPDATE kpi_goals SET awaiting_actual_by = %s, awaiting_since = now() WHERE id = %s AND status = 'active'",
        (telegram_user_id, goal_id),
    )


async def goal_awaiting_actual(telegram_user_id: int) -> dict[str, Any] | None:
    """The goal this person was asked the result of (in the last 3 days)."""
    return await fetch_one(
        f"""SELECT {_GOAL_COLUMNS} FROM kpi_goals g JOIN employees e ON e.id = g.employee_id
            WHERE g.awaiting_actual_by = %s AND g.status = 'active' AND g.awaiting_since > now() - interval '3 days'
            ORDER BY g.awaiting_since DESC LIMIT 1""",
        (telegram_user_id,),
    )


async def clear_goal_awaiting(telegram_user_id: int) -> None:
    await execute("UPDATE kpi_goals SET awaiting_actual_by = NULL WHERE awaiting_actual_by = %s", (telegram_user_id,))


async def set_goal_actual(goal_id: str, actual: float, by: str) -> dict[str, Any] | None:
    await execute(
        """UPDATE kpi_goals SET actual = %s, actual_by = %s, actual_at = now(), awaiting_actual_by = NULL
           WHERE id = %s AND status = 'active'""",
        (actual, by, goal_id),
    )
    return await get_goal(goal_id)


async def ensure_rating(employee_id: str, month: date) -> dict[str, Any] | None:
    """This person's rating row for the month (created empty if missing)."""
    await execute(
        "INSERT INTO kpi_ratings (employee_id, month) VALUES (%s, %s) ON CONFLICT (employee_id, month) DO NOTHING",
        (employee_id, month),
    )
    return await fetch_one("SELECT * FROM kpi_ratings WHERE employee_id = %s AND month = %s", (employee_id, month))


async def set_rating(rating_id: str, criterion: str, value: int, rated_by: int) -> dict[str, Any] | None:
    """Store one 1–5 mark; ``criterion`` must be a kpi_score.RATINGS key."""
    if criterion not in ("performance", "communication", "interaction", "qualifications"):
        raise ValueError(criterion)
    return await fetch_one(
        f"UPDATE kpi_ratings SET {criterion} = %s, rated_by = %s, updated_at = now() WHERE id = %s RETURNING *",
        (value, rated_by, rating_id),
    )


async def ratings_for_month(month: date) -> list[dict[str, Any]]:
    return await fetch_all("SELECT * FROM kpi_ratings WHERE month = %s", (month,))


async def kpi_period(month: date) -> dict[str, Any] | None:
    await execute("INSERT INTO kpi_periods (month) VALUES (%s) ON CONFLICT (month) DO NOTHING", (month,))
    return await fetch_one("SELECT * FROM kpi_periods WHERE month = %s", (month,))


async def mark_kpi_period(month: date, column: str) -> bool:
    """Set ``ratings_requested_at`` / ``final_sent_at`` once; False if it was already set."""
    if column not in ("ratings_requested_at", "final_sent_at"):
        raise ValueError(column)
    await kpi_period(month)
    row = await fetch_one(
        f"UPDATE kpi_periods SET {column} = now() WHERE month = %s AND {column} IS NULL RETURNING month", (month,)
    )
    return row is not None


async def kpi_month_rows(start: date, end: date) -> dict[str, list[dict[str, Any]]]:
    """Everything the KPI needs for ``[start, end]``, keyed by employee_id."""
    reports = await fetch_all(
        # Only the role the person holds now (2026-10-17: a role change is a clean start).
        """SELECT r.employee_id, r.report_date, r.status, r.submitted_at, r.penalty_points, r.bonus_points, e.display_name
           FROM daily_reports r JOIN employees e ON e.id = r.employee_id
           WHERE r.report_date BETWEEN %s AND %s AND r.role = e.role AND r.status <> 'excused'""",
        (start, end),
    )
    tasks = await fetch_all(
        """SELECT t.assigned_employee_id AS employee_id, t.status, t.due_date, t.completed_at, t.created_at,
                  e.display_name
           FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id
           WHERE t.due_date BETWEEN %s AND %s AND t.status <> 'cancelled' AND t.target_role = e.role""",
        (start, end),
    )
    done = await fetch_all(
        """SELECT t.assigned_employee_id AS employee_id, count(*) AS n FROM tasks t
           JOIN employees e ON e.id = t.assigned_employee_id
           WHERE t.status IN ('done', 'review') AND t.target_role = e.role
             AND (t.completed_at AT TIME ZONE 'Asia/Tashkent')::date BETWEEN %s AND %s
           GROUP BY t.assigned_employee_id""",
        (start, end),
    )
    return {"reports": reports, "tasks": tasks, "done": done, "leads": await lead_kpi_rows(start, end)}


# ------------------------------------------------------------------ leads
# The B2B lead tracker (leads.py / lead_tracker.py): back 2026-10-28, the Boss's design.


async def upsert_leads(leads: list[dict[str, Any]]) -> int:
    """Copy the leads sheet into ``leads``; rows already there (same dedupe_key) are left as they are. How many were new."""
    added = 0
    for lead in leads:
        row = await fetch_one(
            """
            INSERT INTO leads (dedupe_key, company_name, project_name, industry, location, project_stage, signal,
                               signal_source_url, contact_name, contact_role, contact_method, priority, confidence,
                               track, date_added)
            VALUES (%(dedupe_key)s, %(company_name)s, %(project_name)s, %(industry)s, %(location)s,
                    %(project_stage)s, %(signal)s, %(signal_source_url)s, %(contact_name)s, %(contact_role)s,
                    %(contact_method)s, %(priority)s, %(confidence)s, %(track)s, %(date_added)s)
            ON CONFLICT (dedupe_key) DO NOTHING
            RETURNING id
            """,
            lead,
        )
        added += row is not None
    return added


async def free_leads() -> list[dict[str, Any]]:
    """Leads nobody has been given yet."""
    return await fetch_all(
        """SELECT l.* FROM leads l
           WHERE l.archived_at IS NULL  -- 03.11: the ones moved to the sheet's «Архив» aren't handed out
             AND NOT EXISTS (SELECT 1 FROM lead_assignments a WHERE a.lead_id = l.id)"""
    )


async def set_lead_brief(lead_id: int, brief: str) -> None:
    """Keep the Uzbek summary written for a lead's card, so it's written once."""
    await execute("UPDATE leads SET brief = %s WHERE id = %s", (brief, lead_id))


async def create_lead_assignment(lead_id: int, employee_id: str, day: date) -> dict[str, Any] | None:
    """Give a lead to someone for ``day``; None if the lead is taken or they already got one today."""
    return await fetch_one(
        """INSERT INTO lead_assignments (lead_id, employee_id, assigned_on) VALUES (%s, %s, %s)
           ON CONFLICT DO NOTHING RETURNING *""",
        (lead_id, employee_id, day),
    )


async def set_lead_assignment_message(assignment_id: str, message_id: int | None) -> None:
    await execute("UPDATE lead_assignments SET message_id = %s WHERE id = %s", (message_id, assignment_id))


async def close_uncontacted_leads(day: date, days: int) -> list[dict[str, Any]]:
    """Leads never contacted ``days`` days after they were given: closed as «алоқага чиқилмади» (by the bot)."""
    return await fetch_all(
        """
        UPDATE lead_assignments a SET status = 'dismissed', outcome = 'алоқага чиқилмади', closed_on = %s,
                                      closed_by = 'auto'
        FROM leads l, employees e
        WHERE l.id = a.lead_id AND e.id = a.employee_id AND a.status = 'new' AND a.contacted_on IS NULL
          AND a.assigned_on <= %s - make_interval(days => %s)
        RETURNING a.id, a.lead_id, a.assigned_on, l.company_name, l.project_name, e.telegram_user_id, e.status AS person_status
        """,
        (day, day, days),
    )


async def open_leads_to_ask(day: date) -> list[dict[str, Any]]:
    """Every open lead of an active sales person not yet asked about today, with the lead and the person.
    Leads given out today are included: the 08:00 lead is asked about at 15:00."""
    return await fetch_all(
        """
        SELECT a.id AS assignment_id, a.assigned_on, a.lead_id, a.status, a.contacted_on,
               l.company_name, l.project_name,
               e.id AS employee_id, e.telegram_user_id, e.full_name, e.display_name, e.address_form,
               e.works_saturday, e.works_sunday, e.work_days, e.role
        FROM lead_assignments a
        JOIN leads l ON l.id = a.lead_id
        JOIN employees e ON e.id = a.employee_id
        WHERE a.status IN ('new', 'in_progress') AND e.status = 'active'
          AND NOT EXISTS (SELECT 1 FROM lead_checkins c WHERE c.assignment_id = a.id AND c.checkin_day = %s)
        ORDER BY e.id, a.assigned_on
        """,
        (day,),
    )


async def create_lead_checkin(assignment_id: str, day: date, telegram_user_id: int) -> dict[str, Any] | None:
    """Open today's 15:00 question for a lead; None if it was already asked today."""
    return await fetch_one(
        """INSERT INTO lead_checkins (assignment_id, checkin_day, telegram_user_id) VALUES (%s, %s, %s)
           ON CONFLICT (assignment_id, checkin_day) DO NOTHING RETURNING *""",
        (assignment_id, day, telegram_user_id),
    )


async def set_lead_checkin_message(checkin_id: str, message_id: int | None) -> None:
    await execute("UPDATE lead_checkins SET message_id = %s WHERE id = %s", (message_id, checkin_id))


async def lead_checkin(checkin_id: str) -> dict[str, Any] | None:
    """A 15:00 question with its lead and assignment (None for a bad id)."""
    try:
        uuid.UUID(str(checkin_id))
    except ValueError:
        return None
    return await fetch_one(
        """
        SELECT c.id, c.checkin_day, c.telegram_user_id, c.status AS answer, c.message_id, c.question,
               a.id AS assignment_id, a.assigned_on, a.contacted_on, a.status, a.lead_id, a.employee_id,
               l.company_name, l.project_name
        FROM lead_checkins c JOIN lead_assignments a ON a.id = c.assignment_id JOIN leads l ON l.id = a.lead_id
        WHERE c.id = %s
        """,
        (checkin_id,),
    )


async def mark_lead_contacted(checkin_id: str, telegram_user_id: int, day: date) -> dict[str, Any] | None:
    """«Ҳа, бугун / кеча»: the day contacted is kept (the first one given); the lead is in progress."""
    return await fetch_one(
        """
        UPDATE lead_assignments a SET contacted_on = COALESCE(a.contacted_on, GREATEST(%s, a.assigned_on)),
                                      status = 'in_progress'
        FROM lead_checkins c
        WHERE c.id = %s AND c.telegram_user_id = %s AND c.status IS NULL AND a.id = c.assignment_id
          AND a.status IN ('new', 'in_progress')
        RETURNING a.id, a.contacted_on
        """,
        (day, checkin_id, telegram_user_id),
    )


async def answer_lead_checkin(checkin_id: str, telegram_user_id: int, status: str,
                              outcome: str | None = None) -> dict[str, Any] | None:
    """Record today's answer once: not contacted / in progress, or the lead closed as sold (done) / not sold
    (dismissed, with the reason). None if it isn't theirs or was already answered."""
    return await fetch_one(
        """
        WITH c AS (
            UPDATE lead_checkins SET status = %(status)s, answered_at = now()
            WHERE id = %(id)s AND telegram_user_id = %(user)s AND status IS NULL
            RETURNING *
        ), a AS (
            UPDATE lead_assignments la
            SET status = CASE WHEN %(status)s = 'not_contacted' THEN la.status ELSE %(status)s END,
                outcome = COALESCE(%(outcome)s, la.outcome),
                closed_on = CASE WHEN %(status)s IN ('dismissed', 'done')
                                 THEN (now() AT TIME ZONE 'Asia/Tashkent')::date END,
                closed_by = CASE WHEN %(status)s IN ('dismissed', 'done') THEN 'seller' END
            FROM c WHERE la.id = c.assignment_id AND la.status IN ('new', 'in_progress')
            RETURNING la.*
        )
        SELECT c.id, c.message_id, a.id AS assignment_id, a.status, a.lead_id, l.company_name, l.project_name
        FROM c JOIN a ON a.id = c.assignment_id JOIN leads l ON l.id = a.lead_id
        """,
        {"status": status, "id": checkin_id, "user": telegram_user_id, "outcome": outcome},
    )


async def ask_lead_question(checkin_id: str, question: str, question_message_id: int | None) -> None:
    """Remember the typed follow-up asked ('sale' / 'reason'), so the answer can be recognised."""
    await execute(
        """UPDATE lead_checkins SET question = %s, question_message_id = %s, question_asked_at = now()
           WHERE id = %s""",
        (question, question_message_id, checkin_id),
    )


async def pending_lead_question(telegram_user_id: int, within_minutes: int) -> dict[str, Any] | None:
    """The latest unanswered typed follow-up asked of this person within ``within_minutes``, with its lead."""
    return await fetch_one(
        """
        SELECT c.id, c.question, c.question_message_id, c.question_asked_at, a.id AS assignment_id, a.lead_id, a.employee_id,
               l.company_name, l.project_name
        FROM lead_checkins c JOIN lead_assignments a ON a.id = c.assignment_id JOIN leads l ON l.id = a.lead_id
        WHERE c.telegram_user_id = %s AND c.question IS NOT NULL AND c.note IS NULL
          AND c.question_asked_at > now() - make_interval(mins => %s)
        ORDER BY c.question_asked_at DESC LIMIT 1
        """,
        (telegram_user_id, within_minutes),
    )


async def save_lead_answer(checkin_id: str, note: str, outcome: str, amount: float | None = None,
                           currency: str | None = None) -> dict[str, Any] | None:
    """The typed answer: kept on the question (once) and on the lead — what was sold and for how much, or the
    reason written for «бошқа сабаб»."""
    return await fetch_one(
        """
        WITH c AS (UPDATE lead_checkins SET note = %(note)s, noted_at = now()
                   WHERE id = %(id)s AND note IS NULL RETURNING *)
        UPDATE lead_assignments a SET outcome = %(outcome)s,
               sold_amount = COALESCE(%(amount)s, a.sold_amount), sold_currency = COALESCE(%(currency)s, a.sold_currency)
        FROM c WHERE a.id = c.assignment_id
        RETURNING a.id, a.lead_id, a.employee_id, a.sold_amount, a.sold_currency, a.outcome
        """,
        {"note": note, "id": checkin_id, "outcome": outcome, "amount": amount, "currency": currency},
    )


async def lead_rows(since: date | None) -> list[dict[str, Any]]:
    """Every lead handed out on or after ``since`` (None = all), with who has it — the Boss's statistics."""
    return await fetch_all(
        """
        SELECT a.lead_id, a.employee_id::text AS employee_id, a.assigned_on, a.contacted_on, a.status, a.outcome,
               a.sold_amount, a.sold_currency, a.closed_on, a.closed_by,
               COALESCE(NULLIF(btrim(e.full_name), ''), e.display_name) AS person,
               l.company_name, l.project_name
        FROM lead_assignments a JOIN employees e ON e.id = a.employee_id JOIN leads l ON l.id = a.lead_id
        WHERE %(since)s::date IS NULL OR a.assigned_on >= %(since)s
        ORDER BY a.assigned_on DESC, a.lead_id DESC
        """,
        {"since": since},
    )


async def average_lead_sale() -> float | None:
    """The average so'm sale of every lead sold so far — prices the lost opportunity; None before the first."""
    row = await fetch_one(
        """SELECT avg(sold_amount) AS avg FROM lead_assignments
           WHERE status = 'done' AND sold_amount > 0 AND COALESCE(sold_currency, 'UZS') = 'UZS'"""
    )
    return float(row["avg"]) if row and row["avg"] is not None else None


async def open_leads_for_employee(employee_id: str) -> list[dict[str, Any]]:
    """This person's own open leads, oldest first — their /lidlar."""
    return await fetch_all(
        """
        SELECT a.lead_id, a.assigned_on, a.contacted_on, a.status, l.company_name, l.project_name
        FROM lead_assignments a JOIN leads l ON l.id = a.lead_id
        WHERE a.employee_id = %s AND a.status IN ('new', 'in_progress')
        ORDER BY a.assigned_on, a.lead_id
        """,
        (employee_id,),
    )


async def lead_switch() -> dict[str, Any] | None:
    """The tracker's stop / start row (None = never started = stopped)."""
    return await fetch_one("SELECT enabled, set_by, set_at FROM lead_handout_switch")


async def set_lead_switch(enabled: bool, set_by: str) -> None:
    await execute(
        """INSERT INTO lead_handout_switch (id, enabled, set_by) VALUES (TRUE, %s, %s)
           ON CONFLICT (id) DO UPDATE SET enabled = EXCLUDED.enabled, set_by = EXCLUDED.set_by, set_at = now()""",
        (enabled, set_by),
    )


async def lead_kpi_rows(start: date, end: date) -> list[dict[str, Any]]:
    """Per person for ``[start, end]``: 15:00 questions asked and answered that day, leads closed and done."""
    asked = await fetch_all(
        """
        SELECT a.employee_id, count(*) AS asked,
               count(*) FILTER (WHERE c.status IS NOT NULL
                                  AND (c.answered_at AT TIME ZONE 'Asia/Tashkent')::date = c.checkin_day) AS answered
        FROM lead_checkins c JOIN lead_assignments a ON a.id = c.assignment_id
        WHERE c.checkin_day BETWEEN %s AND %s
        GROUP BY a.employee_id
        """,
        (start, end),
    )
    closed = await fetch_all(
        """
        SELECT employee_id, count(*) AS closed, count(*) FILTER (WHERE status = 'done') AS done
        FROM lead_assignments WHERE closed_on BETWEEN %s AND %s
        GROUP BY employee_id
        """,
        (start, end),
    )
    by_id: dict[str, dict[str, Any]] = {}
    for row in asked + closed:
        by_id.setdefault(str(row["employee_id"]), {"employee_id": str(row["employee_id"])}).update(
            {k: int(v) for k, v in row.items() if k != "employee_id"}
        )
    return list(by_id.values())


# ---------------------------------------------------------------- days off


async def is_day_off(day: date) -> bool:
    """Whether the admin marked ``day`` as a day off (/dam)."""
    return await fetch_one("SELECT 1 AS off FROM days_off WHERE day = %s", (day,)) is not None


async def days_off_between(start: date, end: date) -> set[date]:
    """The days off in ``[start, end]``."""
    rows = await fetch_all("SELECT day FROM days_off WHERE day BETWEEN %s AND %s", (start, end))
    return {r["day"] for r in rows}


async def toggle_day_off(day: date, set_by: str) -> bool:
    """Mark ``day`` off, or back to a working day. Returns True if it is now a day off."""
    removed = await fetch_one("DELETE FROM days_off WHERE day = %s RETURNING day", (day,))
    if removed is not None:
        return False
    await execute("INSERT INTO days_off (day, set_by) VALUES (%s, %s) ON CONFLICT (day) DO NOTHING", (day, set_by))
    return True


# ----------------------------------------------------- flexible schedule


async def flexible_schedule_ids() -> set[str]:
    """Verifix ids of the people on "эркин график" (never judged late or absent)."""
    return {r["verifix_id"] for r in await fetch_all("SELECT verifix_id FROM attendance_flexible")}


async def attendance_start_times() -> dict[str, Any]:
    """Verifix id -> the person's own start time (a ``datetime.time``), Admin Bot /grafik (2026-10-22)."""
    return {r["verifix_id"]: r["start_time"] for r in await fetch_all("SELECT verifix_id, start_time FROM attendance_starts")}


async def set_attendance_start(verifix_id: str, name: str, start: Any, set_by: str) -> None:
    """A person's own start time, or None to go back to Verifix's schedule."""
    if start is None:
        await execute("DELETE FROM attendance_starts WHERE verifix_id = %s", (verifix_id,))
        return
    await execute(
        """INSERT INTO attendance_starts (verifix_id, name, start_time, set_by) VALUES (%s, %s, %s, %s)
           ON CONFLICT (verifix_id) DO UPDATE SET start_time = EXCLUDED.start_time, name = EXCLUDED.name,
               set_by = EXCLUDED.set_by, set_at = now()""",
        (verifix_id, name, start, set_by),
    )


async def toggle_flexible_schedule(verifix_id: str, name: str, set_by: str) -> bool:
    """Mark someone as on "эркин график", or take the mark off. Returns True if now marked."""
    removed = await fetch_one(
        "DELETE FROM attendance_flexible WHERE verifix_id = %s RETURNING verifix_id", (verifix_id,)
    )
    if removed is not None:
        return False
    await execute(
        "INSERT INTO attendance_flexible (verifix_id, name, set_by) VALUES (%s, %s, %s) "
        "ON CONFLICT (verifix_id) DO NOTHING",
        (verifix_id, name, set_by),
    )
    return True


# ----------------------------------------------------------- announcements


async def create_announcement(text: str, created_by: str) -> dict[str, Any] | None:
    """Keep an announcement until the admin confirms it."""
    return await fetch_one(
        "INSERT INTO announcements (text, created_by) VALUES (%s, %s) RETURNING *", (text, created_by)
    )


async def claim_announcement(announcement_id: int) -> dict[str, Any] | None:
    """Take an announcement for sending, once; None if it was already sent or cancelled."""
    return await fetch_one(
        "UPDATE announcements SET sent_at = now() WHERE id = %s AND sent_at IS NULL RETURNING *", (announcement_id,)
    )


async def finish_announcement(announcement_id: int, sent_count: int) -> None:
    await execute("UPDATE announcements SET sent_count = %s WHERE id = %s", (sent_count, announcement_id))


# ------------------------------------------------------------- task drafts


async def create_task_draft(
    *,
    director_telegram_user_id: int,
    source_message_id: int | None,
    raw_message: str,
    task_summary: str,
    role_slug: str | None,
    due_date: date | None,
    has_media: bool,
    candidate_ids: list[str],
    selected_ids: list[str],
    priority: int = 2,
    expected_result: str | None = None,
    depends_on: str | None = None,
    depends_code: str | None = None,
    helper_for: str | None = None,
) -> dict[str, Any] | None:
    """Hold a Director's task until they confirm who gets it (with the expected result the classifier heard and the
    open task his words named to wait for, 12.11)."""
    return await fetch_one(
        """
        INSERT INTO task_drafts (director_telegram_user_id, source_message_id, raw_message, task_summary, role_slug,
                                 due_date, has_media, candidate_ids, selected_ids, priority, expected_result,
                                 depends_on, depends_code, helper_for)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::uuid[], %s::uuid[], %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (director_telegram_user_id, source_message_id, raw_message, task_summary, role_slug, due_date, has_media,
         candidate_ids, selected_ids, priority, expected_result or None, depends_on or None,
         depends_code if depends_on else None, helper_for or None),
    )


async def drop_task_draft_dependency(draft_id: str, director_telegram_user_id: int) -> dict[str, Any] | None:
    """⏳ Боғлиқликни олиб ташлаш (2026-11-12): it doesn't wait after all; only an open draft of his, within a day."""
    return await fetch_one(
        """UPDATE task_drafts SET depends_on = NULL, depends_code = NULL
           WHERE id = %s AND director_telegram_user_id = %s AND status = 'open' AND created_at > now() - interval '24 hours'
           RETURNING *""",
        (draft_id, director_telegram_user_id),
    )


async def drop_task_draft_expected(draft_id: str, director_telegram_user_id: int) -> dict[str, Any] | None:
    """🎯 Натижани олиб ташлаш (2026-11-12): the guess was wrong; only an open draft of his, within a day."""
    return await fetch_one(
        """UPDATE task_drafts SET expected_result = NULL
           WHERE id = %s AND director_telegram_user_id = %s AND status = 'open' AND created_at > now() - interval '24 hours'
           RETURNING *""",
        (draft_id, director_telegram_user_id),
    )


async def set_task_proof_hint(task_id: str, hint: str) -> None:
    """The advisory AI line on the review card, kept for history (2026-11-12). Writes nothing else — never a status."""
    await execute("UPDATE tasks SET proof_hint = %s WHERE id = %s", (hint, task_id))


async def set_task_draft_priority(draft_id: str, director_telegram_user_id: int, priority: int) -> dict[str, Any] | None:
    """The Director tapped P1–P4 on the card (2026-11-10); only an open draft of theirs, within a day."""
    return await fetch_one(
        """UPDATE task_drafts SET priority = %s
           WHERE id = %s AND director_telegram_user_id = %s AND status = 'open' AND created_at > now() - interval '24 hours'
           RETURNING *""",
        (priority, draft_id, director_telegram_user_id),
    )


async def open_task_draft_accepters(draft_id: str, director_telegram_user_id: int,
                                    candidate_ids: list[str]) -> dict[str, Any] | None:
    """🔎 tapped (2026-11-12): freeze the managers offered now — a picker button carries only its index."""
    return await fetch_one(
        """UPDATE task_drafts SET accepter_candidate_ids = %s::uuid[]
           WHERE id = %s AND director_telegram_user_id = %s AND status = 'open' AND created_at > now() - interval '24 hours'
           RETURNING *""",
        (candidate_ids, draft_id, director_telegram_user_id),
    )


async def set_task_draft_accepter(draft_id: str, director_telegram_user_id: int,
                                  employee_id: str | None) -> dict[str, Any] | None:
    """The Director picked who checks the proof (None = himself); only an open draft of his, within a day."""
    return await fetch_one(
        """UPDATE task_drafts SET accepter_employee_id = %s
           WHERE id = %s AND director_telegram_user_id = %s AND status = 'open' AND created_at > now() - interval '24 hours'
           RETURNING *""",
        (employee_id, draft_id, director_telegram_user_id),
    )


async def set_task_draft_message(draft_id: str, message_id: int | None) -> None:
    await execute("UPDATE task_drafts SET message_id = %s WHERE id = %s", (message_id, draft_id))


async def toggle_task_draft_person(draft_id: str, director_telegram_user_id: int, employee_id: str) -> dict[str, Any] | None:
    """Tick or untick one person on an open draft of this Director's; None if it isn't open or theirs."""
    return await fetch_one(
        """
        UPDATE task_drafts
        SET selected_ids = CASE WHEN %(e)s::uuid = ANY(selected_ids) THEN array_remove(selected_ids, %(e)s::uuid)
                                ELSE array_append(selected_ids, %(e)s::uuid) END
        WHERE id = %(id)s AND director_telegram_user_id = %(d)s AND status = 'open'
        RETURNING *
        """,
        {"e": employee_id, "id": draft_id, "d": director_telegram_user_id},
    )


async def close_task_draft(draft_id: str, director_telegram_user_id: int, status: str) -> dict[str, Any] | None:
    """Mark an open draft sent or cancelled, once; None if it was already closed, isn't theirs or is a day old."""
    return await fetch_one(
        """
        UPDATE task_drafts SET status = %s
        WHERE id = %s AND director_telegram_user_id = %s AND status = 'open'
          AND created_at > now() - interval '24 hours'
        RETURNING *
        """,
        (status, draft_id, director_telegram_user_id),
    )


async def get_task_draft(draft_id: str) -> dict[str, Any] | None:
    return await fetch_one("SELECT * FROM task_drafts WHERE id = %s", (draft_id,))


# ---------------------------------------------------------- clarifying questions


async def create_clarification(director_telegram_user_id: int, question: str, options: list[str]) -> dict[str, Any] | None:
    """Remember the meanings offered to the Director as buttons."""
    return await fetch_one(
        "INSERT INTO director_clarifications (director_telegram_user_id, question, options) "
        "VALUES (%s, %s, %s) RETURNING *",
        (director_telegram_user_id, question, options),
    )


async def choose_clarification(clarification_id: str, director_telegram_user_id: int, index: int) -> dict[str, Any] | None:
    """Record the tapped meaning, once; None if already answered, not theirs, out of range or a day old."""
    return await fetch_one(
        """
        UPDATE director_clarifications SET chosen = %s
        WHERE id = %s AND director_telegram_user_id = %s AND chosen IS NULL
          AND %s < cardinality(options) AND created_at > now() - interval '24 hours'
        RETURNING *
        """,
        (index, clarification_id, director_telegram_user_id, index),
    )


# ---------------------------------------------------------- AI chat (employees)


async def toggle_ai_chat(employee_id: str, changed_by: str) -> dict[str, Any] | None:
    """Switch the work AI off for one person, or back on; logged."""
    after = await fetch_one(
        "UPDATE employees SET ai_chat_off = NOT ai_chat_off WHERE id = %s AND status = 'active' RETURNING *",
        (employee_id,),
    )
    if after is not None:
        await log_employee_change(employee_id, "ai_chat", None, "off" if after["ai_chat_off"] else "on", changed_by)
    return after


async def toggle_data_access(employee_id: str, system: str, changed_by: str) -> dict[str, Any] | None:
    """Give or take one system ('sap', '1c', 'billz') for one person — only Бухгалтерия and Молия; logged.

    None if that person isn't active, isn't in those roles, or the system is unknown.
    """
    from integrations.org_bot.data_access import ROLES, SYSTEMS  # local: data_access imports nothing from here

    if system not in SYSTEMS:
        return None
    before = await fetch_one("SELECT data_access FROM employees WHERE id = %s", (employee_id,))
    after = await fetch_one(
        """
        UPDATE employees SET data_access = CASE WHEN %(s)s = ANY(data_access) THEN array_remove(data_access, %(s)s)
                                                ELSE array_append(data_access, %(s)s) END
        WHERE id = %(id)s AND status = 'active' AND role = ANY(%(roles)s)
        RETURNING *
        """,
        {"s": system, "id": employee_id, "roles": list(ROLES)},
    )
    if after is not None:
        await log_employee_change(employee_id, "data_access", ",".join(sorted((before or {}).get("data_access") or [])),
                                  ",".join(sorted(after["data_access"])), changed_by)
    return after


async def clear_data_access(employee_id: str, changed_by: str) -> dict[str, Any] | None:
    """Close all of one person's data access (the Director's button); logged. None if there was none."""
    before = await fetch_one("SELECT data_access FROM employees WHERE id = %s", (employee_id,))
    after = await fetch_one(
        "UPDATE employees SET data_access = '{}' WHERE id = %s AND cardinality(data_access) > 0 RETURNING *",
        (employee_id,),
    )
    if after is not None:
        await log_employee_change(employee_id, "data_access", ",".join(sorted((before or {}).get("data_access") or [])),
                                  "", changed_by)
    return after


async def set_omai(employee_id: str, role: str | None, location: str | None, changed_by: str) -> dict[str, Any] | None:
    """A person's OMAI role (omai_access.py): None = by their role here, 'none' = no OMAI, else OMAI's role code (with
    the SAP warehouse for staff / custodian); logged. None if they aren't active."""
    from integrations.org_bot.omai_access import LOCATION_ROLES, ROLES  # local: omai_access imports nothing from here

    if role is not None and role != "none" and role not in ROLES:
        return None
    location = (location or "").strip()[:20] or None if role in LOCATION_ROLES else None
    before = await fetch_one("SELECT omai_role, omai_location FROM employees WHERE id = %s", (employee_id,))
    after = await fetch_one(
        "UPDATE employees SET omai_role = %s, omai_location = %s WHERE id = %s AND status = 'active' RETURNING *",
        (role, location, employee_id),
    )
    if after is not None:
        old = "/".join(x for x in ((before or {}).get("omai_role"), (before or {}).get("omai_location")) if x) or None
        new = "/".join(x for x in (role, location) if x) or None
        await log_employee_change(employee_id, "omai", old, new, changed_by)
    return after


async def sap_warehouses() -> list[tuple[str, str]]:
    """SAP's warehouses (code, name) from the latest gateway push — the OMAI warehouse picker on /xodimlar."""
    rows = await fetch_all(
        "SELECT DISTINCT raw->>'WhsCode' AS code, raw->>'WhsName' AS name FROM v_sap_gateway_latest "
        "WHERE tool = 'warehouses' AND coalesce(raw->>'WhsCode', '') <> '' AND coalesce(raw->>'Inactive', 'N') <> 'Y' "
        "ORDER BY 1"
    )
    if not rows:  # no warehouses push yet: the codes that have stock
        rows = await fetch_all("SELECT DISTINCT whs_code AS code, max(whs_name) AS name FROM stock_history "
                               "WHERE day = (SELECT max(day) FROM stock_history) GROUP BY 1 ORDER BY 1")
    return [(str(r["code"]), str(r["name"] or "")) for r in rows]


async def toggle_lang(employee_id: str, changed_by: str) -> dict[str, Any] | None:
    """Switch the AI's language for one person: Uzbek ↔ Russian; logged."""
    after = await fetch_one(
        "UPDATE employees SET lang = CASE WHEN lang = 'ru' THEN 'uz' ELSE 'ru' END WHERE id = %s AND status = 'active' "
        "RETURNING *",
        (employee_id,),
    )
    if after is not None:
        await log_employee_change(employee_id, "lang", None, after["lang"], changed_by)
    return after


async def toggle_reports(employee_id: str, changed_by: str) -> dict[str, Any] | None:
    """Switch daily reports off for one person, or back on; logged.

    Switching off also drops today's still-unanswered ask, so they aren't
    reminded at 17:00 or counted as having missed today's report.
    """
    after = await fetch_one(
        "UPDATE employees SET reports_off = NOT reports_off WHERE id = %s AND status = 'active' RETURNING *",
        (employee_id,),
    )
    if after is not None:
        if after["reports_off"]:
            await execute(
                "DELETE FROM daily_reports WHERE employee_id = %s AND report_date = %s AND status = 'asked'",
                (employee_id, today_local()),
            )
        await log_employee_change(employee_id, "reports", None, "off" if after["reports_off"] else "on", changed_by)
    return after


async def set_responsibilities(employee_id: str, text: str | None) -> dict[str, Any] | None:
    """Keep a person's written duties, for the work AI."""
    return await fetch_one(
        "UPDATE employees SET responsibilities = %s WHERE id = %s AND status = 'active' RETURNING *",
        ((text or "").strip() or None, employee_id),
    )


async def log_ai_turn(telegram_user_id: int, role: str, content: str) -> None:
    await execute(
        "INSERT INTO ai_chat_turns (telegram_user_id, role, content) VALUES (%s, %s, %s)",
        (telegram_user_id, role, content),
    )


async def recent_ai_turns(telegram_user_id: int, limit: int = 12) -> list[dict[str, Any]]:
    """The last turns of someone's AI chat, oldest first."""
    rows = await fetch_all(
        """SELECT role, content FROM ai_chat_turns
           WHERE telegram_user_id = %s AND created_at > now() - interval '1 day'
           ORDER BY created_at DESC LIMIT %s""",
        (telegram_user_id, limit),
    )
    return list(reversed(rows))


async def ai_questions_today(telegram_user_id: int) -> int:
    row = await fetch_one(
        """SELECT count(*) AS n FROM ai_chat_turns
           WHERE telegram_user_id = %s AND role = 'employee'
             AND (created_at AT TIME ZONE 'Asia/Tashkent')::date = (now() AT TIME ZONE 'Asia/Tashkent')::date""",
        (telegram_user_id,),
    )
    return int(row["n"]) if row else 0


# -------------------------------------------- employees' files, today's report


async def create_employee_file(telegram_user_id: int, message_id: int, kind: str, caption: str | None,
                               file: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Hold a file an employee sent until they say what it's for; ``file`` = report_media.file_of (its
    Telegram file_id, type and size — kept so the bot can send it again, 2026-10-22)."""
    file = file or {}
    return await fetch_one(
        """INSERT INTO employee_files (telegram_user_id, message_id, kind, caption, file_id, mime, file_size)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (telegram_user_id, message_id, kind, caption, file.get("file_id"), file.get("mime"), file.get("size")),
    )


async def link_file_to_report(file_row_id: str, report_id: str) -> None:
    await execute("UPDATE employee_files SET report_id = %s WHERE id = %s", (report_id, file_row_id))


async def set_file_text(file_row_id: str, text: str) -> None:
    await execute("UPDATE employee_files SET text = %s WHERE id = %s", (text, file_row_id))


async def add_report_line(report_id: str, placeholder: str, line: str) -> None:
    """A voice / video turned into text takes its «[овозли хабар]» place in the report, or is added to it."""
    await execute(
        """UPDATE daily_reports SET content = CASE
               WHEN content IS NULL OR content = '' THEN %(line)s
               WHEN position(%(ph)s IN content) > 0 THEN overlay(content PLACING %(line)s FROM position(%(ph)s IN content)
                                                                 FOR length(%(ph)s))
               ELSE content || E'\n' || %(line)s END
           WHERE id = %(id)s""",
        {"id": report_id, "ph": placeholder, "line": line},
    )


async def day_chat(telegram_user_id: int, day: date) -> dict[str, list[dict[str, Any]]]:
    """What a person sent the bot that day but never confirmed as the report (2026-10-22): typed messages
    left on «бу бугунги ҳисоботингизми?», files whose purpose wasn't chosen, and what they wrote to the work AI."""
    bounds = {"u": telegram_user_id, "d": day}
    local_day = "(created_at AT TIME ZONE 'Asia/Tashkent')::date = %(d)s"
    held = await fetch_all(
        f"""SELECT id, message_text AS text, created_at FROM pending_relays
            WHERE employee_telegram_user_id = %(u)s AND {local_day}
              AND (outcome IS NULL OR outcome = 'expired') ORDER BY created_at""", bounds)
    files = await fetch_all(
        f"""SELECT * FROM employee_files WHERE telegram_user_id = %(u)s AND {local_day} AND purpose IS NULL
            ORDER BY created_at""", bounds)
    ai = await fetch_all(
        f"""SELECT content AS text, created_at FROM ai_chat_turns
            WHERE telegram_user_id = %(u)s AND role = 'employee' AND {local_day} ORDER BY created_at""", bounds)
    return {"held": held, "files": files, "ai": ai}


async def mark_auto_report(report_id: str, content: str) -> dict[str, Any] | None:
    """The report the bot put together from the day's messages: sent, no minus, marked ``auto_built``."""
    return await fetch_one(
        """UPDATE daily_reports SET status = 'submitted', submitted_at = now(), content = %s, auto_built = true
           WHERE id = %s AND status = 'asked' RETURNING *""",
        (content, report_id),
    )


async def attach_held_files(file_row_ids: list[str], report_id: str) -> None:
    if file_row_ids:
        await execute("""UPDATE employee_files SET purpose = 'report', resolved_at = now(), report_id = %s
                         WHERE id = ANY(%s::uuid[]) AND purpose IS NULL""", (report_id, file_row_ids))


async def owed_reports(day: date) -> list[dict[str, Any]]:
    """The day's asks still unanswered, of people who still owe reports (as close_missed_reports picks them)."""
    return await fetch_all(
        """SELECT r.*, e.full_name, e.display_name, e.address_form, e.role AS employee_role
           FROM daily_reports r JOIN employees e ON e.id = r.employee_id
           WHERE e.status = 'active' AND NOT e.reports_off
             AND e.role NOT IN ('operatsion_direktor', 'garmin_manager')  -- kpi.NO_REPORT_ROLES
             AND r.report_date = %s AND r.status = 'asked' AND r.penalized_at IS NULL""",
        (day,),
    )


async def report_files(telegram_user_id: int, report_ids: list[str]) -> list[dict[str, Any]]:
    """The files of these reports (oldest first); older report files, before report_id was kept, by day."""
    if not report_ids:
        return []
    return await fetch_all(
        """SELECT f.*, coalesce(f.report_id, r.id) AS for_report FROM employee_files f
           LEFT JOIN daily_reports r ON r.id = ANY(%(ids)s::uuid[]) AND f.report_id IS NULL
                AND r.telegram_user_id = f.telegram_user_id
                AND r.report_date = (f.created_at AT TIME ZONE 'Asia/Tashkent')::date
           WHERE f.telegram_user_id = %(u)s AND f.purpose = 'report'
             AND (f.report_id = ANY(%(ids)s::uuid[]) OR r.id IS NOT NULL)
           ORDER BY f.created_at""",
        {"u": telegram_user_id, "ids": report_ids},
    )


async def resolve_employee_file(file_id: str, telegram_user_id: int, purpose: str) -> dict[str, Any] | None:
    """Settle a held file once, by its sender, within a day; None otherwise."""
    return await fetch_one(
        """UPDATE employee_files SET purpose = %s, resolved_at = now()
           WHERE id = %s AND telegram_user_id = %s AND resolved_at IS NULL
             AND created_at > now() - interval '24 hours'
           RETURNING *""",
        (purpose, file_id, telegram_user_id),
    )


async def set_employee_file_sent(file_id: str, sent_count: int) -> None:
    await execute("UPDATE employee_files SET sent_count = %s WHERE id = %s", (sent_count, file_id))


async def report_for_day(telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """This person's report row for the day, asked or submitted."""
    return await fetch_one(
        "SELECT * FROM daily_reports WHERE telegram_user_id = %s AND report_date = %s",
        (telegram_user_id, report_date),
    )


async def attach_media_to_report(telegram_user_id: int, report_date: date, caption: str | None,
                                 placeholder: str | None = None) -> dict[str, Any] | None:
    """A file sent as today's report: submits the report if it's still owed, else counts the file.

    None when no report was asked today (nothing to attach it to).
    """
    return await fetch_one(
        """
        UPDATE daily_reports
        SET media_count = media_count + 1,
            status = 'submitted',
            submitted_at = COALESCE(submitted_at, now()),
            content = CASE WHEN status IN ('asked', 'excused') OR coalesce(content, '') = '' THEN %(text)s
                           ELSE content || E'\n' || %(text)s END
        WHERE telegram_user_id = %(u)s AND report_date = %(d)s
        RETURNING *
        """,
        {"text": placeholder or (caption or "").strip() or "[файл]", "u": telegram_user_id, "d": report_date},
    )


async def start_report_edit(report_id: str, telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """Mark today's submitted report as "the next message is its new text"."""
    return await fetch_one(
        """UPDATE daily_reports SET editing_at = now()
           WHERE id = %s AND telegram_user_id = %s AND report_date = %s AND status = 'submitted'
           RETURNING *""",
        (report_id, telegram_user_id, report_date),
    )


async def report_being_edited(telegram_user_id: int, report_date: date, within_minutes: int) -> dict[str, Any] | None:
    return await fetch_one(
        """SELECT * FROM daily_reports
           WHERE telegram_user_id = %s AND report_date = %s AND status = 'submitted'
             AND editing_at > now() - make_interval(mins => %s)""",
        (telegram_user_id, report_date, within_minutes),
    )


async def replace_report(report_id: str, content: str) -> dict[str, Any] | None:
    """Today's report gets its new text; when it was first sent doesn't change."""
    return await fetch_one(
        """UPDATE daily_reports SET content = %s, editing_at = NULL
           WHERE id = %s AND status = 'submitted' RETURNING *""",
        (content, report_id),
    )


async def delete_report(report_id: str, telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """Take back today's report: it is owed again (it can be written anew until midnight)."""
    return await fetch_one(
        """
        UPDATE daily_reports
        SET status = 'asked', content = NULL, metrics = '{}'::jsonb, submitted_at = NULL, editing_at = NULL,
            followup_asked_at = NULL, followup_answered_at = NULL, media_count = 0
        WHERE id = %s AND telegram_user_id = %s AND report_date = %s AND status = 'submitted'
        RETURNING *
        """,
        (report_id, telegram_user_id, report_date),
    )


# ------------------------------------------------------------------ cheques


async def create_cheque(
    director_telegram_user_id: int, source_message_id: int, caption: str | None, fields: dict[str, Any],
    problems: list[str], status: str = "asked",
) -> dict[str, Any]:
    """Record a cheque photo the Director sent, as the AI read it (``cheques.py``)."""
    row = await fetch_one(
        """
        INSERT INTO cheques (director_telegram_user_id, source_message_id, caption, fields, problems,
                             fiscal_sign, fiscal_module, rrn, status)
        VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s)
        RETURNING *
        """,
        (director_telegram_user_id, source_message_id, caption or None, json.dumps(fields, ensure_ascii=False),
         json.dumps(problems, ensure_ascii=False), fields.get("fiscal_sign"), fields.get("fiscal_module"),
         fields.get("rrn"), status),
    )
    assert row is not None
    return row


async def get_cheque(cheque_id: str) -> dict[str, Any] | None:
    """One cheque by id (a button on its question card)."""
    try:
        return await fetch_one("SELECT * FROM cheques WHERE id = %s", (cheque_id,))
    except Exception:  # noqa: BLE001 — a malformed id from an old button is "not found"
        return None


async def earlier_cheque(fields: dict[str, Any]) -> dict[str, Any] | None:
    """The same cheque already sent to accounting: same fiscal module and sign, or the same terminal RRN.

    Only sent ones count — a photo asked about and then re-sent clearer is not a repeat.
    """
    sign, module, rrn = fields.get("fiscal_sign"), fields.get("fiscal_module"), fields.get("rrn")
    if not (sign and module) and not rrn:
        return None
    return await fetch_one(
        """
        SELECT * FROM cheques
        WHERE status = 'sent'
          AND ((%s::text IS NOT NULL AND %s::text IS NOT NULL AND fiscal_sign = %s AND fiscal_module = %s)
               OR (%s::text IS NOT NULL AND rrn = %s))
        ORDER BY created_at LIMIT 1
        """,
        (sign, module, sign, module, rrn, rrn),
    )


async def resolve_cheque(cheque_id: str, status: str, sent_count: int = 0) -> dict[str, Any] | None:
    """Close a cheque once: sent / cancelled / as a task / no one to send to. None if already closed."""
    return await fetch_one(
        """
        UPDATE cheques SET status = %s, sent_count = %s, resolved_at = now()
        WHERE id = %s AND resolved_at IS NULL
        RETURNING *
        """,
        (status, sent_count, cheque_id),
    )


# ---------------------------------------------------------------- explanations (2026-10-22, the Boss)


async def create_explanation(employee: dict[str, Any], kind: str, asked_for: date, days: list[date]) -> dict[str, Any] | None:
    """One ask per person, kind and day: the new row, or None when it was already asked."""
    return await fetch_one(
        """INSERT INTO explanations (employee_id, telegram_user_id, kind, asked_for, days)
           VALUES (%s, %s, %s, %s, %s) ON CONFLICT (employee_id, kind, asked_for) DO NOTHING RETURNING *""",
        (employee["id"], employee["telegram_user_id"], kind, asked_for, days),
    )


async def explanations_of(employee_id: str, day: date) -> list[dict[str, Any]]:
    """This person's «report» explanation rows about ``day`` (asked or not)."""
    return await fetch_all("SELECT * FROM explanations WHERE employee_id = %s AND kind = 'report' AND asked_for = %s",
                           (employee_id, day))


async def set_explanation_prompt(explanation_id: str, message_id: int | None) -> None:
    await execute("UPDATE explanations SET prompt_message_id = %s WHERE id = %s", (message_id, explanation_id))


async def open_explanations(telegram_user_id: int, hours: int = 36) -> list[dict[str, Any]]:
    """This person's asks still waiting for an answer, newest first."""
    return await fetch_all(
        """SELECT * FROM explanations WHERE telegram_user_id = %s AND answered_at IS NULL AND prompt_message_id IS NOT NULL
             AND asked_at > now() - make_interval(hours => %s) ORDER BY asked_at DESC""",
        (telegram_user_id, hours),
    )


async def answer_explanations(ids: list[str], answer: str) -> list[dict[str, Any]]:
    """The answer for these asks (one message can answer «absent» and «report» at once), once."""
    return await fetch_all(
        """UPDATE explanations SET answer = %s, answered_at = now() WHERE id = ANY(%s::uuid[]) AND answered_at IS NULL
           RETURNING *""",
        (answer, ids),
    )


async def set_explanation_delivered(explanation_id: str, count: int) -> None:
    await execute("UPDATE explanations SET delivered = %s WHERE id = %s", (count, explanation_id))


async def explanations_for(day: date) -> list[dict[str, Any]]:
    """The asks about ``day``, with the person's name and role — for the next morning's summary."""
    return await fetch_all(
        """SELECT x.*, coalesce(nullif(e.full_name, ''), e.display_name) AS name, e.role
           FROM explanations x JOIN employees e ON e.id = x.employee_id
           WHERE x.asked_for = %s AND x.prompt_message_id IS NOT NULL ORDER BY name""",
        (day,),
    )


async def missed_reports_of(day: date) -> list[dict[str, Any]]:
    """The reports of ``day`` that never came (closed at 22:00 as missed)."""
    return await fetch_all(
        """SELECT r.employee_id, e.* FROM daily_reports r JOIN employees e ON e.id = r.employee_id
           WHERE r.report_date = %s AND r.status = 'asked' AND e.status = 'active'""",
        (day,),
    )


# ---- excused days (2026-10-23, the Boss: "set grey when they have a reason") ----------------------------------

async def excuse_day(employee_id: str, day: date, set_by: int, reason: str | None = None) -> bool:
    """Mark a person's day as having a good reason. An unsent report ask that day turns ``excused`` (2026-10-24:
    kept, not deleted — its minus goes, the text stays); the minus it had is kept in ``report_row`` for ↩.
    False when the day was already excused."""
    if await fetch_one("SELECT 1 AS x FROM excused_days WHERE employee_id = %s AND day = %s", (employee_id, day)):
        return False
    row = await fetch_one(
        """WITH old AS (SELECT id, penalty_points FROM daily_reports
                        WHERE employee_id = %s AND report_date = %s AND status = 'asked' FOR UPDATE)
           UPDATE daily_reports d SET status = 'excused', penalty_points = 0 FROM old WHERE d.id = old.id
           RETURNING old.penalty_points AS penalty_points""", (employee_id, day))
    kept = {"kept": True, "penalty_points": int(row["penalty_points"] or 0)} if row else None
    await execute(
        """INSERT INTO excused_days (employee_id, day, reason, set_by, report_row) VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (employee_id, day) DO NOTHING""",
        (employee_id, day, (reason or "")[:500] or None, set_by, json.dumps(kept) if kept else None))
    return True


async def unexcuse_day(employee_id: str, day: date) -> bool:
    """Take the mark off: the day's ask is owed / missed again as it was (minus included). False when not excused.

    Days excused on 23.10.2026 had their ask taken out; ``report_row`` holds it and it is put back."""
    gone = await fetch_one("DELETE FROM excused_days WHERE employee_id = %s AND day = %s RETURNING report_row",
                           (employee_id, day))
    if gone is None:
        return False
    row = gone.get("report_row")
    if isinstance(row, str):
        row = json.loads(row)
    row = row or {}
    await execute(
        """UPDATE daily_reports SET status = 'asked', penalty_points = %s
           WHERE employee_id = %s AND report_date = %s AND status = 'excused'""",
        (int(row.get("penalty_points") or 0), employee_id, day))
    if row and not row.get("kept"):  # a 23.10 mark: the ask was deleted then
        await execute(
            """INSERT INTO daily_reports (report_date, employee_id, telegram_user_id, role, prompt_message_id, asked_at,
                                          reminded_at, penalty_points)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (report_date, employee_id) DO NOTHING""",
            (day, employee_id, row["telegram_user_id"], row["role"], row.get("prompt_message_id"), row["asked_at"],
             row.get("reminded_at"), int(row.get("penalty_points") or 0)))
    return True


async def excused_days_of(employee_id: str, start: date, end: date) -> set[date]:
    rows = await fetch_all("SELECT day FROM excused_days WHERE employee_id = %s AND day BETWEEN %s AND %s",
                           (employee_id, start, end))
    return {r["day"] for r in rows}


async def excused_between(start: date, end: date) -> list[dict[str, Any]]:
    """Every excused day in the range with the person's names (for matching Verifix people) and id."""
    return await fetch_all(
        """SELECT x.employee_id::text AS id, x.day, e.full_name, e.display_name FROM excused_days x
           JOIN employees e ON e.id = x.employee_id WHERE x.day BETWEEN %s AND %s""", (start, end))


async def get_explanation(explanation_id: str) -> dict[str, Any] | None:
    return await fetch_one("SELECT * FROM explanations WHERE id = %s", (explanation_id,))


# ---- late reports (2026-10-23, the Boss: "approved → green") ---------------------------------------------------

async def await_late_report(telegram_user_id: int, report_date: date) -> dict[str, Any] | None:
    """The person tapped «send yesterday's report»: their next message is it. None when that day's ask isn't open."""
    return await fetch_one(
        """UPDATE daily_reports SET late_awaiting_at = now()
           WHERE telegram_user_id = %s AND report_date = %s AND status = 'asked' AND late_content IS NULL
           RETURNING *""", (telegram_user_id, report_date))


async def late_report_awaiting(telegram_user_id: int, hours: int) -> dict[str, Any] | None:
    return await fetch_one(
        """SELECT * FROM daily_reports WHERE telegram_user_id = %s AND status = 'asked' AND late_content IS NULL
             AND late_awaiting_at > now() - make_interval(hours => %s)
           ORDER BY late_awaiting_at DESC LIMIT 1""", (telegram_user_id, hours))


async def save_late_report(report_id: str, content: str) -> dict[str, Any] | None:
    return await fetch_one(
        """UPDATE daily_reports SET late_content = %s, late_sent_at = now(), late_awaiting_at = NULL
           WHERE id = %s AND status = 'asked' AND late_content IS NULL RETURNING *""", (content, report_id))


async def withdraw_late_report(report_id: str) -> str | None:
    """An undecided late report taken back (it was today's): its text, or None when decided / gone. The day's
    morning question, answered by it, is open again."""
    row = await fetch_one(
        """UPDATE daily_reports d SET late_content = NULL, late_sent_at = NULL
           FROM (SELECT id, late_content FROM daily_reports WHERE id = %s FOR UPDATE) old
           WHERE d.id = old.id AND d.status = 'asked' AND d.late_content IS NOT NULL AND d.late_decision IS NULL
           RETURNING old.late_content, d.employee_id, d.report_date""", (report_id,))
    if row is None:
        return None
    await execute("""UPDATE explanations SET answer = NULL, answered_at = NULL
                     WHERE employee_id = %s AND kind = 'report' AND asked_for = %s AND answer = '[кечиккан ҳисобот юборилди]'""",
                  (row["employee_id"], row["report_date"]))
    return row["late_content"]


async def decide_late_report(report_id: str, approve: bool, decided_by: int) -> dict[str, Any] | None:
    """Approve (the report counts as sent: green, its minus removed) or decline (stays missed) — once."""
    if approve:
        sql = """UPDATE daily_reports SET status = 'submitted', content = late_content, submitted_at = late_sent_at,
                                          penalty_points = 0, late_decision = 'approved', late_decided_by = %s,
                                          late_decided_at = now()
                 WHERE id = %s AND status = 'asked' AND late_content IS NOT NULL AND late_decision IS NULL RETURNING *"""
    else:
        sql = """UPDATE daily_reports SET late_decision = 'declined', late_decided_by = %s, late_decided_at = now()
                 WHERE id = %s AND status = 'asked' AND late_content IS NOT NULL AND late_decision IS NULL RETURNING *"""
    return await fetch_one(sql, (decided_by, report_id))


async def waiting_for_boss() -> dict[str, list[dict[str, Any]]]:
    """What still waits for a decision and the AI checker hasn't judged (16.11, Admin «/aicheck»): explanations of
    the last 14 days answered but not excused, late reports not decided, tasks in review."""
    seen = "NOT EXISTS (SELECT 1 FROM ai_decisions a WHERE a.kind = %s AND a.ref_id = {ref})"
    return {
        "explanations": await fetch_all(
            f"""SELECT x.* FROM explanations x WHERE x.answered_at IS NOT NULL AND x.answered_at > now() - interval '14 days'
                  AND x.answer NOT LIKE '[%%'
                  AND NOT EXISTS (SELECT 1 FROM excused_days d WHERE d.employee_id = x.employee_id AND d.day = ANY(x.days))
                  AND {seen.format(ref="x.id::text")} ORDER BY x.answered_at""", ("explanation",)),
        "late_reports": await fetch_all(
            f"""SELECT r.* FROM daily_reports r WHERE r.status = 'asked' AND r.late_content IS NOT NULL
                  AND r.late_decision IS NULL AND {seen.format(ref="r.id::text")} ORDER BY r.report_date""",
            ("late_report",)),
        # A proof the checker could only call «unsure» because its file couldn't be read (before 18.11) is checked
        # again once, now with the file (read_file).
        "tasks": await fetch_all(
            """SELECT t.id FROM tasks t WHERE t.status = 'review'
                 AND NOT EXISTS (SELECT 1 FROM ai_decisions a WHERE a.kind = 'task_proof' AND a.ref_id = t.id::text
                                 AND (a.decision <> 'unsure' OR a.read_file OR t.evidence_message_id IS NULL))
               ORDER BY t.completed_at"""),
    }


async def report_states(employee_id: str, days: list[date]) -> dict[date, str]:
    """For the AI checker (16.11): what the bot holds for this person's report on each day — «submitted», «late
    waiting», «declined», «excused» or «none» (asked, nothing came)."""
    rows = await fetch_all("""SELECT report_date, status, late_content IS NOT NULL AS late, late_decision
                              FROM daily_reports WHERE employee_id = %s AND report_date = ANY(%s)""",
                           (employee_id, list(days)))
    out = {d: "none" for d in days}
    for r in rows:
        if r["status"] in ("submitted", "excused"):
            out[r["report_date"]] = r["status"]
        elif r["late"]:
            out[r["report_date"]] = "declined late report" if r["late_decision"] == "declined" else "late report waiting"
    return out


async def get_report(report_id: str) -> dict[str, Any] | None:
    return await fetch_one("SELECT * FROM daily_reports WHERE id = %s", (report_id,))


async def open_report_explanations(employee_id: str, day: date) -> list[dict[str, Any]]:
    return await fetch_all(
        """SELECT id::text FROM explanations WHERE employee_id = %s AND kind = 'report' AND asked_for = %s
             AND answered_at IS NULL""", (employee_id, day))


# ---- Verifix days without data (2026-10-24, the owner: "Verifix didn't work — employees blamed the bot") ------

async def verifix_bad_days(start: date, end: date) -> set[date]:
    """Days IT marked on Admin Bot /verifix as «Verifix ишламади»: nobody is judged absent or late on them."""
    rows = await fetch_all("SELECT day FROM verifix_bad_days WHERE day BETWEEN %s AND %s", (start, end))
    return {r["day"] for r in rows}


async def toggle_verifix_bad_day(day: date, set_by: str) -> bool:
    """Mark the day as one Verifix didn't record, or take the mark off. True when now marked."""
    if await fetch_one("DELETE FROM verifix_bad_days WHERE day = %s RETURNING day", (day,)):
        return False
    await execute("INSERT INTO verifix_bad_days (day, set_by) VALUES (%s, %s) ON CONFLICT (day) DO NOTHING",
                  (day, set_by))
    return True


async def withdraw_absent_asks(day: date) -> list[dict[str, Any]]:
    """The unanswered «why weren't you at work?» asks that cover a day Verifix didn't record: closed, with the
    people to apologise to."""
    return await fetch_all(
        """UPDATE explanations x SET answer = '[Verifix ишламади — савол бекор қилинди]', answered_at = now()
           FROM employees e
           WHERE e.id = x.employee_id AND x.kind = 'absent' AND %s = ANY(x.days) AND x.answered_at IS NULL
           RETURNING x.id, x.telegram_user_id, e.full_name, e.display_name, e.address_form""", (day,))


# ---- the admin's report sheet (2026-10-24, the owner: "edit reports … grey, red or green as Admin") -------------

async def report_day_rows(employee_id: str, start: date, end: date) -> list[dict[str, Any]]:
    """One person's report rows of the range, every status (the sheet shows them all)."""
    return await fetch_all(
        "SELECT * FROM daily_reports WHERE employee_id = %s AND report_date BETWEEN %s AND %s",
        (employee_id, start, end))


async def set_report_sent(employee: dict[str, Any], day: date, note: str) -> None:
    """The day's report counts as sent (green): an existing row keeps its text; a missing one gets ``note``."""
    await execute(
        """INSERT INTO daily_reports (report_date, employee_id, telegram_user_id, role, status, content, submitted_at)
           VALUES (%s, %s, %s, %s, 'submitted', %s, now())
           ON CONFLICT (report_date, employee_id) DO UPDATE
           SET status = 'submitted', penalty_points = 0, submitted_at = coalesce(daily_reports.submitted_at, now()),
               content = coalesce(nullif(daily_reports.content, ''), EXCLUDED.content)""",
        (day, str(employee["id"]), employee["telegram_user_id"], employee["role"], note))


async def set_report_missed(employee: dict[str, Any], day: date, points: int, closed: bool) -> None:
    """The day's report counts as not sent (red): ``points`` minus once the day is closed (22:00), else still owed."""
    await execute(
        """INSERT INTO daily_reports (report_date, employee_id, telegram_user_id, role, status, penalty_points,
                                      penalized_at)
           VALUES (%(d)s, %(e)s, %(u)s, %(r)s, 'asked', %(p)s, CASE WHEN %(c)s THEN now() END)
           ON CONFLICT (report_date, employee_id) DO UPDATE
           SET status = 'asked', auto_built = false, penalty_points = %(p)s,
               penalized_at = CASE WHEN %(c)s THEN coalesce(daily_reports.penalized_at, now()) END""",
        {"d": day, "e": str(employee["id"]), "u": employee["telegram_user_id"], "r": employee["role"],
         "p": points if closed else 0, "c": closed})


async def record_cell_edit(employee_id: str, day: date, before: str, after: str, set_by: str) -> None:
    await execute(
        "INSERT INTO report_cell_edits (employee_id, day, before, after, set_by) VALUES (%s, %s, %s, %s, %s)",
        (employee_id, day, before, after, set_by))


async def untold_cell_edits() -> list[dict[str, Any]]:
    """The admin's changes the Director hasn't been told about yet, with the person's name, oldest first."""
    return await fetch_all(
        """SELECT c.*, e.full_name, e.display_name FROM report_cell_edits c JOIN employees e ON e.id = c.employee_id
           WHERE c.told_at IS NULL ORDER BY c.set_at""")


async def mark_cell_edits_told(ids: list[str]) -> None:
    if ids:
        await execute("UPDATE report_cell_edits SET told_at = now() WHERE id = ANY(%s::uuid[])", (ids,))


# ---- one morning message per employee (2026-10-24, the owner: "it might ask multiple questions at once") -------

async def add_morning_note(employee: dict[str, Any], day: date, kind: str, detail: dict[str, Any]) -> None:
    """What an 08:00 agent wants to tell (or ask) this person — sent together by agents/morning-notes."""
    await execute(
        """INSERT INTO morning_notes (day, employee_id, telegram_user_id, kind, detail) VALUES (%s, %s, %s, %s, %s)""",
        (day, str(employee.get("employee_id") or employee["id"]), employee["telegram_user_id"], kind,
         json.dumps(detail, default=str, ensure_ascii=False)))


async def claim_morning_notes(day: date, older_than_minutes: int = 0) -> list[dict[str, Any]]:
    """The day's unsent notes, claimed at once (no one else sends them), with each person's name fields."""
    return await fetch_all(
        """WITH claimed AS (
               UPDATE morning_notes SET sent_at = now()
               WHERE day = %s AND sent_at IS NULL AND created_at <= now() - make_interval(mins => %s)
               RETURNING *)
           SELECT c.*, e.full_name, e.display_name, e.address_form, e.status AS employee_status
           FROM claimed c JOIN employees e ON e.id = c.employee_id ORDER BY c.created_at""",
        (day, older_than_minutes))


async def set_morning_notes_message(ids: list[str], message_id: int) -> None:
    """The message the notes went out in (a note claimed but never sent keeps message_id NULL — counted, not retried)."""
    if ids:
        await execute("UPDATE morning_notes SET message_id = %s WHERE id = ANY(%s::uuid[])", (message_id, ids))


async def unanswered_explanation_ids(ids: list[str]) -> set[str]:
    """Of these asks, the ones still waiting — a question withdrawn (Verifix's fault) before the morning message
    went out isn't asked in it."""
    if not ids:
        return set()
    rows = await fetch_all(
        "SELECT id::text FROM explanations WHERE id = ANY(%s::uuid[]) AND answered_at IS NULL", (ids,))
    return {r["id"] for r in rows}


async def latest_open_relay(telegram_user_id: int, minutes: int) -> dict[str, Any] | None:
    """The person's newest held message (a report draft, or a «report or question?» one) still open — so a «ҳа» /
    «хоп» right after it means «send it» (2026-10-26)."""
    return await fetch_one(
        """SELECT * FROM pending_relays WHERE employee_telegram_user_id = %s AND resolved_at IS NULL
             AND created_at > now() - make_interval(mins => %s) ORDER BY created_at DESC LIMIT 1""",
        (telegram_user_id, minutes))


async def clear_bot_blocked(telegram_user_id: int) -> None:
    """They wrote to OPS Manager Bot, so it isn't blocked (any more) — set by ``TelegramBot._note_blocked``."""
    await execute("UPDATE employees SET bot_blocked_at = NULL WHERE telegram_user_id = %s AND bot_blocked_at IS NOT NULL",
                  (telegram_user_id,))


async def bot_blocked_employees() -> list[dict[str, Any]]:
    """Active people who blocked OPS Manager Bot: nothing the bot sends reaches them."""
    return await fetch_all(
        """SELECT full_name, display_name, role, bot_blocked_at FROM employees
           WHERE status = 'active' AND bot_blocked_at IS NOT NULL ORDER BY bot_blocked_at""")


async def tasks_awaiting_proof(telegram_user_id: int) -> list[dict[str, Any]]:
    """This person's tasks where ✅ was pressed and the proof is still awaited, oldest first (2026-11-05)."""
    return await fetch_all(
        """SELECT t.* FROM tasks t JOIN employees e ON e.id = t.assigned_employee_id
           WHERE e.telegram_user_id = %s AND t.awaiting = 'evidence' AND t.status IN ('sent', 'started', 'blocked')
           ORDER BY t.awaiting_since""", (telegram_user_id,))


async def get_employee_file(file_id: str, telegram_user_id: int) -> dict[str, Any] | None:
    """A held file of this person, not settled yet, within a day."""
    return await fetch_one(
        """SELECT * FROM employee_files WHERE id = %s AND telegram_user_id = %s AND resolved_at IS NULL
           AND created_at > now() - interval '24 hours'""", (file_id, telegram_user_id))
