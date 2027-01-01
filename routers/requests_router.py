"""
Requests Router (Owner: Member B)
=================================
Handles creating, viewing, escalating, cancelling, and approving disaster-scoped
relief requests (including same-day duplicate prevention, restricted item approval,
and admin-only emergency cross-hub override).
"""

import concurrent.futures
import csv
import logging
import math
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import require_role, get_active_disaster_id
from engines.forecast_engine import (
    COLD_START_MIN_UPDATES,
    SPHERE_NORMS,
    forecast_camp_item,
)

logger = logging.getLogger(__name__)

ANOMALY_FORECAST_TIMEOUT_SECONDS = 2.0
ANOMALY_SKIP_ITEM_CODES = frozenset({"SH01", "SH02"})
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 50

router = APIRouter()

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))
_CSV_PATH = _PROJECT_ROOT / "seed" / "seed_items.csv"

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


def _resolve_disaster_id(user: dict, cur) -> int:
    if isinstance(user, dict) and user.get("disaster_id"):
        return int(user["disaster_id"])
    return get_active_disaster_id(cur)


def _load_districts_for_html() -> list[str]:
    """Read Kerala district names for HTML filter dropdowns inside a savepoint-safe read."""
    try:
        import database as _db

        conn = _db.get_conn()
    except Exception as exc:
        logger.warning("Failed to open DB connection for districts dropdown: %s", exc)
        return []

    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            try:
                cur.execute("SAVEPOINT sp_req_districts;")
                cur.execute("SELECT name FROM districts ORDER BY name ASC;")
                rows = cur.fetchall() or []
                cur.execute("RELEASE SAVEPOINT sp_req_districts;")
                return [
                    str(r["name"])
                    for r in rows
                    if isinstance(r, dict) and r.get("name")
                ]
            except Exception as exc:
                try:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_req_districts;")
                    cur.execute("RELEASE SAVEPOINT sp_req_districts;")
                except Exception as rb_exc:
                    logger.debug("Savepoint rollback skipped for sp_req_districts: %s", rb_exc)
                logger.warning("Failed to load districts list for requests UI: %s", exc)
                return []
    finally:
        conn.close()


def _load_request_detail_extras(cur, request_id: int) -> dict[str, Any]:
    """Load anomaly and draft metadata for request_detail.html inside a SAVEPOINT."""
    defaults: dict[str, Any] = {
        "is_anomaly": False,
        "anomaly_reason": None,
        "is_draft": False,
        "auto_generated": False,
    }
    try:
        cur.execute("SAVEPOINT sp_req_detail_extras;")
        cur.execute(
            """
            SELECT is_anomaly, anomaly_reason, is_draft, auto_generated
            FROM requests
            WHERE request_id = %s;
            """,
            (request_id,),
        )
        row = cur.fetchone()
        cur.execute("RELEASE SAVEPOINT sp_req_detail_extras;")
        if isinstance(row, dict) and "is_anomaly" in row:
            return {
                "is_anomaly": bool(row.get("is_anomaly")),
                "anomaly_reason": row.get("anomaly_reason"),
                "is_draft": bool(row.get("is_draft")),
                "auto_generated": bool(row.get("auto_generated")),
            }
    except Exception as exc:
        try:
            cur.execute("ROLLBACK TO SAVEPOINT sp_req_detail_extras;")
            cur.execute("RELEASE SAVEPOINT sp_req_detail_extras;")
        except Exception as rb_exc:
            logger.debug("Savepoint rollback skipped for sp_req_detail_extras: %s", rb_exc)
        logger.warning(
            "Failed to load detail extras for request_id=%s: %s",
            request_id,
            exc,
        )
    return defaults


def _group_order_key(item: dict) -> int:
    code = item.get("group_code", "")
    try:
        return ALL_GROUP_CODES.index(code)
    except ValueError:
        return len(ALL_GROUP_CODES)


def get_catalog_items() -> list[dict]:
    """Fetch active catalog items from DB, falling back to CSV if unreachable."""
    items: list[dict] = []
    if get_conn is not None:
        try:
            conn = get_conn()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute(
                        """
                        SELECT i.item_id, i.item_code, i.name, i.group_code,
                               ig.kind AS group_kind,
                               i.unit, i.item_type, i.perishable, i.requires_approval,
                               i.emergency_eligible, i.notes
                        FROM items i
                        JOIN item_groups ig ON i.group_code = ig.group_code
                        WHERE i.active = true
                        ORDER BY i.item_id ASC;
                        """
                    )
                    items = cur.fetchall()
            finally:
                conn.close()
        except Exception:
            items = []

    if not items and _CSV_PATH.is_file():
        with open(_CSV_PATH, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for idx, row in enumerate(reader, start=1):
                if not row.get("item_code", "").strip():
                    continue
                items.append({
                    "item_id": idx,
                    "item_code": row.get("item_code", ""),
                    "name": row.get("name", ""),
                    "group_code": row.get("group_code", "FW"),
                    "group_kind": row.get("group_kind", "core"),
                    "unit": row.get("unit", "piece"),
                    "item_type": row.get("item_type", "Consumable"),
                    "perishable": row.get("perishable", "No"),
                    "requires_approval": row.get("requires_approval", "No"),
                    "emergency_eligible": row.get("emergency_eligible", "no").strip().lower() in ("yes", "true"),
                    "notes": row.get("notes", ""),
                })

    return items


def _parse_bool_flag(raw_val: Any) -> bool:
    if isinstance(raw_val, bool):
        return raw_val
    if raw_val is None:
        return False
    return str(raw_val).strip().lower() in ("true", "1", "yes", "on")


def _format_bound(val: float) -> str:
    """Format a forecast interval bound cleanly (integer when whole, 1 decimal otherwise)."""
    rounded = round(float(val), 1)
    if abs(rounded - round(rounded)) < 1e-6:
        return str(int(round(rounded)))
    return f"{rounded:.1f}"


def _run_anomaly_forecasts(
    disaster_id: int,
    camp_id: int,
    eligible_items: list[dict],
) -> dict[int, dict]:
    """
    Execute forecast_camp_item in a dedicated worker thread using its own DB
    connection, bounded strictly by ANOMALY_FORECAST_TIMEOUT_SECONDS.
    Never blocks saving if the forecast times out or fails.
    """
    if not eligible_items:
        return {}

    def _worker() -> dict[int, dict]:
        forecast_conn = None
        results: dict[int, dict] = {}
        try:
            forecast_conn = get_conn()
            for itm in eligible_items:
                item_id = int(itm["item_id"])
                results[item_id] = forecast_camp_item(
                    forecast_conn,
                    disaster_id,
                    camp_id,
                    item_id,
                    wait_for_model=False,
                )
        finally:
            if forecast_conn is not None:
                try:
                    forecast_conn.close()
                except Exception:
                    pass
        return results

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = pool.submit(_worker)
    try:
        return future.result(timeout=ANOMALY_FORECAST_TIMEOUT_SECONDS)
    except concurrent.futures.TimeoutError:
        future.cancel()
        logger.warning(
            "Anomaly forecast timed out after %.2fs for disaster=%s camp=%s; skipping check.",
            ANOMALY_FORECAST_TIMEOUT_SECONDS,
            disaster_id,
            camp_id,
        )
        return {}
    except Exception as exc:
        logger.warning(
            "Anomaly forecast failed for disaster=%s camp=%s (%s); skipping check.",
            disaster_id,
            camp_id,
            exc,
        )
        return {}
    finally:
        # Non-blocking shutdown so timed-out threads never stall the HTTP request.
        pool.shutdown(wait=False)


def _evaluate_anomaly_triage(
    disaster_id: int,
    camp_id: int,
    n_updates: int,
    validated_items: list[dict],
    item_meta_map: dict[int, dict],
    escalated_val: bool,
    anomaly_reason_val: Optional[str],
    anomaly_ack_val: bool,
) -> tuple[bool, Optional[str], list[str]]:
    """
    Check requested quantities against QRF forecast ranges when the camp has at least
    COLD_START_MIN_UPDATES updates. Returns (is_anomaly, stored_reason, prompt_errors).
    """
    if n_updates < COLD_START_MIN_UPDATES:
        return False, None, []

    eligible_items: list[dict] = []
    for itm in validated_items:
        item_id = int(itm["item_id"])
        meta = item_meta_map.get(item_id, {})
        item_code = str(meta.get("item_code") or "").strip()
        if not item_code or item_code in ANOMALY_SKIP_ITEM_CODES:
            continue
        norm_entry = SPHERE_NORMS.get(item_code)
        if (
            not norm_entry
            or norm_entry.get("consumable") != "Y"
            or norm_entry.get("planning_value_per_person_per_day") is None
        ):
            continue
        item_unit = str(meta.get("unit") or "").strip().lower()
        norm_unit = str(norm_entry.get("unit") or "").strip().lower()
        if not item_unit or item_unit != norm_unit:
            continue
        eligible_items.append(
            {
                "item_id": item_id,
                "item_code": item_code,
                "name": meta.get("name") or item_code,
                "unit": meta.get("unit") or norm_entry.get("unit") or "units",
                "qty": int(itm["qty"]),
            }
        )

    if not eligible_items:
        return False, None, []

    forecasts_by_item = _run_anomaly_forecasts(disaster_id, camp_id, eligible_items)
    if not forecasts_by_item:
        return False, None, []

    flagged_items: list[dict] = []
    for itm in eligible_items:
        res = forecasts_by_item.get(itm["item_id"])
        if not isinstance(res, dict):
            continue
        if res.get("source") in ("baseline_fallback", "no_norm"):
            continue
        if not res.get("interval_available"):
            continue
        low_val = res.get("low")
        high_val = res.get("high")
        if low_val is None or high_val is None:
            continue
        low_f = float(low_val)
        high_f = float(high_val)
        qty_val = float(itm["qty"])
        if qty_val < low_f or qty_val > high_f:
            flagged_items.append(
                {
                    "item_id": itm["item_id"],
                    "item_code": itm["item_code"],
                    "name": itm["name"],
                    "unit": itm["unit"],
                    "qty": itm["qty"],
                    "low": low_f,
                    "high": high_f,
                }
            )

    if not flagged_items:
        return False, None, []

    # Emergency requests must never be delayed by confirmation prompts.
    if escalated_val:
        return True, anomaly_reason_val, []

    if anomaly_reason_val or anomaly_ack_val:
        return True, (anomaly_reason_val if anomaly_reason_val else None), []

    prompt_errors: list[str] = []
    for f_itm in flagged_items:
        low_str = _format_bound(f_itm["low"])
        high_str = _format_bound(f_itm["high"])
        prompt_errors.append(
            f"{f_itm['name']} ({f_itm['qty']} {f_itm['unit']}): this quantity is outside the expected "
            f"daily range ({low_str}\u2013{high_str} {f_itm['unit']}) for a camp of this size. "
            f"The expected range is a model estimate partly built from synthetic data. "
            f"If this quantity is needed, please resubmit with a short note or confirmation, as a short reason helps the district office plan."
        )
    return True, None, prompt_errors


def _validate_and_save_request(
    user: dict,
    input_data: dict,
) -> tuple[Optional[dict], dict, list[str]]:
    """
    Validate and save a disaster-scoped relief request.
    Enforces open camp in active disaster, positive non-absurd qty, no duplicate items
    in one submission, no same-day open duplicate item for the same camp/disaster,
    max 500-char comment, and pending_approval flagging for restricted items.
    """
    role = user.get("role")
    user_camp_id = user.get("camp_id")
    errors: list[str] = []

    target_camp_id_raw = input_data.get("camp_id")
    if role == "camp_officer":
        if user_camp_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Camp officer is not assigned to any open camp.",
            )
        target_camp_id = int(user_camp_id)
        if target_camp_id_raw is not None and str(target_camp_id_raw).strip():
            try:
                if int(target_camp_id_raw) != target_camp_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Forbidden: You can only submit requests for your own assigned camp.",
                    )
            except ValueError:
                pass
    elif role == "admin":
        if not target_camp_id_raw:
            errors.append("Target camp is required.")
            target_camp_id = None
        else:
            try:
                target_camp_id = int(target_camp_id_raw)
            except (ValueError, TypeError):
                errors.append("Invalid camp ID.")
                target_camp_id = None
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only camp officers and administrators can submit requests.",
        )

    camp_record = None
    resolved_disaster_id = int(user.get("disaster_id") or 1)
    if target_camp_id is not None:
        conn = get_conn()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                resolved_disaster_id = _resolve_disaster_id(user, cur)
                cur.execute(
                    """
                    SELECT c.camp_id, c.name, d.name AS district,
                           COALESCE(dc.status, 'closed') AS status,
                           (
                               SELECT COUNT(*)
                               FROM camp_daily_updates cdu
                               WHERE cdu.disaster_id = %s AND cdu.camp_id = c.camp_id
                           ) AS n_updates
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc
                      ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE c.camp_id = %s;
                    """,
                    (resolved_disaster_id, resolved_disaster_id, target_camp_id),
                )
                camp_record = cur.fetchone()
        finally:
            conn.close()

        if not camp_record:
            errors.append(f"Camp with ID {target_camp_id} was not found.")
        elif camp_record.get("status") not in ("open", "active"):
            errors.append(f"Camp '{camp_record.get('name')}' is closed in the active disaster. Requests require an open camp.")

    raw_comment = input_data.get("comment", "")
    comment_text = str(raw_comment).strip() if raw_comment is not None else ""
    if len(comment_text) > 500:
        errors.append("Comment cannot exceed 500 characters.")
    final_comment = comment_text if comment_text else None

    raw_escalated = input_data.get("escalated", False)
    if isinstance(raw_escalated, str):
        escalated_val = raw_escalated.strip().lower() in ("true", "1", "yes", "on")
    else:
        escalated_val = bool(raw_escalated)

    # Admin only: camp_officer cannot self-approve Rule 4 cross-hub emergency override
    raw_override = input_data.get("emergency_override_approved", False)
    override_val = (role == "admin") and (
        raw_override if isinstance(raw_override, bool) else str(raw_override).strip().lower() in ("true", "1", "yes", "on")
    )

    raw_anomaly_reason = input_data.get("anomaly_reason")
    anomaly_reason_val = str(raw_anomaly_reason).strip() if raw_anomaly_reason is not None else ""
    anomaly_reason_clean: Optional[str] = anomaly_reason_val if anomaly_reason_val else None
    anomaly_ack_val = _parse_bool_flag(input_data.get("anomaly_ack", False))

    raw_items = input_data.get("items")
    parsed_items: list[dict] = []

    if isinstance(raw_items, list):
        for entry in raw_items:
            if isinstance(entry, dict):
                i_id = entry.get("item_id")
                q_val = entry.get("qty") or entry.get("quantity") or entry.get("qty_requested")
                if i_id is not None:
                    parsed_items.append({"item_id": i_id, "qty": q_val})
    else:
        item_ids = input_data.get("item_id")
        qtys = input_data.get("quantity") or input_data.get("qty")
        if item_ids and qtys:
            if not isinstance(item_ids, list):
                item_ids = [item_ids]
            if not isinstance(qtys, list):
                qtys = [qtys]
            for i_id, q_val in zip(item_ids, qtys):
                if str(q_val).strip() != "":
                    parsed_items.append({"item_id": i_id, "qty": q_val})
        else:
            for k, v in input_data.items():
                if k.startswith("qty_") and str(v).strip():
                    item_id_str = k[4:]
                    if item_id_str.isdigit():
                        parsed_items.append({"item_id": int(item_id_str), "qty": v})

    if not parsed_items:
        errors.append("At least one item must be requested.")

    validated_items: list[dict] = []
    seen_item_ids: set[int] = set()

    for item in parsed_items:
        try:
            item_id = int(item["item_id"])
        except (ValueError, TypeError):
            errors.append(f"Invalid item ID: {item.get('item_id')}")
            continue

        if item_id in seen_item_ids:
            errors.append(f"Duplicate item found (Item ID {item_id}). Each item may only appear once in a request.")
            continue
        seen_item_ids.add(item_id)

        try:
            qty = int(item["qty"])
            if qty <= 0:
                errors.append(f"Requested quantity for Item ID {item_id} must be greater than 0.")
                continue
            if qty > 100000:
                errors.append(f"Requested quantity ({qty}) for Item ID {item_id} exceeds maximum single-request sanity cap (100,000).")
                continue
        except (ValueError, TypeError):
            errors.append(f"Quantity for Item ID {item_id} must be a valid positive whole number.")
            continue

        validated_items.append({"item_id": item_id, "qty": qty, "approval_status": "approved"})

    form_state = {
        "camp_id": target_camp_id,
        "escalated": escalated_val,
        "comment": comment_text,
        "anomaly_reason": anomaly_reason_val,
        "anomaly_ack": anomaly_ack_val,
        "items": parsed_items,
    }

    if errors:
        return None, form_state, errors

    submitted_by_id = user.get("user_id") or 1
    created_request = None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            # Check same-day open duplicate request lines & requires_approval flags
            item_ids_tuple = tuple(itm["item_id"] for itm in validated_items)
            cur.execute(
                """
                SELECT ri.item_id, i.name
                FROM requests r
                JOIN request_items ri ON r.request_id = ri.request_id
                JOIN items i ON ri.item_id = i.item_id
                WHERE r.disaster_id = %s
                  AND r.camp_id = %s
                  AND r.is_draft = FALSE
                  AND r.status IN ('pending', 'partially_allocated')
                  AND (r.created_at AT TIME ZONE 'UTC')::date = CURRENT_DATE
                  AND ri.item_id = ANY(%s);
                """,
                (resolved_disaster_id, target_camp_id, list(item_ids_tuple)),
            )
            dup_rows = cur.fetchall() or []
            if dup_rows:
                dup_names = ", ".join(r["name"] for r in dup_rows)
                conn.rollback()
                return None, form_state, [
                    f"Duplicate open request today for item(s): {dup_names}. Edit the existing open request instead."
                ]

            cur.execute(
                "SELECT item_id, item_code, name, unit, requires_approval FROM items WHERE item_id = ANY(%s);",
                (list(item_ids_tuple),),
            )
            item_rows = cur.fetchall() or []
            approval_map = {r["item_id"]: (r["requires_approval"] == "Yes") for r in item_rows}
            item_meta_map = {int(r["item_id"]): dict(r) for r in item_rows}

            n_updates = int((camp_record or {}).get("n_updates") or 0)
            is_anomaly_val, stored_anomaly_reason, anomaly_prompt_errors = _evaluate_anomaly_triage(
                disaster_id=resolved_disaster_id,
                camp_id=target_camp_id,
                n_updates=n_updates,
                validated_items=validated_items,
                item_meta_map=item_meta_map,
                escalated_val=escalated_val,
                anomaly_reason_val=anomaly_reason_clean,
                anomaly_ack_val=anomaly_ack_val,
            )
            if anomaly_prompt_errors:
                conn.rollback()
                form_state["anomaly_prompt"] = True
                return None, form_state, anomaly_prompt_errors

            cur.execute(
                """
                INSERT INTO requests (
                    disaster_id, camp_id, submitted_by, status, escalated,
                    emergency_override_approved, is_anomaly, anomaly_reason, comment, created_at
                )
                VALUES (%s, %s, %s, 'pending', %s, %s, %s, %s, %s, now())
                RETURNING request_id, disaster_id, camp_id, submitted_by, status, escalated,
                          emergency_override_approved, is_anomaly, anomaly_reason, comment, created_at;
                """,
                (
                    resolved_disaster_id,
                    target_camp_id,
                    submitted_by_id,
                    escalated_val,
                    override_val,
                    is_anomaly_val,
                    stored_anomaly_reason,
                    final_comment,
                ),
            )
            created_request = cur.fetchone()
            req_id = created_request["request_id"]

            for itm in validated_items:
                app_status = "pending_approval" if approval_map.get(itm["item_id"]) else "approved"
                itm["approval_status"] = app_status
                cur.execute(
                    """
                    INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status)
                    VALUES (%s, %s, %s, 0, %s);
                    """,
                    (req_id, itm["item_id"], itm["qty"], app_status),
                )
        conn.commit()
    finally:
        conn.close()

    created_request["items"] = validated_items
    return created_request, form_state, []


@router.get("/requests/new", response_class=HTMLResponse)
async def get_request_form_page(
    request: Request,
    camp_id: Optional[int] = Query(None),
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")
    target_camp_id = user_camp_id if role == "camp_officer" else camp_id

    camps_list = []
    selected_camp = None
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            if role == "admin":
                cur.execute(
                    """
                    SELECT c.camp_id, c.name, d.name AS district, dc.status
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE dc.disaster_id = %s AND dc.status = 'open'
                    ORDER BY c.name ASC;
                    """,
                    (disaster_id,),
                )
                camps_list = cur.fetchall()
            if target_camp_id:
                cur.execute(
                    """
                    SELECT c.camp_id, c.name, d.name AS district, COALESCE(dc.status, 'closed') AS status
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE c.camp_id = %s;
                    """,
                    (disaster_id, target_camp_id),
                )
                selected_camp = cur.fetchone()
    finally:
        conn.close()

    catalog_items = get_catalog_items()
    sorted_items = sorted(catalog_items, key=_group_order_key)
    grouped_items: dict[str, list[dict]] = {}
    for item in sorted_items:
        grouped_items.setdefault(item.get("group_code", "FW"), []).append(item)

    return templates.TemplateResponse(
        request=request,
        name="request_form.html",
        context={
            "request": request,
            "user": user,
            "camps": camps_list,
            "selected_camp": selected_camp,
            "grouped_items": grouped_items,
            "core_codes": CORE_GROUP_CODES,
            "extended_codes": EXTENDED_GROUP_CODES,
            "group_names": GROUP_FULL_NAMES,
            "errors": [],
            "form_state": {},
        },
    )


@router.post("/requests", response_class=HTMLResponse)
async def create_request(
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    content_type = request.headers.get("content-type", "")
    is_json = "application/json" in content_type

    if is_json:
        try:
            input_data = await request.json()
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
        if not isinstance(input_data, dict):
            msg = ["Request body must be a JSON object."]
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                content={"errors": msg, "detail": msg},
            )
    else:
        form = await request.form()
        input_data = {}
        for k in form.keys():
            val_list = form.getlist(k)
            input_data[k] = val_list if len(val_list) > 1 else (val_list[0] if val_list else "")

    created_request, form_state, errors = _validate_and_save_request(user, input_data)

    if errors:
        if is_json:
            error_content: dict[str, Any] = {"errors": errors, "detail": errors}
            if form_state.get("anomaly_prompt"):
                error_content["code"] = "ANOMALY_PROMPT"
            return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content=error_content)

        catalog_items = get_catalog_items()
        sorted_items = sorted(catalog_items, key=_group_order_key)
        grouped_items: dict[str, list[dict]] = {}
        for item in sorted_items:
            grouped_items.setdefault(item.get("group_code", "FW"), []).append(item)

        selected_camp = None
        camps_list = []
        target_camp_id = form_state.get("camp_id") or user.get("camp_id")
        conn = get_conn()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                disaster_id = _resolve_disaster_id(user, cur)
                if user.get("role") == "admin":
                    cur.execute(
                        """
                        SELECT c.camp_id, c.name, d.name AS district, dc.status
                        FROM disaster_camps dc
                        JOIN camps c ON dc.camp_id = c.camp_id
                        JOIN districts d ON c.district_id = d.district_id
                        WHERE dc.disaster_id = %s AND dc.status = 'open'
                        ORDER BY c.name ASC;
                        """,
                        (disaster_id,),
                    )
                    camps_list = cur.fetchall()
                if target_camp_id:
                    cur.execute(
                        """
                        SELECT c.camp_id, c.name, d.name AS district, COALESCE(dc.status, 'closed') AS status
                        FROM camps c
                        JOIN districts d ON c.district_id = d.district_id
                        LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                        WHERE c.camp_id = %s;
                        """,
                        (disaster_id, target_camp_id),
                    )
                    selected_camp = cur.fetchone()
        finally:
            conn.close()

        return templates.TemplateResponse(
            request=request,
            name="request_form.html",
            context={
                "request": request,
                "user": user,
                "camps": camps_list,
                "selected_camp": selected_camp,
                "grouped_items": grouped_items,
                "core_codes": CORE_GROUP_CODES,
                "extended_codes": EXTENDED_GROUP_CODES,
                "group_names": GROUP_FULL_NAMES,
                "errors": errors,
                "form_state": form_state,
            },
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    if is_json:
        return JSONResponse(status_code=status.HTTP_201_CREATED, content=jsonable_encoder(created_request))

    return RedirectResponse(url=f"/requests/{created_request['request_id']}", status_code=status.HTTP_303_SEE_OTHER)


async def _read_unlisted_payload(request: Request) -> dict:
    """Parse JSON object or form payload cleanly for unlisted item routes."""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
    form = await request.form()
    return {k: v for k, v in form.items()}


# Defined ABOVE /requests/{request_id} so "unlisted" is never matched as an ID
@router.post("/requests/unlisted")
async def create_unlisted_item_request(
    request: Request,
    user: dict = Depends(require_role("camp_officer", "admin")),
):
    """Submit a request for an item not in the standard 196-item catalog."""
    payload = await _read_unlisted_payload(request)

    # Validate item_name and unit (non-empty after trimming)
    item_name = str(payload.get("item_name") or "").strip()
    unit = str(payload.get("unit") or "").strip()
    if not item_name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Item name is required.")
    if not unit:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unit is required.")

    # Validate quantity bounds (1..100,000)
    raw_qty = payload.get("qty")
    try:
        qty = int(raw_qty)
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Quantity must be a positive whole number.")
    if qty <= 0 or qty > 100000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Quantity must be between 1 and 100,000.",
        )

    raw_reason = payload.get("reason")
    reason = str(raw_reason).strip() if raw_reason is not None and str(raw_reason).strip() else None

    role = user.get("role")
    requested_by = user.get("user_id") or 1

    # Determine target camp before opening transaction: officers always use DB-assigned camp
    if role == "camp_officer":
        if user.get("camp_id") is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: Camp officer has no assigned open camp.")
        target_camp_id = int(user["camp_id"])
    else:
        raw_camp_id = payload.get("camp_id")
        if raw_camp_id is None or str(raw_camp_id).strip() == "":
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="camp_id is required for admin submissions.")
        try:
            target_camp_id = int(raw_camp_id)
        except (TypeError, ValueError):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid camp_id.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            # Scope to the active disaster and confirm the camp is open
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute(
                """
                SELECT camp_id, status
                FROM disaster_camps
                WHERE disaster_id = %s AND camp_id = %s;
                """,
                (disaster_id, target_camp_id),
            )
            camp_row = cur.fetchone()
            if not camp_row or camp_row.get("status") not in ("open", "active"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Camp #{target_camp_id} is not open in the active disaster.",
                )

            cur.execute(
                """
                INSERT INTO unlisted_item_requests (
                    disaster_id, camp_id, requested_by, item_name, unit, qty, reason, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
                RETURNING unlisted_id, disaster_id, camp_id, item_name, unit, qty, reason, status, created_at;
                """,
                (disaster_id, target_camp_id, requested_by, item_name, unit, qty, reason),
            )
            created = cur.fetchone()
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder({"id": created["unlisted_id"], **created}),
    )


def _parse_optional_camp_id(raw_camp_id: Any) -> Optional[int]:
    """Parse optional camp_id query string; blank treats as None, non-integer returns 422."""
    if raw_camp_id is None:
        return None
    if isinstance(raw_camp_id, bool):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[
                {
                    "type": "int_parsing",
                    "loc": ["query", "camp_id"],
                    "msg": "Input should be a valid integer, unable to parse string as an integer",
                    "input": raw_camp_id,
                }
            ],
        )
    if isinstance(raw_camp_id, int):
        return raw_camp_id
    cleaned = str(raw_camp_id).strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[
                {
                    "type": "int_parsing",
                    "loc": ["query", "camp_id"],
                    "msg": "Input should be a valid integer, unable to parse string as an integer",
                    "input": raw_camp_id,
                }
            ],
        )


@router.get("/requests", response_class=HTMLResponse)
async def list_requests(
    request: Request,
    camp_id: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    district: Optional[str] = Query(None),
    page: int = Query(1),
    per_page: int = Query(DEFAULT_PAGE_SIZE),
    format: Optional[str] = Query(None),
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")
    parsed_camp_id = _parse_optional_camp_id(camp_id)

    if role == "camp_officer":
        if user_camp_id is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: Camp officer has no assigned camp.")
        if parsed_camp_id is not None and int(parsed_camp_id) != int(user_camp_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only view requests for your own camp.")
        effective_camp_id = int(user_camp_id)
    else:
        effective_camp_id = parsed_camp_id

    page = max(1, page)
    per_page = max(1, min(MAX_PAGE_SIZE, per_page))
    status_clean = status_filter.strip() if status_filter and status_filter.strip() else ""
    district_clean = district.strip() if district and district.strip() else ""

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            where_clauses = ["r.disaster_id = %s"]
            params: list[Any] = [disaster_id]

            if effective_camp_id is not None:
                where_clauses.append("r.camp_id = %s")
                params.append(effective_camp_id)
            if status_clean and status_clean.lower() != "all":
                where_clauses.append("r.status = %s")
                params.append(status_clean)
            if district_clean:
                where_clauses.append("LOWER(d.name) = LOWER(%s)")
                params.append(district_clean)

            where_sql = " AND ".join(where_clauses)

            cur.execute(
                f"""
                SELECT COUNT(*) AS total_count
                FROM requests r
                JOIN camps c ON r.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                WHERE {where_sql};
                """,
                tuple(params),
            )
            count_row = cur.fetchone()
            total_count = int((count_row or {}).get("total_count", 0)) if isinstance(count_row, dict) else int(count_row[0] if count_row else 0)
            total_pages = max(1, math.ceil(total_count / per_page))
            offset = (page - 1) * per_page

            cur.execute(
                f"""
                SELECT r.request_id, r.disaster_id, r.camp_id, c.name AS camp_name, d.name AS district,
                       r.submitted_by, u.full_name AS submitted_by_name,
                       r.status, r.escalated, r.emergency_override_approved,
                       r.is_draft, r.auto_generated, r.is_anomaly, r.anomaly_reason, r.comment, r.created_at,
                       COUNT(ri.request_item_id) AS total_items,
                       COALESCE(SUM(ri.qty_requested), 0) AS total_qty_requested,
                       COALESCE(SUM(ri.qty_allocated), 0) AS total_qty_allocated
                FROM requests r
                JOIN camps c ON r.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN users u ON r.submitted_by = u.user_id
                LEFT JOIN request_items ri ON r.request_id = ri.request_id
                WHERE {where_sql}
                GROUP BY r.request_id, c.name, d.name, u.full_name
                ORDER BY r.created_at DESC, r.request_id DESC
                LIMIT %s OFFSET %s;
                """,
                tuple(params + [per_page, offset]),
            )
            requests_list = cur.fetchall()
    finally:
        conn.close()

    accept_header = request.headers.get("accept", "")
    is_json_response = (
        (format is not None and format.strip().lower() == "json")
        or ("application/json" in accept_header and "text/html" not in accept_header)
    )
    if is_json_response:
        return JSONResponse(
            content=jsonable_encoder(
                {
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "page": page,
                    "per_page": per_page,
                    "status": status_clean,
                    "district": district_clean,
                    "camp_id": effective_camp_id,
                    "requests": requests_list,
                }
            )
        )

    districts_list = _load_districts_for_html()

    return templates.TemplateResponse(
        request=request,
        name="request_list.html",
        context={
            "request": request,
            "requests": requests_list,
            "user": user,
            "districts": districts_list,
            "selected_status": status_clean,
            "selected_camp_id": effective_camp_id,
            "selected_district": district_clean,
            "total_count": total_count,
            "total_pages": total_pages,
            "page": page,
            "per_page": per_page,
        },
    )


@router.post("/requests/{request_id}/confirm-draft")
async def confirm_draft_request(
    request_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    """Officer (own camp only) or admin confirms an open draft so allocation/donors can fulfill it."""
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT request_id, disaster_id, camp_id, status, is_draft, auto_generated, draft_date
                FROM requests
                WHERE request_id = %s
                FOR UPDATE;
                """,
                (request_id,),
            )
            req = cur.fetchone()
            if not req:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Request #{request_id} not found.",
                )

            if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != int(req["camp_id"])):
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: You can only confirm drafts for your own assigned camp.",
                )

            if req["status"] == "cancelled" or not req.get("is_draft"):
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Request #{request_id} is not an open draft (status='{req['status']}', is_draft={bool(req.get('is_draft'))}).",
                )

            cur.execute(
                """
                UPDATE requests
                SET is_draft = FALSE
                WHERE request_id = %s
                RETURNING request_id, disaster_id, camp_id, status, is_draft, auto_generated, draft_date, created_at;
                """,
                (request_id,),
            )
            updated = cur.fetchone()
        conn.commit()
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    accept_header = request.headers.get("accept", "").lower()
    if "text/html" in accept_header and "application/json" not in accept_header:
        return RedirectResponse(url=f"/requests/{request_id}", status_code=status.HTTP_303_SEE_OTHER)
    return JSONResponse(content=jsonable_encoder(updated))


@router.get("/requests/{request_id}", response_class=HTMLResponse)
async def get_request_detail(
    request_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT r.request_id, r.disaster_id, r.camp_id, c.name AS camp_name, d.name AS district,
                       COALESCE(dc.status, 'closed') AS camp_status,
                       r.submitted_by, u.full_name AS submitted_by_name,
                       r.status, r.escalated, r.emergency_override_approved, r.comment, r.created_at
                FROM requests r
                JOIN camps c ON r.camp_id = c.camp_id
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN disaster_camps dc ON dc.camp_id = r.camp_id AND dc.disaster_id = r.disaster_id
                LEFT JOIN users u ON r.submitted_by = u.user_id
                WHERE r.request_id = %s;
                """,
                (request_id,),
            )
            req_record = cur.fetchone()
            if not req_record:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Request {request_id} not found.")

            if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != req_record["camp_id"]):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only view requests for your own camp.")

            cur.execute(
                """
                SELECT ri.request_item_id, ri.request_id, ri.item_id,
                       i.item_code, i.name AS item_name, i.unit, i.group_code,
                       i.emergency_eligible, ri.approval_status,
                       ri.qty_requested, ri.qty_allocated,
                       (ri.qty_requested - ri.qty_allocated) AS qty_pending
                FROM request_items ri
                JOIN items i ON ri.item_id = i.item_id
                WHERE ri.request_id = %s
                ORDER BY i.group_code, i.item_code;
                """,
                (request_id,),
            )
            items = cur.fetchall()
            detail_extras = _load_request_detail_extras(cur, request_id)
    finally:
        conn.close()

    req_record["items"] = items
    merged_req = {**req_record, **detail_extras}
    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header and "text/html" not in accept_header:
        return JSONResponse(content=jsonable_encoder(merged_req))

    return templates.TemplateResponse(
        request=request,
        name="request_detail.html",
        context={"request": request, "req": merged_req, "items": items, "user": user, "group_names": GROUP_FULL_NAMES},
    )


@router.post("/requests/{request_id}/escalate")
async def escalate_request(
    request_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT request_id, camp_id, status, escalated FROM requests WHERE request_id = %s;", (request_id,))
            req = cur.fetchone()
            if not req:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Request {request_id} not found.")

            if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != req["camp_id"]):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only escalate requests for your own camp.")

            if req["status"] not in ("pending", "partially_allocated"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot escalate request with status '{req['status']}'.",
                )

            cur.execute("UPDATE requests SET escalated = TRUE WHERE request_id = %s RETURNING *;", (request_id,))
            updated = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header and "text/html" not in accept_header:
        return JSONResponse(content=jsonable_encoder(updated))
    return RedirectResponse(url=f"/requests/{request_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/requests/{request_id}/cancel")
async def cancel_request(
    request_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT request_id, camp_id, status FROM requests WHERE request_id = %s;", (request_id,))
            req = cur.fetchone()
            if not req:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Request {request_id} not found.")

            if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != req["camp_id"]):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only cancel requests for your own camp.")

            if req["status"] not in ("pending", "partially_allocated"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot cancel request with status '{req['status']}'.",
                )

            cur.execute("UPDATE requests SET status = 'cancelled' WHERE request_id = %s RETURNING *;", (request_id,))
            updated = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header and "text/html" not in accept_header:
        return JSONResponse(content=jsonable_encoder(updated))
    return RedirectResponse(url=f"/requests/{request_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/admin/requests/{request_id}/approve-override")
async def approve_emergency_override(
    request_id: int,
    approved: bool = True,
    user: dict = Depends(require_role("admin")),
):
    """Rule 4: Only admin may approve cross-hub emergency override for another hub's stock."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT request_id, escalated, status FROM requests WHERE request_id = %s;", (request_id,))
            req = cur.fetchone()
            if not req:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Request #{request_id} not found.")
            if not req["escalated"]:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only emergency/escalated requests can receive cross-hub override.")
            cur.execute(
                "UPDATE requests SET emergency_override_approved = %s WHERE request_id = %s RETURNING request_id, emergency_override_approved;",
                (bool(approved), request_id),
            )
            res = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    return JSONResponse(content=jsonable_encoder(res))


@router.post("/admin/requests/approve-item/{request_item_id}")
async def approve_restricted_request_item(
    request_item_id: int,
    decision: str = "approved",
    user: dict = Depends(require_role("admin")),
):
    """Admin approves or rejects a restricted (requires_approval='Yes') request item."""
    if decision not in ("approved", "rejected"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Decision must be 'approved' or 'rejected'.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "UPDATE request_items SET approval_status = %s WHERE request_item_id = %s RETURNING request_item_id, approval_status;",
                (decision, request_item_id),
            )
            res = cur.fetchone()
            if not res:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Request item #{request_item_id} not found.")
        conn.commit()
    finally:
        conn.close()

    return JSONResponse(content=jsonable_encoder(res))


@router.post("/admin/requests/unlisted/{id}/decide")
async def decide_unlisted_item_request(
    id: int,
    request: Request,
    user: dict = Depends(require_role("admin")),
):
    """Admin approves or rejects a pending unlisted item request atomically."""
    payload = await _read_unlisted_payload(request)
    raw_decision = str(payload.get("decision") or "").strip().lower()
    if raw_decision in ("approve", "approved"):
        new_status = "approved"
    elif raw_decision in ("reject", "rejected"):
        new_status = "rejected"
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Decision must be 'approve' or 'reject'.",
        )

    # Optional note is accepted from the caller but not written to DB because
    # unlisted_item_requests in migration 003 has no admin review-note column
    # (only the requester's `reason` column exists).
    _optional_note = payload.get("note")
    reviewer_id = user.get("user_id") or 1

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            # Lock the row before checking status so two concurrent decisions cannot conflict
            cur.execute(
                """
                SELECT unlisted_id, status
                FROM unlisted_item_requests
                WHERE unlisted_id = %s
                FOR UPDATE;
                """,
                (id,),
            )
            row = cur.fetchone()
            if not row:
                conn.rollback()
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unlisted item request #{id} not found.")

            if row["status"] != "pending":
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Unlisted item request #{id} was already decided ('{row['status']}').",
                )

            cur.execute(
                """
                UPDATE unlisted_item_requests
                SET status = %s, reviewed_by = %s, reviewed_at = now()
                WHERE unlisted_id = %s
                RETURNING unlisted_id, status, reviewed_by, reviewed_at;
                """,
                (new_status, reviewer_id, id),
            )
            updated = cur.fetchone()
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    return JSONResponse(
        content=jsonable_encoder({
            "id": updated["unlisted_id"],
            **updated,
        })
    )
