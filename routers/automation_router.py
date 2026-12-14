"""
automation_router.py (Owner: Member B)
======================================

6 AM daily draft requisition job, manual admin trigger (/automation/run-now),
2-day inactivity flagging, yesterday draft carry-forward (Option A), and
APScheduler singleton lifecycle hooks (Asia/Kolkata).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
import psycopg2.extras

import config
from database import get_conn
from deps import require_role
from engines.norms_engine import compute_daily_draft_items

router = APIRouter()

IST_TIMEZONE = ZoneInfo("Asia/Kolkata")
DAILY_DRAFT_JOB_ID = "daily_6am_draft_job"

_scheduler: Optional[BackgroundScheduler] = None
_scheduler_started: bool = False


def _to_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def run_daily_draft_job(
    now: Optional[datetime] = None,
    submitted_by_user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Create daily 6 AM Sphere-norm draft requisitions for each open camp in the
    active disaster, carry forward yesterday's unconfirmed draft (Option A),
    and flag camps inactive for >= INACTIVITY_THRESHOLD_DAYS.

    Uses one independent transaction per camp so a failure on one camp rolls
    back only that camp, records the error in summary["errors"], and continues.
    """
    ref_now = now or datetime.now(IST_TIMEZONE)
    if isinstance(ref_now, datetime):
        today = ref_now.date()
    else:
        today = ref_now
    inactivity_cutoff = today - timedelta(days=int(config.INACTIVITY_THRESHOLD_DAYS))

    summary: Dict[str, Any] = {
        "run_date": today.isoformat(),
        "disaster_id": None,
        "drafts_created": 0,
        "skipped_existing": 0,
        "skipped_no_items": 0,
        "carried_forward": 0,
        "flagged_inactive": 0,
        "errors": [],
    }

    # Step 1: Read active disaster, admin submitter user_id, active catalog, and open camps.
    meta_conn = get_conn()
    active_disaster_id: Optional[int] = None
    effective_submitter_id: Optional[int] = (
        int(submitted_by_user_id) if submitted_by_user_id is not None else None
    )
    catalog_items: List[Dict[str, Any]] = []
    open_camps: List[Dict[str, Any]] = []

    try:
        with meta_conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT disaster_id
                FROM disasters
                WHERE status = 'active'
                ORDER BY disaster_id DESC
                LIMIT 1;
                """
            )
            d_row = cur.fetchone()
            if not d_row:
                summary["errors"].append({"camp_id": None, "error": "No active disaster found."})
                return summary
            active_disaster_id = int(d_row["disaster_id"])
            summary["disaster_id"] = active_disaster_id

            if effective_submitter_id is None:
                cur.execute(
                    """
                    SELECT user_id
                    FROM users
                    WHERE role = 'admin' AND active = TRUE
                    ORDER BY user_id ASC
                    LIMIT 1;
                    """
                )
                admin_row = cur.fetchone()
                if not admin_row:
                    summary["errors"].append(
                        {"camp_id": None, "error": "No active admin user found for submitted_by."}
                    )
                    return summary
                effective_submitter_id = int(admin_row["user_id"])

            cur.execute(
                """
                SELECT item_id, item_code, name, group_code, unit,
                       item_type, perishable, requires_approval, active
                FROM items
                WHERE active = TRUE
                ORDER BY item_id ASC;
                """
            )
            catalog_items = list(cur.fetchall() or [])

            cur.execute(
                """
                SELECT dc.disaster_id,
                       dc.camp_id,
                       dc.occupancy,
                       COALESCE(dc.inactive_flagged, FALSE) AS inactive_flagged,
                       dc.created_at::date AS created_date,
                       (
                           SELECT MAX(u.update_date)
                           FROM camp_daily_updates u
                           WHERE u.disaster_id = dc.disaster_id
                             AND u.camp_id = dc.camp_id
                       ) AS last_update_date
                FROM disaster_camps dc
                WHERE dc.disaster_id = %s
                  AND dc.status = 'open'
                ORDER BY dc.camp_id ASC;
                """,
                (active_disaster_id,),
            )
            open_camps = list(cur.fetchall() or [])
    finally:
        meta_conn.close()

    # Step 2: Process each open camp inside its own ACID transaction.
    for camp in open_camps:
        camp_id = int(camp["camp_id"])
        occupancy = int(camp.get("occupancy") or 0)
        already_flagged = bool(camp.get("inactive_flagged"))
        ref_date = _to_date(camp.get("last_update_date")) or _to_date(camp.get("created_date"))
        is_stale = ref_date is not None and ref_date <= inactivity_cutoff

        camp_conn = get_conn()
        try:
            with camp_conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # 1. Flag inactive camps (>= INACTIVITY_THRESHOLD_DAYS since last update / camp activation)
                if is_stale and not already_flagged:
                    cur.execute(
                        """
                        UPDATE disaster_camps
                        SET inactive_flagged = TRUE, updated_at = now()
                        WHERE disaster_id = %s AND camp_id = %s AND inactive_flagged = FALSE;
                        """,
                        (active_disaster_id, camp_id),
                    )
                    summary["flagged_inactive"] += 1

                # 2. Idempotency: if a draft for today already exists for this camp, do nothing.
                cur.execute(
                    """
                    SELECT request_id
                    FROM requests
                    WHERE disaster_id = %s
                      AND camp_id = %s
                      AND draft_date = %s
                      AND status <> 'cancelled'
                    LIMIT 1;
                    """,
                    (active_disaster_id, camp_id, today),
                )
                if cur.fetchone():
                    summary["skipped_existing"] += 1
                    camp_conn.commit()
                    continue

                # 3. Carry-forward (Option A): keep yesterday's unconfirmed draft as the 1 live draft.
                cur.execute(
                    """
                    SELECT request_id, auto_generated, draft_date
                    FROM requests
                    WHERE disaster_id = %s
                      AND camp_id = %s
                      AND is_draft = TRUE
                      AND status IN ('pending', 'partially_allocated')
                      AND draft_date < %s
                    ORDER BY draft_date DESC, request_id DESC
                    LIMIT 1
                    FOR UPDATE;
                    """,
                    (active_disaster_id, camp_id, today),
                )
                prior_draft = cur.fetchone()
                if prior_draft:
                    cur.execute(
                        """
                        UPDATE requests
                        SET auto_generated = TRUE,
                            inactive_flagged = %s
                        WHERE request_id = %s;
                        """,
                        (bool(is_stale or already_flagged), int(prior_draft["request_id"])),
                    )
                    summary["carried_forward"] += 1
                    camp_conn.commit()
                    continue

                # 4. Compute pure norm items; skip camps with 0 occupancy or 0 eligible items.
                draft_calc = compute_daily_draft_items({"occupancy": occupancy}, catalog_items)
                items_to_draft = draft_calc.get("items", [])
                if not items_to_draft:
                    summary["skipped_no_items"] += 1
                    camp_conn.commit()
                    continue

                # 5. Insert ONE daily auto-draft request and its approved line items.
                cur.execute(
                    """
                    INSERT INTO requests (
                        disaster_id, camp_id, submitted_by, status,
                        escalated, emergency_override_approved,
                        is_draft, auto_generated, draft_date, inactive_flagged,
                        comment, created_at
                    )
                    VALUES (%s, %s, %s, 'pending', FALSE, FALSE, TRUE, TRUE, %s, %s, %s, now())
                    RETURNING request_id;
                    """,
                    (
                        active_disaster_id,
                        camp_id,
                        effective_submitter_id,
                        today,
                        bool(is_stale or already_flagged),
                        f"Auto-generated 6 AM daily draft for {today.isoformat()}",
                    ),
                )
                created_req = cur.fetchone()
                req_id = int(created_req["request_id"])

                for item_row in items_to_draft:
                    cur.execute(
                        """
                        INSERT INTO request_items (
                            request_id, item_id, qty_requested, qty_allocated, approval_status
                        )
                        VALUES (%s, %s, %s, 0, 'approved');
                        """,
                        (req_id, int(item_row["item_id"]), int(item_row["qty"])),
                    )

                summary["drafts_created"] += 1
            camp_conn.commit()
        except Exception as exc:
            camp_conn.rollback()
            summary["errors"].append({"camp_id": camp_id, "error": str(exc)})
        finally:
            camp_conn.close()

    return summary


@router.post("/automation/run-now")
async def trigger_daily_drafts_now(
    user: dict = Depends(require_role("admin")),
):
    """Admin-only manual trigger to run the 6 AM daily draft job immediately."""
    summary = run_daily_draft_job(submitted_by_user_id=user.get("user_id"))
    return JSONResponse(content=jsonable_encoder(summary))


def start_scheduler() -> BackgroundScheduler:
    """
    Start the singleton APScheduler registering one daily 06:00 Asia/Kolkata cron job.
    Safe to call twice or under uvicorn --reload; never runs at import time.
    """
    global _scheduler, _scheduler_started
    if _scheduler_started and _scheduler is not None and getattr(_scheduler, "running", False):
        return _scheduler

    scheduler = BackgroundScheduler(timezone=IST_TIMEZONE)
    scheduler.add_job(
        run_daily_draft_job,
        trigger=CronTrigger(hour=6, minute=0, timezone=IST_TIMEZONE),
        id=DAILY_DRAFT_JOB_ID,
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    _scheduler_started = True
    return scheduler


def shutdown_scheduler() -> None:
    """Gracefully stop the APScheduler instance if running."""
    global _scheduler, _scheduler_started
    if _scheduler is not None:
        try:
            if getattr(_scheduler, "running", False):
                _scheduler.shutdown(wait=False)
        finally:
            _scheduler = None
            _scheduler_started = False
