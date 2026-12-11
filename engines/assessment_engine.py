"""
assessment_engine.py (Owner: Member B)
======================================

Pure 8-question factual camp-opening condition assessment scoring and
disaster-scoped persistence helpers for DisasterReliefMVP.

No web framework dependencies and no database calls inside pure scoring functions.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from psycopg2.extras import RealDictCursor
from database import get_conn


# ---------------------------------------------------------------------------
# Exact 8 Observable Questions & Allowed Point Values (0..2)
# ---------------------------------------------------------------------------
# Part A and Part B have equal weight (1:1 additive sum) because the team has
# not decided otherwise.

PART_A_QUESTIONS: Dict[str, Dict[str, Any]] = {
    "q1": {
        "name": "arrival",
        "prompt": "How did most evacuees arrive at the camp?",
        "options": {
            0: "With belongings / some preparation",
            1: "Only what they were wearing",
            2: "Fled empty-handed in emergency evacuation",
        },
    },
    "q2": {
        "name": "clothing_footwear",
        "prompt": "Are residents lacking basic clothing or footwear?",
        "options": {
            0: "No, mostly fine",
            1: "Some affected",
            2: "Most/all lack basics",
        },
    },
    "q3": {
        "name": "onset",
        "prompt": "How sudden was disaster onset for this shelter area?",
        "options": {
            0: "Slow-onset with some warning",
            2: "Sudden with little/no warning",
        },
    },
    "q4": {
        "name": "family_separation",
        "prompt": "Is there family separation among camp residents?",
        "options": {
            0: "No",
            1: "Some separated",
            2: "Widespread",
        },
    },
}

PART_B_QUESTIONS: Dict[str, Dict[str, Any]] = {
    "q5": {
        "name": "road_access",
        "prompt": "What is the current road access status to the camp?",
        "options": {
            0: "Fully open",
            1: "Partially blocked",
            2: "Completely cut off",
        },
    },
    "q6": {
        "name": "power",
        "prompt": "What is the electricity / power status at the camp?",
        "options": {
            0: "Working",
            1: "Intermittent",
            2: "No power",
        },
    },
    "q7": {
        "name": "drinking_water",
        "prompt": "What is the on-site drinking water status?",
        "options": {
            0: "Safe and available",
            1: "Limited",
            2: "Contaminated/unavailable",
        },
    },
    "q8": {
        "name": "building_condition",
        "prompt": "What is the structural condition of the shelter building?",
        "options": {
            0: "No damage",
            1: "Partial damage",
            2: "Unsafe/major damage",
        },
    },
}

ALL_QUESTIONS: Dict[str, Dict[str, Any]] = {**PART_A_QUESTIONS, **PART_B_QUESTIONS}
PART_A_KEYS = tuple(PART_A_QUESTIONS.keys())
PART_B_KEYS = tuple(PART_B_QUESTIONS.keys())
ALL_QUESTION_KEYS = frozenset(ALL_QUESTIONS.keys())

TIER_THRESHOLDS = (
    (5, "Minor"),
    (11, "Moderate"),
    (16, "Severe"),
)

# ---------------------------------------------------------------------------
# PROPOSAL FOR TEAM CONFIRMATION (NOT YET SETTLED DESIGN)
# Maps total 8-question score (0..16) -> disaster_camps.damage_level (1..5),
# and Part B infrastructure/access subtotal (0..8) -> access_difficulty (1..5).
# ---------------------------------------------------------------------------
PROPOSAL_TOTAL_TO_DAMAGE_LEVEL = (
    (2, 1),   # 0..2   -> 1 (Minimal)
    (5, 2),   # 3..5   -> 2 (Minor)
    (9, 3),   # 6..9   -> 3 (Moderate)
    (12, 4),  # 10..12 -> 4 (Major)
    (16, 5),  # 13..16 -> 5 (Severe)
)

PROPOSAL_PART_B_TO_ACCESS_DIFFICULTY = (
    (1, 1),  # 0..1 -> 1 (Fully open / working utilities)
    (3, 2),  # 2..3 -> 2 (Minor disruption)
    (5, 3),  # 4..5 -> 3 (Moderate access & utility difficulty)
    (7, 4),  # 6..7 -> 4 (Severe disruption)
    (8, 5),  # 8    -> 5 (Cut off & utilities down)
)


def _validate_answers(answers: Dict[str, Any]) -> Dict[str, int]:
    """Validate exact question keys and discrete option scores; return clean int dict."""
    if not isinstance(answers, dict):
        raise ValueError("Assessment answers must be provided as a dictionary keyed by q1..q8.")

    unknown_keys = sorted(set(answers.keys()) - ALL_QUESTION_KEYS)
    if unknown_keys:
        raise ValueError(f"Unknown assessment question key(s): {', '.join(unknown_keys)}")

    missing_keys = sorted(ALL_QUESTION_KEYS - set(answers.keys()))
    if missing_keys:
        raise ValueError(f"Missing assessment question(s): {', '.join(missing_keys)}")

    normalized: Dict[str, int] = {}
    for key in sorted(ALL_QUESTION_KEYS):
        val = answers[key]
        # Reject bool explicitly because isinstance(True, int) is True in Python.
        if isinstance(val, bool) or not isinstance(val, int):
            raise ValueError(
                f"Invalid answer type for {key} ({ALL_QUESTIONS[key]['name']}): expected integer points, got {val!r}."
            )
        allowed = ALL_QUESTIONS[key]["options"]
        if val not in allowed:
            allowed_list = ", ".join(str(k) for k in sorted(allowed.keys()))
            raise ValueError(
                f"Invalid answer value {val} for {key} ({ALL_QUESTIONS[key]['name']}); allowed values: {allowed_list}."
            )
        normalized[key] = val

    return normalized


def _tier_for_total(total: int) -> str:
    for upper, label in TIER_THRESHOLDS:
        if total <= upper:
            return label
    return "Severe"


def map_scores_to_levels(part_b: int, total: int) -> Dict[str, int]:
    """
    Map assessment totals to PostgreSQL 1..5 scale columns using PROPOSAL thresholds.
    """
    damage_level = 5
    for upper, lvl in PROPOSAL_TOTAL_TO_DAMAGE_LEVEL:
        if total <= upper:
            damage_level = lvl
            break

    access_difficulty = 5
    for upper, lvl in PROPOSAL_PART_B_TO_ACCESS_DIFFICULTY:
        if part_b <= upper:
            access_difficulty = lvl
            break

    return {
        "damage_level": damage_level,
        "access_difficulty": access_difficulty,
    }


def score_assessment(answers: Dict[str, Any]) -> Dict[str, Any]:
    """
    Pure scoring function for the 8 observable camp condition questions.

    Returns {"part_a": int, "part_b": int, "total": int, "tier": str}.
    """
    clean = _validate_answers(answers)
    # Part A and Part B have equal weight (1:1 sum) as the team has not decided otherwise.
    part_a = sum(clean[k] for k in PART_A_KEYS)
    part_b = sum(clean[k] for k in PART_B_KEYS)
    total = part_a + part_b
    return {
        "part_a": part_a,
        "part_b": part_b,
        "total": total,
        "tier": _tier_for_total(total),
    }


def apply_assessment(
    disaster_id: int,
    camp_id: int,
    answers: Dict[str, Any],
    updated_by: Optional[int] = None,
    opening_checklist: Optional[Dict[str, Any]] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Score the 8-question assessment and persist results atomically:
    - Writes full answers, scores, and computed levels into disaster_camps.damage_assessment_json.
    - Updates disaster_camps.damage_level unless damage_override is TRUE (preserves manual value).
    - Writes computed access_difficulty to disaster_camps.
    - Upserts today's camp_daily_updates row with applied damage_level and access_difficulty only
      (camp_daily_updates has no JSON column).
    """
    clean_answers = _validate_answers(answers)
    scores = score_assessment(clean_answers)
    computed_levels = map_scores_to_levels(scores["part_b"], scores["total"])

    owns_conn = conn is None
    if owns_conn:
        conn = get_conn()

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT camp_id, occupancy, children_count, elderly_count,
                       pregnant_count, disabled_count, damage_level,
                       access_difficulty, damage_override
                FROM disaster_camps
                WHERE disaster_id = %s AND camp_id = %s
                FOR UPDATE;
                """,
                (int(disaster_id), int(camp_id)),
            )
            existing = cur.fetchone()
            if not existing:
                raise ValueError(
                    f"Camp #{camp_id} is not registered in disaster #{disaster_id}."
                )

            override_active = bool(existing.get("damage_override"))
            if override_active:
                applied_damage_level = int(existing["damage_level"])
            else:
                applied_damage_level = computed_levels["damage_level"]

            applied_access_difficulty = computed_levels["access_difficulty"]

            assessment_doc = {
                "answers": clean_answers,
                "scores": scores,
                "computed_levels": computed_levels,
                "applied_damage_level": applied_damage_level,
                "applied_access_difficulty": applied_access_difficulty,
                "damage_override_respected": override_active,
            }
            assessment_json = json.dumps(assessment_doc)
            checklist_json = (
                json.dumps(opening_checklist)
                if opening_checklist is not None
                else None
            )

            cur.execute(
                """
                UPDATE disaster_camps
                SET damage_assessment_json = %s::jsonb,
                    opening_checklist_json = COALESCE(%s::jsonb, opening_checklist_json),
                    damage_level = %s,
                    access_difficulty = %s,
                    updated_at = now()
                WHERE disaster_id = %s AND camp_id = %s;
                """,
                (
                    assessment_json,
                    checklist_json,
                    applied_damage_level,
                    applied_access_difficulty,
                    int(disaster_id),
                    int(camp_id),
                ),
            )

            cur.execute(
                """
                INSERT INTO camp_daily_updates (
                    disaster_id, camp_id, update_date, occupancy,
                    children_count, elderly_count, pregnant_count, disabled_count,
                    damage_level, access_difficulty, updated_by, updated_at
                )
                VALUES (%s, %s, CURRENT_DATE, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (disaster_id, camp_id, update_date)
                DO UPDATE SET
                    damage_level = EXCLUDED.damage_level,
                    access_difficulty = EXCLUDED.access_difficulty,
                    updated_by = COALESCE(EXCLUDED.updated_by, camp_daily_updates.updated_by),
                    updated_at = now();
                """,
                (
                    int(disaster_id),
                    int(camp_id),
                    int(existing["occupancy"]),
                    int(existing["children_count"]),
                    int(existing["elderly_count"]),
                    int(existing["pregnant_count"]),
                    int(existing["disabled_count"]),
                    applied_damage_level,
                    applied_access_difficulty,
                    updated_by,
                ),
            )

        if owns_conn:
            conn.commit()
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()

    return {
        "disaster_id": int(disaster_id),
        "camp_id": int(camp_id),
        "scores": scores,
        "computed_levels": computed_levels,
        "applied_damage_level": applied_damage_level,
        "applied_access_difficulty": applied_access_difficulty,
        "damage_override": override_active,
        "manual_damage_preserved": override_active,
    }
