"""
dashboard_router.py (Owner: Member C)
=====================================
Read-only Admin Control Room Dashboard API:
  - GET /dashboard
  - GET /dashboard?format=json

Provides disaster KPIs, triage counts (anomalies, inactive camps >= 2 days,
pending unlisted item requests), vectorized forecast-vs-actual summary, and
GeoJSON markers (open camps and active hubs by default, with optional standby
toggle). Falls back cleanly to JSON when templates/admin_dashboard.html does
not yet exist.
"""

from datetime import date
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import get_active_disaster_id, require_role
from engines.forecast_engine import (
    COLD_START_MIN_UPDATES,
    empty_forecast_metrics,
    get_forecast_metrics,
    get_forecast_vs_actual,
    retrain_forecast_model,
)

router = APIRouter(tags=["dashboard"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_TEMPLATE_DIR = _PROJECT_ROOT / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATE_DIR))

_REQUEST_STATUSES = ("pending", "partially_allocated", "fulfilled", "cancelled")
_ALLOCATION_STATUSES = ("planned", "dispatched", "delivered", "cancelled")
_DONATION_STATUSES = (
    "pledged",
    "offered",
    "hub_assigned",
    "received",
    "expired",
    "rejected",
    "cancelled",
)


def _empty_dashboard_payload(
    target_date_str: str,
    *,
    district: Optional[str] = None,
    districts: Optional[List[str]] = None,
    include_standby: bool = False,
) -> Dict[str, Any]:
    empty_model = {
        "is_synthetic_trained": False,
        "training_rows": {"synthetic": 0, "real": 0},
        "has_real_data": False,
    }
    return {
        "disaster": None,
        "active_disaster": None,
        "kpis": {
            "open_camps": 0,
            "total_occupancy": 0,
            "camps_needing_supply": 0,
            "active_hubs": 0,
            "requests": {
                "total": 0,
                "by_status": {s: 0 for s in _REQUEST_STATUSES},
            },
            "drafts_pending": 0,
            "allocations": {
                "total": 0,
                "by_status": {s: 0 for s in _ALLOCATION_STATUSES},
            },
            "donations": {
                "total": 0,
                "by_status": {s: 0 for s in _DONATION_STATUSES},
            },
        },
        "top_priorities": [],
        "shortages_summary": {
            "open_lines": 0,
            "unmet_qty_total": 0,
            "by_item": [],
        },
        "hub_stock_summary": [],
        "triage": {
            "anomalies": 0,
            "inactive_camps": 0,
            "unlisted_requests": 0,
        },
        "triage_alerts": {
            "anomalies": {"count": 0, "items": []},
            "inactive_camps": {"count": 0, "items": []},
            "unlisted_requests": {"count": 0, "items": []},
        },
        "forecast_vs_actual": {
            "disaster_id": 0,
            "target_date": target_date_str,
            "items": [],
            "totals": {
                "forecast_low": 0.0,
                "forecast_median": 0.0,
                "forecast_high": 0.0,
                "actual_requested": 0,
                "n_open_camps": 0,
            },
            "model": dict(empty_model),
        },
        "map_geojson": {
            "type": "FeatureCollection",
            "features": [],
        },
        "map_links_geojson": {
            "type": "FeatureCollection",
            "features": [],
        },
        "model": dict(empty_model),
        "forecast_metrics": empty_forecast_metrics(disaster_id=None),
        "approvals_pending": {
            "items": 0,
            "overrides": 0,
            "unlisted": 0,
            "total": 0,
        },
        "district": district,
        "districts": list(districts or []),
        "include_standby": bool(include_standby),
    }


def _safe_coord_pair(lon_val: Any, lat_val: Any) -> Optional[List[float]]:
    if lon_val is None or lat_val is None:
        return None
    try:
        lon = float(lon_val)
        lat = float(lat_val)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return None
    return [lon, lat]


def _get_val(row: Any, key: str, idx: int, default: Any = None) -> Any:
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    return row[idx] if idx < len(row) else default


def _district_predicate(
    district_clean: Optional[str],
    alias: str = "d",
) -> tuple[str, tuple[Any, ...]]:
    if district_clean is None:
        return ("", ())
    if district_clean.isdigit():
        return (f"AND {alias}.district_id = %s", (int(district_clean),))
    return (f"AND LOWER({alias}.name) = LOWER(%s)", (district_clean,))


def _safe_preview_query(cur, sp_name: str, sql: str, params: tuple[Any, ...]) -> List[Any]:
    """Run a read-only preview SELECT inside a savepoint; return [] on missing column/table."""
    try:
        cur.execute(f"SAVEPOINT {sp_name};")
        cur.execute(sql, params)
        rows = cur.fetchall() or []
        cur.execute(f"RELEASE SAVEPOINT {sp_name};")
        return list(rows)
    except Exception:
        try:
            cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
        except Exception:
            pass
        return []


class _DistrictFvaCursor:
    """Cursor wrapper injecting district JOIN/filter into get_forecast_vs_actual queries."""

    def __init__(self, real_cur: Any, dist_pred: str, dist_params: tuple[Any, ...]) -> None:
        self._cur = real_cur
        self._dist_pred = dist_pred
        self._dist_params = dist_params

    def __enter__(self):
        self._cur.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._cur.__exit__(exc_type, exc, tb)

    def execute(self, sql: str, params: Any = None):
        if (
            "FROM disaster_camps dc" in sql
            and "WHERE dc.disaster_id = %s" in sql
            and "AND dc.status = 'open'" in sql
        ):
            sql = sql.replace(
                "WHERE dc.disaster_id = %s",
                "JOIN camps AS _fva_c ON _fva_c.camp_id = dc.camp_id\n"
                "                JOIN districts AS d ON d.district_id = _fva_c.district_id\n"
                "                WHERE dc.disaster_id = %s",
                1,
            ).replace(
                "AND dc.status = 'open'",
                f"AND dc.status = 'open'\n                {self._dist_pred}",
                1,
            )
            params = tuple(params or ()) + self._dist_params
        elif (
            "FROM requests r" in sql
            and "WHERE r.disaster_id = %s" in sql
            and "GROUP BY ri.item_id" in sql
        ):
            sql = sql.replace(
                "WHERE r.disaster_id = %s",
                "JOIN camps AS _fva_c ON _fva_c.camp_id = r.camp_id\n"
                "                JOIN districts AS d ON d.district_id = _fva_c.district_id\n"
                "                WHERE r.disaster_id = %s",
                1,
            ).replace(
                "GROUP BY ri.item_id",
                f"{self._dist_pred}\n                GROUP BY ri.item_id",
                1,
            )
            params = tuple(params or ()) + self._dist_params
        return self._cur.execute(sql, params)

    def fetchall(self):
        return self._cur.fetchall()

    def fetchone(self):
        return self._cur.fetchone()

    def __getattr__(self, name: str):
        return getattr(self._cur, name)


class _DistrictFvaConnProxy:
    """Connection wrapper applying district scoping to get_forecast_vs_actual."""

    def __init__(self, real_conn: Any, dist_pred: str, dist_params: tuple[Any, ...]) -> None:
        self._conn = real_conn
        self._dist_pred = dist_pred
        self._dist_params = dist_params

    def cursor(self, *args, **kwargs):
        return _DistrictFvaCursor(
            self._conn.cursor(*args, **kwargs),
            self._dist_pred,
            self._dist_params,
        )

    def __getattr__(self, name: str):
        return getattr(self._conn, name)


@router.get("/dashboard")
def get_dashboard(
    request: Request,
    disaster_id: Optional[int] = Query(None),
    format: Optional[str] = Query(None),
    include_standby: bool = Query(False),
    target_date: Optional[date] = Query(None),
    district: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """
    Read-only admin dashboard endpoint returning KPIs, triage flags/previews,
    forecast-vs-actual, and GeoJSON features (plus camp-to-hub link collection)
    for the active or specified disaster, with optional district filtering.
    """
    resolved_date = target_date or date.today()
    district_clean = district.strip() if district is not None and district.strip() else None
    dist_pred, dist_params = _district_predicate(district_clean, "d")
    payload = _empty_dashboard_payload(
        resolved_date.isoformat(),
        district=district_clean,
        include_standby=include_standby,
    )

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT name FROM districts ORDER BY name ASC;")
            payload["districts"] = [
                str(_get_val(r, "name", 0, ""))
                for r in (cur.fetchall() or [])
                if _get_val(r, "name", 0, None) is not None
            ]

            # 1. Disaster header
            if disaster_id is not None:
                cur.execute(
                    """
                    SELECT disaster_id, name, status, started_at
                    FROM disasters
                    WHERE disaster_id = %s;
                    """,
                    (int(disaster_id),),
                )
            else:
                cur.execute(
                    """
                    SELECT disaster_id, name, status, started_at
                    FROM disasters
                    ORDER BY (status = 'active') DESC, disaster_id DESC
                    LIMIT 1;
                    """
                )
            d_row = cur.fetchone()

            if d_row is None:
                return _render_dashboard_response(request, format, user, payload)

            active_did = int(_get_val(d_row, "disaster_id", 0))
            started_at = _get_val(d_row, "started_at", 3)
            payload["disaster"] = {
                "disaster_id": active_did,
                "name": str(_get_val(d_row, "name", 1, "")),
                "status": str(_get_val(d_row, "status", 2, "")),
                "started_at": (
                    started_at.isoformat()
                    if hasattr(started_at, "isoformat")
                    else (str(started_at) if started_at is not None else None)
                ),
            }
            payload["active_disaster"] = dict(payload["disaster"])

            # 2. Open camps, occupancy, needing supply, and 2-day inactivity triage count
            if dist_pred:
                cur.execute(
                    f"""
                    SELECT
                        COUNT(*) AS open_camps,
                        COALESCE(SUM(dc.occupancy), 0) AS total_occupancy,
                        COUNT(*) FILTER (WHERE dc.inactive_flagged = TRUE) AS inactive_camps,
                        COUNT(*) FILTER (WHERE dc.last_supply_at IS NULL) AS camps_needing_supply
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE dc.disaster_id = %s AND dc.status = 'open'
                    {dist_pred};
                    """,
                    (active_did, *dist_params),
                )
            else:
                cur.execute(
                    """
                    SELECT
                        COUNT(*) AS open_camps,
                        COALESCE(SUM(occupancy), 0) AS total_occupancy,
                        COUNT(*) FILTER (WHERE inactive_flagged = TRUE) AS inactive_camps,
                        COUNT(*) FILTER (WHERE last_supply_at IS NULL) AS camps_needing_supply
                    FROM disaster_camps
                    WHERE disaster_id = %s AND status = 'open';
                    """,
                    (active_did,),
                )
            camp_kpi = cur.fetchone()
            payload["kpis"]["open_camps"] = int(_get_val(camp_kpi, "open_camps", 0, 0) or 0)
            payload["kpis"]["total_occupancy"] = int(_get_val(camp_kpi, "total_occupancy", 1, 0) or 0)
            payload["triage"]["inactive_camps"] = int(_get_val(camp_kpi, "inactive_camps", 2, 0) or 0)
            payload["kpis"]["camps_needing_supply"] = int(_get_val(camp_kpi, "camps_needing_supply", 3, 0) or 0)

            # 3. Active hubs count
            if dist_pred:
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS active_hubs
                    FROM disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    JOIN districts d ON o.district_id = d.district_id
                    WHERE dh.disaster_id = %s AND dh.status = 'active'
                    {dist_pred};
                    """,
                    (active_did, *dist_params),
                )
            else:
                cur.execute(
                    """
                    SELECT COUNT(*) AS active_hubs
                    FROM disaster_hubs
                    WHERE disaster_id = %s AND status = 'active';
                    """,
                    (active_did,),
                )
            hub_kpi = cur.fetchone()
            payload["kpis"]["active_hubs"] = int(_get_val(hub_kpi, "active_hubs", 0, 0) or 0)

            # 4. Requests breakdown, pending drafts, and anomaly triage count
            if dist_pred:
                cur.execute(
                    f"""
                    SELECT
                        r.status,
                        r.is_draft,
                        COUNT(*) AS cnt,
                        COUNT(*) FILTER (WHERE r.is_anomaly = TRUE AND r.status <> 'cancelled') AS anomaly_cnt
                    FROM requests r
                    JOIN camps c ON r.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE r.disaster_id = %s
                    {dist_pred}
                    GROUP BY r.status, r.is_draft;
                    """,
                    (active_did, *dist_params),
                )
            else:
                cur.execute(
                    """
                    SELECT
                        status,
                        is_draft,
                        COUNT(*) AS cnt,
                        COUNT(*) FILTER (WHERE is_anomaly = TRUE AND status <> 'cancelled') AS anomaly_cnt
                    FROM requests
                    WHERE disaster_id = %s
                    GROUP BY status, is_draft;
                    """,
                    (active_did,),
                )
            req_total = 0
            req_by_status = {s: 0 for s in _REQUEST_STATUSES}
            drafts_pending = 0
            anomalies_count = 0
            for rrow in cur.fetchall():
                st = str(_get_val(rrow, "status", 0, ""))
                is_draft = bool(_get_val(rrow, "is_draft", 1, False))
                cnt = int(_get_val(rrow, "cnt", 2, 0) or 0)
                anom = int(_get_val(rrow, "anomaly_cnt", 3, 0) or 0)
                req_total += cnt
                if st in req_by_status:
                    req_by_status[st] += cnt
                if is_draft and st != "cancelled":
                    drafts_pending += cnt
                anomalies_count += anom
            payload["kpis"]["requests"] = {"total": req_total, "by_status": req_by_status}
            payload["kpis"]["drafts_pending"] = drafts_pending
            payload["triage"]["anomalies"] = anomalies_count

            # 5. Allocations breakdown
            if dist_pred:
                cur.execute(
                    f"""
                    SELECT a.status, COUNT(*) AS cnt
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    JOIN camps c ON a.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE ar.disaster_id = %s
                    {dist_pred}
                    GROUP BY a.status;
                    """,
                    (active_did, *dist_params),
                )
            else:
                cur.execute(
                    """
                    SELECT a.status, COUNT(*) AS cnt
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    WHERE ar.disaster_id = %s
                    GROUP BY a.status;
                    """,
                    (active_did,),
                )
            alloc_total = 0
            alloc_by_status = {s: 0 for s in _ALLOCATION_STATUSES}
            for arow in cur.fetchall():
                st = str(_get_val(arow, "status", 0, ""))
                cnt = int(_get_val(arow, "cnt", 1, 0) or 0)
                alloc_total += cnt
                if st in alloc_by_status:
                    alloc_by_status[st] += cnt
            payload["kpis"]["allocations"] = {
                "total": alloc_total,
                "by_status": alloc_by_status,
            }

            # 6. Pending unlisted item requests awaiting admin review
            if dist_pred:
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS cnt
                    FROM unlisted_item_requests u
                    JOIN camps c ON u.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE u.disaster_id = %s AND u.status = 'pending'
                    {dist_pred};
                    """,
                    (active_did, *dist_params),
                )
            else:
                cur.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM unlisted_item_requests
                    WHERE disaster_id = %s AND status = 'pending';
                    """,
                    (active_did,),
                )
            unlisted_row = cur.fetchone()
            payload["triage"]["unlisted_requests"] = int(_get_val(unlisted_row, "cnt", 0, 0) or 0)

            # 6b. Structured triage_alerts (counts + short preview lists, graceful on missing cols)
            anom_rows = _safe_preview_query(
                cur,
                "dash_triage_anom",
                f"""
                SELECT r.request_id, r.camp_id, c.name AS camp_name, d.name AS district,
                       r.status, r.anomaly_reason, r.created_at
                FROM districts d
                JOIN camps c ON c.district_id = d.district_id
                JOIN requests r ON r.camp_id = c.camp_id
                WHERE r.disaster_id = %s
                  AND r.is_anomaly = TRUE
                  AND r.status <> 'cancelled'
                {dist_pred}
                ORDER BY r.created_at DESC, r.request_id DESC
                LIMIT 10;
                """,
                (active_did, *dist_params),
            )
            inact_rows = _safe_preview_query(
                cur,
                "dash_triage_inact",
                f"""
                SELECT dc.camp_id, c.name AS camp_name, d.name AS district,
                       dc.occupancy, dc.updated_at
                FROM districts d
                JOIN camps c ON c.district_id = d.district_id
                JOIN disaster_camps dc ON dc.camp_id = c.camp_id
                WHERE dc.disaster_id = %s
                  AND dc.status = 'open'
                  AND dc.inactive_flagged = TRUE
                {dist_pred}
                ORDER BY dc.updated_at ASC NULLS FIRST, dc.camp_id ASC
                LIMIT 10;
                """,
                (active_did, *dist_params),
            )
            unlist_rows = _safe_preview_query(
                cur,
                "dash_triage_unlisted",
                f"""
                SELECT uir.unlisted_id, uir.camp_id, c.name AS camp_name, d.name AS district,
                       uir.item_name, uir.unit, uir.qty, uir.reason, uir.created_at
                FROM districts d
                JOIN camps c ON c.district_id = d.district_id
                JOIN unlisted_item_requests uir ON uir.camp_id = c.camp_id
                WHERE uir.disaster_id = %s
                  AND uir.status = 'pending'
                {dist_pred}
                ORDER BY uir.created_at ASC, uir.unlisted_id ASC
                LIMIT 10;
                """,
                (active_did, *dist_params),
            )
            payload["triage_alerts"] = {
                "anomalies": {
                    "count": payload["triage"]["anomalies"],
                    "items": [dict(r) for r in anom_rows],
                },
                "inactive_camps": {
                    "count": payload["triage"]["inactive_camps"],
                    "items": [dict(r) for r in inact_rows],
                },
                "unlisted_requests": {
                    "count": payload["triage"]["unlisted_requests"],
                    "items": [dict(r) for r in unlist_rows],
                },
            }

            # 6b2. Approvals queue badge counts (disaster-wide, matching approvals_router.py; graceful on error)
            ap_items_rows = _safe_preview_query(
                cur,
                "dash_ap_items",
                """
                SELECT COUNT(*) AS cnt
                FROM request_items ri
                JOIN requests r ON ri.request_id = r.request_id
                WHERE r.disaster_id = %s
                  AND ri.approval_status = 'pending_approval'
                  AND r.status <> 'cancelled';
                """,
                (active_did,),
            )
            ap_overrides_rows = _safe_preview_query(
                cur,
                "dash_ap_overrides",
                """
                SELECT COUNT(*) AS cnt
                FROM requests r
                WHERE r.disaster_id = %s
                  AND r.escalated = TRUE
                  AND r.emergency_override_approved = FALSE
                  AND r.status IN ('pending', 'partially_allocated');
                """,
                (active_did,),
            )
            ap_unlisted_rows = _safe_preview_query(
                cur,
                "dash_ap_unlisted",
                """
                SELECT COUNT(*) AS cnt
                FROM unlisted_item_requests uir
                WHERE uir.disaster_id = %s
                  AND uir.status = 'pending';
                """,
                (active_did,),
            )
            ap_items = int(_get_val(ap_items_rows[0], "cnt", 0, 0) or 0) if ap_items_rows else 0
            ap_overrides = int(_get_val(ap_overrides_rows[0], "cnt", 0, 0) or 0) if ap_overrides_rows else 0
            ap_unlisted = int(_get_val(ap_unlisted_rows[0], "cnt", 0, 0) or 0) if ap_unlisted_rows else 0
            payload["approvals_pending"] = {
                "items": ap_items,
                "overrides": ap_overrides,
                "unlisted": ap_unlisted,
                "total": ap_items + ap_overrides + ap_unlisted,
            }

            # 6c. Donations KPI breakdown (active disaster; destination-district filtered when set)
            if dist_pred:
                don_rows = _safe_preview_query(
                    cur,
                    "dash_kpis_donations",
                    f"""
                    SELECT dn.status, COUNT(*) AS cnt
                    FROM donations AS dn
                    LEFT JOIN camps AS dn_c ON dn_c.camp_id = dn.assigned_camp_id
                    LEFT JOIN disaster_hubs AS dn_dh ON dn_dh.hub_id = dn.assigned_hub_id
                    LEFT JOIN offices AS dn_o ON dn_o.office_id = dn_dh.office_id
                    JOIN districts AS d ON d.district_id = COALESCE(dn_c.district_id, dn_o.district_id)
                    WHERE dn.disaster_id = %s
                    {dist_pred}
                    GROUP BY dn.status;
                    """,
                    (active_did, *dist_params),
                )
            else:
                don_rows = _safe_preview_query(
                    cur,
                    "dash_kpis_donations",
                    """
                    SELECT status, COUNT(*) AS cnt
                    FROM donations
                    WHERE disaster_id = %s
                    GROUP BY status;
                    """,
                    (active_did,),
                )
            don_by_status = {s: 0 for s in _DONATION_STATUSES}
            don_total = 0
            for drow in don_rows:
                st = str(_get_val(drow, "status", 0, ""))
                cnt = int(_get_val(drow, "cnt", 1, 0) or 0)
                don_total += cnt
                if st in don_by_status:
                    don_by_status[st] += cnt
                elif st:
                    don_by_status[st] = cnt
            payload["kpis"]["donations"] = {
                "total": don_total,
                "by_status": don_by_status,
            }

            # 6d. Top priorities (max 20) from the LATEST priority run of active disaster
            top_prio_rows = _safe_preview_query(
                cur,
                "dash_top_priorities",
                f"""
                WITH latest_pr AS (
                    SELECT run_id
                    FROM priority_runs
                    WHERE disaster_id = %s
                    ORDER BY run_id DESC
                    LIMIT 1
                )
                SELECT
                    ps.rank,
                    ps.camp_id,
                    c.name AS camp_name,
                    d.name AS district,
                    ps.score,
                    ps.run_id
                FROM priority_scores AS ps
                JOIN latest_pr AS lpr ON ps.run_id = lpr.run_id
                JOIN camps AS c ON ps.camp_id = c.camp_id
                JOIN districts AS d ON c.district_id = d.district_id
                WHERE 1=1
                {dist_pred}
                ORDER BY ps.rank ASC, ps.score DESC, ps.camp_id ASC
                LIMIT 20;
                """,
                (active_did, *dist_params),
            )
            payload["top_priorities"] = [
                {
                    "rank": int(_get_val(pr, "rank", 0, 0) or 0),
                    "camp_id": int(_get_val(pr, "camp_id", 1, 0) or 0),
                    "camp_name": str(_get_val(pr, "camp_name", 2, "")),
                    "district": str(_get_val(pr, "district", 3, "")),
                    "score": float(_get_val(pr, "score", 4, 0.0) or 0.0),
                    "run_id": int(_get_val(pr, "run_id", 5, 0) or 0),
                }
                for pr in top_prio_rows
            ]

            # 6e. Shortages summary (unmet request_items on non-draft, non-cancelled requests)
            short_tot_rows = _safe_preview_query(
                cur,
                "dash_shortages_totals",
                f"""
                SELECT
                    COUNT(*) AS open_lines,
                    COALESCE(SUM(ri.qty_requested - ri.qty_allocated), 0) AS unmet_qty_total
                FROM request_items AS ri
                JOIN requests AS r ON ri.request_id = r.request_id
                JOIN camps AS c ON r.camp_id = c.camp_id
                JOIN districts AS d ON c.district_id = d.district_id
                WHERE r.disaster_id = %s
                  AND r.is_draft = FALSE
                  AND r.status <> 'cancelled'
                  AND ri.approval_status <> 'rejected'
                  AND (ri.qty_requested - ri.qty_allocated) > 0
                {dist_pred};
                """,
                (active_did, *dist_params),
            )
            short_tot = short_tot_rows[0] if short_tot_rows else None
            short_item_rows = _safe_preview_query(
                cur,
                "dash_shortages_by_item",
                f"""
                SELECT
                    ri.item_id,
                    i.name AS item_name,
                    COALESCE(SUM(ri.qty_requested - ri.qty_allocated), 0) AS unmet_qty,
                    COUNT(DISTINCT r.camp_id) AS camps_affected
                FROM request_items AS ri
                JOIN requests AS r ON ri.request_id = r.request_id
                JOIN items AS i ON ri.item_id = i.item_id
                JOIN camps AS c ON r.camp_id = c.camp_id
                JOIN districts AS d ON c.district_id = d.district_id
                WHERE r.disaster_id = %s
                  AND r.is_draft = FALSE
                  AND r.status <> 'cancelled'
                  AND ri.approval_status <> 'rejected'
                  AND (ri.qty_requested - ri.qty_allocated) > 0
                {dist_pred}
                GROUP BY ri.item_id, i.name
                ORDER BY unmet_qty DESC, ri.item_id ASC
                LIMIT 10;
                """,
                (active_did, *dist_params),
            )
            payload["shortages_summary"] = {
                "open_lines": int(_get_val(short_tot, "open_lines", 0, 0) or 0),
                "unmet_qty_total": int(_get_val(short_tot, "unmet_qty_total", 1, 0) or 0),
                "by_item": [
                    {
                        "item_id": int(_get_val(sr, "item_id", 0, 0) or 0),
                        "item_name": str(_get_val(sr, "item_name", 1, "")),
                        "unmet_qty": int(_get_val(sr, "unmet_qty", 2, 0) or 0),
                        "camps_affected": int(_get_val(sr, "camps_affected", 3, 0) or 0),
                    }
                    for sr in short_item_rows
                ],
            }

            # 6f. Hub stock & expiry + active transfer counts per active hub (set-based CTEs)
            hub_stock_rows = _safe_preview_query(
                cur,
                "dash_hub_stock",
                f"""
                WITH stk AS (
                    SELECT
                        s.hub_id,
                        COUNT(*) FILTER (WHERE s.qty_available > 0) AS stock_lines,
                        COALESCE(SUM(s.qty_available), 0) AS stock_units
                    FROM stock AS s
                    GROUP BY s.hub_id
                ),
                bat AS (
                    SELECT
                        sb.hub_id,
                        COUNT(*) FILTER (
                            WHERE sb.qty_remaining > 0
                              AND sb.expiry_date IS NOT NULL
                              AND sb.expiry_date >= CURRENT_DATE
                              AND sb.expiry_date <= CURRENT_DATE + 2
                        ) AS batches_expiring_48h,
                        COUNT(*) FILTER (
                            WHERE sb.qty_remaining > 0
                              AND sb.expiry_date IS NOT NULL
                              AND sb.expiry_date < CURRENT_DATE
                        ) AS batches_expired
                    FROM stock_batches AS sb
                    GROUP BY sb.hub_id
                ),
                tr_in AS (
                    SELECT ht.to_hub_id AS hub_id, COUNT(*) AS active_transfers_in
                    FROM hub_transfers AS ht
                    WHERE ht.disaster_id = %s
                      AND ht.status IN ('suggested', 'approved', 'dispatched')
                    GROUP BY ht.to_hub_id
                ),
                tr_out AS (
                    SELECT ht.from_hub_id AS hub_id, COUNT(*) AS active_transfers_out
                    FROM hub_transfers AS ht
                    WHERE ht.disaster_id = %s
                      AND ht.status IN ('suggested', 'approved', 'dispatched')
                    GROUP BY ht.from_hub_id
                )
                SELECT
                    dh.hub_id,
                    o.name AS hub_name,
                    COALESCE(stk.stock_lines, 0) AS stock_lines,
                    COALESCE(stk.stock_units, 0) AS stock_units,
                    COALESCE(bat.batches_expiring_48h, 0) AS batches_expiring_48h,
                    COALESCE(bat.batches_expired, 0) AS batches_expired,
                    COALESCE(tr_in.active_transfers_in, 0) AS active_transfers_in,
                    COALESCE(tr_out.active_transfers_out, 0) AS active_transfers_out
                FROM disaster_hubs AS dh
                JOIN offices AS o ON dh.office_id = o.office_id
                JOIN districts AS d ON o.district_id = d.district_id
                LEFT JOIN stk ON stk.hub_id = dh.hub_id
                LEFT JOIN bat ON bat.hub_id = dh.hub_id
                LEFT JOIN tr_in ON tr_in.hub_id = dh.hub_id
                LEFT JOIN tr_out ON tr_out.hub_id = dh.hub_id
                WHERE dh.disaster_id = %s
                  AND dh.status = 'active'
                {dist_pred}
                ORDER BY dh.hub_id ASC;
                """,
                (active_did, active_did, active_did, *dist_params),
            )
            payload["hub_stock_summary"] = [
                {
                    "hub_id": int(_get_val(hr, "hub_id", 0, 0) or 0),
                    "hub_name": str(_get_val(hr, "hub_name", 1, "")),
                    "stock_lines": int(_get_val(hr, "stock_lines", 2, 0) or 0),
                    "stock_units": int(_get_val(hr, "stock_units", 3, 0) or 0),
                    "batches_expiring_48h": int(_get_val(hr, "batches_expiring_48h", 4, 0) or 0),
                    "batches_expired": int(_get_val(hr, "batches_expired", 5, 0) or 0),
                    "active_transfers_in": int(_get_val(hr, "active_transfers_in", 6, 0) or 0),
                    "active_transfers_out": int(_get_val(hr, "active_transfers_out", 7, 0) or 0),
                }
                for hr in hub_stock_rows
            ]

            # 7. GeoJSON Camps (OPEN by default; optional standby toggle)
            if include_standby:
                cur.execute(
                    f"""
                    SELECT c.camp_id, c.name, d.name AS district,
                           c.latitude, c.longitude,
                           COALESCE(dc.occupancy, 0) AS occupancy,
                           COALESCE(dc.damage_level, 1) AS damage_level,
                           COALESCE(dc.status, 'standby') AS status,
                           (dc.status IS NULL OR dc.status <> 'open') AS is_standby,
                           c.capacity,
                           cha.hub_id AS assigned_hub_id,
                           a_ho.name AS assigned_hub_name,
                           ps.score AS saw_score
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc
                        ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    LEFT JOIN camp_hub_assignments cha
                        ON cha.disaster_id = %s
                       AND cha.camp_id = c.camp_id
                       AND cha.assigned_to IS NULL
                    LEFT JOIN disaster_hubs a_dh
                        ON a_dh.hub_id = cha.hub_id
                       AND a_dh.disaster_id = cha.disaster_id
                    LEFT JOIN offices a_ho
                        ON a_ho.office_id = a_dh.office_id
                    LEFT JOIN priority_scores ps
                        ON ps.camp_id = c.camp_id
                       AND ps.run_id = (
                           SELECT pr.run_id
                           FROM priority_runs pr
                           WHERE pr.disaster_id = %s
                           ORDER BY pr.run_id DESC
                           LIMIT 1
                       )
                    WHERE c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                    {dist_pred}
                    ORDER BY c.camp_id ASC;
                    """,
                    (active_did, active_did, active_did, *dist_params),
                )
            else:
                cur.execute(
                    f"""
                    SELECT c.camp_id, c.name, d.name AS district,
                           c.latitude, c.longitude,
                           dc.occupancy, dc.damage_level, dc.status,
                           FALSE AS is_standby,
                           c.capacity,
                           cha.hub_id AS assigned_hub_id,
                           a_ho.name AS assigned_hub_name,
                           ps.score AS saw_score
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN camp_hub_assignments cha
                        ON cha.disaster_id = dc.disaster_id
                       AND cha.camp_id = dc.camp_id
                       AND cha.assigned_to IS NULL
                    LEFT JOIN disaster_hubs a_dh
                        ON a_dh.hub_id = cha.hub_id
                       AND a_dh.disaster_id = cha.disaster_id
                    LEFT JOIN offices a_ho
                        ON a_ho.office_id = a_dh.office_id
                    LEFT JOIN priority_scores ps
                        ON ps.camp_id = c.camp_id
                       AND ps.run_id = (
                           SELECT pr.run_id
                           FROM priority_runs pr
                           WHERE pr.disaster_id = %s
                           ORDER BY pr.run_id DESC
                           LIMIT 1
                       )
                    WHERE dc.disaster_id = %s
                      AND dc.status = 'open'
                      AND c.latitude IS NOT NULL
                      AND c.longitude IS NOT NULL
                    {dist_pred}
                    ORDER BY c.camp_id ASC;
                    """,
                    (active_did, active_did, *dist_params),
                )
            camp_geo_rows = cur.fetchall()

            # 7b. Set-based emergency camp flags (open escalated/override requests, combined with damage_level >= 4 below)
            emergency_rows = _safe_preview_query(
                cur,
                "dash_camp_emergency",
                f"""
                SELECT DISTINCT r.camp_id
                FROM districts d
                JOIN camps c ON c.district_id = d.district_id
                JOIN requests r ON r.camp_id = c.camp_id
                WHERE r.disaster_id = %s
                  AND r.is_draft = FALSE
                  AND r.status IN ('pending', 'partially_allocated')
                  AND (r.escalated = TRUE OR r.emergency_override_approved = TRUE)
                  {dist_pred};
                """,
                (active_did, *dist_params),
            )
            emergency_camp_ids = {
                int(_get_val(er, "camp_id", 0))
                for er in emergency_rows
                if _get_val(er, "camp_id", 0) is not None
            }

            # 8. GeoJSON Hubs (ACTIVE by default; optional standby toggle)
            if include_standby:
                cur.execute(
                    f"""
                    SELECT COALESCE(dh.hub_id, o.office_id) AS hub_id,
                           o.name, d.name AS district,
                           o.latitude, o.longitude,
                           COALESCE(dh.status, 'standby') AS status,
                           (dh.hub_id IS NULL OR dh.status <> 'active') AS is_standby
                    FROM offices o
                    JOIN districts d ON o.district_id = d.district_id
                    LEFT JOIN disaster_hubs dh
                        ON dh.office_id = o.office_id AND dh.disaster_id = %s
                    WHERE o.active = TRUE
                      AND o.latitude IS NOT NULL
                      AND o.longitude IS NOT NULL
                    {dist_pred}
                    ORDER BY o.office_id ASC;
                    """,
                    (active_did, *dist_params),
                )
            else:
                cur.execute(
                    f"""
                    SELECT dh.hub_id, o.name, d.name AS district,
                           o.latitude, o.longitude, dh.status,
                           FALSE AS is_standby
                    FROM disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    JOIN districts d ON o.district_id = d.district_id
                    WHERE dh.disaster_id = %s
                      AND dh.status = 'active'
                      AND o.latitude IS NOT NULL
                      AND o.longitude IS NOT NULL
                    {dist_pred}
                    ORDER BY dh.hub_id ASC;
                    """,
                    (active_did, *dist_params),
                )
            hub_geo_rows = cur.fetchall()

            # 8b. Camp-to-Hub LineString links FeatureCollection (open+active by default)
            link_standby_clause = "" if include_standby else "AND dc.status = 'open' AND dh.status = 'active'"
            link_rows = _safe_preview_query(
                cur,
                "dash_map_links",
                f"""
                SELECT cha.camp_id, cha.hub_id,
                       c.name AS camp_name, o.name AS hub_name, d.name AS district,
                       c.latitude AS camp_lat, c.longitude AS camp_lon,
                       o.latitude AS hub_lat, o.longitude AS hub_lon,
                       COALESCE(dc.status, 'standby') AS camp_status,
                       COALESCE(dh.status, 'standby') AS hub_status
                FROM camp_hub_assignments cha
                JOIN camps c ON cha.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                JOIN disaster_hubs dh ON cha.hub_id = dh.hub_id AND dh.disaster_id = cha.disaster_id
                JOIN offices o ON dh.office_id = o.office_id
                LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = cha.disaster_id
                WHERE cha.disaster_id = %s
                  AND cha.assigned_to IS NULL
                  AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                  AND o.latitude IS NOT NULL AND o.longitude IS NOT NULL
                  {link_standby_clause}
                  {dist_pred}
                ORDER BY cha.camp_id ASC, cha.hub_id ASC;
                """,
                (active_did, *dist_params),
            )
            link_features: List[Dict[str, Any]] = []
            for lrow in link_rows:
                c_coords = _safe_coord_pair(
                    _get_val(lrow, "camp_lon", 6),
                    _get_val(lrow, "camp_lat", 5),
                )
                h_coords = _safe_coord_pair(
                    _get_val(lrow, "hub_lon", 8),
                    _get_val(lrow, "hub_lat", 7),
                )
                if c_coords is None or h_coords is None:
                    continue
                c_st = str(_get_val(lrow, "camp_status", 9, "open"))
                h_st = str(_get_val(lrow, "hub_status", 10, "active"))
                link_standby = (c_st != "open" or h_st != "active")
                l_props: Dict[str, Any] = {
                    "kind": "camp_hub_link",
                    "camp_id": int(_get_val(lrow, "camp_id", 0)),
                    "hub_id": int(_get_val(lrow, "hub_id", 1)),
                    "camp_name": str(_get_val(lrow, "camp_name", 2, "")),
                    "hub_name": str(_get_val(lrow, "hub_name", 3, "")),
                    "district": str(_get_val(lrow, "district", 4, "")),
                    "camp_status": c_st,
                    "hub_status": h_st,
                }
                if include_standby or link_standby:
                    l_props["standby"] = link_standby
                link_features.append(
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [c_coords, h_coords],
                        },
                        "properties": l_props,
                    }
                )
            payload["map_links_geojson"] = {
                "type": "FeatureCollection",
                "features": link_features,
            }

        features: List[Dict[str, Any]] = []
        for crow in camp_geo_rows:
            coords = _safe_coord_pair(
                _get_val(crow, "longitude", 4),
                _get_val(crow, "latitude", 3),
            )
            if coords is None:
                continue
            camp_id_val = int(_get_val(crow, "camp_id", 0))
            cap_raw = _get_val(crow, "capacity", 9, None)
            hub_id_raw = _get_val(crow, "assigned_hub_id", 10, None)
            hub_name_raw = _get_val(crow, "assigned_hub_name", 11, None)
            saw_raw = _get_val(crow, "saw_score", 12, None)
            is_sb = bool(_get_val(crow, "is_standby", 8, False))
            dmg_val = int(_get_val(crow, "damage_level", 6, 1) or 1)
            props: Dict[str, Any] = {
                "kind": "camp",
                "id": camp_id_val,
                "camp_id": camp_id_val,
                "name": str(_get_val(crow, "name", 1, "")),
                "district": str(_get_val(crow, "district", 2, "")),
                "occupancy": int(_get_val(crow, "occupancy", 5, 0) or 0),
                "capacity": int(cap_raw) if cap_raw is not None else None,
                "damage_level": dmg_val,
                "status": str(_get_val(crow, "status", 7, "open")),
                "saw_score": float(saw_raw) if saw_raw is not None else None,
                "assigned_hub_id": int(hub_id_raw) if hub_id_raw is not None else None,
                "assigned_hub_name": str(hub_name_raw) if hub_name_raw is not None else None,
                "emergency": (camp_id_val in emergency_camp_ids) or (dmg_val >= 4),
            }
            if include_standby or is_sb:
                props["standby"] = is_sb
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": coords},
                    "properties": props,
                }
            )

        for hrow in hub_geo_rows:
            coords = _safe_coord_pair(
                _get_val(hrow, "longitude", 4),
                _get_val(hrow, "latitude", 3),
            )
            if coords is None:
                continue
            hub_id_val = int(_get_val(hrow, "hub_id", 0))
            hub_status = str(_get_val(hrow, "status", 5, "active"))
            is_sb = bool(_get_val(hrow, "is_standby", 6, False))
            props = {
                "kind": "hub",
                "id": hub_id_val,
                "hub_id": hub_id_val,
                "name": str(_get_val(hrow, "name", 1, "")),
                "district": str(_get_val(hrow, "district", 2, "")),
                "status": hub_status,
                "active": hub_status == "active",
            }
            if include_standby or is_sb:
                props["standby"] = is_sb
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": coords},
                    "properties": props,
                }
            )

        payload["map_geojson"] = {
            "type": "FeatureCollection",
            "features": features,
        }

        # 9. Forecast vs Actual summary (uses vectorized prediction + cached model)
        fva_conn = (
            _DistrictFvaConnProxy(conn, dist_pred, dist_params)
            if dist_pred
            else conn
        )
        fva = get_forecast_vs_actual(
            fva_conn,
            active_did,
            target_date=resolved_date,
            wait_for_model=False,
        )
        payload["forecast_vs_actual"] = fva
        payload["model"] = fva.get("model", payload["model"])
        payload["forecast_metrics"] = get_forecast_metrics(conn, active_did)

    finally:
        conn.close()

    return _render_dashboard_response(request, format, user, payload)


def _render_dashboard_response(
    request: Request,
    format_param: Optional[str],
    user: Dict[str, Any],
    payload: Dict[str, Any],
):
    wants_json = (
        (format_param is not None and format_param.strip().lower() == "json")
        or "application/json" in request.headers.get("accept", "").lower()
    )
    template_exists = (_TEMPLATE_DIR / "admin_dashboard.html").is_file()

    if wants_json or not template_exists:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=jsonable_encoder(payload),
        )

    return templates.TemplateResponse(
        request=request,
        name="admin_dashboard.html",
        context={
            **payload,
            "request": request,
            "user": user,
            "current_user": user,
        },
    )


@router.post("/admin/forecast/retrain")
def retrain_forecast_endpoint(
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """
    Admin-only endpoint to force-retrain the blended QRF model and report holdout
    metrics plus open-camp forecast coverage. Read-only on the database.
    """
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            active_did = int(get_active_disaster_id(cur))
            cur.execute(
                """
                WITH update_counts AS (
                    SELECT camp_id, COUNT(*) AS n_updates
                    FROM camp_daily_updates
                    WHERE disaster_id = %s
                    GROUP BY camp_id
                )
                SELECT
                    COUNT(*) AS open_camps,
                    COUNT(*) FILTER (WHERE COALESCE(uc.n_updates, 0) >= %s) AS qrf_eligible_camps
                FROM disaster_camps dc
                LEFT JOIN update_counts uc ON uc.camp_id = dc.camp_id
                WHERE dc.disaster_id = %s
                  AND dc.status = 'open';
                """,
                (active_did, COLD_START_MIN_UPDATES, active_did),
            )
            camp_cnt_row = cur.fetchone()

        open_camps = max(0, int(_get_val(camp_cnt_row, "open_camps", 0, 0) or 0))
        qrf_eligible = min(
            open_camps,
            max(0, int(_get_val(camp_cnt_row, "qrf_eligible_camps", 1, 0) or 0)),
        )

        retrain_result = retrain_forecast_model(conn=conn, disaster_id=active_did)
        if retrain_result["qrf_usable"]:
            camps_by_source = {
                "qrf_synthetic_pilot": qrf_eligible,
                "sphere_baseline": max(0, open_camps - qrf_eligible),
            }
        else:
            camps_by_source = {
                "qrf_synthetic_pilot": 0,
                "sphere_baseline": open_camps,
            }

        payload = {
            "status": retrain_result["status"],
            "disaster_id": active_did,
            "model_version": retrain_result["model_version"],
            "qrf_usable": retrain_result["qrf_usable"],
            "training_rows": retrain_result["training_rows"],
            "camps_by_source": camps_by_source,
            "metrics": retrain_result["metrics"],
            "real_data_error": retrain_result["real_data_error"],
        }
        return JSONResponse(status_code=status.HTTP_200_OK, content=jsonable_encoder(payload))
    except HTTPException:
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Forecast retrain failed: {exc}",
        )
    finally:
        conn.close()
