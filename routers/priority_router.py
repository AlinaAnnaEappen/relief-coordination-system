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
from datetime import datetime
from typing import Dict, Any

from fastapi import APIRouter, Depends, Request, HTTPException, status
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


def get_weights_and_time_cap():
    """Loads configured SAW weights and time cap from config.py or defaults."""
    try:
        from config import SAW_WEIGHTS, TIME_CAP_HOURS
        return SAW_WEIGHTS, TIME_CAP_HOURS
    except ImportError:
        return DEFAULT_SAW_WEIGHTS, DEFAULT_TIME_CAP_HOURS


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
    now = datetime.now()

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
                    MIN(r.created_at) AS oldest_open_request_at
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
                    dc.last_supply_at, dc.created_at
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
            for r in rows:
                camp_dicts.append({
                    "camp_id": r[0],
                    "name": r[1],
                    "district": r[2],
                    "occupancy": r[3],
                    "children_count": r[4],
                    "elderly_count": r[5],
                    "pregnant_count": r[6],
                    "disabled_count": r[7],
                    "damage_level": r[8],
                    "access_difficulty": r[9],
                    "last_supply_at": r[10],
                    "created_at": r[11],
                    "has_escalation": r[12],
                    "oldest_open_request_at": r[13],
                })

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

            for item in ranked:
                cur.execute(
                    """
                    INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown)
                    VALUES (%s, %s, %s, %s, %s);
                    """,
                    (
                        run_id,
                        item["camp_id"],
                        item["score"],
                        item["rank"],
                        json.dumps(item["breakdown"]),
                    ),
                )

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
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """Retrieves newest SAW priority ranking for the active disaster."""
    conn = get_conn()
    run_meta = None
    scores_list = []

    try:
        with conn.cursor() as cur:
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

                cur.execute(
                    """
                    SELECT
                        ps.rank,
                        ps.score,
                        ps.breakdown,
                        c.camp_id,
                        c.name,
                        d.name AS district,
                        COALESCE(dc.occupancy, 0) AS occupancy,
                        COALESCE(BOOL_OR(r.escalated), FALSE) AS has_escalation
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
                    GROUP BY ps.rank, ps.score, ps.breakdown, c.camp_id, c.name, d.name, dc.occupancy
                    ORDER BY ps.rank ASC;
                    """,
                    (disaster_id, disaster_id, run_meta["run_id"]),
                )

                for r in cur.fetchall():
                    breakdown = r[2] if isinstance(r[2], dict) else json.loads(r[2])
                    scores_list.append({
                        "rank": r[0],
                        "score": float(r[1]),
                        "breakdown": breakdown,
                        "camp_id": r[3],
                        "name": r[4],
                        "district": r[5],
                        "occupancy": r[6],
                        "has_escalation": r[7],
                    })
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error reading latest priority scores: {e}",
        )
    finally:
        conn.close()

    accept_header = request.headers.get("accept", "")
    if "text/html" in accept_header or "text/*" in accept_header or "*/*" in accept_header:
        configured_weights, time_cap = get_weights_and_time_cap()
        return templates.TemplateResponse(
            request=request,
            name="admin_priority.html",
            context={
                "request": request,
                "user": user,
                "run": run_meta,
                "scores": scores_list,
                "configured_weights": configured_weights,
                "time_cap": time_cap,
            },
        )

    return {"run": run_meta, "ranking": scores_list}


@router.get("", include_in_schema=False)
def priority_index():
    return RedirectResponse(url="/priority/latest")
