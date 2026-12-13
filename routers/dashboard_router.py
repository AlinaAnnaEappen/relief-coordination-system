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

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import require_role
from engines.forecast_engine import get_forecast_vs_actual

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_TEMPLATE_DIR = _PROJECT_ROOT / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATE_DIR))

_REQUEST_STATUSES = ("pending", "partially_allocated", "fulfilled", "cancelled")
_ALLOCATION_STATUSES = ("planned", "dispatched", "delivered", "cancelled")


def _empty_dashboard_payload(target_date_str: str) -> Dict[str, Any]:
    empty_model = {
        "is_synthetic_trained": False,
        "training_rows": {"synthetic": 0, "real": 0},
        "has_real_data": False,
    }
    return {
        "disaster": None,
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
        },
        "triage": {
            "anomalies": 0,
            "inactive_camps": 0,
            "unlisted_requests": 0,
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
        "model": dict(empty_model),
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
    return [lon, lat]


def _get_val(row: Any, key: str, idx: int, default: Any = None) -> Any:
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    return row[idx] if idx < len(row) else default


@router.get("")
def get_dashboard(
    request: Request,
    disaster_id: Optional[int] = Query(None),
    format: Optional[str] = Query(None),
    include_standby: bool = Query(False),
    target_date: Optional[date] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """
    Read-only admin dashboard endpoint returning KPIs, triage flags,
    forecast-vs-actual, and GeoJSON features for the active or specified disaster.
    """
    resolved_date = target_date or date.today()
    payload = _empty_dashboard_payload(resolved_date.isoformat())

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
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

            # 2. Open camps, occupancy, needing supply, and 2-day inactivity triage count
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

            # 7. GeoJSON Camps (OPEN by default; optional standby toggle)
            if include_standby:
                cur.execute(
                    """
                    SELECT c.camp_id, c.name, d.name AS district,
                           c.latitude, c.longitude,
                           COALESCE(dc.occupancy, 0) AS occupancy,
                           COALESCE(dc.damage_level, 1) AS damage_level,
                           COALESCE(dc.status, 'standby') AS status,
                           (dc.status IS NULL OR dc.status <> 'open') AS is_standby
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc
                        ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC;
                    """,
                    (active_did,),
                )
            else:
                cur.execute(
                    """
                    SELECT c.camp_id, c.name, d.name AS district,
                           c.latitude, c.longitude,
                           dc.occupancy, dc.damage_level, dc.status,
                           FALSE AS is_standby
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE dc.disaster_id = %s
                      AND dc.status = 'open'
                      AND c.latitude IS NOT NULL
                      AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC;
                    """,
                    (active_did,),
                )
            camp_geo_rows = cur.fetchall()

            # 8. GeoJSON Hubs (ACTIVE by default; optional standby toggle)
            if include_standby:
                cur.execute(
                    """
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
                    ORDER BY o.office_id ASC;
                    """,
                    (active_did,),
                )
            else:
                cur.execute(
                    """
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
                    ORDER BY dh.hub_id ASC;
                    """,
                    (active_did,),
                )
            hub_geo_rows = cur.fetchall()

        features: List[Dict[str, Any]] = []
        for crow in camp_geo_rows:
            coords = _safe_coord_pair(
                _get_val(crow, "longitude", 4),
                _get_val(crow, "latitude", 3),
            )
            if coords is None:
                continue
            is_sb = bool(_get_val(crow, "is_standby", 8, False))
            props: Dict[str, Any] = {
                "kind": "camp",
                "id": int(_get_val(crow, "camp_id", 0)),
                "name": str(_get_val(crow, "name", 1, "")),
                "district": str(_get_val(crow, "district", 2, "")),
                "occupancy": int(_get_val(crow, "occupancy", 5, 0) or 0),
                "damage_level": int(_get_val(crow, "damage_level", 6, 1) or 1),
                "status": str(_get_val(crow, "status", 7, "open")),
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
            is_sb = bool(_get_val(hrow, "is_standby", 6, False))
            props = {
                "kind": "hub",
                "id": int(_get_val(hrow, "hub_id", 0)),
                "name": str(_get_val(hrow, "name", 1, "")),
                "district": str(_get_val(hrow, "district", 2, "")),
                "status": str(_get_val(hrow, "status", 5, "active")),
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
        fva = get_forecast_vs_actual(conn, active_did, target_date=resolved_date)
        payload["forecast_vs_actual"] = fva
        payload["model"] = fva.get("model", payload["model"])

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
