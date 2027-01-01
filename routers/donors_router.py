"""
donors_router.py (Owner: Member A)
==================================
Phase 2 Day 3 Donors & Admin Donations backend routes:
  - expire_stale_pledges(cur, disaster_id)
  - GET  /donor/requirements
  - POST /donations
  - GET  /donor/history
  - GET  /admin/donations
  - POST /admin/donations/expire-stale
"""

from datetime import date, datetime, timedelta
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
import psycopg2
import psycopg2.extras

import config
from database import get_conn
from deps import get_active_disaster_id, require_role

router = APIRouter(tags=["donors"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))

_ACTIVE_PLEDGE_STATUSES = ("pledged", "hub_assigned")
_REQUIREMENTS_TABS = ("camps", "hubs")
_HISTORY_FILTER_SQL: Dict[str, Optional[str]] = {
    "all": None,
    "active": "d.status IN ('pledged', 'hub_assigned')",
    "pledged": "d.status = 'pledged'",
    "hub_assigned": "d.status = 'hub_assigned'",
    "received": "d.status = 'received'",
    "expired": "d.status = 'expired'",
    "cancelled": "d.status = 'cancelled'",
    "rejected": "d.status = 'rejected'",
    "expired_cancelled": "d.status IN ('expired', 'cancelled')",
}
_ADMIN_DONATION_STATUS_SQL: Dict[str, Optional[str]] = {
    "all": None,
    "pledged": "d.status = 'pledged'",
    "hub_assigned": "d.status = 'hub_assigned'",
    "offered": "d.status = 'offered'",
    "received": "d.status = 'received'",
    "expired": "d.status = 'expired'",
    "cancelled": "d.status = 'cancelled'",
    "rejected": "d.status = 'rejected'",
}


def _wants_html_response(request: Request) -> bool:
    """Return True when the client explicitly prefers HTML over JSON."""
    if request.query_params.get("format") == "json":
        return False
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        return False
    accept = request.headers.get("accept", "").lower()
    return "text/html" in accept and "application/json" not in accept


def _fetch_active_disaster(cur) -> Optional[Dict[str, Any]]:
    cur.execute(
        """
        SELECT disaster_id, name, disaster_type, status
        FROM disasters
        WHERE status = 'active'
        ORDER BY disaster_id DESC
        LIMIT 1;
        """
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _fetch_districts(cur) -> List[Dict[str, Any]]:
    cur.execute("SELECT district_id, name FROM districts ORDER BY name ASC;")
    return [dict(r) for r in cur.fetchall()]


def expire_stale_pledges(cur, disaster_id: int) -> int:
    """
    Mark unreceived pledges past their expires_at deadline as 'expired'
    so unmet camp needs are released back to other donors.
    """
    cur.execute(
        """
        UPDATE donations
        SET status = 'expired'
        WHERE disaster_id = %s
          AND status = ANY(%s)
          AND expires_at IS NOT NULL
          AND expires_at <= now();
        """,
        (disaster_id, list(_ACTIVE_PLEDGE_STATUSES)),
    )
    return int(cur.rowcount or 0)


def _resolve_target_disaster_id(cur, explicit_disaster_id: Optional[int]) -> int:
    if explicit_disaster_id is None:
        return get_active_disaster_id(cur)
    cur.execute("SELECT disaster_id FROM disasters WHERE disaster_id = %s;", (explicit_disaster_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Disaster #{explicit_disaster_id} not found.")
    return explicit_disaster_id


async def _parse_donation_payload(request: Request) -> Dict[str, Any]:
    """Parse JSON or Form payload for POST /donations into a normalized dict."""
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
        if not isinstance(body, dict):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="JSON body must be an object.")
        return body

    form = await request.form()
    item_ids = form.getlist("item_id")
    qtys = form.getlist("qty")
    expiry_dates = form.getlist("expiry_date")
    req_item_ids = form.getlist("request_item_id")

    data: Dict[str, Any] = {k: v for k, v in form.items() if k not in ("item_id", "qty", "expiry_date", "request_item_id")}
    if len(item_ids) > 1 or len(qtys) > 1:
        items: List[Dict[str, Any]] = []
        for idx, iid in enumerate(item_ids):
            qty_val = qtys[idx] if idx < len(qtys) else None
            exp_val = expiry_dates[idx] if idx < len(expiry_dates) else None
            ri_val = req_item_ids[idx] if idx < len(req_item_ids) else None
            if str(iid).strip() == "" and str(qty_val or "").strip() == "":
                continue
            items.append(
                {
                    "item_id": iid,
                    "qty": qty_val,
                    "expiry_date": exp_val,
                    "request_item_id": ri_val,
                }
            )
        data["items"] = items
    else:
        if item_ids:
            data["item_id"] = item_ids[0]
        if qtys:
            data["qty"] = qtys[0]
        if expiry_dates:
            data["expiry_date"] = expiry_dates[0]
        if req_item_ids:
            data["request_item_id"] = req_item_ids[0]
    return data


def _parse_positive_int(raw: Any, field: str) -> int:
    if raw is None or str(raw).strip() == "":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} is required.")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be a valid integer.")
    if val <= 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be greater than 0.")
    return val


def _parse_optional_positive_int(raw: Any, field: str) -> Optional[int]:
    if raw is None or str(raw).strip() == "":
        return None
    return _parse_positive_int(raw, field)


def _parse_optional_date(raw: Any, field: str) -> Optional[date]:
    if raw is None or str(raw).strip() == "":
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field} must be a valid ISO date (YYYY-MM-DD).",
        )


def _normalize_line_items(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract and validate line items list from either `items` array or flat fields."""
    raw_items = payload.get("items")
    if raw_items is None:
        if payload.get("item_id") is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="At least one donation item is required.",
            )
        raw_items = [
            {
                "item_id": payload.get("item_id"),
                "qty": payload.get("qty"),
                "expiry_date": payload.get("expiry_date"),
                "request_item_id": payload.get("request_item_id"),
            }
        ]
    elif not isinstance(raw_items, list) or len(raw_items) == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Donation must include at least one item.",
        )

    normalized: List[Dict[str, Any]] = []
    seen_item_ids: set[int] = set()
    for entry in raw_items:
        if not isinstance(entry, dict):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Each item must be an object.")
        item_id = _parse_positive_int(entry.get("item_id"), "item_id")
        qty = _parse_positive_int(entry.get("qty"), "qty")
        if item_id in seen_item_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate item #{item_id} in donation submission.",
            )
        seen_item_ids.add(item_id)
        normalized.append(
            {
                "item_id": item_id,
                "qty": qty,
                "expiry_date": _parse_optional_date(entry.get("expiry_date"), "expiry_date"),
                "request_item_id": _parse_optional_positive_int(entry.get("request_item_id"), "request_item_id"),
            }
        )
    return normalized


def _resolve_destination(payload: Dict[str, Any]) -> tuple[str, Optional[int], Optional[int]]:
    """Validate single-destination rule: either an open camp XOR an active hub."""
    camp_id = _parse_optional_positive_int(
        payload.get("assigned_camp_id") if payload.get("assigned_camp_id") is not None else payload.get("camp_id"),
        "camp_id",
    )
    hub_id = _parse_optional_positive_int(
        payload.get("assigned_hub_id") if payload.get("assigned_hub_id") is not None else payload.get("hub_id"),
        "hub_id",
    )
    raw_dest = payload.get("destination_type")
    dest_type = str(raw_dest).strip().lower() if raw_dest is not None and str(raw_dest).strip() != "" else None

    if dest_type is not None and dest_type not in ("camp", "hub"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="destination_type must be 'camp' or 'hub'.",
        )

    if camp_id is not None and hub_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Specify either camp_id or hub_id, not both.",
        )

    if dest_type is None:
        if camp_id is not None:
            dest_type = "camp"
        elif hub_id is not None:
            dest_type = "hub"
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="destination_type ('camp' or 'hub') and target camp_id/hub_id are required.",
            )

    if dest_type == "camp":
        if camp_id is None or hub_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Camp donations require camp_id and must not specify hub_id.",
            )
        return "camp", camp_id, None

    if hub_id is None or camp_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Hub donations require hub_id and must not specify camp_id.",
        )
    return "hub", None, hub_id


def _validate_target_camp_or_hub(cur, disaster_id: int, dest_type: str, camp_id: Optional[int], hub_id: Optional[int]) -> None:
    """Reject closed/non-open camps and closed/cross-disaster hubs."""
    if dest_type == "camp":
        cur.execute("SELECT camp_id, name FROM camps WHERE camp_id = %s;", (camp_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp #{camp_id} not found.")
        cur.execute(
            """
            SELECT status
            FROM disaster_camps
            WHERE disaster_id = %s AND camp_id = %s;
            """,
            (disaster_id, camp_id),
        )
        dc = cur.fetchone()
        if not dc or dc["status"] != "open":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Camp #{camp_id} is closed in disaster #{disaster_id} and cannot accept donations.",
            )
        return

    cur.execute(
        "SELECT hub_id, disaster_id, status FROM disaster_hubs WHERE hub_id = %s;",
        (hub_id,),
    )
    hub = cur.fetchone()
    if not hub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Hub #{hub_id} not found.")
    if int(hub["disaster_id"]) != int(disaster_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Hub #{hub_id} belongs to disaster #{hub['disaster_id']}, not disaster #{disaster_id}.",
        )
    if hub["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Hub #{hub_id} is not active and cannot accept donations.",
        )


def _validate_catalog_and_perishables(
    cur,
    line_items: List[Dict[str, Any]],
) -> Dict[int, Dict[str, Any]]:
    """Validate active items and perishable SAFE_PERISHABLE_MIN_DAYS expiry."""
    item_ids = [li["item_id"] for li in line_items]
    cur.execute(
        """
        SELECT item_id, name, perishable, active
        FROM items
        WHERE item_id = ANY(%s);
        """,
        (item_ids,),
    )
    catalog = {int(row["item_id"]): dict(row) for row in cur.fetchall()}

    min_expiry = date.today() + timedelta(days=config.SAFE_PERISHABLE_MIN_DAYS)

    for li in line_items:
        item = catalog.get(li["item_id"])
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Item #{li['item_id']} not found.")
        if not item["active"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Item '{item['name']}' is inactive and cannot be donated.",
            )

        if item["perishable"] in ("Yes", "Semi"):
            exp_date = li["expiry_date"]
            if exp_date is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"expiry_date is required for perishable item '{item['name']}'.",
                )
            if exp_date < min_expiry:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        f"Perishable item '{item['name']}' must have expiry_date >= {min_expiry.isoformat()} "
                        f"(at least {config.SAFE_PERISHABLE_MIN_DAYS} days from today)."
                    ),
                )

    return catalog


def _lock_and_validate_camp_pledge(
    cur,
    disaster_id: int,
    camp_id: int,
    line_items: List[Dict[str, Any]],
    catalog: Dict[int, Dict[str, Any]],
) -> None:
    """
    Serialize camp pledges with run_allocation via advisory lock, lock open approved
    request_items in deterministic order, subtract active pledges, and reject
    over-allocation with 409.
    """
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('run_allocation'), %s);", (disaster_id,))

    sorted_items = sorted(line_items, key=lambda li: li["item_id"])
    item_ids = [li["item_id"] for li in sorted_items]

    cur.execute(
        """
        SELECT ri.request_item_id, ri.item_id, ri.qty_requested, ri.qty_allocated,
               r.escalated, r.created_at
        FROM request_items ri
        JOIN requests r ON ri.request_id = r.request_id
        WHERE r.disaster_id = %s
          AND r.camp_id = %s
          AND ri.item_id = ANY(%s)
          AND r.is_draft = FALSE
          AND r.status IN ('pending', 'partially_allocated')
          AND ri.approval_status = 'approved'
          AND (ri.qty_requested - ri.qty_allocated) > 0
        ORDER BY ri.request_item_id ASC
        FOR UPDATE OF ri;
        """,
        (disaster_id, camp_id, item_ids),
    )
    locked_rows = cur.fetchall() or []
    locked_by_item: Dict[int, List[Dict[str, Any]]] = {}
    for row in locked_rows:
        rdict = dict(row)
        locked_by_item.setdefault(int(rdict["item_id"]), []).append(rdict)

    cur.execute(
        """
        SELECT di.item_id, COALESCE(SUM(di.qty), 0) AS pledged_qty
        FROM donation_items di
        JOIN donations d ON di.donation_id = d.donation_id
        WHERE d.disaster_id = %s
          AND d.destination_type = 'camp'
          AND d.assigned_camp_id = %s
          AND d.status IN ('pledged', 'hub_assigned')
          AND (d.expires_at IS NULL OR d.expires_at > now())
          AND di.item_id = ANY(%s)
        GROUP BY di.item_id;
        """,
        (disaster_id, camp_id, item_ids),
    )
    pledged_by_item = {
        int(row["item_id"]): int(row["pledged_qty"] or 0)
        for row in (cur.fetchall() or [])
    }

    for li in sorted_items:
        item_id = li["item_id"]
        item_locked = locked_by_item.get(item_id, [])
        ri_id = li["request_item_id"]

        if ri_id is not None:
            locked_ids = {int(r["request_item_id"]) for r in item_locked}
            if int(ri_id) not in locked_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Request item #{ri_id} is not an open approved request for item #{item_id} at camp #{camp_id}.",
                )
        elif item_locked:
            best = min(
                item_locked,
                key=lambda r: (
                    0 if r.get("escalated") else 1,
                    r.get("created_at") or "",
                    int(r["request_item_id"]),
                ),
            )
            li["request_item_id"] = int(best["request_item_id"])

        if item_locked:
            total_unallocated = sum(
                max(0, int(r["qty_requested"]) - int(r["qty_allocated"]))
                for r in item_locked
            )
            active_pledged = pledged_by_item.get(item_id, 0)
            remaining = max(0, total_unallocated - active_pledged)
            if int(li["qty"]) > remaining:
                item_name = catalog[item_id]["name"]
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Pledge for '{item_name}' ({li['qty']}) exceeds remaining camp need ({remaining}).",
                )


def _validate_items_and_perishables(
    cur,
    disaster_id: int,
    dest_type: str,
    camp_id: Optional[int],
    line_items: List[Dict[str, Any]],
) -> None:
    """Validate active items, perishable SAFE_PERISHABLE_MIN_DAYS expiry, and optional request_item links."""
    catalog = _validate_catalog_and_perishables(cur, line_items)

    if dest_type == "camp" and camp_id is not None:
        _lock_and_validate_camp_pledge(cur, disaster_id, camp_id, line_items, catalog)
        return

    for li in line_items:
        ri_id = li["request_item_id"]
        if ri_id is not None:
            cur.execute(
                """
                SELECT ri.request_item_id, ri.item_id, r.camp_id, r.disaster_id, r.status, r.is_draft
                FROM request_items ri
                JOIN requests r ON ri.request_id = r.request_id
                WHERE ri.request_item_id = %s;
                """,
                (ri_id,),
            )
            ri_row = cur.fetchone()
            if not ri_row:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Request item #{ri_id} not found.")
            if int(ri_row["disaster_id"]) != int(disaster_id):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Request item #{ri_id} belongs to another disaster.",
                )
            if int(ri_row["item_id"]) != li["item_id"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Request item #{ri_id} does not match item #{li['item_id']}.",
                )
            if ri_row["is_draft"] or ri_row["status"] not in ("pending", "partially_allocated"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Request item #{ri_id} is no longer open for pledges.",
                )


def _attach_donation_items(cur, donations: List[Dict[str, Any]]) -> None:
    if not donations:
        return
    donation_ids = [int(d["donation_id"]) for d in donations]
    cur.execute(
        """
        SELECT di.donation_item_id, di.donation_id, di.item_id, di.request_item_id,
               di.qty, di.expiry_date, i.name AS item_name, i.unit, i.perishable
        FROM donation_items di
        JOIN items i ON di.item_id = i.item_id
        WHERE di.donation_id = ANY(%s)
        ORDER BY di.donation_item_id ASC;
        """,
        (donation_ids,),
    )
    by_donation: Dict[int, List[Dict[str, Any]]] = {}
    for row in cur.fetchall():
        by_donation.setdefault(int(row["donation_id"]), []).append(dict(row))
    for don in donations:
        don["items"] = by_donation.get(int(don["donation_id"]), [])


@router.get("/donor/requirements")
def get_donor_requirements(
    request: Request,
    district: Optional[str] = Query(None),
    item: Optional[str] = Query(None),
    emergency_only: bool = Query(False),
    disaster_id: Optional[int] = Query(None),
    tab: str = Query("camps"),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=50),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("donor", "admin")),
):
    """
    Expire stale pledges first, then list priority-ranked open camp unmet needs
    and active disaster hubs (which accept both needed items and surplus stock).
    """
    clean_tab = (tab or "camps").strip().lower()
    if clean_tab not in _REQUIREMENTS_TABS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="tab must be 'camps' or 'hubs'.",
        )
    wants_html = _wants_html_response(request)
    districts: List[Dict[str, Any]] = []
    active_disaster: Optional[Dict[str, Any]] = None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            expired_count = expire_stale_pledges(cur, target_disaster_id)

            camp_clauses = [
                "r.disaster_id = %s",
                "dc.status = 'open'",
                "r.is_draft = FALSE",
                "r.status IN ('pending', 'partially_allocated')",
                "ri.approval_status = 'approved'",
                "(ri.qty_requested - ri.qty_allocated) > 0",
            ]
            camp_params: List[Any] = [target_disaster_id, target_disaster_id, target_disaster_id]

            if district and district.strip():
                camp_clauses.append("LOWER(d.name) = LOWER(%s)")
                camp_params.append(district.strip())
            if item and item.strip():
                camp_clauses.append("(i.name ILIKE %s OR i.item_code ILIKE %s)")
                like_pat = f"%{item.strip()}%"
                camp_params.extend([like_pat, like_pat])
            if emergency_only:
                camp_clauses.append("r.escalated = TRUE")

            camp_where = " AND ".join(camp_clauses)
            cur.execute(
                f"""
                WITH latest_priority AS (
                    SELECT ps.camp_id, ps.rank, ps.score
                    FROM priority_scores ps
                    WHERE ps.run_id = (
                        SELECT pr.run_id
                        FROM priority_runs pr
                        WHERE pr.disaster_id = %s
                        ORDER BY pr.run_at DESC, pr.run_id DESC
                        LIMIT 1
                    )
                ),
                active_camp_pledges AS (
                    SELECT d.assigned_camp_id AS camp_id,
                           di.item_id,
                           COALESCE(SUM(di.qty), 0) AS pledged_qty
                    FROM donations d
                    JOIN donation_items di ON d.donation_id = di.donation_id
                    WHERE d.disaster_id = %s
                      AND d.destination_type = 'camp'
                      AND d.status IN ('pledged', 'hub_assigned')
                      AND (d.expires_at IS NULL OR d.expires_at > now())
                    GROUP BY d.assigned_camp_id, di.item_id
                )
                SELECT r.request_id,
                       ri.request_item_id,
                       c.camp_id,
                       c.name AS camp_name,
                       d.name AS district,
                       dc.occupancy,
                       r.escalated,
                       lp.rank AS priority_rank,
                       lp.score AS priority_score,
                       i.item_id,
                       i.item_code,
                       i.name AS item_name,
                       i.unit,
                       i.perishable,
                       ri.qty_requested,
                       ri.qty_allocated,
                       COALESCE(acp.pledged_qty, 0) AS active_pledged_qty,
                       GREATEST(0, (ri.qty_requested - ri.qty_allocated) - COALESCE(acp.pledged_qty, 0)) AS unmet_qty
                FROM requests r
                JOIN request_items ri ON r.request_id = ri.request_id
                JOIN camps c ON r.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                JOIN disaster_camps dc ON dc.disaster_id = r.disaster_id AND dc.camp_id = r.camp_id
                JOIN items i ON ri.item_id = i.item_id
                LEFT JOIN latest_priority lp ON lp.camp_id = c.camp_id
                LEFT JOIN active_camp_pledges acp ON acp.camp_id = c.camp_id AND acp.item_id = i.item_id
                WHERE {camp_where}
                ORDER BY r.escalated DESC,
                         lp.rank ASC NULLS LAST,
                         dc.occupancy DESC,
                         unmet_qty DESC,
                         ri.request_item_id ASC;
                """,
                tuple(camp_params),
            )
            all_camp_requirements = [dict(r) for r in cur.fetchall()]

            hub_clauses = ["dh.disaster_id = %s", "dh.status = 'active'"]
            hub_params: List[Any] = [target_disaster_id, target_disaster_id, target_disaster_id]
            if district and district.strip():
                hub_clauses.append("LOWER(d.name) = LOWER(%s)")
                hub_params.append(district.strip())
            hub_where = " AND ".join(hub_clauses)

            cur.execute(
                f"""
                WITH camp_counts AS (
                    SELECT cha.hub_id, COUNT(*) AS assigned_camps_count
                    FROM camp_hub_assignments cha
                    JOIN disaster_camps dc ON cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id
                    WHERE cha.disaster_id = %s
                      AND cha.assigned_to IS NULL
                      AND dc.status = 'open'
                    GROUP BY cha.hub_id
                ),
                hub_stock AS (
                    SELECT s.hub_id, COALESCE(SUM(s.qty_available), 0) AS total_stock_units
                    FROM stock s
                    GROUP BY s.hub_id
                ),
                hub_needs AS (
                    SELECT cha.hub_id, COALESCE(SUM(GREATEST(0, ri.qty_requested - ri.qty_allocated)), 0) AS total_assigned_need
                    FROM camp_hub_assignments cha
                    JOIN disaster_camps dc ON cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id
                    JOIN requests r ON r.disaster_id = cha.disaster_id AND r.camp_id = cha.camp_id
                    JOIN request_items ri ON r.request_id = ri.request_id
                    WHERE cha.disaster_id = %s
                      AND cha.assigned_to IS NULL
                      AND dc.status = 'open'
                      AND r.is_draft = FALSE
                      AND r.status IN ('pending', 'partially_allocated')
                      AND ri.approval_status = 'approved'
                    GROUP BY cha.hub_id
                )
                SELECT dh.hub_id,
                       dh.disaster_id,
                       o.office_id,
                       o.name AS hub_name,
                       o.office_type,
                       d.name AS district,
                       COALESCE(cc.assigned_camps_count, 0) AS assigned_camps_count,
                       COALESCE(hs.total_stock_units, 0) AS total_stock_units,
                       COALESCE(hn.total_assigned_need, 0) AS total_assigned_need,
                       TRUE AS surplus_allowed
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                LEFT JOIN camp_counts cc ON cc.hub_id = dh.hub_id
                LEFT JOIN hub_stock hs ON hs.hub_id = dh.hub_id
                LEFT JOIN hub_needs hn ON hn.hub_id = dh.hub_id
                WHERE {hub_where}
                ORDER BY dh.hub_id ASC;
                """,
                tuple(hub_params),
            )
            all_active_hubs = [dict(r) for r in cur.fetchall()]

            if wants_html:
                districts = _fetch_districts(cur)
                active_disaster = _fetch_active_disaster(cur)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    offset = (page - 1) * per_page
    if clean_tab == "hubs":
        total_count = len(all_active_hubs)
        active_hubs = all_active_hubs[offset : offset + per_page]
        camp_requirements = all_camp_requirements
    else:
        total_count = len(all_camp_requirements)
        camp_requirements = all_camp_requirements[offset : offset + per_page]
        active_hubs = all_active_hubs
    total_pages = max(1, math.ceil(total_count / per_page))

    payload = {
        "disaster_id": target_disaster_id,
        "expired_pledges_updated": expired_count,
        "tab": clean_tab,
        "page": page,
        "per_page": per_page,
        "total_count": total_count,
        "total_pages": total_pages,
        "camp_requirements": camp_requirements,
        "active_hubs": active_hubs,
    }

    if wants_html:
        return templates.TemplateResponse(
            request=request,
            name="donor_requirements.html",
            context={
                **payload,
                "request": request,
                "user": user,
                "current_user": user,
                "active_disaster": active_disaster,
                "districts": districts,
                "selected_district": district or "",
                "item_query": item or "",
                "emergency_only": emergency_only,
                "camps_total_count": len(all_camp_requirements),
                "hubs_total_count": len(all_active_hubs),
            },
        )

    return JSONResponse(content=jsonable_encoder(payload))


@router.get("/donations")
def new_donation_page(
    request: Request,
    destination_type: Optional[str] = Query(None),
    camp_id: Optional[int] = Query(None, ge=1),
    hub_id: Optional[int] = Query(None, ge=1),
    item_id: Optional[int] = Query(None, ge=1),
    request_item_id: Optional[int] = Query(None, ge=1),
    qty: Optional[int] = Query(None, ge=1),
    disaster_id: Optional[int] = Query(None),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("donor")),
):
    """Render the donor pledge creation form (or JSON metadata when ?format=json)."""
    clean_dest = (destination_type or "").strip().lower()
    if clean_dest not in ("camp", "hub"):
        if hub_id is not None and camp_id is None:
            clean_dest = "hub"
        else:
            clean_dest = "camp"

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            active_disaster = _fetch_active_disaster(cur)

            cur.execute(
                """
                SELECT c.camp_id, c.name AS camp_name, d.name AS district, dc.occupancy, c.capacity
                FROM disaster_camps dc
                JOIN camps c ON dc.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                WHERE dc.disaster_id = %s AND dc.status = 'open'
                ORDER BY c.name ASC;
                """,
                (target_disaster_id,),
            )
            open_camps = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT dh.hub_id, o.name AS hub_name, o.office_type, d.name AS district
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                WHERE dh.disaster_id = %s AND dh.status = 'active'
                ORDER BY o.name ASC;
                """,
                (target_disaster_id,),
            )
            active_hubs = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT i.item_id, i.item_code, i.name, i.unit, i.item_type, i.perishable,
                       ig.name AS group_name
                FROM items i
                JOIN item_groups ig ON i.group_code = ig.group_code
                WHERE i.active = TRUE
                ORDER BY i.name ASC;
                """
            )
            items = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                WITH active_camp_pledges AS (
                    SELECT d.assigned_camp_id AS camp_id,
                           di.item_id,
                           COALESCE(SUM(di.qty), 0) AS pledged_qty
                    FROM donations d
                    JOIN donation_items di ON d.donation_id = di.donation_id
                    WHERE d.disaster_id = %s
                      AND d.destination_type = 'camp'
                      AND d.status IN ('pledged', 'hub_assigned')
                      AND (d.expires_at IS NULL OR d.expires_at > now())
                    GROUP BY d.assigned_camp_id, di.item_id
                )
                SELECT r.camp_id,
                       ri.request_item_id,
                       ri.item_id,
                       r.escalated,
                       GREATEST(0, (ri.qty_requested - ri.qty_allocated) - COALESCE(acp.pledged_qty, 0)) AS unmet_qty
                FROM requests r
                JOIN request_items ri ON r.request_id = ri.request_id
                JOIN disaster_camps dc ON dc.disaster_id = r.disaster_id AND dc.camp_id = r.camp_id
                LEFT JOIN active_camp_pledges acp ON acp.camp_id = r.camp_id AND acp.item_id = ri.item_id
                WHERE r.disaster_id = %s
                  AND dc.status = 'open'
                  AND r.is_draft = FALSE
                  AND r.status IN ('pending', 'partially_allocated')
                  AND ri.approval_status = 'approved'
                  AND GREATEST(0, (ri.qty_requested - ri.qty_allocated) - COALESCE(acp.pledged_qty, 0)) > 0
                ORDER BY r.escalated DESC, ri.request_item_id ASC;
                """,
                (target_disaster_id, target_disaster_id),
            )
            camp_open_needs = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    min_expiry_date = (date.today() + timedelta(days=config.SAFE_PERISHABLE_MIN_DAYS)).isoformat()
    payload = {
        "disaster_id": target_disaster_id,
        "safe_perishable_min_days": config.SAFE_PERISHABLE_MIN_DAYS,
        "min_expiry_date": min_expiry_date,
        "pledge_expiry_hours": config.PLEDGE_EXPIRY_HOURS,
        "open_camps": open_camps,
        "active_hubs": active_hubs,
        "items": items,
        "camp_open_needs": camp_open_needs,
        "prefill": {
            "destination_type": clean_dest,
            "camp_id": camp_id if clean_dest == "camp" else None,
            "hub_id": hub_id if clean_dest == "hub" else None,
            "item_id": item_id,
            "request_item_id": request_item_id,
            "qty": qty,
        },
    }

    if _wants_html_response(request):
        return templates.TemplateResponse(
            request=request,
            name="donor_form.html",
            context={
                **payload,
                "request": request,
                "user": user,
                "current_user": user,
                "active_disaster": active_disaster,
            },
        )

    return JSONResponse(content=jsonable_encoder(payload))


@router.post("/donations", status_code=status.HTTP_201_CREATED)
async def create_donation(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("donor", "admin")),
):
    """
    Create a donor pledge targeting either an open camp OR an active disaster hub
    (hubs allow surplus donations). Rejects closed camps and near-expiry perishables.
    """
    payload = await _parse_donation_payload(request)
    dest_type, camp_id, hub_id = _resolve_destination(payload)
    line_items = _normalize_line_items(payload)
    explicit_disaster_id = _parse_optional_positive_int(payload.get("disaster_id"), "disaster_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_target_disaster_id(cur, explicit_disaster_id)
            _validate_target_camp_or_hub(cur, disaster_id, dest_type, camp_id, hub_id)
            _validate_items_and_perishables(cur, disaster_id, dest_type, camp_id, line_items)

            cur.execute(
                """
                INSERT INTO donations (
                    disaster_id, donor_id, destination_type, status,
                    assigned_hub_id, assigned_camp_id, expires_at
                )
                VALUES (
                    %s, %s, %s, 'pledged',
                    %s, %s, now() + make_interval(hours => %s)
                )
                RETURNING donation_id, disaster_id, donor_id, destination_type, status,
                          assigned_hub_id, assigned_camp_id, expires_at, created_at;
                """,
                (
                    disaster_id,
                    int(user["user_id"]),
                    dest_type,
                    hub_id,
                    camp_id,
                    config.PLEDGE_EXPIRY_HOURS,
                ),
            )
            donation = dict(cur.fetchone())

            saved_items: List[Dict[str, Any]] = []
            for li in line_items:
                cur.execute(
                    """
                    INSERT INTO donation_items (donation_id, item_id, request_item_id, qty, expiry_date)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING donation_item_id, donation_id, item_id, request_item_id, qty, expiry_date;
                    """,
                    (
                        donation["donation_id"],
                        li["item_id"],
                        li["request_item_id"],
                        li["qty"],
                        li["expiry_date"],
                    ),
                )
                saved_items.append(dict(cur.fetchone()))
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Donation violates destination or item constraints.",
        )
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(
            {
                "status": "ok",
                "donation": donation,
                "items": saved_items,
                **donation,
            }
        ),
    )


@router.get("/donor/history")
def get_donor_history(
    request: Request,
    status_filter: Optional[str] = Query(None, alias="status"),
    tab: Optional[str] = Query(None),
    disaster_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=50),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("donor", "admin")),
):
    """Return the authenticated donor's pledge & delivery history after expiring stale pledges."""
    raw_filter = tab if (tab is not None and tab.strip() != "") else (
        status_filter if (status_filter is not None and status_filter.strip() != "") else "all"
    )
    clean_tab = raw_filter.strip().lower()
    if clean_tab not in _HISTORY_FILTER_SQL:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid status/tab filter.",
        )
    filter_clause = _HISTORY_FILTER_SQL[clean_tab]
    wants_html = _wants_html_response(request)
    active_disaster: Optional[Dict[str, Any]] = None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            expired_count = expire_stale_pledges(cur, target_disaster_id)

            clauses = ["d.disaster_id = %s", "d.donor_id = %s"]
            params: List[Any] = [target_disaster_id, int(user["user_id"])]
            if filter_clause is not None:
                clauses.append(filter_clause)

            where_sql = " AND ".join(clauses)
            cur.execute(f"SELECT COUNT(*) AS total FROM donations d WHERE {where_sql};", tuple(params))
            total_count = int(cur.fetchone()["total"])

            offset = (page - 1) * per_page
            cur.execute(
                f"""
                SELECT d.donation_id, d.disaster_id, d.donor_id, d.destination_type, d.status,
                       d.assigned_camp_id, c.name AS camp_name,
                       d.assigned_hub_id, o.name AS hub_name,
                       d.expires_at, d.created_at, d.received_at,
                       CASE
                         WHEN d.status IN ('pledged', 'hub_assigned') AND d.expires_at IS NOT NULL
                         THEN GREATEST(0, ROUND(EXTRACT(EPOCH FROM (d.expires_at - now())) / 3600.0, 1))
                         ELSE NULL
                       END AS hours_left
                FROM donations d
                LEFT JOIN camps c ON d.assigned_camp_id = c.camp_id
                LEFT JOIN disaster_hubs dh ON d.assigned_hub_id = dh.hub_id
                LEFT JOIN offices o ON dh.office_id = o.office_id
                WHERE {where_sql}
                ORDER BY d.created_at DESC, d.donation_id DESC
                LIMIT %s OFFSET %s;
                """,
                tuple(params + [per_page, offset]),
            )
            donations = [dict(r) for r in cur.fetchall()]
            _attach_donation_items(cur, donations)

            if wants_html:
                active_disaster = _fetch_active_disaster(cur)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    total_pages = max(1, math.ceil(total_count / per_page))
    payload = {
        "disaster_id": target_disaster_id,
        "expired_pledges_updated": expired_count,
        "tab": clean_tab,
        "page": page,
        "per_page": per_page,
        "total_count": total_count,
        "total_pages": total_pages,
        "donations": donations,
    }

    if wants_html:
        return templates.TemplateResponse(
            request=request,
            name="donor_history.html",
            context={
                **payload,
                "request": request,
                "user": user,
                "current_user": user,
                "active_disaster": active_disaster,
            },
        )

    return JSONResponse(content=jsonable_encoder(payload))


@router.get("/admin/donations")
def list_admin_donations(
    request: Request,
    status_filter: Optional[str] = Query(None, alias="status"),
    destination_type: Optional[str] = Query(None),
    disaster_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=50),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Admin ledger of all donations across camps and hubs for a disaster."""
    clean_status = (status_filter or "all").strip().lower()
    if clean_status not in _ADMIN_DONATION_STATUS_SQL:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid donation status filter.",
        )
    status_clause = _ADMIN_DONATION_STATUS_SQL[clean_status]

    clean_dest = (destination_type or "").strip().lower()
    if clean_dest not in ("", "all", "camp", "hub"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="destination_type must be 'camp' or 'hub'.",
        )

    wants_html = _wants_html_response(request)
    active_disaster: Optional[Dict[str, Any]] = None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            expired_count = expire_stale_pledges(cur, target_disaster_id)

            clauses = ["d.disaster_id = %s"]
            params: List[Any] = [target_disaster_id]
            if status_clause is not None:
                clauses.append(status_clause)
            if clean_dest in ("camp", "hub"):
                clauses.append("d.destination_type = %s")
                params.append(clean_dest)

            where_sql = " AND ".join(clauses)
            cur.execute(f"SELECT COUNT(*) AS total FROM donations d WHERE {where_sql};", tuple(params))
            total_count = int(cur.fetchone()["total"])

            offset = (page - 1) * per_page
            cur.execute(
                f"""
                SELECT d.donation_id, d.disaster_id, d.donor_id, u.username AS donor_username, u.full_name AS donor_name,
                       d.destination_type, d.status,
                       d.assigned_camp_id, c.name AS camp_name,
                       d.assigned_hub_id, o.name AS hub_name,
                       d.expires_at, d.created_at, d.received_at, d.received_by
                FROM donations d
                JOIN users u ON d.donor_id = u.user_id
                LEFT JOIN camps c ON d.assigned_camp_id = c.camp_id
                LEFT JOIN disaster_hubs dh ON d.assigned_hub_id = dh.hub_id
                LEFT JOIN offices o ON dh.office_id = o.office_id
                WHERE {where_sql}
                ORDER BY d.created_at DESC, d.donation_id DESC
                LIMIT %s OFFSET %s;
                """,
                tuple(params + [per_page, offset]),
            )
            donations = [dict(r) for r in cur.fetchall()]
            _attach_donation_items(cur, donations)

            if wants_html:
                active_disaster = _fetch_active_disaster(cur)
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    total_pages = max(1, math.ceil(total_count / per_page))
    payload = {
        "disaster_id": target_disaster_id,
        "expired_pledges_updated": expired_count,
        "page": page,
        "per_page": per_page,
        "total_count": total_count,
        "total_pages": total_pages,
        "donations": donations,
    }

    if wants_html:
        return templates.TemplateResponse(
            request=request,
            name="admin_donations.html",
            context={
                **payload,
                "request": request,
                "user": user,
                "current_user": user,
                "active_disaster": active_disaster,
                "selected_status": clean_status,
                "selected_destination_type": clean_dest if clean_dest in ("camp", "hub") else "all",
            },
        )

    return JSONResponse(content=jsonable_encoder(payload))


@router.post("/admin/donations/expire-stale")
def expire_stale_pledges_endpoint(
    disaster_id: Optional[int] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Manually trigger expiration of stale pledges for a disaster (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            target_disaster_id = _resolve_target_disaster_id(cur, disaster_id)
            expired_count = expire_stale_pledges(cur, target_disaster_id)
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
                "disaster_id": target_disaster_id,
                "expired_count": expired_count,
            }
        )
    )
