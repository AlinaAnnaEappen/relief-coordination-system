"""
hubs_router.py (Owner: Member D)
================================
Manages permanent government offices and per-disaster relief hub activations:
  - GET  /offices                : List permanent government offices (admin)
  - POST /offices                : Register any government office (admin)
  - GET  /hubs                   : List disaster-activated hubs (admin, hub_coordinator)
  - POST /hubs                   : Create office + activate as hub for active disaster (admin)
  - POST /hubs/activate          : Activate an existing government office as a hub (admin)
  - POST /hubs/{hub_id}/deactivate : Deactivate a hub in the active disaster (admin)
  - GET  /hubs/{hub_id}          : Hub metadata / redirect to inventory
  - GET  /transfers              : Paginated list of disaster hub transfers (admin, hub_coordinator)
  - POST /transfers/suggest      : Suggest rebalancing transfers (admin)
  - POST /transfers/{transfer_id}/approve  : Approve suggested transfer & reserve FEFO batches (admin)
  - POST /transfers/{transfer_id}/dispatch : Mark approved transfer dispatched (source hub_coordinator)
  - POST /transfers/{transfer_id}/confirm  : Confirm receipt of dispatched transfer (dest hub_coordinator)
  - POST /transfers/{transfer_id}/cancel   : Cancel suggested or approved transfer (admin)
"""

import math
from decimal import Decimal
from pathlib import Path
from typing import Optional, Dict, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import require_role, get_active_disaster_id
from engines.transfer_engine import (
    TransferError,
    approve_transfer,
    cancel_transfer,
    confirm_transfer,
    dispatch_transfer,
    suggest_transfers,
)

VALID_TRANSFER_STATUSES = ("suggested", "approved", "dispatched", "completed", "cancelled")

router = APIRouter(tags=["hubs"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))


def _serialize_rows(rows) -> list[dict]:
    out = []
    for row in rows:
        item = dict(row)
        for k, v in item.items():
            if isinstance(v, Decimal):
                item[k] = float(v)
        out.append(item)
    return out


def _extract_total_count(
    cur,
    rows: list[dict],
    page: int,
    fallback_count_sql: str,
    fallback_params: tuple = (),
) -> int:
    """Read window-function total_count (stripping it from rows) or count when page > 1 is empty."""
    if rows:
        raw_total = rows[0].get("total_count")
        total_count = int(raw_total) if raw_total is not None else len(rows)
        for row in rows:
            row.pop("total_count", None)
        return total_count
    if page > 1:
        cur.execute(fallback_count_sql, fallback_params)
        count_row = cur.fetchone()
        return int(count_row["total_count"]) if count_row else 0
    return 0


@router.get("/offices", response_class=HTMLResponse)
async def list_offices(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """List permanent government offices as HTML (browser) or paginated JSON."""
    per_page = min(per_page, 50)
    offset = (page - 1) * per_page

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)
            cur.execute(
                """
                SELECT o.office_id, o.name, o.office_type, d.name AS district, o.address,
                       o.latitude, o.longitude, o.active, o.created_at,
                       dh.hub_id AS active_hub_id, dh.status AS hub_status,
                       COUNT(*) OVER() AS total_count
                FROM offices o
                JOIN districts d ON o.district_id = d.district_id
                LEFT JOIN disaster_hubs dh
                  ON o.office_id = dh.office_id AND dh.disaster_id = %s
                ORDER BY o.office_id ASC
                LIMIT %s OFFSET %s;
                """,
                (disaster_id, per_page, offset),
            )
            offices = _serialize_rows(cur.fetchall())
            total_count = _extract_total_count(
                cur,
                offices,
                page,
                "SELECT COUNT(*) AS total_count FROM offices o;",
            )
    finally:
        conn.close()

    total_pages = max(1, math.ceil(total_count / per_page))

    if format == "json" or "application/json" in request.headers.get("accept", "").lower():
        return JSONResponse(
            content=jsonable_encoder(
                {
                    "disaster_id": disaster_id,
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "page": page,
                    "per_page": per_page,
                    "offices": offices,
                }
            )
        )

    return templates.TemplateResponse(
        request=request,
        name="office_list.html",
        context={
            "request": request,
            "offices": offices,
            "user": user,
            "current_user": user,
            "is_admin": user.get("role") == "admin",
            "disaster_id": disaster_id,
            "total_count": total_count,
            "total_pages": total_pages,
            "page": page,
            "per_page": per_page,
        },
    )


@router.post("/offices")
async def create_office(
    request: Request,
    name: str = Form(...),
    district: str = Form(...),
    office_type: str = Form("Government Office"),
    address: Optional[str] = Form(None),
    latitude: float = Form(...),
    longitude: float = Form(...),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Register any government office in the permanent offices catalog (admin only)."""
    cleaned_name = name.strip()
    cleaned_district = district.strip()
    if not cleaned_name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Office name is required.")
    if not (-90.0 <= latitude <= 90.0) or not (-180.0 <= longitude <= 180.0):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid coordinates.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = LOWER(%s);", (cleaned_district,))
            dist_row = cur.fetchone()
            if not dist_row:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown district '{cleaned_district}'.")
            cur.execute(
                """
                INSERT INTO offices (name, office_type, district_id, address, latitude, longitude, active, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE, now())
                RETURNING office_id;
                """,
                (cleaned_name, office_type.strip() or "Government Office", dist_row["district_id"], address, latitude, longitude),
            )
            office_id = cur.fetchone()["office_id"]
        conn.commit()
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(status_code=status.HTTP_201_CREATED, content={"status": "created", "office_id": office_id})
    return RedirectResponse(url="/hubs", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/hubs", response_class=HTMLResponse)
async def list_hubs(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """List disaster-activated relief distribution hubs joined to permanent offices."""
    per_page = min(per_page, 50)
    offset = (page - 1) * per_page

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)
            cur.execute(
                """
                SELECT dh.hub_id, dh.disaster_id, dh.office_id, dh.status,
                       (dh.status = 'active') AS active,
                       dh.activated_at AS created_at, dh.closed_at,
                       o.name, o.office_type, d.name AS district, o.address,
                       o.latitude, o.longitude,
                       COALESCE(COUNT(DISTINCT s.item_id), 0) AS distinct_items_stocked,
                       COALESCE(SUM(s.qty_available), 0) AS total_units_available,
                       (
                           SELECT COUNT(*)
                           FROM camp_hub_assignments cha
                           WHERE cha.disaster_id = dh.disaster_id
                             AND cha.hub_id = dh.hub_id
                             AND cha.assigned_to IS NULL
                       ) AS assigned_camps_count,
                       (
                           SELECT STRING_AGG(u.full_name, ', ' ORDER BY u.full_name)
                           FROM hub_coordinator_assignments hca
                           JOIN users u ON hca.user_id = u.user_id
                           WHERE hca.disaster_id = dh.disaster_id
                             AND hca.hub_id = dh.hub_id
                             AND hca.assigned_to IS NULL
                       ) AS coordinators,
                       COUNT(*) OVER() AS total_count
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                LEFT JOIN stock s ON dh.hub_id = s.hub_id AND s.qty_available > 0
                WHERE dh.disaster_id = %s
                GROUP BY dh.hub_id, dh.disaster_id, dh.office_id, dh.status,
                         dh.activated_at, dh.closed_at, o.name, o.office_type,
                         d.name, o.address, o.latitude, o.longitude
                ORDER BY dh.hub_id ASC
                LIMIT %s OFFSET %s;
                """,
                (disaster_id, per_page, offset),
            )
            serialized_hubs = _serialize_rows(cur.fetchall())
            total_count = _extract_total_count(
                cur,
                serialized_hubs,
                page,
                "SELECT COUNT(*) AS total_count FROM disaster_hubs dh WHERE dh.disaster_id = %s;",
                (disaster_id,),
            )
    finally:
        conn.close()

    total_pages = max(1, math.ceil(total_count / per_page))

    if format == "json":
        return JSONResponse(content=jsonable_encoder(serialized_hubs))

    return templates.TemplateResponse(
        request=request,
        name="hub_list.html",
        context={
            "request": request,
            "hubs": serialized_hubs,
            "user": user,
            "current_user": user,
            "is_admin": user.get("role") == "admin",
            "user_hub_id": user.get("hub_id"),
            "disaster_id": disaster_id,
            "total_count": total_count,
            "total_pages": total_pages,
            "page": page,
            "per_page": per_page,
        },
    )


@router.post("/hubs/activate")
async def activate_office_as_hub(
    request: Request,
    office_id: int = Form(...),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Activate an existing government office as a relief hub for the active disaster."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)
            cur.execute("SELECT office_id FROM offices WHERE office_id = %s;", (office_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Office #{office_id} not found.")
            cur.execute(
                """
                INSERT INTO disaster_hubs (disaster_id, office_id, status, activated_at, closed_at)
                VALUES (%s, %s, 'active', now(), NULL)
                ON CONFLICT (disaster_id, office_id)
                DO UPDATE SET status = 'active', closed_at = NULL
                RETURNING hub_id;
                """,
                (disaster_id, office_id),
            )
            hub_id = cur.fetchone()["hub_id"]
        conn.commit()
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(content={"status": "active", "hub_id": hub_id, "office_id": office_id, "disaster_id": disaster_id})
    return RedirectResponse(url="/hubs", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/hubs/{hub_id}/deactivate")
async def deactivate_hub(
    hub_id: int,
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Close/deactivate a hub in the active disaster."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)
            cur.execute(
                """
                UPDATE disaster_hubs
                SET status = 'closed', closed_at = now()
                WHERE hub_id = %s AND disaster_id = %s
                RETURNING hub_id;
                """,
                (hub_id, disaster_id),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Hub #{hub_id} not found in active disaster.")
        conn.commit()
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(content={"status": "closed", "hub_id": hub_id})
    return RedirectResponse(url="/hubs", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/hubs", response_class=HTMLResponse)
async def create_hub(
    request: Request,
    name: str = Form(...),
    district: str = Form(...),
    address: Optional[str] = Form(None),
    latitude: float = Form(...),
    longitude: float = Form(...),
    active: bool = Form(True),
    office_type: str = Form("Government Supply Depot"),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Register a permanent office and activate it as a hub in the active disaster (admin only)."""
    errors = []
    cleaned_name = name.strip()
    cleaned_district = district.strip()
    cleaned_address = address.strip() if address else None

    if not cleaned_name:
        errors.append("Hub name is required.")
    if not cleaned_district:
        errors.append("District is required.")
    if not (-90.0 <= latitude <= 90.0):
        errors.append("Latitude must be between -90.0 and 90.0 degrees.")
    if not (-180.0 <= longitude <= 180.0):
        errors.append("Longitude must be between -180.0 and 180.0 degrees.")

    if errors:
        return templates.TemplateResponse(
            request=request,
            name="hub_list.html",
            context={
                "request": request,
                "hubs": [],
                "user": user,
                "current_user": user,
                "is_admin": True,
                "errors": errors,
                "form_data": {
                    "name": name,
                    "district": district,
                    "address": address,
                    "latitude": latitude,
                    "longitude": longitude,
                    "active": active,
                },
            },
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            disaster_id = get_active_disaster_id(cur)
            cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = LOWER(%s);", (cleaned_district,))
            dist_row = cur.fetchone()
            if not dist_row:
                conn.rollback()
                return templates.TemplateResponse(
                    request=request,
                    name="hub_list.html",
                    context={
                        "request": request,
                        "hubs": [],
                        "user": user,
                        "current_user": user,
                        "is_admin": True,
                        "errors": [f"Unknown district '{cleaned_district}'. Please select a valid Kerala district."],
                        "form_data": {
                            "name": name,
                            "district": district,
                            "address": address,
                            "latitude": latitude,
                            "longitude": longitude,
                            "active": active,
                        },
                    },
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

            cur.execute(
                """
                INSERT INTO offices (name, office_type, district_id, address, latitude, longitude, active, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE, now())
                RETURNING office_id;
                """,
                (cleaned_name, office_type.strip() or "Government Supply Depot", dist_row[0], cleaned_address, latitude, longitude),
            )
            office_id = cur.fetchone()[0]

            hub_status = "active" if active else "closed"
            cur.execute(
                """
                INSERT INTO disaster_hubs (disaster_id, office_id, status, activated_at)
                VALUES (%s, %s, %s, now())
                RETURNING hub_id;
                """,
                (disaster_id, office_id, hub_status),
            )
            hub_id = cur.fetchone()[0]
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Database error while creating hub: {exc}")
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content={"status": "created", "hub_id": hub_id, "office_id": office_id, "name": cleaned_name},
        )

    return RedirectResponse(url="/hubs", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/hubs/{hub_id}")
async def get_hub_details(
    hub_id: int,
    request: Request,
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """Returns single disaster hub metadata (joined to its permanent office) or redirects to /stock."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT dh.hub_id, dh.disaster_id, dh.office_id, dh.status,
                       (dh.status = 'active') AS active,
                       dh.activated_at AS created_at,
                       o.name, o.office_type, d.name AS district, o.address,
                       o.latitude, o.longitude
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                WHERE dh.hub_id = %s;
                """,
                (hub_id,),
            )
            hub = cur.fetchone()
    finally:
        conn.close()

    if not hub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Hub #{hub_id} not found.")

    item = _serialize_rows([hub])[0]
    if format == "json":
        return JSONResponse(content=jsonable_encoder(item))

    return RedirectResponse(url=f"/stock?hub_id={hub_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/transfers/suggest")
async def suggest_hub_transfers(
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Compute surplus-to-deficit hub transfer suggestions for the active disaster (admin only)."""
    conn = get_conn()
    try:
        created = suggest_transfers(conn, disaster_id=None)
        return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(created))
    except TransferError as err:
        raise HTTPException(status_code=err.code, detail=err.message)
    finally:
        conn.close()


def _compute_transfer_allowed_actions(
    row: Dict[str, Any],
    user_role: Optional[str],
    user_hub_id: Optional[int],
) -> list[str]:
    """Return UI action names permitted for the viewer on a transfer row."""
    status_val = row.get("status")
    actions: list[str] = []

    if user_role == "admin":
        if status_val == "suggested":
            actions.append("approve")
        if status_val in ("suggested", "approved"):
            actions.append("cancel")
        return actions

    if user_role == "hub_coordinator":
        if user_hub_id is None:
            return actions
        if status_val == "approved" and row.get("from_hub_id") == user_hub_id:
            actions.append("dispatch")
        if status_val == "dispatched" and row.get("to_hub_id") == user_hub_id:
            actions.append("confirm")
        return actions

    return actions


@router.get("/transfers")
async def list_transfers(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=50),
    status_filter: Optional[str] = Query(None, alias="status"),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """
    Paginated list of hub-to-hub transfers for the active disaster (admin, hub_coordinator).

    Returns a JSON object (both by default and when ``?format=json`` is set) with shape:
    ``{disaster_id, total_count, total_pages, page, per_page, status, user_role, user_hub_id, transfers}``.
    ``total_pages`` is ``max(1, ceil(total_count / per_page))``, and each transfer row includes
    ``allowed_actions`` computed from the row values and viewer role/hub.
    """
    if status_filter is not None and status_filter not in VALID_TRANSFER_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid transfer status '{status_filter}'. Allowed: {', '.join(VALID_TRANSFER_STATUSES)}.",
        )

    role = user.get("role")
    user_hub_id = user.get("hub_id")
    if role == "hub_coordinator" and user_hub_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Hub coordinator account is not currently assigned to an active hub.",
        )

    offset = (page - 1) * per_page
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)
            base_params: list[Any] = [disaster_id]
            status_clause = ""
            if status_filter is not None:
                status_clause = "AND ht.status = %s"
                base_params.append(status_filter)

            hub_clause = ""
            if role == "hub_coordinator":
                hub_clause = "AND (ht.from_hub_id = %s OR ht.to_hub_id = %s)"
                base_params.extend([int(user_hub_id), int(user_hub_id)])

            cur.execute(
                f"""
                SELECT COUNT(*) AS total_count
                FROM hub_transfers ht
                WHERE ht.disaster_id = %s
                  {status_clause}
                  {hub_clause};
                """,
                tuple(base_params),
            )
            count_row = cur.fetchone()
            total_count = int(count_row["total_count"]) if count_row else 0
            total_pages = max(1, math.ceil(total_count / per_page))

            query_params = list(base_params) + [per_page, offset]
            cur.execute(
                f"""
                SELECT ht.transfer_id, ht.disaster_id, ht.from_hub_id, ht.to_hub_id,
                       ht.item_id, ht.qty, ht.status, ht.reason,
                       ht.suggested_at, ht.approved_by, ht.approved_at,
                       ht.dispatched_by, ht.dispatched_at, ht.completed_by, ht.completed_at,
                       fo.name AS from_hub_name,
                       t_o.name AS to_hub_name,
                       i.item_code, i.name AS item_name, i.unit
                FROM hub_transfers ht
                JOIN disaster_hubs fh ON ht.from_hub_id = fh.hub_id
                JOIN offices fo ON fh.office_id = fo.office_id
                JOIN disaster_hubs th ON ht.to_hub_id = th.hub_id
                JOIN offices t_o ON th.office_id = t_o.office_id
                JOIN items i ON ht.item_id = i.item_id
                WHERE ht.disaster_id = %s
                  {status_clause}
                  {hub_clause}
                ORDER BY ht.suggested_at DESC, ht.transfer_id DESC
                LIMIT %s OFFSET %s;
                """,
                tuple(query_params),
            )
            transfers = _serialize_rows(cur.fetchall())
            for row in transfers:
                row["allowed_actions"] = _compute_transfer_allowed_actions(row, role, user_hub_id)
    finally:
        conn.close()

    payload = {
        "disaster_id": disaster_id,
        "total_count": total_count,
        "total_pages": total_pages,
        "page": page,
        "per_page": per_page,
        "status": status_filter,
        "user_role": role,
        "user_hub_id": user_hub_id,
        "transfers": transfers,
    }
    return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(payload))


@router.post("/transfers/{transfer_id}/dispatch")
async def dispatch_hub_transfer(
    transfer_id: int,
    user: Dict[str, Any] = Depends(require_role("hub_coordinator")),
):
    """Mark an approved transfer as dispatched (source hub coordinator only)."""
    conn = get_conn()
    try:
        updated = dispatch_transfer(
            conn,
            transfer_id=transfer_id,
            user_id=user.get("user_id"),
            actor_hub_id=user.get("hub_id"),
            actor_role=user.get("role"),
            disaster_id=None,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(updated))
    except TransferError as err:
        raise HTTPException(status_code=err.code, detail=err.message)
    finally:
        conn.close()


@router.post("/transfers/{transfer_id}/confirm")
async def confirm_hub_transfer(
    transfer_id: int,
    user: Dict[str, Any] = Depends(require_role("hub_coordinator")),
):
    """Confirm receipt of a dispatched transfer at the destination hub (destination hub coordinator only)."""
    conn = get_conn()
    try:
        updated = confirm_transfer(
            conn,
            transfer_id=transfer_id,
            user_id=user.get("user_id"),
            actor_hub_id=user.get("hub_id"),
            actor_role=user.get("role"),
            disaster_id=None,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(updated))
    except TransferError as err:
        raise HTTPException(status_code=err.code, detail=err.message)
    finally:
        conn.close()


@router.post("/transfers/{transfer_id}/approve")
async def approve_hub_transfer(
    transfer_id: int,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Approve a suggested transfer and reserve source FEFO stock batches (admin only)."""
    conn = get_conn()
    try:
        updated = approve_transfer(
            conn,
            transfer_id=transfer_id,
            user_id=user.get("user_id"),
            actor_role=user.get("role"),
            disaster_id=None,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(updated))
    except TransferError as err:
        raise HTTPException(status_code=err.code, detail=err.message)
    finally:
        conn.close()


@router.post("/transfers/{transfer_id}/cancel")
async def cancel_hub_transfer(
    transfer_id: int,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Cancel a suggested or approved transfer, restoring reserved batches if approved (admin only)."""
    conn = get_conn()
    try:
        updated = cancel_transfer(
            conn,
            transfer_id=transfer_id,
            user_id=user.get("user_id"),
            actor_role=user.get("role"),
            disaster_id=None,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(updated))
    except TransferError as err:
        raise HTTPException(status_code=err.code, detail=err.message)
    finally:
        conn.close()

