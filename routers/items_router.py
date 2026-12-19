"""
Item Catalog router – GET /items (HTML and JSON).

Data source: reads seed/seed_items.csv through get_items().
When the database exists, only get_items() needs to change.
"""

import csv
import os
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from deps import get_current_user, require_role

router = APIRouter()

# Resolve paths relative to the project root (one level up from routers/)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CSV_PATH = _PROJECT_ROOT / "seed" / "seed_items.csv"

templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))

# ── Group ordering and display names ─────────────────────────────────────

CORE_GROUP_CODES = ["FW", "CB", "SH", "MF", "KU", "SU"]
EXTENDED_GROUP_CODES = ["SG", "CA", "SS", "WI", "PR", "LV", "RC", "TL"]
ALL_GROUP_CODES = CORE_GROUP_CODES + EXTENDED_GROUP_CODES

GROUP_FULL_NAMES = {
    "FW": "Food & Water",
    "CB": "Clothing & Bedding",
    "SH": "Sanitation & Hygiene",
    "MF": "Medical / First Aid",
    "KU": "Kitchen & Utensils",
    "SU": "Shelter & Utility",
    "SG": "Special Groups",
    "CA": "Communication & Administration",
    "SS": "Safety & Security",
    "WI": "Waste & WASH Infrastructure",
    "PR": "Psychosocial & Recreation",
    "LV": "Livestock & Pets",
    "RC": "Recovery & Cleaning",
    "TL": "Transport & Logistics",
}


# ── Data access ──────────────────────────────────────────────────────────

def _parse_bool(value: str) -> bool:
    """Accept yes/no/true/false in any capitalisation → Python bool."""
    return value.strip().lower() in ("yes", "true")


def get_items() -> list[dict]:
    """
    Read active items from PostgreSQL (items JOIN item_groups), falling back to
    seed/seed_items.csv if the database is unavailable or unseeded.
    """
    try:
        from database import get_conn
        import psycopg2.extras
        conn = get_conn()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT i.item_id, i.item_code, i.name, i.group_code,
                           ig.kind AS group_kind, ig.name AS group_name,
                           i.unit, i.item_type, i.perishable,
                           i.requires_approval, i.emergency_eligible,
                           COALESCE(i.notes, '') AS notes
                    FROM items i
                    JOIN item_groups ig ON i.group_code = ig.group_code
                    WHERE i.active = TRUE
                    ORDER BY i.item_id ASC;
                    """
                )
                rows = [dict(r) for r in cur.fetchall()]
                if rows:
                    for r in rows:
                        r["emergency_eligible"] = bool(r.get("emergency_eligible"))
                    return rows
        finally:
            conn.close()
    except Exception:
        pass

    items: list[dict] = []
    with open(_CSV_PATH, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            # Skip blank trailing rows
            if not row.get("item_code", "").strip():
                continue
            row["emergency_eligible"] = _parse_bool(row.get("emergency_eligible", "no"))
            items.append(row)
    return items


# ── Helpers ──────────────────────────────────────────────────────────────

def _group_order_key(item: dict) -> int:
    """Return a sort key so core groups come first, then extended, in the
    canonical order defined by ALL_GROUP_CODES."""
    code = item.get("group_code", "")
    try:
        return ALL_GROUP_CODES.index(code)
    except ValueError:
        return len(ALL_GROUP_CODES)  # unknown codes go last


def _group_items(items: list[dict]) -> OrderedDict:
    """Group items by group_code, preserving canonical ordering."""
    sorted_items = sorted(items, key=_group_order_key)
    grouped: OrderedDict[str, list[dict]] = OrderedDict()
    for item in sorted_items:
        code = item["group_code"]
        grouped.setdefault(code, []).append(item)
    return grouped


# ── Route ────────────────────────────────────────────────────────────────

# admin add/edit comes after the database and login exist


@router.get("/items", response_class=HTMLResponse)
async def list_items(
    request: Request,
    group_code: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    group_kind: Optional[str] = Query(None),
    emergency_only: Optional[str] = Query(None),
    format: Optional[str] = Query(None),
):
    """
    Show the item catalog.

    Filters (all optional, via query string):
        group_code / category  – e.g. FW, CB  (category is an alias)
        group_kind             – "core" or "extended"
        emergency_only         – "true" to show only emergency-eligible items

    Add ?format=json to get the filtered result as JSON instead of HTML.
    """
    items = get_items()

    # ── Apply filters ────────────────────────────────────────────────
    effective_group = group_code or category
    if effective_group:
        gc = effective_group.upper()
        items = [i for i in items if i["group_code"] == gc]

    if group_kind:
        gk = group_kind.lower()
        items = [i for i in items if i.get("group_kind", "").lower() == gk]

    if emergency_only and emergency_only.lower() in ("true", "yes", "1"):
        items = [i for i in items if i["emergency_eligible"] is True]

    # ── JSON response ────────────────────────────────────────────────
    if format and format.lower() == "json":
        return JSONResponse(content=items)

    # ── Prepare template context ─────────────────────────────────────
    grouped = _group_items(items)

    total = len(items)
    emergency_count = sum(1 for i in items if i["emergency_eligible"] is True)
    approval_count = sum(
        1 for i in items if i.get("requires_approval", "").lower() in ("yes", "true")
    )

    user = get_current_user(request)

    return templates.TemplateResponse(
        request=request,
        name="items.html",
        context={
            "user": user,
            "grouped": grouped,
            "total": total,
            "emergency_count": emergency_count,
            "approval_count": approval_count,
            "group_names": GROUP_FULL_NAMES,
            "core_codes": CORE_GROUP_CODES,
            "extended_codes": EXTENDED_GROUP_CODES,
            "all_codes": ALL_GROUP_CODES,
            # Echo current filter values back to the form
            "sel_group": effective_group or "",
            "sel_kind": group_kind or "",
            "sel_emergency": emergency_only or "",
        },
    )


@router.post("/items")
async def create_item(
    request: Request,
    item_code: str = Form(...),
    name: str = Form(...),
    group_code: str = Form(...),
    unit: str = Form(...),
    item_type: str = Form("Consumable"),
    perishable: str = Form("No"),
    requires_approval: str = Form("No"),
    emergency_eligible: bool = Form(False),
    notes: Optional[str] = Form(None),
    user: dict = Depends(require_role("admin")),
):
    """Create a catalog item in PostgreSQL (admin only)."""
    from database import get_conn
    clean_code = item_code.strip().upper()
    clean_name = name.strip()
    clean_group = group_code.strip().upper()
    clean_unit = unit.strip()
    if not clean_code or not clean_name or not clean_unit:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="item_code, name, and unit are required.")
    if clean_group not in ALL_GROUP_CODES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Invalid group_code '{clean_group}'.")

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO items (
                    item_code, name, group_code, unit, item_type,
                    perishable, requires_approval, emergency_eligible, notes, active
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                RETURNING item_id;
                """,
                (clean_code, clean_name, clean_group, clean_unit, item_type, perishable, requires_approval, emergency_eligible, notes),
            )
            item_id = cur.fetchone()[0]
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to create item: {exc}")
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(status_code=status.HTTP_201_CREATED, content={"item_id": item_id, "item_code": clean_code})
    return RedirectResponse(url="/items", status_code=status.HTTP_303_SEE_OTHER)


@router.put("/items/{item_id}")
async def update_item(
    item_id: int,
    request: Request,
    user: dict = Depends(require_role("admin")),
):
    """Update catalog item attributes (admin only)."""
    from database import get_conn
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Request body must be a JSON object.",
        )
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT item_id FROM items WHERE item_id = %s;", (item_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Item #{item_id} not found.")
            allowed = {"name", "unit", "item_type", "perishable", "requires_approval", "emergency_eligible", "notes", "active"}
            updates = [(k, v) for k, v in payload.items() if k in allowed]
            if not updates:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid fields supplied.")
            set_clause = ", ".join(f"{k} = %s" for k, _ in updates)
            vals = [v for _, v in updates] + [item_id]
            cur.execute(f"UPDATE items SET {set_clause} WHERE item_id = %s;", tuple(vals))
        conn.commit()
    finally:
        conn.close()

    return JSONResponse(content={"status": "updated", "item_id": item_id})
