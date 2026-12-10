"""
auth_router.py (Owner: Member A)
================================
Phase 2 Day 1 admin routes for disaster lifecycle and temporary per-disaster assignments:
  - GET  /admin/disasters
  - POST /admin/disasters
  - POST /admin/disasters/{disaster_id}/activate
  - POST /admin/disasters/{disaster_id}/close
  - GET/POST /admin/camp-hub-assign
  - GET/POST /admin/assign-officer
  - GET/POST /admin/assign-hub-coordinator
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
import psycopg2
import psycopg2.extras

from database import get_conn
from deps import get_active_disaster_id, require_role

router = APIRouter(tags=["admin-auth"])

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
