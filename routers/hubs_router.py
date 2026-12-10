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
"""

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


@router.get("/offices")
async def list_offices(
    request: Request,
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """List all registered permanent government offices."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)
            cur.execute(
                """
                SELECT o.office_id, o.name, o.office_type, d.name AS district, o.address,
                       o.latitude, o.longitude, o.active, o.created_at,
                       dh.hub_id AS active_hub_id, dh.status AS hub_status
                FROM offices o
                JOIN districts d ON o.district_id = d.district_id
                LEFT JOIN disaster_hubs dh
                  ON o.office_id = dh.office_id AND dh.disaster_id = %s
                ORDER BY o.office_id ASC;
                """,
                (disaster_id,),
            )
            offices = _serialize_rows(cur.fetchall())
    finally:
        conn.close()

    if format == "json" or "application/json" in request.headers.get("accept", ""):
        return JSONResponse(content=jsonable_encoder(offices))

    return JSONResponse(content=jsonable_encoder({"disaster_id": disaster_id, "offices": offices}))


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
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """List disaster-activated relief distribution hubs joined to permanent offices."""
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
                       COALESCE(SUM(s.qty_available), 0) AS total_units_available
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                LEFT JOIN stock s ON dh.hub_id = s.hub_id AND s.qty_available > 0
                WHERE dh.disaster_id = %s
                GROUP BY dh.hub_id, dh.disaster_id, dh.office_id, dh.status,
                         dh.activated_at, dh.closed_at, o.name, o.office_type,
                         d.name, o.address, o.latitude, o.longitude
                ORDER BY dh.hub_id ASC;
                """,
                (disaster_id,),
            )
            serialized_hubs = _serialize_rows(cur.fetchall())
    finally:
        conn.close()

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
