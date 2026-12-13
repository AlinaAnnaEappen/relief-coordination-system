"""
auth_router.py (Owner: Member A)
================================
Phase 2 Day 1 & Day 2 auth, OTP onboarding, disaster lifecycle, and temporary assignment routes:
  - GET  /admin/disasters
  - POST /admin/disasters
  - POST /admin/disasters/{disaster_id}/activate
  - POST /admin/disasters/{disaster_id}/close
  - GET/POST /admin/camp-hub-assign
  - GET/POST /admin/assign-officer
  - GET/POST /admin/assign-hub-coordinator
  - POST /auth/login, POST /auth/logout, GET /auth/me
  - POST /admin/users/invite, POST /auth/accept-invite
  - POST /auth/register-donor, POST /auth/verify-otp
"""

from email.message import EmailMessage
from pathlib import Path
import secrets
import smtplib
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
import psycopg2
import psycopg2.extras

import config
from database import get_conn
from deps import get_active_disaster_id, get_current_user, make_session_payload, require_role, serializer
from seed.seed_users import hash_password, verify_password

router = APIRouter(tags=["admin-auth"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))


def sanitize_local_next_path(raw_next: str) -> str:
    """Allow only safe local relative paths in `next`, defaulting to `/`."""
    if not raw_next or not raw_next.startswith("/"):
        return "/"
    if raw_next.startswith("//") or "\\" in raw_next or "\r" in raw_next or "\n" in raw_next:
        return "/"
    parsed = urlsplit(raw_next)
    if parsed.scheme or parsed.netloc:
        return "/"
    return raw_next

_ASSIGNMENT_SPECS = {
    "camp_hub": {
        "table": "camp_hub_assignments",
        "subject_col": "camp_id",
        "target_col": "hub_id",
    },
    "officer": {
        "table": "camp_officer_assignments",
        "subject_col": "user_id",
        "target_col": "camp_id",
    },
    "hub_coordinator": {
        "table": "hub_coordinator_assignments",
        "subject_col": "user_id",
        "target_col": "hub_id",
    },
}


async def _read_payload(request: Request) -> Dict[str, Any]:
    """Parse JSON object or form payload cleanly."""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
        if not isinstance(data, dict):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="JSON body must be an object.")
        return data
    form = await request.form()
    return {k: v for k, v in form.items()}


def _parse_required_int(payload: Dict[str, Any], field: str) -> int:
    raw = payload.get(field)
    if raw is None or str(raw).strip() == "":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} is required.")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be a valid integer.")
    if val <= 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be a positive integer.")
    return val


def _parse_optional_int(payload: Dict[str, Any], field: str) -> Optional[int]:
    raw = payload.get(field)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be a valid integer.")
    if val <= 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be a positive integer.")
    return val


def _resolve_target_disaster_id(cur, explicit_disaster_id: Optional[int]) -> int:
    if explicit_disaster_id is None:
        disaster_id = get_active_disaster_id(cur)
    else:
        disaster_id = explicit_disaster_id
    cur.execute("SELECT disaster_id FROM disasters WHERE disaster_id = %s;", (disaster_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Disaster #{disaster_id} not found.")
    return disaster_id


def _rotate_assignment(cur, kind: str, disaster_id: int, subject_id: int, target_id: int) -> tuple[Dict[str, Any], int]:
    """
    Close any active assignment row (assigned_to = now()) and insert the new active row
    in the same database transaction without deleting historical records.
    """
    spec = _ASSIGNMENT_SPECS[kind]
    table = spec["table"]
    subject_col = spec["subject_col"]
    target_col = spec["target_col"]

    cur.execute(
        f"""
        UPDATE {table}
        SET assigned_to = now()
        WHERE disaster_id = %s
          AND {subject_col} = %s
          AND assigned_to IS NULL;
        """,
        (disaster_id, subject_id),
    )
    previous_closed = cur.rowcount or 0

    cur.execute(
        f"""
        INSERT INTO {table} (disaster_id, {subject_col}, {target_col})
        VALUES (%s, %s, %s)
        RETURNING assignment_id, disaster_id, {subject_col}, {target_col}, assigned_from, assigned_to;
        """,
        (disaster_id, subject_id, target_id),
    )
    created = dict(cur.fetchone())
    return created, previous_closed


def _validate_camp_exists(cur, camp_id: int) -> None:
    cur.execute("SELECT camp_id FROM camps WHERE camp_id = %s;", (camp_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp #{camp_id} not found.")


def _validate_active_hub_in_disaster(cur, hub_id: int, disaster_id: int) -> None:
    cur.execute(
        "SELECT hub_id, disaster_id, status FROM disaster_hubs WHERE hub_id = %s;",
        (hub_id,),
    )
    hub_row = cur.fetchone()
    if not hub_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Hub #{hub_id} not found.")
    if int(hub_row["disaster_id"]) != int(disaster_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Hub #{hub_id} belongs to disaster #{hub_row['disaster_id']}, not disaster #{disaster_id}.",
        )
    if hub_row["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Hub #{hub_id} is not active in disaster #{disaster_id}.",
        )


def _validate_user_role(cur, user_id: int, expected_role: str) -> None:
    cur.execute(
        "SELECT user_id, username, role, active FROM users WHERE user_id = %s;",
        (user_id,),
    )
    user_row = cur.fetchone()
    if not user_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"User #{user_id} not found.")
    if not user_row["active"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"User '{user_row['username']}' is inactive.",
        )
    if user_row["role"] != expected_role:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"User '{user_row['username']}' has role '{user_row['role']}', expected '{expected_role}'.",
        )


def _is_single_active_disaster_conflict(exc: psycopg2.IntegrityError) -> bool:
    diag = getattr(exc, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None) or ""
    return "uq_disasters_single_active" in constraint_name or "uq_disasters_single_active" in str(exc)


@router.get("/admin/disasters")
def list_disasters(user: Dict[str, Any] = Depends(require_role("admin"))):
    """List all disasters with the active disaster first (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT disaster_id, name, disaster_type, status, started_at, ended_at
                FROM disasters
                ORDER BY (status = 'active') DESC, disaster_id DESC;
                """
            )
            disasters = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    active = next((d["disaster_id"] for d in disasters if d["status"] == "active"), None)
    return JSONResponse(content=jsonable_encoder({"disasters": disasters, "active_disaster_id": active}))


@router.post("/admin/disasters", status_code=status.HTTP_201_CREATED)
async def create_disaster(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Create a disaster (admin only). Enforces single active disaster without returning 500."""
    payload = await _read_payload(request)
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Disaster name is required.")

    disaster_type = str(payload.get("disaster_type") or "flood").strip() or "flood"

    raw_status = payload.get("status")
    if raw_status is not None and str(raw_status).strip() != "":
        target_status = str(raw_status).strip().lower()
    elif "activate" in payload:
        activate_val = payload.get("activate")
        is_active = (
            activate_val if isinstance(activate_val, bool)
            else str(activate_val).strip().lower() in ("true", "1", "yes")
        )
        target_status = "active" if is_active else "closed"
    else:
        target_status = "active"

    if target_status not in ("active", "closed"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="status must be 'active' or 'closed'.",
        )

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if target_status == "active":
                cur.execute("SELECT disaster_id, name FROM disasters WHERE status = 'active' LIMIT 1;")
                existing_active = cur.fetchone()
                if existing_active:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"Cannot create active disaster: disaster #{existing_active['disaster_id']} "
                            f"('{existing_active['name']}') is already active. Close it first."
                        ),
                    )

            cur.execute(
                """
                INSERT INTO disasters (name, disaster_type, status, ended_at)
                VALUES (%s, %s, %s, CASE WHEN %s = 'closed' THEN now() ELSE NULL END)
                RETURNING disaster_id, name, disaster_type, status, started_at, ended_at;
                """,
                (name, disaster_type, target_status, target_status),
            )
            created = dict(cur.fetchone())
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError as exc:
        conn.rollback()
        if _is_single_active_disaster_conflict(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot activate disaster: another disaster is already active. Close it first.",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid disaster data.")
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder({"disaster": created, **created}),
    )


@router.post("/admin/disasters/{disaster_id}/activate")
def activate_disaster(
    disaster_id: int,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Activate an existing disaster (admin only). Returns 409 if another disaster is active."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT disaster_id, name, disaster_type, status, started_at, ended_at
                FROM disasters
                WHERE disaster_id = %s
                FOR UPDATE;
                """,
                (disaster_id,),
            )
            target = cur.fetchone()
            if not target:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Disaster #{disaster_id} not found.")

            if target["status"] == "active":
                conn.commit()
                row = dict(target)
                return JSONResponse(content=jsonable_encoder({"disaster": row, **row}))

            cur.execute(
                "SELECT disaster_id, name FROM disasters WHERE status = 'active' AND disaster_id <> %s LIMIT 1;",
                (disaster_id,),
            )
            other_active = cur.fetchone()
            if other_active:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Cannot activate disaster #{disaster_id}: disaster #{other_active['disaster_id']} "
                        f"('{other_active['name']}') is already active. Close it first."
                    ),
                )

            cur.execute(
                """
                UPDATE disasters
                SET status = 'active', ended_at = NULL
                WHERE disaster_id = %s
                RETURNING disaster_id, name, disaster_type, status, started_at, ended_at;
                """,
                (disaster_id,),
            )
            updated = dict(cur.fetchone())
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError as exc:
        conn.rollback()
        if _is_single_active_disaster_conflict(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot activate disaster: another disaster is already active. Close it first.",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unable to activate disaster.")
    finally:
        conn.close()

    return JSONResponse(content=jsonable_encoder({"disaster": updated, **updated}))


@router.post("/admin/disasters/{disaster_id}/close")
def close_disaster(
    disaster_id: int,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Close an active disaster so another disaster can be activated (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE disasters
                SET status = 'closed', ended_at = COALESCE(ended_at, now())
                WHERE disaster_id = %s
                RETURNING disaster_id, name, disaster_type, status, started_at, ended_at;
                """,
                (disaster_id,),
            )
            updated = cur.fetchone()
            if not updated:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Disaster #{disaster_id} not found.")
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    row = dict(updated)
    return JSONResponse(content=jsonable_encoder({"disaster": row, **row}))


@router.get("/admin/camp-hub-assign")
def list_camp_hub_assignments(
    disaster_id: Optional[int] = Query(None),
    include_history: bool = Query(True),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """List camp-to-hub assignments and history for a disaster (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            where_active = "" if include_history else "AND cha.assigned_to IS NULL"
            cur.execute(
                f"""
                SELECT cha.assignment_id, cha.disaster_id, cha.camp_id, c.name AS camp_name,
                       cha.hub_id, o.name AS hub_name, cha.assigned_from, cha.assigned_to
                FROM camp_hub_assignments cha
                JOIN camps c ON cha.camp_id = c.camp_id
                JOIN disaster_hubs dh ON cha.hub_id = dh.hub_id
                JOIN offices o ON dh.office_id = o.office_id
                WHERE cha.disaster_id = %s {where_active}
                ORDER BY cha.assigned_to IS NULL DESC, cha.assigned_from DESC, cha.assignment_id DESC;
                """,
                (target_disaster_id,),
            )
            rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    return JSONResponse(content=jsonable_encoder({"disaster_id": target_disaster_id, "assignments": rows}))


@router.post("/admin/camp-hub-assign", status_code=status.HTTP_201_CREATED)
async def assign_camp_to_hub(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Assign or reassign a camp to an active disaster hub while keeping assignment history."""
    payload = await _read_payload(request)
    camp_id = _parse_required_int(payload, "camp_id")
    hub_id = _parse_required_int(payload, "hub_id")
    explicit_disaster_id = _parse_optional_int(payload, "disaster_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_target_disaster_id(cur, explicit_disaster_id)
            _validate_camp_exists(cur, camp_id)
            _validate_active_hub_in_disaster(cur, hub_id, disaster_id)
            created, previous_closed = _rotate_assignment(cur, "camp_hub", disaster_id, camp_id, hub_id)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting active camp-to-hub assignment.",
        )
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder({"assignment": created, "previous_closed": previous_closed, **created}),
    )


@router.get("/admin/assign-officer")
def list_officer_assignments(
    disaster_id: Optional[int] = Query(None),
    user_id: Optional[int] = Query(None),
    include_history: bool = Query(True),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """List camp officer temporary assignments and history (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            clauses = ["coa.disaster_id = %s"]
            params: list[Any] = [target_disaster_id]
            if user_id is not None:
                clauses.append("coa.user_id = %s")
                params.append(user_id)
            if not include_history:
                clauses.append("coa.assigned_to IS NULL")
            where_sql = " AND ".join(clauses)
            cur.execute(
                f"""
                SELECT coa.assignment_id, coa.disaster_id, coa.user_id, u.username, u.full_name,
                       coa.camp_id, c.name AS camp_name, coa.assigned_from, coa.assigned_to
                FROM camp_officer_assignments coa
                JOIN users u ON coa.user_id = u.user_id
                JOIN camps c ON coa.camp_id = c.camp_id
                WHERE {where_sql}
                ORDER BY coa.assigned_to IS NULL DESC, coa.assigned_from DESC, coa.assignment_id DESC;
                """,
                tuple(params),
            )
            rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    return JSONResponse(content=jsonable_encoder({"disaster_id": target_disaster_id, "assignments": rows}))


@router.post("/admin/assign-officer", status_code=status.HTTP_201_CREATED)
async def assign_officer_to_camp(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Assign or reassign a camp officer to a camp for a disaster, closing the previous row."""
    payload = await _read_payload(request)
    officer_user_id = _parse_required_int(payload, "user_id")
    camp_id = _parse_required_int(payload, "camp_id")
    explicit_disaster_id = _parse_optional_int(payload, "disaster_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_target_disaster_id(cur, explicit_disaster_id)
            _validate_user_role(cur, officer_user_id, "camp_officer")
            _validate_camp_exists(cur, camp_id)
            created, previous_closed = _rotate_assignment(cur, "officer", disaster_id, officer_user_id, camp_id)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting active camp officer assignment.",
        )
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder({"assignment": created, "previous_closed": previous_closed, **created}),
    )


@router.get("/admin/assign-hub-coordinator")
def list_hub_coordinator_assignments(
    disaster_id: Optional[int] = Query(None),
    user_id: Optional[int] = Query(None),
    include_history: bool = Query(True),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """List hub coordinator temporary assignments and history (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            clauses = ["hca.disaster_id = %s"]
            params: list[Any] = [target_disaster_id]
            if user_id is not None:
                clauses.append("hca.user_id = %s")
                params.append(user_id)
            if not include_history:
                clauses.append("hca.assigned_to IS NULL")
            where_sql = " AND ".join(clauses)
            cur.execute(
                f"""
                SELECT hca.assignment_id, hca.disaster_id, hca.user_id, u.username, u.full_name,
                       hca.hub_id, o.name AS hub_name, hca.assigned_from, hca.assigned_to
                FROM hub_coordinator_assignments hca
                JOIN users u ON hca.user_id = u.user_id
                JOIN disaster_hubs dh ON hca.hub_id = dh.hub_id
                JOIN offices o ON dh.office_id = o.office_id
                WHERE {where_sql}
                ORDER BY hca.assigned_to IS NULL DESC, hca.assigned_from DESC, hca.assignment_id DESC;
                """,
                tuple(params),
            )
            rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    return JSONResponse(content=jsonable_encoder({"disaster_id": target_disaster_id, "assignments": rows}))


@router.post("/admin/assign-hub-coordinator", status_code=status.HTTP_201_CREATED)
async def assign_hub_coordinator(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Assign or reassign a hub coordinator to an active hub for a disaster, closing the previous row."""
    payload = await _read_payload(request)
    coord_user_id = _parse_required_int(payload, "user_id")
    hub_id = _parse_required_int(payload, "hub_id")
    explicit_disaster_id = _parse_optional_int(payload, "disaster_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_target_disaster_id(cur, explicit_disaster_id)
            _validate_user_role(cur, coord_user_id, "hub_coordinator")
            _validate_active_hub_in_disaster(cur, hub_id, disaster_id)
            created, previous_closed = _rotate_assignment(cur, "hub_coordinator", disaster_id, coord_user_id, hub_id)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting active hub coordinator assignment.",
        )
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder({"assignment": created, "previous_closed": previous_closed, **created}),
    )


# ── Phase 2 Day 2: Auth, Session Cookie & OTP Onboarding ─────────────────────

_INVITE_ROLES = ("admin", "camp_officer", "hub_coordinator")


def _parse_required_text(payload: Dict[str, Any], field: str, min_len: int = 1, strip: bool = True) -> str:
    """Extract and validate a required text field from JSON or form payloads."""
    raw = payload.get(field)
    if raw is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} is required.")
    val = str(raw).strip() if strip else str(raw)
    if not val or (strip and val == ""):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} is required.")
    if len(val) < min_len:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field} must be at least {min_len} characters.",
        )
    return val


def _parse_optional_text(payload: Dict[str, Any], field: str) -> Optional[str]:
    """Return stripped optional text field or None when blank."""
    raw = payload.get(field)
    if raw is None:
        return None
    val = str(raw).strip()
    return val if val else None


def _resolve_district_for_user(cur, payload: Dict[str, Any]) -> Optional[int]:
    """Validate optional district_id or district name against districts table."""
    district_id = _parse_optional_int(payload, "district_id")
    if district_id is not None:
        cur.execute("SELECT district_id FROM districts WHERE district_id = %s;", (district_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"District #{district_id} not found.")
        return district_id

    district_name = _parse_optional_text(payload, "district")
    if district_name is not None:
        cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = LOWER(%s);", (district_name,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown district '{district_name}'.",
            )
        return int(row["district_id"])
    return None


def _generate_otp_code() -> str:
    """Generate a cryptographically random 6-digit OTP."""
    return str(secrets.randbelow(900000) + 100000)


def _smtp_enabled() -> bool:
    """Return True when SMTP_HOST is configured."""
    return bool((config.SMTP_HOST or "").strip())


def _send_otp_via_smtp(target_email: str, otp_code: str, purpose: str, username: str) -> None:
    """Send 6-digit OTP via configured SMTP server without logging the OTP."""
    msg = EmailMessage()
    msg["Subject"] = f"Kerala Relief Coordination OTP ({purpose})"
    msg["From"] = config.SMTP_FROM
    msg["To"] = target_email
    msg.set_content(
        f"Hello {username},\n\n"
        f"Your 6-digit verification code is: {otp_code}\n"
        f"This code expires in {config.OTP_EXPIRY_MINUTES} minutes.\n"
    )

    port = int(config.SMTP_PORT)
    if port == 465:
        with smtplib.SMTP_SSL(config.SMTP_HOST, port, timeout=10) as server:
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
    else:
        with smtplib.SMTP(config.SMTP_HOST, port, timeout=10) as server:
            server.ehlo()
            try:
                server.starttls()
                server.ehlo()
            except smtplib.SMTPNotSupportedError:
                pass
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)


def _issue_otp_token(
    cur,
    user_id: int,
    username: str,
    purpose: str,
    target_email: Optional[str],
) -> tuple[Optional[str], str]:
    """
    Create and store a hashed 6-digit OTP in otp_tokens (15-min expiry).
    Delivers via SMTP when SMTP_HOST is set; otherwise returns the OTP for local demo display only.
    """
    otp_code = _generate_otp_code()
    otp_hash = hash_password(otp_code)

    cur.execute(
        """
        INSERT INTO otp_tokens (user_id, purpose, target_email, otp_hash, expires_at)
        VALUES (%s, %s, %s, %s, now() + make_interval(mins => %s))
        RETURNING otp_id, expires_at;
        """,
        (user_id, purpose, target_email, otp_hash, config.OTP_EXPIRY_MINUTES),
    )
    cur.fetchone()

    if _smtp_enabled():
        try:
            _send_otp_via_smtp(target_email or "", otp_code, purpose, username)
        except (smtplib.SMTPException, OSError):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to deliver OTP email via SMTP.",
            )
        return None, "smtp"

    return otp_code, "demo"


def _lookup_user_for_otp(cur, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Find a user by username, user_id, or pending OTP target_email."""
    username = _parse_optional_text(payload, "username")
    if username:
        cur.execute(
            """
            SELECT user_id, username, full_name, role, district_id, active
            FROM users
            WHERE username = %s;
            """,
            (username,),
        )
        user_row = cur.fetchone()
        if not user_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        return dict(user_row)

    user_id = _parse_optional_int(payload, "user_id")
    if user_id is not None:
        cur.execute(
            """
            SELECT user_id, username, full_name, role, district_id, active
            FROM users
            WHERE user_id = %s;
            """,
            (user_id,),
        )
        user_row = cur.fetchone()
        if not user_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        return dict(user_row)

    email = _parse_optional_text(payload, "email")
    if email:
        cur.execute(
            """
            SELECT u.user_id, u.username, u.full_name, u.role, u.district_id, u.active
            FROM otp_tokens ot
            JOIN users u ON ot.user_id = u.user_id
            WHERE LOWER(ot.target_email) = LOWER(%s)
              AND ot.consumed_at IS NULL
            ORDER BY ot.created_at DESC, ot.otp_id DESC
            LIMIT 1;
            """,
            (email,),
        )
        user_row = cur.fetchone()
        if not user_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        return dict(user_row)

    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="username is required.")


def _verify_and_consume_otp(
    conn,
    cur,
    user_id: int,
    otp_code: str,
    purposes: tuple[str, ...],
) -> Dict[str, Any]:
    """
    Validate the latest unconsumed OTP for user_id and purpose(s), enforcing expiry
    and max attempts (lockout after config.OTP_MAX_ATTEMPTS failed attempts).
    """
    cur.execute(
        """
        SELECT otp_id, purpose, otp_hash, expires_at, attempts,
               (expires_at <= now()) AS is_expired
        FROM otp_tokens
        WHERE user_id = %s
          AND purpose = ANY(%s)
          AND consumed_at IS NULL
        ORDER BY created_at DESC, otp_id DESC
        LIMIT 1
        FOR UPDATE;
        """,
        (user_id, list(purposes)),
    )
    token_row = cur.fetchone()
    if not token_row:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No active OTP found.")

    if token_row["is_expired"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OTP has expired.")

    attempts = int(token_row["attempts"] or 0)
    if attempts >= config.OTP_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="OTP is locked due to too many invalid attempts.",
        )

    if not verify_password(otp_code, token_row["otp_hash"]):
        cur.execute(
            "UPDATE otp_tokens SET attempts = attempts + 1 WHERE otp_id = %s;",
            (token_row["otp_id"],),
        )
        conn.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP.")

    cur.execute(
        """
        UPDATE otp_tokens
        SET consumed_at = now(), attempts = attempts + 1
        WHERE otp_id = %s;
        """,
        (token_row["otp_id"],),
    )
    return dict(token_row)


@router.post("/auth/login")
async def login(request: Request):
    """Verify username/password with bcrypt and set signed HttpOnly SameSite=Lax cookie."""
    payload = await _read_payload(request)
    username = _parse_required_text(payload, "username")
    password = _parse_required_text(payload, "password", strip=False)

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT u.user_id, u.username, u.full_name, u.password_hash, u.role,
                       u.district_id, d.name AS district, u.active
                FROM users u
                LEFT JOIN districts d ON u.district_id = d.district_id
                WHERE u.username = %s;
                """,
                (username,),
            )
            user_row = cur.fetchone()
    finally:
        conn.close()

    if not user_row or not verify_password(password, user_row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if not user_row["active"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive.",
        )

    session_payload = make_session_payload(user_row)
    signed_cookie = serializer.dumps(session_payload)
    safe_user = {
        "user_id": int(user_row["user_id"]),
        "username": user_row["username"],
        "full_name": user_row["full_name"],
        "role": user_row["role"],
        "district_id": user_row["district_id"],
        "district": user_row["district"],
    }

    resp = JSONResponse(content=jsonable_encoder({"status": "ok", "user": safe_user}))
    resp.set_cookie(
        key="session_user",
        value=signed_cookie,
        httponly=True,
        samesite="lax",
        max_age=config.SESSION_MAX_AGE_SECONDS,
    )
    return resp


@router.post("/auth/logout")
def logout():
    """Clear the signed session_user cookie."""
    resp = JSONResponse(content={"status": "ok", "message": "Logged out successfully."})
    resp.delete_cookie(key="session_user", httponly=True, samesite="lax")
    return resp


@router.get("/auth/me")
def get_me(current_user: Optional[Dict[str, Any]] = Depends(get_current_user)):
    """Return the currently authenticated user profile and live assignment context."""
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return JSONResponse(content=jsonable_encoder(current_user))


@router.post("/admin/users/invite", status_code=status.HTTP_201_CREATED)
async def invite_user(
    request: Request,
    admin_user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Invite an official (admin only), creating an inactive user and a 6-digit invite OTP."""
    payload = await _read_payload(request)
    username = _parse_required_text(payload, "username", min_len=3)
    full_name = _parse_required_text(payload, "full_name", min_len=2)
    role = _parse_required_text(payload, "role").lower()
    email = _parse_optional_text(payload, "email")

    if role not in _INVITE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"role must be one of: {', '.join(_INVITE_ROLES)}.",
        )
    if _smtp_enabled() and not email:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="email is required when SMTP delivery is enabled.",
        )

    placeholder_hash = hash_password(secrets.token_urlsafe(32))
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT user_id FROM users WHERE username = %s;", (username,))
            if cur.fetchone():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Username '{username}' is already registered.",
                )

            district_id = _resolve_district_for_user(cur, payload)
            cur.execute(
                """
                INSERT INTO users (username, full_name, password_hash, role, district_id, active)
                VALUES (%s, %s, %s, %s, %s, FALSE)
                RETURNING user_id, username, full_name, role, district_id, active, created_at;
                """,
                (username, full_name, placeholder_hash, role, district_id),
            )
            created_user = dict(cur.fetchone())
            demo_otp, delivery = _issue_otp_token(
                cur,
                int(created_user["user_id"]),
                created_user["username"],
                "invite",
                email,
            )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{username}' is already registered.",
        )
    finally:
        conn.close()

    body: Dict[str, Any] = {
        "status": "ok",
        "message": "Invite created. OTP sent via email." if delivery == "smtp" else "Invite created. Use demo OTP to activate.",
        "user": created_user,
        "delivery": delivery,
        "expires_in_minutes": config.OTP_EXPIRY_MINUTES,
    }
    if demo_otp is not None:
        body["otp"] = demo_otp

    return JSONResponse(status_code=status.HTTP_201_CREATED, content=jsonable_encoder(body))


@router.post("/auth/accept-invite")
async def accept_invite(request: Request):
    """Verify an official's 6-digit invite OTP, set their password, and activate the account."""
    payload = await _read_payload(request)
    otp_code = _parse_optional_text(payload, "otp_code") or _parse_optional_text(payload, "otp")
    if not otp_code:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="otp_code is required.")

    raw_pwd = payload.get("new_password") if payload.get("new_password") is not None else payload.get("password")
    if raw_pwd is None or str(raw_pwd) == "":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="new_password is required.")
    new_password = str(raw_pwd)
    if len(new_password) < 4:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="new_password must be at least 4 characters.",
        )
    confirm_password = payload.get("confirm_password")
    if confirm_password is not None and str(confirm_password) != new_password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="confirm_password does not match new_password.",
        )

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            user_row = _lookup_user_for_otp(cur, payload)
            if user_row["active"]:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Account is already active.")

            _verify_and_consume_otp(conn, cur, int(user_row["user_id"]), otp_code, ("invite",))
            pwd_hash = hash_password(new_password)
            cur.execute(
                """
                UPDATE users
                SET password_hash = %s, active = TRUE
                WHERE user_id = %s
                RETURNING user_id, username, full_name, role, district_id, active;
                """,
                (pwd_hash, user_row["user_id"]),
            )
            activated_user = dict(cur.fetchone())
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    return JSONResponse(
        content=jsonable_encoder(
            {
                "status": "ok",
                "message": "Invite accepted and account activated.",
                "user": activated_user,
            }
        )
    )


@router.post("/auth/register-donor", status_code=status.HTTP_201_CREATED)
async def register_donor(request: Request):
    """Public donor registration creating an inactive donor account and a 6-digit OTP."""
    payload = await _read_payload(request)
    username = _parse_required_text(payload, "username", min_len=3)
    password = _parse_required_text(payload, "password", min_len=4, strip=False)
    full_name = _parse_required_text(payload, "full_name", min_len=2)
    email = _parse_optional_text(payload, "email")

    if _smtp_enabled() and not email:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="email is required when SMTP delivery is enabled.",
        )

    pwd_hash = hash_password(password)
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT user_id FROM users WHERE username = %s;", (username,))
            if cur.fetchone():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Username '{username}' is already registered.",
                )

            district_id = _resolve_district_for_user(cur, payload)
            # Role is strictly forced to 'donor' regardless of payload input
            cur.execute(
                """
                INSERT INTO users (username, full_name, password_hash, role, district_id, active)
                VALUES (%s, %s, %s, 'donor', %s, FALSE)
                RETURNING user_id, username, full_name, role, district_id, active, created_at;
                """,
                (username, full_name, pwd_hash, district_id),
            )
            created_user = dict(cur.fetchone())
            demo_otp, delivery = _issue_otp_token(
                cur,
                int(created_user["user_id"]),
                created_user["username"],
                "donor_register",
                email,
            )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{username}' is already registered.",
        )
    finally:
        conn.close()

    body: Dict[str, Any] = {
        "status": "ok",
        "message": (
            "Donor registered. Verify the OTP sent to your email."
            if delivery == "smtp"
            else "Donor registered. Use demo OTP to verify account."
        ),
        "user": created_user,
        "delivery": delivery,
        "expires_in_minutes": config.OTP_EXPIRY_MINUTES,
    }
    if demo_otp is not None:
        body["otp"] = demo_otp

    return JSONResponse(status_code=status.HTTP_201_CREATED, content=jsonable_encoder(body))


@router.post("/auth/verify-otp")
async def verify_otp(request: Request):
    """Verify a 6-digit OTP for donor registration (or login) and activate the account."""
    payload = await _read_payload(request)
    otp_code = _parse_optional_text(payload, "otp_code") or _parse_optional_text(payload, "otp")
    if not otp_code:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="otp_code is required.")

    raw_purpose = _parse_optional_text(payload, "purpose")
    if raw_purpose is not None:
        if raw_purpose == "invite":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Use /auth/accept-invite to verify invite OTP and set password.",
            )
        if raw_purpose not in ("donor_register", "login"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="purpose must be 'donor_register' or 'login'.",
            )
        purposes: tuple[str, ...] = (raw_purpose,)
    else:
        purposes = ("donor_register", "login")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            user_row = _lookup_user_for_otp(cur, payload)
            _verify_and_consume_otp(conn, cur, int(user_row["user_id"]), otp_code, purposes)
            cur.execute(
                """
                UPDATE users
                SET active = TRUE
                WHERE user_id = %s
                RETURNING user_id, username, full_name, role, district_id, active;
                """,
                (user_row["user_id"],),
            )
            verified_user = dict(cur.fetchone())
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    return JSONResponse(
        content=jsonable_encoder(
            {
                "status": "ok",
                "message": "OTP verified successfully.",
                "user": verified_user,
            }
        )
    )


@router.get("/login", response_class=HTMLResponse)
def login_page(
    request: Request,
    next: Optional[str] = Query(None),
    expired: Optional[str] = Query(None),
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """Render the phone-first sign-in page with sanitized local `next` path."""
    safe_next = sanitize_local_next_path(next or "")
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "request": request,
            "current_user": current_user,
            "user": current_user,
            "next_url": safe_next,
            "session_expired": expired == "1",
        },
    )


@router.get("/auth/accept-invite", response_class=HTMLResponse)
def accept_invite_page(
    request: Request,
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """Render the official invite activation page (no OTP or password in template context)."""
    return templates.TemplateResponse(
        request=request,
        name="accept_invite.html",
        context={
            "request": request,
            "current_user": current_user,
            "user": current_user,
            "otp_expiry_minutes": config.OTP_EXPIRY_MINUTES,
        },
    )


@router.get("/auth/register-donor", response_class=HTMLResponse)
def register_donor_page(
    request: Request,
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """Render the two-step donor self-registration page with optional Kerala districts dropdown."""
    districts: list[Dict[str, Any]] = []
    try:
        conn = get_conn()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT district_id, name FROM districts ORDER BY name ASC;")
                districts = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()
    except Exception:
        districts = []

    return templates.TemplateResponse(
        request=request,
        name="register_donor.html",
        context={
            "request": request,
            "current_user": current_user,
            "user": current_user,
            "districts": districts,
            "smtp_enabled": _smtp_enabled(),
            "otp_expiry_minutes": config.OTP_EXPIRY_MINUTES,
        },
    )


