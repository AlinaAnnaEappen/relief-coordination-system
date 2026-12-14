"""
forecast_router.py (Owner: Member C)
====================================
Read-only JSON endpoint exposing QRF / Sphere-baseline demand forecasts for
relief camps:
  - GET /forecast/camp/{camp_id}
"""

import os
import sys
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
import psycopg2.extras

from database import get_conn
from deps import get_active_disaster_id, require_role
from engines.forecast_engine import (
    forecast_demand,
    get_blended_model,
    get_core_forecast_items,
    load_camp_forecast_context,
    qrf_usable,
    warmup_model_async,
)

router = APIRouter(prefix="/forecast", tags=["forecast"])


def _should_auto_warmup() -> bool:
    """Return True unless FORECAST_WARMUP=0 or running inside unittest/pytest."""
    if os.environ.get("FORECAST_WARMUP", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    if "unittest" in sys.modules or "pytest" in sys.modules:
        return False
    return True


if _should_auto_warmup():
    warmup_model_async()


@router.get("/camp/{camp_id}")
def get_camp_forecast(
    camp_id: int,
    disaster_id: Optional[int] = Query(None),
    item_id: Optional[int] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin", "camp_officer")),
):
    """
    Return per-item demand forecast intervals ``[low, median, high]`` for a camp.

    - Admins may query any camp.
    - Camp officers may query only their own assigned camp (403 otherwise).
    - Read-only: never writes to the database.
    """
    role = user.get("role")
    if role == "camp_officer":
        user_camp_id = user.get("camp_id")
        if user_camp_id is None or int(user_camp_id) != camp_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Camp officers can only view forecasts for their own assigned camp.",
            )

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            active_disaster_id = (
                int(disaster_id)
                if disaster_id is not None
                else get_active_disaster_id(cur)
            )

            cur.execute("SELECT camp_id FROM camps WHERE camp_id = %s;", (camp_id,))
            if cur.fetchone() is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Camp #{camp_id} not found.",
                )

            if item_id is not None:
                cur.execute(
                    """
                    SELECT item_id, item_code, name, group_code, unit, item_type
                    FROM items
                    WHERE item_id = %s;
                    """,
                    (item_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Item #{item_id} not found.",
                    )
                target_items = [dict(row)]
            else:
                eligible_codes = [e["item_code"] for e in get_core_forecast_items()]
                cur.execute(
                    """
                    SELECT item_id, item_code, name, group_code, unit, item_type
                    FROM items
                    WHERE active = TRUE
                      AND item_code = ANY(%s)
                    ORDER BY item_id ASC;
                    """,
                    (eligible_codes,),
                )
                target_items = [dict(r) for r in cur.fetchall()]

        ctx = load_camp_forecast_context(conn, active_disaster_id, camp_id)

        bundle = None
        if qrf_usable():
            try:
                bundle = get_blended_model(conn=conn, disaster_id=active_disaster_id)
            except Exception:
                bundle = None

        items_out: List[Dict[str, Any]] = []
        for it in target_items:
            pred = forecast_demand(
                occupancy=ctx["occupancy"],
                vulnerable_share=ctx["vulnerable_share"],
                damage_level=ctx["damage_level"],
                access_difficulty=ctx["access_difficulty"],
                item_group=it["group_code"],
                day_index=ctx["day_index"],
                item_code=it["item_code"],
                n_updates=ctx["n_updates"],
                is_known_camp=ctx["is_known_camp"],
                model_bundle=bundle,
            )
            items_out.append(
                {
                    "item_id": int(it["item_id"]),
                    "item_code": str(it["item_code"]),
                    "name": str(it["name"]),
                    "unit": str(it["unit"]),
                    "low": pred["low"],
                    "median": pred["median"],
                    "high": pred["high"],
                    "source": pred["source"],
                    "interval_available": bool(pred["interval_available"]),
                }
            )

        if bundle is not None:
            model_meta = {
                "is_synthetic_trained": bool(bundle.get("is_synthetic_trained", True)),
                "training_rows": {
                    "synthetic": int(bundle.get("n_synthetic", bundle.get("n_train_rows", 0))),
                    "real": int(bundle.get("n_real", 0)),
                },
                "has_real_data": bool(bundle.get("has_real_data", False)),
            }
        else:
            model_meta = {
                "is_synthetic_trained": False,
                "training_rows": {"synthetic": 0, "real": 0},
                "has_real_data": False,
            }

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "camp_id": int(camp_id),
                "disaster_id": int(active_disaster_id),
                "occupancy": int(ctx["occupancy"]),
                "n_updates": int(ctx["n_updates"]),
                "items": items_out,
                "model": model_meta,
            },
        )
    finally:
        conn.close()
