"""
priority_router.py (Owner: Member C)
=====================================
FastAPI router for Disaster-Scoped Camp Priority Ranking operations.

Endpoints:
  - POST /priority/run     : Runs SAW priority engine for open disaster camps and stores results.
  - GET  /priority/latest  : Fetches or displays newest ranking for the active disaster.
"""

import os
import sys
import json
import math
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

import psycopg2.extras
from fastapi import APIRouter, Depends, Request, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn
from deps import require_role, get_active_disaster_id
from engines.priority_engine import compute_priority, DEFAULT_SAW_WEIGHTS, DEFAULT_TIME_CAP_HOURS

templates = Jinja2Templates(directory=os.path.join(PROJECT_ROOT, "templates"))
router = APIRouter(prefix="/priority", tags=["priority"])

PRIORITY_WEIGHTS_DISCLOSURE = (
    "SAW weights are set by the project team (no DDMA office visit or endorsement); "
    "priority scores are relative within the active disaster. Demand rates use "
    "KSDMA Orange Book / Sphere 2018 where cited (FW01) and TEAM_ASSUMPTION placeholders otherwise."
)


def get_weights_and_time_cap():
    """Loads configured SAW weights and time cap from config.py or defaults."""
    try:
        from config import SAW_WEIGHTS, TIME_CAP_HOURS
        return SAW_WEIGHTS, TIME_CAP_HOURS
    except ImportError:
        return DEFAULT_SAW_WEIGHTS, DEFAULT_TIME_CAP_HOURS


def resolve_effective_damage_and_tier(
    damage_level: Optional[int],
    damage_override: Optional[bool],
    damage_assessment_json: Any,
) -> Tuple[int, bool, Optional[str]]:
    """
    Derive the effective 1..5 damage_level and 8-question assessment tier.

    - ``damage_override == True`` preserves the admin's manual ``disaster_camps.damage_level``.
    - ``damage_override == False`` uses ``disaster_camps.damage_level`` normally,
      or falls back to ``computed_levels.damage_level`` if an assessment recorded
      ``damage_override_respected == True`` and override was later turned off.
    - ``assessment_tier`` comes from ``damage_assessment_json['scores']['tier']``
      (``Minor`` | ``Moderate`` | ``Severe``) when present, else ``None``.
    """
    override_flag = bool(damage_override)
    base_lvl = 1 if damage_level is None else max(1, min(5, int(damage_level)))

    assessment: Dict[str, Any] = {}
    if isinstance(damage_assessment_json, dict):
        assessment = damage_assessment_json
    elif isinstance(damage_assessment_json, str) and damage_assessment_json.strip():
        try:
            parsed = json.loads(damage_assessment_json)
            if isinstance(parsed, dict):
                assessment = parsed
        except Exception:
            assessment = {}

    tier_val = (assessment.get("scores") or {}).get("tier")
    assessment_tier = str(tier_val) if tier_val is not None else None

    computed_lvl = (assessment.get("computed_levels") or {}).get("damage_level")
    if (
        not override_flag
        and assessment.get("damage_override_respected") is True
        and computed_lvl is not None
    ):
        effective_lvl = max(1, min(5, int(computed_lvl)))
    else:
        effective_lvl = base_lvl

    return effective_lvl, override_flag, assessment_tier


def build_priority_score_rows(
    run_id: int, ranked: List[Dict[str, Any]]
) -> List[Tuple[int, int, float, int, str]]:
    """Build parameter tuples matching the priority_scores insert column order."""
    return [
        (
            run_id,
            item["camp_id"],
            item["score"],
            item["rank"],
            json.dumps(item["breakdown"]),
        )
        for item in ranked
    ]


def insert_priority_scores_batch(
    cur,
    run_id: int,
    ranked: List[Dict[str, Any]],
    page_size: int = 1000,
) -> int:
    """
    Insert all ranked priority_scores rows for a run in one batch statement
    using ``psycopg2.extras.execute_values``.
    """
    if not ranked:
        return 0
    rows = build_priority_score_rows(run_id, ranked)
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown)
        VALUES %s;
        """,
        rows,
        page_size=page_size,
    )
    return len(rows)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Attach UTC tzinfo to naive datetimes so aware UTC arithmetic stays safe."""
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@router.post("/run")
def run_priority_calculation(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """
    Executes a new SAW priority ranking run across open camps in the active disaster.
    """
    conn = get_conn()
    weights, time_cap = get_weights_and_time_cap()
    now = datetime.now(timezone.utc)

    try:
        with conn.cursor() as cur:
            disaster_id = int(user.get("disaster_id") or get_active_disaster_id(cur))
            cur.execute(
                """
                SELECT
                    c.camp_id,
                    c.name,
                    d.name AS district,
                    dc.occupancy,
                    dc.children_count,
                    dc.elderly_count,
                    dc.pregnant_count,
                    dc.disabled_count,
                    dc.damage_level,
                    dc.access_difficulty,
                    dc.last_supply_at,
                    dc.created_at,
                    COALESCE(BOOL_OR(r.escalated), FALSE) AS has_escalation,
                    MIN(r.created_at) AS oldest_open_request_at,
                    COALESCE(dc.damage_override, FALSE) AS damage_override,
                    dc.damage_assessment_json
                FROM disaster_camps dc
                JOIN camps c ON dc.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN requests r
                    ON r.disaster_id = dc.disaster_id
                   AND r.camp_id = dc.camp_id
                   AND r.is_draft = FALSE
                   AND r.status IN ('pending', 'partially_allocated')
                WHERE dc.disaster_id = %s
                  AND dc.status = 'open'
                GROUP BY
                    c.camp_id, c.name, d.name, dc.occupancy, dc.children_count, dc.elderly_count,
                    dc.pregnant_count, dc.disabled_count, dc.damage_level, dc.access_difficulty,
                    dc.last_supply_at, dc.created_at, dc.damage_override, dc.damage_assessment_json
                ORDER BY c.camp_id;
                """,
                (disaster_id,),
            )
            rows = cur.fetchall()

            if not rows:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No open camps found in the active disaster to rank.",
                )

            camp_dicts = []
            meta_by_camp: Dict[int, Dict[str, Any]] = {}
            for r in rows:
                dmg_override_raw = r[14] if len(r) > 14 else False
                assessment_raw = r[15] if len(r) > 15 else None
                eff_damage, ovr_flag, tier = resolve_effective_damage_and_tier(
                    r[8], dmg_override_raw, assessment_raw
                )
                camp_dicts.append({
                    "camp_id": r[0],
                    "name": r[1],
                    "district": r[2],
                    "occupancy": r[3],
                    "children_count": r[4],
                    "elderly_count": r[5],
                    "pregnant_count": r[6],
                    "disabled_count": r[7],
                    "damage_level": eff_damage,
                    "access_difficulty": r[9],
                    "last_supply_at": _ensure_utc(r[10]),
                    "created_at": _ensure_utc(r[11]),
                    "has_escalation": r[12],
                    "oldest_open_request_at": _ensure_utc(r[13]),
                    "damage_override": ovr_flag,
                    "assessment_tier": tier,
                })
                meta_by_camp[r[0]] = {
                    "damage_override": ovr_flag,
                    "assessment_tier": tier,
                }

            ranked = compute_priority(camp_dicts, weights=weights, now=now, time_cap_hours=time_cap)

            run_by_id = user.get("user_id") if isinstance(user, dict) else 1
            cur.execute(
                """
                INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                VALUES (%s, %s, %s, %s)
                RETURNING run_id;
                """,
                (disaster_id, now, run_by_id, json.dumps(weights)),
            )
            run_id = cur.fetchone()[0]

            insert_priority_scores_batch(cur, run_id, ranked)

            for item in ranked:
                meta = meta_by_camp.get(item["camp_id"], {})
                item["damage_override"] = meta.get("damage_override", False)
                item["assessment_tier"] = meta.get("assessment_tier")

        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to calculate and store priority ranking: {e}",
        )
    finally:
        conn.close()

    accept_header = request.headers.get("accept", "")
    if "text/html" in accept_header:
        return RedirectResponse(url="/priority/latest", status_code=status.HTTP_303_SEE_OTHER)

    return {
        "status": "ok",
        "disaster_id": disaster_id,
        "run_id": run_id,
        "run_at": now.isoformat(),
        "camps_ranked": len(ranked),
        "rankings": ranked,
    }


@router.get("/latest")
def get_latest_priority(
    request: Request,
    district: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=50),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """
    Retrieves newest SAW priority ranking for the active disaster with
    optional district filtering and deterministic pagination.
    """
    conn = get_conn()
    run_meta = None
    scores_list: List[Dict[str, Any]] = []
    district_clean = district.strip() if district is not None and district.strip() else None
    total_count = 0
    districts_list: List[str] = []

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT name FROM districts ORDER BY name ASC;")
            districts_list = [
                str(drow[0]) for drow in (cur.fetchall() or []) if drow and drow[0] is not None
            ]

            disaster_id = int(user.get("disaster_id") or get_active_disaster_id(cur))
            cur.execute(
                """
                SELECT pr.run_id, pr.run_at, pr.weights_json, u.full_name, u.username
                FROM priority_runs pr
                LEFT JOIN users u ON pr.run_by = u.user_id
                WHERE pr.disaster_id = %s
                ORDER BY pr.run_id DESC
                LIMIT 1;
                """,
                (disaster_id,),
            )
            run_row = cur.fetchone()

            if run_row:
                weights = run_row[2] if isinstance(run_row[2], dict) else json.loads(run_row[2])
                run_meta = {
                    "run_id": run_row[0],
                    "disaster_id": disaster_id,
                    "run_at": run_row[1],
                    "weights": weights,
                    "run_by": run_row[3] or run_row[4] or "Admin Control Room",
                }

                if district_clean is None:
                    district_predicate = ""
                    district_params: Tuple[Any, ...] = ()
                elif district_clean.isdigit():
                    district_predicate = "AND d.district_id = %s"
                    district_params = (int(district_clean),)
                else:
                    district_predicate = "AND LOWER(d.name) = LOWER(%s)"
                    district_params = (district_clean,)

                cur.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM priority_scores ps
                    JOIN camps c ON ps.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE ps.run_id = %s
                    {district_predicate};
                    """,
                    (run_meta["run_id"], *district_params),
                )
                total_count = int(cur.fetchone()[0])

                offset = (page - 1) * per_page
                cur.execute(
                    f"""
                    SELECT
                        ps.rank,
                        ps.score,
                        ps.breakdown,
                        c.camp_id,
                        c.name,
                        d.name AS district,
                        COALESCE(dc.occupancy, 0) AS occupancy,
                        COALESCE(BOOL_OR(r.escalated), FALSE) AS has_escalation,
                        COALESCE(dc.damage_override, FALSE) AS damage_override,
                        dc.damage_assessment_json
                    FROM priority_scores ps
                    JOIN camps c ON ps.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc
                        ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    LEFT JOIN requests r
                        ON r.camp_id = c.camp_id
                       AND r.disaster_id = %s
                       AND r.status IN ('pending', 'partially_allocated')
                    WHERE ps.run_id = %s
                    {district_predicate}
                    GROUP BY
                        ps.rank, ps.score, ps.breakdown, c.camp_id, c.name, d.name,
                        dc.occupancy, dc.damage_override, dc.damage_assessment_json
                    ORDER BY ps.rank ASC, ps.score DESC, c.camp_id ASC
                    LIMIT %s OFFSET %s;
                    """,
                    (disaster_id, disaster_id, run_meta["run_id"], *district_params, per_page, offset),
                )

                for r in cur.fetchall():
                    breakdown = r[2] if isinstance(r[2], dict) else json.loads(r[2])
                    dmg_override_raw = r[8] if len(r) > 8 else False
                    assessment_raw = r[9] if len(r) > 9 else None
                    _, ovr_flag, tier = resolve_effective_damage_and_tier(
                        None, dmg_override_raw, assessment_raw
                    )
                    scores_list.append({
                        "rank": r[0],
                        "score": float(r[1]),
                        "breakdown": breakdown,
                        "camp_id": r[3],
                        "name": r[4],
                        "district": r[5],
                        "occupancy": r[6],
                        "has_escalation": r[7],
                        "damage_override": ovr_flag,
                        "assessment_tier": tier,
                    })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error reading latest priority scores: {e}",
        )
    finally:
        conn.close()

    total_pages = max(1, math.ceil(total_count / per_page))
    pagination = {
        "page": page,
        "per_page": per_page,
        "total": total_count,
        "total_count": total_count,
        "total_pages": total_pages,
        "district": district_clean,
    }

    configured_weights, time_cap = get_weights_and_time_cap()
    active_weights = (
        dict(run_meta["weights"])
        if run_meta and isinstance(run_meta.get("weights"), dict)
        else dict(configured_weights)
    )
    weights_payload = {
        **active_weights,
        "weights": active_weights,
        "time_cap_hours": time_cap,
        "status": "TEAM_ASSUMPTION",
        "disclosure": PRIORITY_WEIGHTS_DISCLOSURE,
    }
    has_run = run_meta is not None
    if not has_run:
        empty_message: Optional[str] = "No priority ranking run has been calculated yet."
    elif not scores_list:
        empty_message = "No ranked camps match the current page or district filter."
    else:
        empty_message = None

    wants_json_param = format is not None and format.strip().lower() == "json"
    accept_header = request.headers.get("accept", "")
    accept_lower = accept_header.lower()
    wants_json_accept = (
        "application/json" in accept_lower
        and "text/html" not in accept_lower
        and "text/*" not in accept_lower
        and "*/*" not in accept_lower
    )
    if not (wants_json_param or wants_json_accept):
        return templates.TemplateResponse(
            request=request,
            name="admin_priority.html",
            context={
                "request": request,
                "user": user,
                "run": run_meta,
                "scores": scores_list,
                "ranking": scores_list,
                "items": scores_list,
                "configured_weights": configured_weights,
                "time_cap": time_cap,
                "weights": weights_payload,
                "total": total_count,
                "total_count": total_count,
                "total_pages": total_pages,
                "page": page,
                "per_page": per_page,
                "pagination": pagination,
                "district": district_clean,
                "districts": districts_list,
                "has_run": has_run,
                "empty_message": empty_message,
            },
        )

    return {
        "run": run_meta,
        "ranking": scores_list,
        "scores": scores_list,
        "items": scores_list,
        "weights": weights_payload,
        "configured_weights": configured_weights,
        "time_cap": time_cap,
        "total": total_count,
        "total_count": total_count,
        "total_pages": total_pages,
        "page": page,
        "per_page": per_page,
        "district": district_clean,
        "districts": districts_list,
        "has_run": has_run,
        "empty_message": empty_message,
        "pagination": pagination,
    }


@router.get("", include_in_schema=False)
def priority_index():
    return RedirectResponse(url="/priority/latest")
