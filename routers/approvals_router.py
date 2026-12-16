"""
Approvals Router (Owner: Member A)
==================================
Read-only, admin-only GET /admin/approvals queue with 3 paginated tabs:
  1. Restricted catalog items (approval_status = 'pending_approval')
  2. Escalated requests awaiting Rule-4 cross-hub emergency override
  3. Pending unlisted item requests
"""

import logging
import math
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import get_active_disaster_id, require_role

logger = logging.getLogger(__name__)

router = APIRouter()

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 50
VALID_TABS = ("items", "overrides", "unlisted")


def _extract_count(row: Any) -> int:
    if isinstance(row, dict):
        return int(row.get("total_count", 0) or 0)
    if isinstance(row, (list, tuple)) and row:
        return int(row[0] or 0)
    return 0


def _run_savepoint_query(cur, sp_name: str, label: str, disaster_id: int, fn, default: Any):
    """Execute a read-only query inside a SAVEPOINT so any failure rolls back safely."""
    try:
        cur.execute(f"SAVEPOINT {sp_name};")
        result = fn()
        cur.execute(f"RELEASE SAVEPOINT {sp_name};")
        return result
    except Exception as exc:
        try:
            cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
            cur.execute(f"RELEASE SAVEPOINT {sp_name};")
        except Exception as rb_exc:
            logger.debug("Savepoint rollback skipped for %s: %s", sp_name, rb_exc)
        logger.warning(
            "Approvals lookup failed for %s (disaster_id=%s): %s",
            label,
            disaster_id,
            exc,
        )
        return default


@router.get("/admin/approvals", response_class=HTMLResponse)
async def get_admin_approvals(
    request: Request,
    tab: str = Query("items"),
    page: int = Query(1),
    per_page: int = Query(DEFAULT_PAGE_SIZE),
    format: Optional[str] = Query(None),
    user: dict = Depends(require_role("admin")),
):
    """Render or return JSON for the 3-tab admin approvals queue (read-only, paginated)."""
    active_tab = tab.strip().lower() if tab and tab.strip().lower() in VALID_TABS else "items"
    page = max(1, page)
    per_page = max(1, min(MAX_PAGE_SIZE, per_page))
    offset = (page - 1) * per_page

    counts = {"items": 0, "overrides": 0, "unlisted": 0}
    rows: list[dict[str, Any]] = []
    active_disaster: Optional[dict[str, Any]] = None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = int(user.get("disaster_id") or get_active_disaster_id(cur))

            def _fetch_disaster():
                cur.execute(
                    "SELECT disaster_id, name, disaster_type, status FROM disasters WHERE disaster_id = %s;",
                    (disaster_id,),
                )
                row = cur.fetchone()
                return dict(row) if isinstance(row, dict) and "disaster_id" in row else None

            active_disaster = _run_savepoint_query(
                cur, "sp_approvals_disaster", "active_disaster", disaster_id, _fetch_disaster, None
            )

            def _count_items():
                cur.execute(
                    """
                    SELECT COUNT(*) AS total_count
                    FROM request_items ri
                    JOIN requests r ON ri.request_id = r.request_id
                    WHERE r.disaster_id = %s
                      AND ri.approval_status = 'pending_approval'
                      AND r.status <> 'cancelled';
                    """,
                    (disaster_id,),
                )
                return _extract_count(cur.fetchone())

            def _count_overrides():
                cur.execute(
                    """
                    SELECT COUNT(*) AS total_count
                    FROM requests r
                    WHERE r.disaster_id = %s
                      AND r.escalated = TRUE
                      AND r.emergency_override_approved = FALSE
                      AND r.status IN ('pending', 'partially_allocated');
                    """,
                    (disaster_id,),
                )
                return _extract_count(cur.fetchone())

            def _count_unlisted():
                cur.execute(
                    """
                    SELECT COUNT(*) AS total_count
                    FROM unlisted_item_requests uir
                    WHERE uir.disaster_id = %s
                      AND uir.status = 'pending';
                    """,
                    (disaster_id,),
                )
                return _extract_count(cur.fetchone())

            counts["items"] = _run_savepoint_query(
                cur, "sp_approvals_cnt_items", "count_items", disaster_id, _count_items, 0
            )
            counts["overrides"] = _run_savepoint_query(
                cur, "sp_approvals_cnt_overrides", "count_overrides", disaster_id, _count_overrides, 0
            )
            counts["unlisted"] = _run_savepoint_query(
                cur, "sp_approvals_cnt_unlisted", "count_unlisted", disaster_id, _count_unlisted, 0
            )

            def _fetch_tab_rows():
                if active_tab == "items":
                    cur.execute(
                        """
                        SELECT ri.request_item_id, ri.request_id, ri.item_id,
                               ri.qty_requested, ri.approval_status,
                               i.item_code, i.name AS item_name, i.unit, i.group_code,
                               r.camp_id, r.escalated, r.is_anomaly, r.anomaly_reason, r.comment, r.created_at,
                               c.name AS camp_name, d.name AS district
                        FROM request_items ri
                        JOIN requests r ON ri.request_id = r.request_id
                        JOIN items i ON ri.item_id = i.item_id
                        JOIN camps c ON r.camp_id = c.camp_id
                        JOIN districts d ON c.district_id = d.district_id
                        WHERE r.disaster_id = %s
                          AND ri.approval_status = 'pending_approval'
                          AND r.status <> 'cancelled'
                        ORDER BY r.created_at ASC, ri.request_item_id ASC
                        LIMIT %s OFFSET %s;
                        """,
                        (disaster_id, per_page, offset),
                    )
                elif active_tab == "overrides":
                    cur.execute(
                        """
                        SELECT r.request_id, r.camp_id, r.status, r.escalated,
                               r.emergency_override_approved, r.is_anomaly, r.anomaly_reason,
                               r.comment, r.created_at,
                               c.name AS camp_name, d.name AS district,
                               COUNT(ri.request_item_id) AS total_items,
                               COALESCE(SUM(ri.qty_requested), 0) AS total_qty_requested
                        FROM requests r
                        JOIN camps c ON r.camp_id = c.camp_id
                        JOIN districts d ON c.district_id = d.district_id
                        LEFT JOIN request_items ri ON r.request_id = ri.request_id
                        WHERE r.disaster_id = %s
                          AND r.escalated = TRUE
                          AND r.emergency_override_approved = FALSE
                          AND r.status IN ('pending', 'partially_allocated')
                        GROUP BY r.request_id, c.name, d.name
                        ORDER BY r.created_at ASC, r.request_id ASC
                        LIMIT %s OFFSET %s;
                        """,
                        (disaster_id, per_page, offset),
                    )
                else:
                    cur.execute(
                        """
                        SELECT uir.unlisted_id, uir.disaster_id, uir.camp_id,
                               uir.item_name, uir.unit, uir.qty, uir.reason, uir.status, uir.created_at,
                               c.name AS camp_name, d.name AS district,
                               u.full_name AS requested_by_name
                        FROM unlisted_item_requests uir
                        JOIN camps c ON uir.camp_id = c.camp_id
                        JOIN districts d ON c.district_id = d.district_id
                        LEFT JOIN users u ON uir.requested_by = u.user_id
                        WHERE uir.disaster_id = %s
                          AND uir.status = 'pending'
                        ORDER BY uir.created_at ASC, uir.unlisted_id ASC
                        LIMIT %s OFFSET %s;
                        """,
                        (disaster_id, per_page, offset),
                    )
                fetched = cur.fetchall() or []
                return [dict(r) for r in fetched if isinstance(r, dict)]

            rows = _run_savepoint_query(
                cur, "sp_approvals_rows", f"rows_{active_tab}", disaster_id, _fetch_tab_rows, []
            )
    finally:
        conn.close()

    total_count = counts[active_tab]
    total_pages = max(1, math.ceil(total_count / per_page))

    accept_header = request.headers.get("accept", "")
    wants_json = (
        (format is not None and format.strip().lower() == "json")
        or ("application/json" in accept_header and "text/html" not in accept_header)
    )
    if wants_json:
        return JSONResponse(
            content=jsonable_encoder(
                {
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "page": page,
                    "per_page": per_page,
                    "tab": active_tab,
                    "counts": counts,
                    "rows": rows,
                }
            )
        )

    return templates.TemplateResponse(
        request=request,
        name="admin_approvals.html",
        context={
            "request": request,
            "user": user,
            "active_disaster": active_disaster,
            "tab": active_tab,
            "counts": counts,
            "rows": rows,
            "total_count": total_count,
            "total_pages": total_pages,
            "page": page,
            "per_page": per_page,
        },
    )
