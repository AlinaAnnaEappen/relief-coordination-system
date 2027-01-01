"""
Camps Router (Owner: Member B)
==============================
Handles listing permanent Kerala shelters & per-disaster activations (disaster_camps),
operational headcount updates, camp open/close with transactional cleanup,
incoming supply tracking, and direct camp donation confirmation.
"""

import json
import logging
import math
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import require_role, get_active_disaster_id
from engines.assessment_engine import (
    ALL_QUESTION_KEYS,
    PART_A_QUESTIONS,
    PART_B_QUESTIONS,
    PROPOSAL_PART_B_TO_ACCESS_DIFFICULTY,
    PROPOSAL_TOTAL_TO_DAMAGE_LEVEL,
    TIER_THRESHOLDS,
    apply_assessment,
    score_assessment,
)

MAX_OPENING_CHECKLIST_BYTES = 20 * 1024  # 20 KB size cap for opening_checklist_json
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 50

KERALA_DISTRICTS = (
    "Alappuzha",
    "Ernakulam",
    "Idukki",
    "Kannur",
    "Kasaragod",
    "Kollam",
    "Kottayam",
    "Kozhikode",
    "Malappuram",
    "Palakkad",
    "Pathanamthitta",
    "Thiruvananthapuram",
    "Thrissur",
    "Wayanad",
)


def _assessment_template_context() -> dict[str, Any]:
    """Expose assessment_engine constants as template context (single source of truth)."""
    return {
        "tier_thresholds": [list(item) for item in TIER_THRESHOLDS],
        "part_a_questions": PART_A_QUESTIONS,
        "part_b_questions": PART_B_QUESTIONS,
        "damage_level_map": [list(item) for item in PROPOSAL_TOTAL_TO_DAMAGE_LEVEL],
        "access_difficulty_map": [list(item) for item in PROPOSAL_PART_B_TO_ACCESS_DIFFICULTY],
    }


def _load_camp_hub_context(cur, disaster_id: int, camp_id: int) -> dict[str, Any]:
    """Read-only lookup for assigned hub, active hubs, and active camp_hub_blocks with savepoint safety."""
    ctx: dict[str, Any] = {
        "assigned_hub": None,
        "active_hubs": [],
        "active_blocks": [],
        "blocked_hub_ids": [],
    }
    log = logging.getLogger(__name__)

    def _run_lookup(sp_name: str, label: str, fn) -> None:
        try:
            cur.execute(f"SAVEPOINT {sp_name};")
            fn()
            cur.execute(f"RELEASE SAVEPOINT {sp_name};")
        except Exception as exc:
            try:
                cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
                cur.execute(f"RELEASE SAVEPOINT {sp_name};")
            except Exception:
                pass
            log.warning(
                "Failed to load %s for camp_id=%s disaster_id=%s: %s",
                label,
                camp_id,
                disaster_id,
                exc,
            )

    def _fetch_assigned_hub() -> None:
        cur.execute(
            """
            SELECT cha.hub_id, o.name AS hub_name, d.name AS hub_district
            FROM camp_hub_assignments cha
            JOIN disaster_hubs dh ON cha.hub_id = dh.hub_id
            JOIN offices o ON dh.office_id = o.office_id
            JOIN districts d ON o.district_id = d.district_id
            WHERE cha.disaster_id = %s AND cha.camp_id = %s AND cha.assigned_to IS NULL
            ORDER BY cha.assigned_from DESC
            LIMIT 1;
            """,
            (disaster_id, camp_id),
        )
        row = cur.fetchone()
        if isinstance(row, dict) and "hub_id" in row:
            ctx["assigned_hub"] = dict(row)

    def _fetch_active_hubs() -> None:
        cur.execute(
            """
            SELECT dh.hub_id, o.name AS hub_name, d.name AS hub_district
            FROM disaster_hubs dh
            JOIN offices o ON dh.office_id = o.office_id
            JOIN districts d ON o.district_id = d.district_id
            WHERE dh.disaster_id = %s AND dh.status = 'active'
            ORDER BY dh.hub_id ASC;
            """,
            (disaster_id,),
        )
        rows = cur.fetchall() or []
        ctx["active_hubs"] = [dict(r) for r in rows if isinstance(r, dict) and "hub_id" in r]

    def _fetch_active_blocks() -> None:
        cur.execute(
            """
            SELECT chb.block_id, chb.hub_id, chb.reason, chb.blocked_at, o.name AS hub_name
            FROM camp_hub_blocks chb
            JOIN disaster_hubs dh ON chb.hub_id = dh.hub_id
            JOIN offices o ON dh.office_id = o.office_id
            WHERE chb.disaster_id = %s AND chb.camp_id = %s AND chb.cleared_at IS NULL
            ORDER BY chb.blocked_at DESC;
            """,
            (disaster_id, camp_id),
        )
        rows = cur.fetchall() or []
        blocks = [dict(r) for r in rows if isinstance(r, dict) and "hub_id" in r]
        ctx["active_blocks"] = blocks
        ctx["blocked_hub_ids"] = [b["hub_id"] for b in blocks]

    _run_lookup("sp_camp_assigned_hub", "assigned_hub", _fetch_assigned_hub)
    _run_lookup("sp_camp_active_hubs", "active_hubs", _fetch_active_hubs)
    _run_lookup("sp_camp_hub_blocks", "active_blocks", _fetch_active_blocks)

    return ctx


def _escape_like(term: str) -> str:
    """Escape LIKE/ILIKE wildcards so % and _ in search queries match literally."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

router = APIRouter()

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))


def _resolve_disaster_id(user: dict, cur) -> int:
    if isinstance(user, dict) and user.get("disaster_id"):
        return int(user["disaster_id"])
    return get_active_disaster_id(cur)


def _validate_and_save_camp_update(
    camp_id: int,
    user: dict,
    input_data: dict,
) -> tuple[Optional[dict], dict, list[str]]:
    """
    Validate and save updates to a camp and its disaster_camps operational snapshot.
    - Officers update operational fields of their assigned camp only.
    - Admins may also update camp master metadata (name, district, address, lat/lon, capacity)
      and disaster_camps.status ('open' / 'closed', accepting 'active' as alias for 'open').
    - Writes historical snapshot to camp_daily_updates(disaster_id, camp_id, update_date).
    """
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    if role == "camp_officer":
        if user_camp_id is None or int(user_camp_id) != camp_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: You can only update your own assigned camp.",
            )
    elif role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: You do not have permission to update relief camps.",
        )

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute(
                """
                SELECT c.camp_id, c.name, c.district_id, d.name AS district,
                       c.lsg, c.village, c.camp_type, c.disabled_friendly,
                       c.address, c.latitude, c.longitude, c.capacity,
                       COALESCE(dc.occupancy, 0) AS occupancy,
                       COALESCE(dc.children_count, 0) AS children_count,
                       COALESCE(dc.elderly_count, 0) AS elderly_count,
                       COALESCE(dc.pregnant_count, 0) AS pregnant_count,
                       COALESCE(dc.disabled_count, 0) AS disabled_count,
                       COALESCE(dc.damage_level, 1) AS damage_level,
                       COALESCE(dc.access_difficulty, 1) AS access_difficulty,
                       COALESCE(dc.damage_override, FALSE) AS damage_override,
                       dc.opening_checklist_json,
                       dc.damage_assessment_json,
                       COALESCE(dc.status, 'closed') AS status,
                       dc.last_supply_at, c.created_at,
                       COALESCE(dc.updated_at, c.updated_at) AS updated_at
                FROM camps c
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN disaster_camps dc
                  ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                WHERE c.camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            current_camp = cur.fetchone()
    finally:
        conn.close()

    if not current_camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp {camp_id} not found.")

    errors: list[str] = []
    merged_state = dict(current_camp)

    raw_occupancy = input_data.get("occupancy", current_camp["occupancy"])
    raw_children = input_data.get("children_count", current_camp["children_count"])
    raw_elderly = input_data.get("elderly_count", current_camp["elderly_count"])
    raw_pregnant = input_data.get("pregnant_count", current_camp["pregnant_count"])
    raw_disabled = input_data.get("disabled_count", current_camp["disabled_count"])
    raw_damage = input_data.get("damage_level", current_camp["damage_level"])
    raw_access = input_data.get("access_difficulty", current_camp["access_difficulty"])

    # Admin-only override flag: camp_officer attempts are silently ignored (matching other admin fields).
    current_override = bool(current_camp.get("damage_override", False))
    damage_override_val = current_override
    if role == "admin" and "damage_override" in input_data:
        raw_ovr = input_data.get("damage_override")
        if isinstance(raw_ovr, bool):
            damage_override_val = raw_ovr
        elif raw_ovr is None or str(raw_ovr).strip() == "":
            damage_override_val = False
        elif str(raw_ovr).strip().lower() in ("true", "1", "yes", "on"):
            damage_override_val = True
        elif str(raw_ovr).strip().lower() in ("false", "0", "no", "off"):
            damage_override_val = False
        else:
            errors.append("damage_override must be a boolean value.")

    # Parse optional opening checklist (must be a JSON object / dict, max 20 KB)
    opening_checklist_val: Optional[dict[str, Any]] = None
    checklist_key = (
        "opening_checklist_json"
        if "opening_checklist_json" in input_data
        else ("opening_checklist" if "opening_checklist" in input_data else None)
    )
    if checklist_key is not None:
        raw_cl = input_data.get(checklist_key)
        if raw_cl is not None and (not isinstance(raw_cl, str) or raw_cl.strip() != ""):
            parsed_cl: Any = raw_cl
            if isinstance(raw_cl, str):
                try:
                    parsed_cl = json.loads(raw_cl)
                except Exception:
                    errors.append("Opening checklist must be a valid JSON object.")
                    parsed_cl = None
            if parsed_cl is not None:
                if not isinstance(parsed_cl, dict):
                    errors.append("Opening checklist must be a JSON object (key-value dictionary).")
                else:
                    serialized_cl = json.dumps(parsed_cl).encode("utf-8")
                    if len(serialized_cl) > MAX_OPENING_CHECKLIST_BYTES:
                        errors.append("Opening checklist exceeds maximum allowed size of 20 KB.")
                    else:
                        opening_checklist_val = parsed_cl

    # Parse optional 8-question assessment (q1..q8 or nested assessment dict)
    assessment_answers: Optional[dict[str, Any]] = None
    raw_nested_assessment = input_data.get("assessment") or input_data.get("assessment_answers")
    present_q_keys = [
        k for k in ALL_QUESTION_KEYS
        if k in input_data and input_data.get(k) is not None and str(input_data.get(k)).strip() != ""
    ]
    if raw_nested_assessment is not None:
        if not isinstance(raw_nested_assessment, dict):
            errors.append("Assessment answers must be a JSON object containing q1 through q8.")
        else:
            candidate_answers: dict[str, Any] = {}
            for k, v in raw_nested_assessment.items():
                if k in ALL_QUESTION_KEYS:
                    if isinstance(v, bool) or isinstance(v, int):
                        candidate_answers[k] = v
                    else:
                        try:
                            candidate_answers[k] = int(str(v).strip())
                        except (ValueError, TypeError):
                            candidate_answers[k] = v
                else:
                    candidate_answers[k] = v
            try:
                score_assessment(candidate_answers)
                assessment_answers = candidate_answers
            except ValueError as exc:
                errors.append(str(exc))
    elif present_q_keys:
        candidate_answers = {}
        for k in present_q_keys:
            raw_q = input_data.get(k)
            if isinstance(raw_q, bool) or isinstance(raw_q, int):
                candidate_answers[k] = raw_q
            else:
                try:
                    candidate_answers[k] = int(str(raw_q).strip())
                except (ValueError, TypeError):
                    candidate_answers[k] = raw_q
        try:
            score_assessment(candidate_answers)
            assessment_answers = candidate_answers
        except ValueError as exc:
            errors.append(str(exc))

    merged_state.update({
        "occupancy": raw_occupancy,
        "children_count": raw_children,
        "elderly_count": raw_elderly,
        "pregnant_count": raw_pregnant,
        "disabled_count": raw_disabled,
        "damage_level": raw_damage,
        "access_difficulty": raw_access,
        "damage_override": damage_override_val,
    })

    occupancy_val: Optional[int] = None
    try:
        if raw_occupancy is None or str(raw_occupancy).strip() == "":
            errors.append("Occupancy is required.")
        else:
            occupancy_val = int(raw_occupancy)
            if occupancy_val < 0:
                errors.append("Occupancy cannot be negative.")
    except (ValueError, TypeError):
        errors.append("Occupancy must be a non-negative whole number.")

    def parse_count(label: str, raw_val) -> Optional[int]:
        if raw_val is None or str(raw_val).strip() == "":
            return 0
        try:
            val = int(raw_val)
            if val < 0:
                errors.append(f"{label} cannot be negative.")
                return None
            return val
        except (ValueError, TypeError):
            errors.append(f"{label} must be a non-negative whole number.")
            return None

    children_val = parse_count("Children count", raw_children)
    elderly_val = parse_count("Elderly count", raw_elderly)
    pregnant_val = parse_count("Pregnant women count", raw_pregnant)
    disabled_val = parse_count("Persons with disabilities count", raw_disabled)

    if occupancy_val is not None and occupancy_val >= 0:
        if children_val is not None and children_val > occupancy_val:
            errors.append("Children count cannot be greater than occupancy.")
        if elderly_val is not None and elderly_val > occupancy_val:
            errors.append("Elderly count cannot be greater than occupancy.")
        if pregnant_val is not None and pregnant_val > occupancy_val:
            errors.append("Pregnant count cannot be greater than occupancy.")
        if disabled_val is not None and disabled_val > occupancy_val:
            errors.append("Disabled count cannot be greater than occupancy.")

    damage_val: Optional[int] = None
    try:
        damage_val = int(raw_damage)
        if damage_val < 1 or damage_val > 5:
            errors.append("Damage level must be between 1 and 5.")
    except (ValueError, TypeError):
        errors.append("Damage level must be a whole number between 1 and 5.")

    access_val: Optional[int] = None
    try:
        access_val = int(raw_access)
        if access_val < 1 or access_val > 5:
            errors.append("Access difficulty must be between 1 and 5.")
    except (ValueError, TypeError):
        errors.append("Access difficulty must be a whole number between 1 and 5.")

    name_val = current_camp["name"]
    district_val = current_camp["district"]
    district_id_val = current_camp.get("district_id")
    address_val = current_camp["address"]
    lat_val = current_camp["latitude"]
    lon_val = current_camp["longitude"]
    cap_val = current_camp["capacity"]
    status_val = "open" if current_camp["status"] in ("open", "active") else "closed"

    if role == "admin":
        if "name" in input_data:
            raw_name = input_data["name"]
            merged_state["name"] = raw_name
            clean_name = str(raw_name).strip() if raw_name else ""
            if not clean_name:
                errors.append("Camp name is required.")
            else:
                name_val = clean_name

        if "district" in input_data:
            raw_district = input_data["district"]
            merged_state["district"] = raw_district
            clean_district = str(raw_district).strip() if raw_district else ""
            if not clean_district:
                errors.append("District is required.")
            else:
                district_val = clean_district

        if "address" in input_data:
            raw_address = input_data["address"]
            merged_state["address"] = raw_address
            address_val = str(raw_address).strip() if raw_address and str(raw_address).strip() else None

        if "latitude" in input_data:
            raw_lat = input_data["latitude"]
            merged_state["latitude"] = raw_lat
            try:
                parsed_lat = Decimal(str(raw_lat).strip())
                if parsed_lat < Decimal("-90") or parsed_lat > Decimal("90"):
                    errors.append("Latitude must be between -90.0 and 90.0 degrees.")
                else:
                    lat_val = parsed_lat
            except Exception:
                errors.append("Latitude must be a valid number.")

        if "longitude" in input_data:
            raw_lon = input_data["longitude"]
            merged_state["longitude"] = raw_lon
            try:
                parsed_lon = Decimal(str(raw_lon).strip())
                if parsed_lon < Decimal("-180") or parsed_lon > Decimal("180"):
                    errors.append("Longitude must be between -180.0 and 180.0 degrees.")
                else:
                    lon_val = parsed_lon
            except Exception:
                errors.append("Longitude must be a valid number.")

        if "capacity" in input_data:
            raw_cap = input_data["capacity"]
            merged_state["capacity"] = raw_cap
            if raw_cap is None or str(raw_cap).strip() == "":
                cap_val = None
            else:
                try:
                    parsed_cap = int(raw_cap)
                    if parsed_cap < 0:
                        errors.append("Capacity cannot be negative.")
                    else:
                        cap_val = parsed_cap
                except (ValueError, TypeError):
                    errors.append("Capacity must be a non-negative whole number (or left empty).")

        if "status" in input_data:
            raw_status = input_data["status"]
            merged_state["status"] = raw_status
            clean_status = str(raw_status).strip().lower() if raw_status else ""
            if clean_status in ("open", "active"):
                status_val = "open"
            elif clean_status == "closed":
                status_val = "closed"
            else:
                errors.append("Status must be either 'open' (or 'active') or 'closed'.")

    # When damage_override is TRUE, only an admin may change manual damage_level;
    # officers cannot overwrite an active manual override.
    if damage_override_val and role != "admin":
        damage_val = int(current_camp["damage_level"])

    if occupancy_val is not None and cap_val is not None and cap_val > 0:
        if occupancy_val > cap_val:
            errors.append(f"Occupancy ({occupancy_val}) cannot exceed camp capacity ({cap_val}).")

    if errors:
        return None, merged_state, errors

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)

            if role == "admin":
                if "district" in input_data or district_id_val is None:
                    cur.execute("SELECT district_id, name FROM districts WHERE LOWER(name) = LOWER(%s);", (district_val,))
                    dist_row = cur.fetchone()
                    if not dist_row:
                        return None, merged_state, [f"Unknown district '{district_val}'. Please select a valid Kerala district."]
                    district_id_val = dist_row["district_id"]
                    district_val = dist_row["name"]

                cur.execute(
                    """
                    UPDATE camps
                    SET name = %s, district_id = %s, address = %s,
                        latitude = %s, longitude = %s, capacity = %s, updated_at = now()
                    WHERE camp_id = %s;
                    """,
                    (name_val, district_id_val, address_val, lat_val, lon_val, cap_val, camp_id),
                )

            checklist_json_str = json.dumps(opening_checklist_val) if opening_checklist_val is not None else None
            cur.execute(
                """
                INSERT INTO disaster_camps (
                    disaster_id, camp_id, status, occupancy, children_count,
                    elderly_count, pregnant_count, disabled_count,
                    damage_level, access_difficulty,
                    damage_override, opening_checklist_json, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, now())
                ON CONFLICT (disaster_id, camp_id) DO UPDATE SET
                    status                 = CASE WHEN %s = 'admin' THEN EXCLUDED.status ELSE disaster_camps.status END,
                    occupancy              = EXCLUDED.occupancy,
                    children_count         = EXCLUDED.children_count,
                    elderly_count          = EXCLUDED.elderly_count,
                    pregnant_count         = EXCLUDED.pregnant_count,
                    disabled_count         = EXCLUDED.disabled_count,
                    damage_level           = EXCLUDED.damage_level,
                    access_difficulty      = EXCLUDED.access_difficulty,
                    damage_override        = CASE WHEN %s = 'admin' THEN EXCLUDED.damage_override ELSE disaster_camps.damage_override END,
                    opening_checklist_json = COALESCE(EXCLUDED.opening_checklist_json, disaster_camps.opening_checklist_json),
                    inactive_flagged       = FALSE,
                    updated_at             = now()
                RETURNING *;
                """,
                (
                    disaster_id,
                    camp_id,
                    status_val,
                    occupancy_val,
                    children_val or 0,
                    elderly_val or 0,
                    pregnant_val or 0,
                    disabled_val or 0,
                    damage_val,
                    access_val,
                    damage_override_val,
                    checklist_json_str,
                    role,
                    role,
                ),
            )
            updated_dc = cur.fetchone()
            updated_camp = dict(current_camp)
            if updated_dc:
                updated_camp.update(updated_dc)
            updated_camp["name"] = name_val
            updated_camp["district"] = district_val
            updated_camp["address"] = address_val
            updated_camp["latitude"] = lat_val
            updated_camp["longitude"] = lon_val
            updated_camp["capacity"] = cap_val

            if assessment_answers is not None:
                # Runs scoring, respects damage_override, writes damage_assessment_json,
                # and upserts camp_daily_updates inside this same transaction.
                assessment_result = apply_assessment(
                    disaster_id=disaster_id,
                    camp_id=camp_id,
                    answers=assessment_answers,
                    updated_by=user.get("user_id"),
                    opening_checklist=opening_checklist_val,
                    conn=conn,
                )
                updated_camp["damage_level"] = assessment_result["applied_damage_level"]
                updated_camp["access_difficulty"] = assessment_result["applied_access_difficulty"]
                updated_camp["damage_override"] = assessment_result["damage_override"]
                updated_camp["assessment"] = assessment_result
            else:
                cur.execute(
                    """
                    INSERT INTO camp_daily_updates (
                        disaster_id, camp_id, update_date, occupancy, children_count, elderly_count,
                        pregnant_count, disabled_count, damage_level, access_difficulty,
                        updated_by, updated_at
                    )
                    VALUES (%s, %s, CURRENT_DATE, %s, %s, %s, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (disaster_id, camp_id, update_date) DO UPDATE SET
                        occupancy         = EXCLUDED.occupancy,
                        children_count    = EXCLUDED.children_count,
                        elderly_count     = EXCLUDED.elderly_count,
                        pregnant_count    = EXCLUDED.pregnant_count,
                        disabled_count    = EXCLUDED.disabled_count,
                        damage_level      = EXCLUDED.damage_level,
                        access_difficulty = EXCLUDED.access_difficulty,
                        updated_by        = EXCLUDED.updated_by,
                        updated_at        = now();
                    """,
                    (
                        disaster_id,
                        camp_id,
                        occupancy_val,
                        children_val or 0,
                        elderly_val or 0,
                        pregnant_val or 0,
                        disabled_val or 0,
                        damage_val,
                        access_val,
                        user.get("user_id"),
                    ),
                )
        conn.commit()
    finally:
        conn.close()

    return updated_camp, merged_state, []


@router.get("/camps", response_class=HTMLResponse)
async def list_camps(
    request: Request,
    status_filter: Optional[str] = Query(None, alias="status"),
    district: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    page: int = Query(1),
    per_page: int = Query(DEFAULT_PAGE_SIZE),
    format: Optional[str] = Query(None),
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    """
    List permanent Kerala shelters alongside their active-disaster operational status.
    - Legacy ?format=json with no pagination/filter controls preserves the bare full list
      expected by existing normalization checks.
    - Otherwise applies open-default (admin), explicit/optional filters, and pagination.
    - Camp officer sees only their assigned camp in the active disaster (status filter only if passed).
    """
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    is_json_fmt = bool(format and format.strip().lower() == "json")
    has_query_controls = any(
        param in request.query_params
        for param in ("page", "per_page", "status", "district", "q")
    )
    legacy_bare_json = is_json_fmt and not has_query_controls

    page = max(1, page)
    per_page = max(1, min(MAX_PAGE_SIZE, per_page))
    district_clean = district.strip() if district and district.strip() else ""
    q_clean = q.strip() if q and q.strip() else ""

    raw_status = status_filter.strip().lower() if status_filter and status_filter.strip() else ""
    if legacy_bare_json:
        effective_status = raw_status
    elif role == "camp_officer":
        # Camp officer always sees their own camp unless a status filter is explicitly passed.
        effective_status = raw_status if raw_status and raw_status != "all" else ""
    else:
        effective_status = raw_status or "open"

    if effective_status == "active":
        effective_status = "open"

    total_count = 0
    camps: list[dict] = []

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            where_parts: list[str] = []
            where_params: list[Any] = []

            if role == "camp_officer":
                if not user_camp_id:
                    where_parts.append("1 = 0")
                else:
                    where_parts.append("c.camp_id = %s")
                    where_params.append(int(user_camp_id))

            if effective_status == "open":
                where_parts.append("dc.status = 'open'")
            elif effective_status == "closed":
                where_parts.append("(dc.status = 'closed' OR dc.status IS NULL)")

            if district_clean:
                where_parts.append("LOWER(d.name) = LOWER(%s)")
                where_params.append(district_clean)

            if q_clean:
                where_parts.append("c.name ILIKE %s ESCAPE '\\'")
                where_params.append(f"%{_escape_like(q_clean)}%")

            where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

            if legacy_bare_json:
                cur.execute(
                    f"""
                    SELECT c.camp_id, c.name, d.name AS district,
                           c.lsg, c.village, c.camp_type, c.disabled_friendly,
                           c.address, c.latitude, c.longitude, c.capacity,
                           COALESCE(dc.occupancy, 0) AS occupancy,
                           COALESCE(dc.children_count, 0) AS children_count,
                           COALESCE(dc.elderly_count, 0) AS elderly_count,
                           COALESCE(dc.pregnant_count, 0) AS pregnant_count,
                           COALESCE(dc.disabled_count, 0) AS disabled_count,
                           COALESCE(dc.damage_level, 1) AS damage_level,
                           COALESCE(dc.access_difficulty, 1) AS access_difficulty,
                           COALESCE(dc.status, 'standby') AS disaster_status,
                           CASE WHEN dc.status = 'open' THEN 'active' ELSE COALESCE(dc.status, 'closed') END AS status,
                           dc.last_supply_at, c.created_at, COALESCE(dc.updated_at, c.updated_at) AS updated_at,
                           cha.hub_id AS assigned_hub_id
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc ON c.camp_id = dc.camp_id AND dc.disaster_id = %s
                    LEFT JOIN camp_hub_assignments cha
                      ON c.camp_id = cha.camp_id AND cha.disaster_id = %s AND cha.assigned_to IS NULL
                    {where_sql}
                    ORDER BY c.camp_id ASC;
                    """,
                    tuple([disaster_id, disaster_id] + where_params),
                )
                camps = cur.fetchall()
            else:
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS total_count
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc ON c.camp_id = dc.camp_id AND dc.disaster_id = %s
                    {where_sql};
                    """,
                    tuple([disaster_id] + where_params),
                )
                count_row = cur.fetchone()
                total_count = int((count_row or {}).get("total_count", 0)) if isinstance(count_row, dict) else int(count_row[0] if count_row else 0)
                offset = (page - 1) * per_page

                cur.execute(
                    f"""
                    SELECT c.camp_id, c.name, d.name AS district,
                           c.lsg, c.village, c.camp_type, c.disabled_friendly,
                           c.address, c.latitude, c.longitude, c.capacity,
                           COALESCE(dc.occupancy, 0) AS occupancy,
                           COALESCE(dc.children_count, 0) AS children_count,
                           COALESCE(dc.elderly_count, 0) AS elderly_count,
                           COALESCE(dc.pregnant_count, 0) AS pregnant_count,
                           COALESCE(dc.disabled_count, 0) AS disabled_count,
                           COALESCE(dc.damage_level, 1) AS damage_level,
                           COALESCE(dc.access_difficulty, 1) AS access_difficulty,
                           COALESCE(dc.status, 'standby') AS disaster_status,
                           CASE WHEN dc.status = 'open' THEN 'active' ELSE COALESCE(dc.status, 'closed') END AS status,
                           dc.last_supply_at, c.created_at, COALESCE(dc.updated_at, c.updated_at) AS updated_at,
                           cha.hub_id AS assigned_hub_id
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc ON c.camp_id = dc.camp_id AND dc.disaster_id = %s
                    LEFT JOIN camp_hub_assignments cha
                      ON c.camp_id = cha.camp_id AND cha.disaster_id = %s AND cha.assigned_to IS NULL
                    {where_sql}
                    ORDER BY c.camp_id ASC
                    LIMIT %s OFFSET %s;
                    """,
                    tuple([disaster_id, disaster_id] + where_params + [per_page, offset]),
                )
                camps = cur.fetchall()
    finally:
        conn.close()

    if legacy_bare_json:
        return JSONResponse(content=jsonable_encoder(camps))

    total_pages = max(1, math.ceil(total_count / per_page))

    if is_json_fmt:
        return JSONResponse(
            content=jsonable_encoder(
                {
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "page": page,
                    "per_page": per_page,
                    "status": effective_status or "all",
                    "district": district_clean,
                    "q": q_clean,
                    "camps": camps,
                }
            )
        )

    return templates.TemplateResponse(
        request=request,
        name="camp_list.html",
        context={
            "request": request,
            "camps": camps,
            "user": user,
            "total_count": total_count,
            "total_pages": total_pages,
            "page": page,
            "per_page": per_page,
            "selected_status": effective_status or "all",
            "selected_district": district_clean,
            "q": q_clean,
            "districts": KERALA_DISTRICTS,
        },
    )


@router.get("/camps/new", response_class=HTMLResponse)
async def new_camp_form(
    request: Request,
    user: dict = Depends(require_role("admin")),
):
    empty_form = {
        "name": "",
        "district": "",
        "address": "",
        "latitude": "",
        "longitude": "",
        "capacity": "",
        "status": "open",
    }
    return templates.TemplateResponse(
        request=request,
        name="camp_form.html",
        context={"request": request, "camp": empty_form, "errors": [], "user": user, "is_new": True, "districts": KERALA_DISTRICTS},
    )


@router.get("/camps/qr-scan", response_class=HTMLResponse)
async def get_camp_qr_scan_page(
    request: Request,
    user: dict = Depends(require_role("camp_officer", "admin")),
):
    """Render the QR delivery scanner page for camp officers and admins."""
    return templates.TemplateResponse(
        request=request,
        name="camp_qr_scan.html",
        context={"request": request, "user": user, "current_user": user},
    )


@router.post("/camps", response_class=HTMLResponse)
async def create_camp(
    request: Request,
    name: str = Form(""),
    district: str = Form(""),
    address: Optional[str] = Form(None),
    latitude: str = Form(""),
    longitude: str = Form(""),
    capacity: Optional[str] = Form(None),
    camp_status: str = Form("open", alias="status"),
    user: dict = Depends(require_role("admin")),
):
    """Create a permanent camp row and optionally activate it in disaster_camps for current disaster."""
    errors: list[str] = []
    form_data = {
        "name": name,
        "district": district,
        "address": address or "",
        "latitude": latitude,
        "longitude": longitude,
        "capacity": capacity or "",
        "status": camp_status,
    }

    clean_name = name.strip()
    if not clean_name:
        errors.append("Camp name is required.")
    clean_district = district.strip()
    if not clean_district:
        errors.append("District is required.")

    lat_val: Optional[Decimal] = None
    if not latitude.strip():
        errors.append("Latitude is required.")
    else:
        try:
            lat_val = Decimal(latitude.strip())
            if lat_val < Decimal("-90") or lat_val > Decimal("90"):
                errors.append("Latitude must be between -90.0 and 90.0 degrees.")
        except Exception:
            errors.append("Latitude must be a valid number.")

    lon_val: Optional[Decimal] = None
    if not longitude.strip():
        errors.append("Longitude is required.")
    else:
        try:
            lon_val = Decimal(longitude.strip())
            if lon_val < Decimal("-180") or lon_val > Decimal("180"):
                errors.append("Longitude must be between -180.0 and 180.0 degrees.")
        except Exception:
            errors.append("Longitude must be a valid number.")

    cap_val: Optional[int] = None
    if capacity is not None and capacity.strip():
        try:
            cap_val = int(capacity.strip())
            if cap_val < 0:
                errors.append("Capacity cannot be negative.")
        except ValueError:
            errors.append("Capacity must be a non-negative whole number (or left empty).")

    raw_s = camp_status.strip().lower()
    if raw_s in ("open", "active"):
        dc_status = "open"
    elif raw_s == "closed":
        dc_status = "closed"
    else:
        dc_status = "open"
        errors.append("Status must be either 'open' (or 'active') or 'closed'.")

    if errors:
        return templates.TemplateResponse(
            request=request,
            name="camp_form.html",
            context={"request": request, "camp": form_data, "errors": errors, "user": user, "is_new": True, "districts": KERALA_DISTRICTS},
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = LOWER(%s);", (clean_district,))
            dist_row = cur.fetchone()
            if not dist_row:
                errors.append(f"Unknown district '{clean_district}'. Please select a valid Kerala district.")
                return templates.TemplateResponse(
                    request=request,
                    name="camp_form.html",
                    context={"request": request, "camp": form_data, "errors": errors, "user": user, "is_new": True, "districts": KERALA_DISTRICTS},
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

            cur.execute(
                """
                INSERT INTO camps (name, district_id, address, latitude, longitude, capacity)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING camp_id;
                """,
                (clean_name, dist_row["district_id"], address.strip() if address and address.strip() else None, lat_val, lon_val, cap_val),
            )
            new_cid = cur.fetchone()["camp_id"]

            cur.execute(
                """
                INSERT INTO disaster_camps (disaster_id, camp_id, status)
                VALUES (%s, %s, %s);
                """,
                (disaster_id, new_cid, dc_status),
            )
        conn.commit()
    finally:
        conn.close()

    return RedirectResponse(url="/camps", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/camps/{camp_id}/open")
async def open_camp_for_disaster(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin")),
):
    """Activate an identified shelter for the currently active disaster (admin only)."""
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute("SELECT camp_id FROM camps WHERE camp_id = %s;", (camp_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp #{camp_id} not found.")
            cur.execute(
                """
                INSERT INTO disaster_camps (disaster_id, camp_id, status, updated_at)
                VALUES (%s, %s, 'open', now())
                ON CONFLICT (disaster_id, camp_id)
                DO UPDATE SET status = 'open', updated_at = now();
                """,
                (disaster_id, camp_id),
            )
        conn.commit()
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(content={"status": "open", "camp_id": camp_id, "disaster_id": disaster_id})
    return RedirectResponse(url="/camps", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/camps/{camp_id}/close")
async def close_camp_for_disaster(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin")),
):
    """
    Close a camp in the active disaster inside ONE atomic transaction:
    1. Set disaster_camps.status = 'closed'
    2. Cancel open ('pending', 'partially_allocated') requests for this camp & disaster
    3. Cancel 'planned' allocations and refund reserved hub stock via stock_movements
    4. Cancel open ('pledged') direct-to-camp donor pledges
    """
    user_id = user.get("user_id")
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute(
                """
                SELECT camp_id, status
                FROM disaster_camps
                WHERE disaster_id = %s AND camp_id = %s
                FOR UPDATE;
                """,
                (disaster_id, camp_id),
            )
            dc_row = cur.fetchone()
            if not dc_row:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp #{camp_id} not open in current disaster.")

            cur.execute(
                """
                UPDATE disaster_camps
                SET status = 'closed', updated_at = now()
                WHERE disaster_id = %s AND camp_id = %s;
                """,
                (disaster_id, camp_id),
            )

            # Cancel planned allocations belonging to this disaster + camp and restore hub stock
            cur.execute(
                """
                SELECT a.allocation_id, a.hub_id, a.item_id, a.qty, a.request_item_id
                FROM allocations a
                JOIN allocation_runs ar ON a.run_id = ar.run_id
                WHERE ar.disaster_id = %s
                  AND a.camp_id = %s
                  AND a.status = 'planned'
                ORDER BY a.hub_id ASC, a.item_id ASC, a.allocation_id ASC
                FOR UPDATE OF a;
                """,
                (disaster_id, camp_id),
            )
            planned_allocs = cur.fetchall() or []
            for hid, iid in sorted({(int(a["hub_id"]), int(a["item_id"])) for a in planned_allocs}):
                cur.execute(
                    "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s FOR UPDATE;",
                    (hid, iid),
                )
                cur.fetchone()

            batch_rows_by_alloc: dict[int, list[dict]] = {}
            planned_alloc_ids = [int(a["allocation_id"]) for a in planned_allocs]
            if planned_alloc_ids:
                cur.execute(
                    """
                    SELECT allocation_id, batch_id, qty
                    FROM allocation_batches
                    WHERE allocation_id = ANY(%s)
                    ORDER BY batch_id ASC, allocation_id ASC;
                    """,
                    (planned_alloc_ids,),
                )
                batch_rows = cur.fetchall() or []
                batch_ids = sorted({int(b["batch_id"]) for b in batch_rows})
                if batch_ids:
                    cur.execute(
                        """
                        SELECT batch_id
                        FROM stock_batches
                        WHERE batch_id = ANY(%s)
                        ORDER BY batch_id ASC
                        FOR UPDATE;
                        """,
                        (batch_ids,),
                    )
                    cur.fetchall()
                for b in batch_rows:
                    batch_rows_by_alloc.setdefault(int(b["allocation_id"]), []).append(b)

            refunded_request_item_ids: list[int] = []
            for alloc in planned_allocs:
                cur.execute(
                    """
                    UPDATE allocations
                    SET status = 'cancelled'
                    WHERE allocation_id = %s AND status = 'planned'
                    RETURNING allocation_id;
                    """,
                    (alloc["allocation_id"],),
                )
                if not cur.fetchone():
                    continue

                refund_qty = int(alloc["qty"])
                if refund_qty > 0:
                    cur.execute(
                        """
                        INSERT INTO stock (hub_id, item_id, qty_available, updated_at)
                        VALUES (%s, %s, %s, now())
                        ON CONFLICT (hub_id, item_id)
                        DO UPDATE SET qty_available = stock.qty_available + EXCLUDED.qty_available,
                                      updated_at = now()
                        RETURNING qty_available;
                        """,
                        (alloc["hub_id"], alloc["item_id"], refund_qty),
                    )
                    if cur.fetchone() is not None:
                        cur.execute(
                            """
                            INSERT INTO stock_movements (
                                hub_id, item_id, change_qty, reason, donation_id, allocation_id, transfer_id, created_by, created_at
                            )
                            VALUES (%s, %s, %s, 'allocation_cancel_refund', NULL, %s, NULL, %s, now());
                            """,
                            (alloc["hub_id"], alloc["item_id"], refund_qty, alloc["allocation_id"], user_id),
                        )
                        for batch_row in batch_rows_by_alloc.get(int(alloc["allocation_id"]), ()):
                            batch_qty = int(batch_row["qty"])
                            if batch_qty > 0:
                                cur.execute(
                                    "UPDATE stock_batches SET qty_remaining = qty_remaining + %s WHERE batch_id = %s;",
                                    (batch_qty, int(batch_row["batch_id"])),
                                )
                if alloc.get("request_item_id"):
                    refunded_request_item_ids.append(int(alloc["request_item_id"]))
                    cur.execute(
                        """
                        UPDATE request_items
                        SET qty_allocated = GREATEST(0, qty_allocated - %s)
                        WHERE request_item_id = %s;
                        """,
                        (alloc["qty"], alloc["request_item_id"]),
                    )

            # Cancel open requests, plus any 'fulfilled' request whose planned allocation
            # was refunded in this close leaving an approved line short.
            if refunded_request_item_ids:
                cur.execute(
                    """
                    UPDATE requests
                    SET status = 'cancelled'
                    WHERE disaster_id = %s
                      AND camp_id = %s
                      AND (
                        status IN ('pending', 'partially_allocated')
                        OR (
                          status = 'fulfilled'
                          AND EXISTS (
                            SELECT 1
                            FROM request_items ri
                            WHERE ri.request_id = requests.request_id
                              AND ri.request_item_id = ANY(%s)
                              AND ri.approval_status <> 'rejected'
                              AND ri.qty_allocated < ri.qty_requested
                          )
                        )
                      );
                    """,
                    (disaster_id, camp_id, list(set(refunded_request_item_ids))),
                )
            else:
                cur.execute(
                    """
                    UPDATE requests
                    SET status = 'cancelled'
                    WHERE disaster_id = %s
                      AND camp_id = %s
                      AND status IN ('pending', 'partially_allocated');
                    """,
                    (disaster_id, camp_id),
                )

            # Cancel unreceived direct-to-camp pledges
            cur.execute(
                """
                UPDATE donations
                SET status = 'cancelled'
                WHERE disaster_id = %s
                  AND destination_type = 'camp'
                  AND assigned_camp_id = %s
                  AND status = 'pledged';
                """,
                (disaster_id, camp_id),
            )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(content={"status": "closed", "camp_id": camp_id, "refunded_allocations": len(planned_allocs)})
    return RedirectResponse(url="/camps", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/camps/{camp_id}/donations/{donation_id}/receive")
async def confirm_direct_camp_donation(
    camp_id: int,
    donation_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    """
    Camp officer confirms receipt of a direct-to-camp donor pledge atomically
    without double-allocating against hub allocations or other active pledges.
    """
    role = user.get("role")
    user_camp_id = user.get("camp_id")
    user_id = user.get("user_id")

    if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != camp_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only confirm donations for your own assigned camp.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            # Unlocked metadata lookup so disaster_id is known before acquiring locks in order:
            # (1) pg_advisory_xact_lock -> (2) request_items FOR UPDATE -> (3) donations FOR UPDATE
            cur.execute(
                """
                SELECT donation_id, disaster_id, destination_type, assigned_camp_id, status
                FROM donations
                WHERE donation_id = %s;
                """,
                (donation_id,),
            )
            don = cur.fetchone()
            if not don:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Donation #{donation_id} not found.")
            if don["destination_type"] != "camp" or don["assigned_camp_id"] != camp_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Donation does not belong to this camp.")
            if don["status"] == "received":
                conn.rollback()
                return RedirectResponse(url=f"/camps/{camp_id}/allocations", status_code=status.HTTP_303_SEE_OTHER)
            if don["status"] != "pledged":
                conn.rollback()
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot receive donation in status '{don['status']}'.")

            disaster_id = int(don["disaster_id"])

            cur.execute(
                """
                SELECT item_id, request_item_id, qty
                FROM donation_items
                WHERE donation_id = %s
                ORDER BY donation_item_id ASC;
                """,
                (donation_id,),
            )
            items = cur.fetchall() or []
            if not items:
                conn.rollback()
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Donation #{donation_id} has no items to receive.")

            item_ids = sorted({int(it["item_id"]) for it in items})

            # Lock (1): per-disaster advisory lock (serializes with run_allocation)
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtext('run_allocation'), %s);",
                (disaster_id,),
            )

            # Lock (2): all open approved non-draft request_items for this camp & items ordered by request_item_id ASC
            cur.execute(
                """
                SELECT ri.request_item_id, ri.request_id, ri.item_id, ri.qty_requested, ri.qty_allocated
                FROM requests r
                JOIN request_items ri ON r.request_id = ri.request_id
                WHERE r.disaster_id = %s
                  AND r.camp_id = %s
                  AND r.is_draft = FALSE
                  AND r.status IN ('pending', 'partially_allocated')
                  AND ri.approval_status = 'approved'
                  AND ri.item_id = ANY(%s)
                ORDER BY ri.request_item_id ASC
                FOR UPDATE OF ri;
                """,
                (disaster_id, camp_id, item_ids),
            )
            open_req_items = cur.fetchall() or []

            # Lock (3): target donation + active camp pledges ordered by donation_id ASC
            cur.execute(
                """
                SELECT d.donation_id, d.disaster_id, d.destination_type, d.assigned_camp_id, d.status,
                       d.expires_at,
                       (d.expires_at IS NOT NULL AND d.expires_at <= now()) AS is_expired
                FROM donations d
                WHERE d.donation_id = %s
                   OR (
                        d.disaster_id = %s
                    AND d.destination_type = 'camp'
                    AND d.assigned_camp_id = %s
                    AND d.status = 'pledged'
                   )
                ORDER BY d.donation_id ASC
                FOR UPDATE OF d;
                """,
                (donation_id, disaster_id, camp_id),
            )
            locked_donations = cur.fetchall() or []
            locked_don = next((d for d in locked_donations if int(d["donation_id"]) == donation_id), None)

            # Fresh post-lock re-checks so a concurrent close_camp or status/expiry change is caught cleanly
            cur.execute(
                """
                SELECT status
                FROM disaster_camps
                WHERE disaster_id = %s AND camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            dc_row = cur.fetchone()
            if not dc_row or dc_row.get("status") != "open":
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Camp #{camp_id} is not open in disaster #{disaster_id}.",
                )

            if not locked_don:
                conn.rollback()
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Donation #{donation_id} not found.")
            if locked_don["destination_type"] != "camp" or locked_don["assigned_camp_id"] != camp_id:
                conn.rollback()
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Donation does not belong to this camp.")
            if locked_don["status"] == "received":
                conn.rollback()
                return RedirectResponse(url=f"/camps/{camp_id}/allocations", status_code=status.HTTP_303_SEE_OTHER)
            if locked_don["status"] != "pledged":
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot receive donation in status '{locked_don['status']}'.",
                )
            if locked_don.get("is_expired"):
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Donation #{donation_id} has expired.",
                )

            # Active other pledges (exclude current donation_id so it never blocks itself)
            active_other_pledge_ids = [
                int(d["donation_id"])
                for d in locked_donations
                if int(d["donation_id"]) != donation_id
                and d["status"] == "pledged"
                and not d.get("is_expired")
            ]

            linked_pledged_by_ri: dict[int, int] = {}
            unlinked_pledged_by_item: dict[int, int] = {}
            if active_other_pledge_ids:
                cur.execute(
                    """
                    SELECT di.item_id, di.request_item_id, SUM(di.qty) AS pledged_qty
                    FROM donation_items di
                    WHERE di.donation_id = ANY(%s)
                      AND di.item_id = ANY(%s)
                    GROUP BY di.item_id, di.request_item_id;
                    """,
                    (active_other_pledge_ids, item_ids),
                )
                for row in cur.fetchall() or []:
                    p_qty = int(row["pledged_qty"] or 0)
                    if row.get("request_item_id") is not None:
                        rid = int(row["request_item_id"])
                        linked_pledged_by_ri[rid] = linked_pledged_by_ri.get(rid, 0) + p_qty
                    else:
                        iid = int(row["item_id"])
                        unlinked_pledged_by_item[iid] = unlinked_pledged_by_item.get(iid, 0) + p_qty

            open_ri_by_id: dict[int, dict] = {}
            open_ris_by_item: dict[int, list[dict]] = {}
            net_ri: dict[int, int] = {}
            for ri in open_req_items:
                rid = int(ri["request_item_id"])
                iid = int(ri["item_id"])
                open_ri_by_id[rid] = ri
                open_ris_by_item.setdefault(iid, []).append(ri)
                raw_unmet = int(ri["qty_requested"]) - int(ri["qty_allocated"])
                net_ri[rid] = max(0, raw_unmet - linked_pledged_by_ri.get(rid, 0))

            camp_item_remaining: dict[int, int] = {}
            for iid in item_ids:
                sum_net_ri = sum(net_ri[int(ri["request_item_id"])] for ri in open_ris_by_item.get(iid, ()))
                camp_item_remaining[iid] = max(0, sum_net_ri - unlinked_pledged_by_item.get(iid, 0))

            ri_alloc_delta: dict[int, int] = {}
            affected_reqs = set()

            for it in items:
                iid = int(it["item_id"])
                qty = int(it["qty"])
                ri_id = it.get("request_item_id")
                if qty <= 0:
                    conn.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Donation item quantity must be positive.",
                    )

                if ri_id is not None:
                    rid = int(ri_id)
                    ri_row = open_ri_by_id.get(rid)
                    if not ri_row or int(ri_row["item_id"]) != iid:
                        conn.rollback()
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=f"Request item #{rid} has no remaining open need for item #{iid}.",
                        )
                    avail_ri = net_ri.get(rid, 0)
                    avail_camp_item = camp_item_remaining.get(iid, 0)
                    if qty > avail_ri or qty > avail_camp_item:
                        conn.rollback()
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=(
                                f"Donation qty ({qty}) exceeds remaining need for request item #{rid} "
                                f"(item remaining: {avail_ri}, camp-item remaining: {avail_camp_item})."
                            ),
                        )
                    net_ri[rid] -= qty
                    camp_item_remaining[iid] -= qty
                    ri_alloc_delta[rid] = ri_alloc_delta.get(rid, 0) + qty
                    affected_reqs.add(int(ri_row["request_id"]))
                else:
                    avail_camp_item = camp_item_remaining.get(iid, 0)
                    if qty > avail_camp_item:
                        conn.rollback()
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=f"Donation qty ({qty}) exceeds remaining camp need ({avail_camp_item}) for item #{iid}.",
                        )
                    camp_item_remaining[iid] -= qty
                    rem = qty
                    for ri_row in open_ris_by_item.get(iid, ()):
                        rid = int(ri_row["request_item_id"])
                        take = min(rem, net_ri.get(rid, 0))
                        if take <= 0:
                            continue
                        net_ri[rid] -= take
                        ri_alloc_delta[rid] = ri_alloc_delta.get(rid, 0) + take
                        affected_reqs.add(int(ri_row["request_id"]))
                        rem -= take
                        if rem <= 0:
                            break
                    if rem > 0:
                        conn.rollback()
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=f"Unable to allocate full quantity ({qty}) for item #{iid}.",
                        )

            for rid, add_qty in sorted(ri_alloc_delta.items()):
                cur.execute(
                    """
                    UPDATE request_items
                    SET qty_allocated = qty_allocated + %s
                    WHERE request_item_id = %s
                    RETURNING request_id;
                    """,
                    (add_qty, rid),
                )
                rrow = cur.fetchone()
                if rrow:
                    affected_reqs.add(int(rrow["request_id"]))

            for req_id in sorted(affected_reqs):
                cur.execute(
                    "SELECT qty_requested, qty_allocated, approval_status FROM request_items WHERE request_id = %s;",
                    (req_id,),
                )
                lines = cur.fetchall() or []
                all_done = all(
                    ln["qty_allocated"] >= ln["qty_requested"]
                    for ln in lines
                    if ln.get("approval_status", "approved") != "rejected"
                )
                any_done = any(ln["qty_allocated"] > 0 for ln in lines)
                new_status = "fulfilled" if all_done else ("partially_allocated" if any_done else "pending")
                cur.execute("UPDATE requests SET status = %s WHERE request_id = %s;", (new_status, req_id))

            cur.execute(
                "UPDATE donations SET status = 'received', received_at = now(), received_by = %s WHERE donation_id = %s;",
                (user_id, donation_id),
            )
            cur.execute(
                "UPDATE disaster_camps SET last_supply_at = now(), updated_at = now() WHERE disaster_id = %s AND camp_id = %s;",
                (disaster_id, camp_id),
            )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(content={"status": "received", "donation_id": donation_id, "camp_id": camp_id})
    return RedirectResponse(url=f"/camps/{camp_id}/allocations", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/camps/{camp_id}/update", response_class=HTMLResponse)
async def get_camp_update_page(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != camp_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only update your own assigned camp.")

    hub_ctx = {
        "assigned_hub": None,
        "active_hubs": [],
        "active_blocks": [],
        "blocked_hub_ids": [],
    }
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute(
                """
                SELECT c.camp_id, c.name, d.name AS district,
                       c.lsg, c.village, c.camp_type, c.disabled_friendly,
                       c.address, c.latitude, c.longitude, c.capacity,
                       COALESCE(dc.occupancy, 0) AS occupancy,
                       COALESCE(dc.children_count, 0) AS children_count,
                       COALESCE(dc.elderly_count, 0) AS elderly_count,
                       COALESCE(dc.pregnant_count, 0) AS pregnant_count,
                       COALESCE(dc.disabled_count, 0) AS disabled_count,
                       COALESCE(dc.damage_level, 1) AS damage_level,
                       COALESCE(dc.access_difficulty, 1) AS access_difficulty,
                       COALESCE(dc.damage_override, FALSE) AS damage_override,
                       COALESCE(dc.inactive_flagged, FALSE) AS inactive_flagged,
                       dc.opening_checklist_json,
                       dc.damage_assessment_json,
                       CASE WHEN dc.status = 'open' THEN 'active' ELSE COALESCE(dc.status, 'closed') END AS status,
                       dc.last_supply_at, c.created_at, COALESCE(dc.updated_at, c.updated_at) AS updated_at
                FROM camps c
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN disaster_camps dc ON c.camp_id = dc.camp_id AND dc.disaster_id = %s
                WHERE c.camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            camp = cur.fetchone()
            if camp:
                hub_ctx = _load_camp_hub_context(cur, disaster_id, camp_id)
    finally:
        conn.close()

    if not camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp {camp_id} not found.")

    return templates.TemplateResponse(
        request=request,
        name="camp_update.html",
        context={
            "request": request,
            "camp": camp,
            "errors": [],
            "user": user,
            "districts": KERALA_DISTRICTS,
            **_assessment_template_context(),
            **hub_ctx,
        },
    )


async def _read_camp_payload(request: Request) -> tuple[dict, bool]:
    """Parse JSON or HTML form payload cleanly; returns (payload_dict, is_json)."""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
        if not isinstance(data, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Request body must be a JSON object.")
        return data, True
    form_data = await request.form()
    return dict(form_data), False


async def _handle_camp_update_submission(
    camp_id: int,
    request: Request,
    user: dict,
    return_json_always: bool = False,
):
    """Shared handler for POST /camps/{id}/update, POST /camps/{id}/setup, and PUT /camps/{id}."""
    input_dict, is_json = await _read_camp_payload(request)
    updated_camp, form_state, errors = _validate_and_save_camp_update(camp_id, user, input_dict)

    wants_json = return_json_always or is_json or (
        "application/json" in request.headers.get("accept", "")
        and "text/html" not in request.headers.get("accept", "")
    )

    if errors:
        if wants_json:
            return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"errors": errors, "detail": errors})
        return templates.TemplateResponse(
            request=request,
            name="camp_update.html",
            context={
                "request": request,
                "camp": form_state,
                "errors": errors,
                "user": user,
                "districts": KERALA_DISTRICTS,
                "assigned_hub": None,
                "active_hubs": [],
                "active_blocks": [],
                "blocked_hub_ids": [],
                **_assessment_template_context(),
            },
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    if wants_json:
        return JSONResponse(content=jsonable_encoder(updated_camp))
    return RedirectResponse(url="/camps", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/camps/{camp_id}/update", response_class=HTMLResponse)
async def post_camp_update(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    return await _handle_camp_update_submission(camp_id, request, user, return_json_always=False)


@router.post("/camps/{camp_id}/setup", response_class=HTMLResponse)
async def post_camp_setup(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    """Thin alias for camp opening checklist & 8-question assessment using shared update logic."""
    return await _handle_camp_update_submission(camp_id, request, user, return_json_always=False)


@router.put("/camps/{camp_id}")
async def put_camp(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    return await _handle_camp_update_submission(camp_id, request, user, return_json_always=True)


@router.get("/camps/{camp_id}", response_class=HTMLResponse)
async def get_camp(
    camp_id: int,
    request: Request,
    format: Optional[str] = Query(None),
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    if role == "camp_officer" and (user_camp_id is None or int(user_camp_id) != camp_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only view your own assigned camp.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute(
                """
                SELECT c.camp_id, c.name, d.name AS district,
                       c.lsg, c.village, c.camp_type, c.disabled_friendly,
                       c.address, c.latitude, c.longitude, c.capacity,
                       COALESCE(dc.occupancy, 0) AS occupancy,
                       COALESCE(dc.children_count, 0) AS children_count,
                       COALESCE(dc.elderly_count, 0) AS elderly_count,
                       COALESCE(dc.pregnant_count, 0) AS pregnant_count,
                       COALESCE(dc.disabled_count, 0) AS disabled_count,
                       COALESCE(dc.damage_level, 1) AS damage_level,
                       COALESCE(dc.access_difficulty, 1) AS access_difficulty,
                       COALESCE(dc.damage_override, FALSE) AS damage_override,
                       dc.opening_checklist_json,
                       dc.damage_assessment_json,
                       CASE WHEN dc.status = 'open' THEN 'active' ELSE COALESCE(dc.status, 'closed') END AS status,
                       dc.last_supply_at, c.created_at, COALESCE(dc.updated_at, c.updated_at) AS updated_at
                FROM camps c
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN disaster_camps dc ON c.camp_id = dc.camp_id AND dc.disaster_id = %s
                WHERE c.camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            camp = cur.fetchone()
    finally:
        conn.close()

    if not camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp {camp_id} not found.")

    if format and format.lower() == "json":
        return JSONResponse(content=jsonable_encoder(camp))

    return templates.TemplateResponse(
        request=request,
        name="camp_form.html",
        context={"request": request, "camp": camp, "errors": [], "user": user, "is_new": False, "districts": KERALA_DISTRICTS},
    )


@router.get("/camps/{camp_id}/allocations", response_class=HTMLResponse)
async def get_camp_allocations(
    camp_id: int,
    request: Request,
    format: Optional[str] = Query(None),
    user: dict = Depends(require_role("admin", "camp_officer", "hub_coordinator")),
):
    role = user.get("role")
    user_camp_id = user.get("camp_id")

    if role == "camp_officer":
        if user_camp_id is None or int(user_camp_id) != camp_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You can only view allocations for your own assigned camp.")
    elif role not in ("admin", "hub_coordinator"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden: You do not have permission to view camp allocations.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)
            cur.execute(
                """
                SELECT c.camp_id, c.name, d.name AS district,
                       COALESCE(dc.status, 'closed') AS status, dc.last_supply_at
                FROM camps c
                JOIN districts d ON c.district_id = d.district_id
                LEFT JOIN disaster_camps dc ON c.camp_id = dc.camp_id AND dc.disaster_id = %s
                WHERE c.camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            camp = cur.fetchone()
            if not camp:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Camp {camp_id} not found.")

            cur.execute(
                """
                SELECT a.allocation_id, a.run_id, a.camp_id, a.hub_id, a.item_id,
                       a.request_item_id, a.qty, a.status AS allocation_status,
                       a.created_at AS allocated_at,
                       i.item_code, i.name AS item_name, i.group_code, i.unit, i.emergency_eligible,
                       o.name AS hub_name, dh_d.name AS hub_district,
                       r.request_id, r.status AS request_status
                FROM allocations a
                JOIN allocation_runs ar ON a.run_id = ar.run_id
                JOIN items i ON a.item_id = i.item_id
                JOIN disaster_hubs dh ON a.hub_id = dh.hub_id
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts dh_d ON o.district_id = dh_d.district_id
                LEFT JOIN request_items ri ON a.request_item_id = ri.request_item_id
                LEFT JOIN requests r ON ri.request_id = r.request_id
                WHERE ar.disaster_id = %s AND a.camp_id = %s
                ORDER BY a.created_at DESC, a.allocation_id DESC;
                """,
                (disaster_id, camp_id),
            )
            allocations = cur.fetchall()

            cur.execute(
                """
                SELECT d.donation_id, d.status, d.created_at, d.expires_at,
                       u.full_name AS donor_name, di.qty, di.expiry_date,
                       i.item_code, i.name AS item_name, i.unit
                FROM donations d
                JOIN users u ON d.donor_id = u.user_id
                JOIN donation_items di ON d.donation_id = di.donation_id
                JOIN items i ON di.item_id = i.item_id
                WHERE d.disaster_id = %s
                  AND d.destination_type = 'camp'
                  AND d.assigned_camp_id = %s
                  AND d.status IN ('pledged', 'received')
                ORDER BY d.created_at DESC;
                """,
                (disaster_id, camp_id),
            )
            direct_donations = cur.fetchall()
    finally:
        conn.close()

    if isinstance(format, str) and format.lower() == "json":
        return JSONResponse(content=jsonable_encoder(allocations))

    return templates.TemplateResponse(
        request=request,
        name="camp_allocations.html",
        context={
            "request": request,
            "camp": camp,
            "allocations": allocations,
            "direct_donations": direct_donations,
            "user": user,
        },
    )


def _parse_positive_hub_id(raw_hub_id: Any) -> int:
    """Validate hub_id from JSON or form payload as a strictly positive integer."""
    if raw_hub_id is None or isinstance(raw_hub_id, bool):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="hub_id must be a positive integer.",
        )
    try:
        hub_id = int(str(raw_hub_id).strip())
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="hub_id must be a positive integer.",
        )
    if hub_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="hub_id must be a positive integer.",
        )
    return hub_id


async def _toggle_camp_hub_block(
    camp_id: int,
    request: Request,
    user: dict,
    *,
    block: bool,
):
    """
    Create or clear an active road block in camp_hub_blocks for (disaster_id, camp_id, hub_id).
    - Allowed callers: admin (any camp) or the camp_officer assigned to camp_id.
    - Never deletes history: unblock sets cleared_at = now().
    - Concurrent/repeated block and not-blocked unblock both return 200 idempotently.
    """
    role = user.get("role")
    user_camp_id = user.get("camp_id")
    if role == "camp_officer":
        if user_camp_id is None or int(user_camp_id) != camp_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: You can only manage hub road blocks for your own assigned camp.",
            )
    elif role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: You do not have permission to manage camp hub road blocks.",
        )

    input_dict, is_json = await _read_camp_payload(request)
    hub_id = _parse_positive_hub_id(input_dict.get("hub_id"))
    raw_reason = input_dict.get("reason")
    reason = str(raw_reason).strip() or None if raw_reason is not None else None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = _resolve_disaster_id(user, cur)

            # Confirm camp is registered in the active disaster's disaster_camps.
            cur.execute(
                """
                SELECT dc.camp_id, dc.status
                FROM disaster_camps dc
                JOIN camps c ON c.camp_id = dc.camp_id
                WHERE dc.disaster_id = %s AND dc.camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            if not cur.fetchone():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Camp #{camp_id} not found in active disaster #{disaster_id}.",
                )

            # Confirm hub belongs to the active disaster.
            cur.execute(
                """
                SELECT hub_id, status
                FROM disaster_hubs
                WHERE disaster_id = %s AND hub_id = %s;
                """,
                (disaster_id, hub_id),
            )
            hub_row = cur.fetchone()
            if not hub_row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Hub #{hub_id} not found in active disaster #{disaster_id}.",
                )

            if block:
                if hub_row.get("status") != "active":
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Hub #{hub_id} is not active (status='{hub_row.get('status')}').",
                    )

                # Partial unique index uq_active_camp_hub_block prevents concurrent duplicate active blocks.
                cur.execute(
                    """
                    INSERT INTO camp_hub_blocks (disaster_id, camp_id, hub_id, reason, blocked_at, cleared_at)
                    VALUES (%s, %s, %s, %s, now(), NULL)
                    ON CONFLICT (disaster_id, camp_id, hub_id) WHERE cleared_at IS NULL
                    DO NOTHING
                    RETURNING block_id, disaster_id, camp_id, hub_id, reason, blocked_at, cleared_at;
                    """,
                    (disaster_id, camp_id, hub_id, reason),
                )
                row = cur.fetchone()
                already_blocked = row is None
                if already_blocked:
                    cur.execute(
                        """
                        SELECT block_id, disaster_id, camp_id, hub_id, reason, blocked_at, cleared_at
                        FROM camp_hub_blocks
                        WHERE disaster_id = %s AND camp_id = %s AND hub_id = %s AND cleared_at IS NULL;
                        """,
                        (disaster_id, camp_id, hub_id),
                    )
                    row = cur.fetchone()

                result = {
                    "blocked": True,
                    "already_blocked": already_blocked,
                    "block_id": row["block_id"] if row else None,
                    "disaster_id": disaster_id,
                    "camp_id": camp_id,
                    "hub_id": hub_id,
                    "reason": row.get("reason") if row else reason,
                    "blocked_at": row.get("blocked_at") if row else None,
                    "cleared_at": row.get("cleared_at") if row else None,
                }
            else:
                # Unblocking is allowed even if the hub is no longer active.
                cur.execute(
                    """
                    UPDATE camp_hub_blocks
                    SET cleared_at = now()
                    WHERE disaster_id = %s
                      AND camp_id = %s
                      AND hub_id = %s
                      AND cleared_at IS NULL
                    RETURNING block_id, disaster_id, camp_id, hub_id, reason, blocked_at, cleared_at;
                    """,
                    (disaster_id, camp_id, hub_id),
                )
                row = cur.fetchone()
                already_unblocked = row is None
                result = {
                    "blocked": False,
                    "already_unblocked": already_unblocked,
                    "block_id": row["block_id"] if row else None,
                    "disaster_id": disaster_id,
                    "camp_id": camp_id,
                    "hub_id": hub_id,
                    "reason": row.get("reason") if row else None,
                    "blocked_at": row.get("blocked_at") if row else None,
                    "cleared_at": row.get("cleared_at") if row else None,
                }

        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    accept = request.headers.get("accept", "")
    wants_json = is_json or (
        request.query_params.get("format", "").strip().lower() == "json"
    ) or ("application/json" in accept and "text/html" not in accept)
    if wants_json:
        return JSONResponse(content=jsonable_encoder(result))
    return RedirectResponse(url=f"/camps/{camp_id}/update", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/camps/{camp_id}/block-hub")
async def block_camp_hub(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    """Flag a hub road route as temporarily blocked for this camp in the active disaster."""
    return await _toggle_camp_hub_block(camp_id, request, user, block=True)


@router.post("/camps/{camp_id}/unblock-hub")
async def unblock_camp_hub(
    camp_id: int,
    request: Request,
    user: dict = Depends(require_role("admin", "camp_officer")),
):
    """Clear an active hub road block for this camp in the active disaster."""
    return await _toggle_camp_hub_block(camp_id, request, user, block=False)
