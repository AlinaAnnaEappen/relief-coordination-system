"""
demo_scenario.py (Owner: Member C)
==================================
One-command non-destructive Disaster Demo Mode reset & seed script.

Usage:
    python seed/demo_scenario.py --reset

Safety & Guarantees:
- Runs inside ONE ACID transaction (all-or-nothing rollback on failure).
- NEVER truncates or deletes ``camps`` (6,377 rows), ``items`` (196 rows),
  ``offices``, ``districts``, ``item_groups``, ``users``, or ``schema_migrations``.
- Deletes ONLY operational rows scoped to ``disaster_id = 1`` in FK-safe order.
- Reuses ``seed/seed_users.py`` (``seed_users``) and ``engines/assessment_engine.py``
  (``apply_assessment``). Assigns ``hub2`` to Hub #2 only if the user exists,
  otherwise prints a notice and continues.
- Keeps ``stock``, ``stock_batches``, and ``stock_movements`` strictly balanced
  per ``(hub_id, item_id)`` pair.
"""

from __future__ import annotations

import argparse
from datetime import timedelta
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn
from engines.assessment_engine import apply_assessment
from seed.seed_users import seed_users

DEMO_DISASTER_ID: int = 1
DEMO_DISASTER_NAME: str = "Kerala Flood Relief 2026"
REQUIRED_DEMO_DB: str = "relief_demo"


def _assert_demo_target(database_name: Optional[str]) -> str:
    """Refuse unless the connected database is exactly ``relief_demo``."""
    if database_name != REQUIRED_DEMO_DB:
        raise SystemExit(
            f"Refusing demo reset: target database is {database_name!r}, "
            f"expected {REQUIRED_DEMO_DB!r}."
        )
    return database_name

# The 8 verified Kerala camps from docs/DEMO_SHELTERS.md, assigned to nearest Hub (1, 2, 3)
# Fields: camp_id, hub_id, occ_progression (d-2, d-1, d0), children, elderly, pregnant, disabled,
#         checklist_dict, assessment_answers (q1..q8)
DEMO_CAMPS: Tuple[Dict[str, Any], ...] = (
    {
        "camp_id": 1490,  # s.n.m.h.s.s purakkad (Alappuzha, cap 2000) -> officer1
        "hub_id": 1,
        "occupancy_days": (180, 240, 310),
        "children": 48,
        "elderly": 36,
        "pregnant": 6,
        "disabled": 9,
        "checklist": {
            "drinking_water_ok": False,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": False,
            "first_aid_kit": True,
        },
        "answers": {"q1": 2, "q2": 2, "q3": 2, "q4": 1, "q5": 2, "q6": 2, "q7": 2, "q8": 1},
    },
    {
        "camp_id": 1586,  # Kandamamgalam HSS (Alappuzha, cap 1500) -> officer2
        "hub_id": 1,
        "occupancy_days": (110, 150, 195),
        "children": 30,
        "elderly": 22,
        "pregnant": 3,
        "disabled": 5,
        "checklist": {
            "drinking_water_ok": True,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": False,
            "first_aid_kit": True,
        },
        "answers": {"q1": 1, "q2": 1, "q3": 0, "q4": 1, "q5": 1, "q6": 1, "q7": 1, "q8": 0},
    },
    {
        "camp_id": 1675,  # Brahmamangalam VHSS (Kottayam, cap 4500)
        "hub_id": 2,
        "occupancy_days": (200, 280, 350),
        "children": 54,
        "elderly": 40,
        "pregnant": 5,
        "disabled": 8,
        "checklist": {
            "drinking_water_ok": True,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": True,
            "first_aid_kit": True,
        },
        "answers": {"q1": 1, "q2": 1, "q3": 2, "q4": 1, "q5": 1, "q6": 1, "q7": 1, "q8": 0},
    },
    {
        "camp_id": 1711,  # Town Hall (Kottayam, cap 1600)
        "hub_id": 2,
        "occupancy_days": (90, 125, 160),
        "children": 22,
        "elderly": 18,
        "pregnant": 2,
        "disabled": 4,
        "checklist": {
            "drinking_water_ok": True,
            "toilets_usable": True,
            "kitchen_ready": False,
            "power_backup": True,
            "first_aid_kit": True,
        },
        "answers": {"q1": 1, "q2": 0, "q3": 0, "q4": 0, "q5": 0, "q6": 1, "q7": 0, "q8": 0},
    },
    {
        "camp_id": 2055,  # Athurasramom School,Nanadom (Kottayam, cap 2600)
        "hub_id": 2,
        "occupancy_days": (140, 185, 230),
        "children": 35,
        "elderly": 28,
        "pregnant": 4,
        "disabled": 6,
        "checklist": {
            "drinking_water_ok": False,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": False,
            "first_aid_kit": True,
        },
        "answers": {"q1": 1, "q2": 2, "q3": 2, "q4": 1, "q5": 2, "q6": 1, "q7": 1, "q8": 1},
    },
    {
        "camp_id": 903,  # Catholicate HSS Pathanamthitta (Pathanamthitta, cap 4000)
        "hub_id": 3,
        "occupancy_days": (260, 350, 420),
        "children": 65,
        "elderly": 48,
        "pregnant": 7,
        "disabled": 10,
        "checklist": {
            "drinking_water_ok": False,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": False,
            "first_aid_kit": True,
        },
        "answers": {"q1": 2, "q2": 1, "q3": 2, "q4": 1, "q5": 1, "q6": 2, "q7": 1, "q8": 1},
    },
    {
        "camp_id": 947,  # M G M Auditorium Thekkemala (Pathanamthitta, cap 4000)
        "hub_id": 3,
        "occupancy_days": (240, 310, 380),
        "children": 58,
        "elderly": 44,
        "pregnant": 5,
        "disabled": 9,
        "checklist": {
            "drinking_water_ok": True,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": True,
            "first_aid_kit": True,
        },
        "answers": {"q1": 1, "q2": 1, "q3": 2, "q4": 1, "q5": 1, "q6": 1, "q7": 1, "q8": 1},
    },
    {
        "camp_id": 1123,  # Devaswam Board HSS (Pathanamthitta, cap 1500)
        "hub_id": 3,
        "occupancy_days": (120, 155, 180),
        "children": 26,
        "elderly": 20,
        "pregnant": 3,
        "disabled": 5,
        "checklist": {
            "drinking_water_ok": True,
            "toilets_usable": True,
            "kitchen_ready": True,
            "power_backup": False,
            "first_aid_kit": True,
        },
        "answers": {"q1": 1, "q2": 1, "q3": 0, "q4": 1, "q5": 1, "q6": 1, "q7": 0, "q8": 1},
    },
)

DEMO_HUB_OFFICES: Tuple[Tuple[int, int], ...] = (
    # (hub_id, office_id) — keeps existing office names & hub_id 1, 2, 3 unchanged
    (1, 1),
    (2, 2),
    (3, 3),
)

# Limited hub inventory with surplus at Hub 1 and constrained supply at Hubs 2 & 3.
# Values are (hub_id, item_code, batches=[(qty, expiry_offset_days_or_None), ...])
DEMO_HUB_STOCK_SPEC: Tuple[Tuple[int, str, Tuple[Tuple[int, Optional[int]], ...]], ...] = (
    # Hub 1 — Test Hub Alappuzha (surplus hub + 48h expiring MF02 perishable batch)
    (1, "FW01", ((300, None),)),
    (1, "FW02", ((180, None),)),
    (1, "FW03", ((60, None),)),
    (1, "FW05", ((40, None),)),
    (1, "FW14", ((120, None),)),
    (1, "FW19", ((10, 120), (20, 300))),
    (1, "CB11", ((80, None),)),
    (1, "SH01", ((90, None),)),
    (1, "SH10", ((60, None),)),
    (1, "MF02", ((15, 2), (25, 180))),  # 15 units expiring within 48h (>= SAFE_PERISHABLE_MIN_DAYS)
    (1, "MF21", ((50, 270),)),
    (1, "SU01", ((30, None),)),
    # Hub 2 — Test Hub Kottayam (deficit hub)
    (2, "FW01", ((120, None),)),
    (2, "FW02", ((30, None),)),
    (2, "FW03", ((20, None),)),
    (2, "FW05", ((15, None),)),
    (2, "FW14", ((50, None),)),
    (2, "FW19", ((10, 150),)),
    (2, "CB11", ((20, None),)),
    (2, "SH01", ((30, None),)),
    (2, "SH10", ((20, None),)),
    (2, "MF02", ((15, 180),)),
    (2, "MF21", ((20, 270),)),
    (2, "SU01", ((10, None),)),
    # Hub 3 — Test Hub Pathanamthitta (high-demand deficit hub)
    (3, "FW01", ((150, None),)),
    (3, "FW02", ((60, None),)),
    (3, "FW03", ((25, None),)),
    (3, "FW05", ((15, None),)),
    (3, "FW14", ((60, None),)),
    (3, "FW19", ((12, 150),)),
    (3, "CB11", ((30, None),)),
    (3, "SH01", ((40, None),)),
    (3, "SH10", ((25, None),)),
    (3, "MF02", ((20, 180),)),
    (3, "MF21", ((25, 270),)),
    (3, "SU01", ((15, None),)),
)

# Exact 22 disaster-scoped DELETE statements in FK-safe dependency order.
RESET_DELETE_STATEMENTS: Tuple[Tuple[str, str], ...] = (
    ("stock_movements", "DELETE FROM stock_movements WHERE hub_id IN (SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s);"),
    ("allocation_batches", "DELETE FROM allocation_batches WHERE allocation_id IN (SELECT a.allocation_id FROM allocations a JOIN allocation_runs ar ON a.run_id = ar.run_id WHERE ar.disaster_id = %s);"),
    ("allocations", "DELETE FROM allocations WHERE run_id IN (SELECT run_id FROM allocation_runs WHERE disaster_id = %s);"),
    ("allocation_runs", "DELETE FROM allocation_runs WHERE disaster_id = %s;"),
    ("hub_transfer_batches", "DELETE FROM hub_transfer_batches WHERE transfer_id IN (SELECT transfer_id FROM hub_transfers WHERE disaster_id = %s);"),
    ("hub_transfers", "DELETE FROM hub_transfers WHERE disaster_id = %s;"),
    ("donation_items", "DELETE FROM donation_items WHERE donation_id IN (SELECT donation_id FROM donations WHERE disaster_id = %s);"),
    ("stock_batches", "DELETE FROM stock_batches WHERE hub_id IN (SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s);"),
    ("stock", "DELETE FROM stock WHERE hub_id IN (SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s);"),
    ("donations", "DELETE FROM donations WHERE disaster_id = %s;"),
    ("priority_scores", "DELETE FROM priority_scores WHERE run_id IN (SELECT run_id FROM priority_runs WHERE disaster_id = %s);"),
    ("priority_runs", "DELETE FROM priority_runs WHERE disaster_id = %s;"),
    ("request_items", "DELETE FROM request_items WHERE request_id IN (SELECT request_id FROM requests WHERE disaster_id = %s);"),
    ("requests", "DELETE FROM requests WHERE disaster_id = %s;"),
    ("unlisted_item_requests", "DELETE FROM unlisted_item_requests WHERE disaster_id = %s;"),
    ("camp_daily_updates", "DELETE FROM camp_daily_updates WHERE disaster_id = %s;"),
    ("camp_hub_blocks", "DELETE FROM camp_hub_blocks WHERE disaster_id = %s;"),
    ("camp_hub_assignments", "DELETE FROM camp_hub_assignments WHERE disaster_id = %s;"),
    ("camp_officer_assignments", "DELETE FROM camp_officer_assignments WHERE disaster_id = %s;"),
    ("hub_coordinator_assignments", "DELETE FROM hub_coordinator_assignments WHERE disaster_id = %s;"),
    ("disaster_camps", "DELETE FROM disaster_camps WHERE disaster_id = %s;"),
    ("disaster_hubs", "DELETE FROM disaster_hubs WHERE disaster_id = %s;"),
)


def reset_demo_scenario(conn: Any = None, confirm_db: Optional[str] = None) -> Dict[str, Any]:
    """
    Non-destructively reset operational rows for ``disaster_id = 1`` and seed
    the verified 8-camp, 3-hub Disaster Demo Mode scenario inside ONE transaction.

    Never modifies or truncates ``camps`` or ``items``.
    """
    t0 = time.perf_counter()
    owns_conn = conn is None
    if owns_conn:
        conn = get_conn()

    notices: List[str] = []

    try:
        with conn.cursor() as cur:
            # 0. Guard target database before any DELETE or mutation runs
            cur.execute("SELECT current_database();")
            db_row = cur.fetchone()
            current_db = str(db_row[0]) if db_row and db_row[0] is not None else None
            _assert_demo_target(current_db)
            if confirm_db is not None and confirm_db != current_db:
                raise SystemExit(
                    f"Refusing demo reset: --confirm-db {confirm_db!r} does not match "
                    f"current database {current_db!r}."
                )

            # 1. Ensure disaster_id = 1 exists and is active (close any competing active row first)
            cur.execute(
                "UPDATE disasters SET status = 'closed', ended_at = COALESCE(ended_at, now()) "
                "WHERE disaster_id <> %s AND status = 'active';",
                (DEMO_DISASTER_ID,),
            )
            cur.execute(
                """
                INSERT INTO disasters (disaster_id, name, disaster_type, status, started_at, ended_at)
                VALUES (%s, %s, 'flood', 'active', now() - INTERVAL '2 days', NULL)
                ON CONFLICT (disaster_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    disaster_type = EXCLUDED.disaster_type,
                    status = 'active',
                    started_at = now() - INTERVAL '2 days',
                    ended_at = NULL;
                """,
                (DEMO_DISASTER_ID, DEMO_DISASTER_NAME),
            )
            cur.execute(
                "SELECT setval(pg_get_serial_sequence('disasters', 'disaster_id'), "
                "COALESCE((SELECT MAX(disaster_id) FROM disasters), 1));"
            )

            # 2. Verify permanent catalog/office prerequisites exist
            demo_camp_ids = [int(c["camp_id"]) for c in DEMO_CAMPS]
            cur.execute("SELECT camp_id FROM camps WHERE camp_id = ANY(%s);", (demo_camp_ids,))
            found_camps = {int(r[0]) for r in cur.fetchall()}
            missing_camps = sorted(set(demo_camp_ids) - found_camps)
            if missing_camps:
                raise RuntimeError(f"Missing required demo camp_id(s) in camps: {missing_camps}")

            demo_office_ids = [int(oid) for _, oid in DEMO_HUB_OFFICES]
            cur.execute("SELECT office_id FROM offices WHERE office_id = ANY(%s);", (demo_office_ids,))
            found_offices = {int(r[0]) for r in cur.fetchall()}
            missing_offices = sorted(set(demo_office_ids) - found_offices)
            if missing_offices:
                raise RuntimeError(f"Missing required demo office_id(s) in offices: {missing_offices}")

            # 3. Delete all 22 disaster-scoped tables in strict FK-safe order
            for _table, sql in RESET_DELETE_STATEMENTS:
                cur.execute(sql, (DEMO_DISASTER_ID,))

            # 4. Activate the 3 existing offices as disaster_hubs with fixed hub_id 1, 2, 3
            #    BEFORE seed_users() so hub1's assignment to hub_id = 1 succeeds cleanly.
            cur.execute(
                "UPDATE offices SET active = TRUE WHERE office_id = ANY(%s);",
                (demo_office_ids,),
            )
            for hub_id, office_id in DEMO_HUB_OFFICES:
                cur.execute(
                    """
                    INSERT INTO disaster_hubs (hub_id, disaster_id, office_id, status)
                    VALUES (%s, %s, %s, 'active')
                    ON CONFLICT (hub_id) DO UPDATE SET
                        disaster_id = EXCLUDED.disaster_id,
                        office_id = EXCLUDED.office_id,
                        status = 'active',
                        closed_at = NULL;
                    """,
                    (int(hub_id), DEMO_DISASTER_ID, int(office_id)),
                )
            cur.execute(
                "SELECT setval(pg_get_serial_sequence('disaster_hubs', 'hub_id'), "
                "COALESCE((SELECT MAX(hub_id) FROM disaster_hubs), 1));"
            )

        # 5. Reuse Member A's idempotent seed_users() helper on the same connection
        users_seeded = seed_users(conn=conn)

        with conn.cursor() as cur:
            cur.execute("SELECT CURRENT_DATE;")
            today = cur.fetchone()[0]

            cur.execute("SELECT username, user_id FROM users WHERE username IN ('admin1', 'officer1', 'officer2', 'hub1', 'hub2');")
            user_map = {str(r[0]): int(r[1]) for r in cur.fetchall()}
            admin_uid = user_map["admin1"]
            officer1_uid = user_map["officer1"]
            officer2_uid = user_map["officer2"]

            # 6. Activate the 8 verified demo camps + camp_hub_assignments + 3 days of updates
            for spec in DEMO_CAMPS:
                cid = int(spec["camp_id"])
                hid = int(spec["hub_id"])
                occ_d2, occ_d1, occ_d0 = (int(v) for v in spec["occupancy_days"])
                children = int(spec["children"])
                elderly = int(spec["elderly"])
                pregnant = int(spec["pregnant"])
                disabled = int(spec["disabled"])
                init_dmg = int(spec["answers"]["q8"]) + 1

                cur.execute(
                    """
                    INSERT INTO disaster_camps (
                        disaster_id, camp_id, status, occupancy, children_count,
                        elderly_count, pregnant_count, disabled_count,
                        damage_level, access_difficulty, damage_override
                    )
                    VALUES (%s, %s, 'open', %s, %s, %s, %s, %s, %s, 1, FALSE)
                    ON CONFLICT (disaster_id, camp_id) DO UPDATE SET
                        status = 'open',
                        occupancy = EXCLUDED.occupancy,
                        children_count = EXCLUDED.children_count,
                        elderly_count = EXCLUDED.elderly_count,
                        pregnant_count = EXCLUDED.pregnant_count,
                        disabled_count = EXCLUDED.disabled_count,
                        damage_override = FALSE,
                        inactive_flagged = FALSE,
                        last_supply_at = NULL,
                        updated_at = now();
                    """,
                    (DEMO_DISASTER_ID, cid, occ_d0, children, elderly, pregnant, disabled, init_dmg),
                )

                cur.execute(
                    """
                    INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id)
                    VALUES (%s, %s, %s);
                    """,
                    (DEMO_DISASTER_ID, cid, hid),
                )

                # Historical Days -2 and -1 in camp_daily_updates
                upd_by = officer1_uid if cid == 1490 else (officer2_uid if cid == 1586 else admin_uid)
                for day_offset, hist_occ in ((2, occ_d2), (1, occ_d1)):
                    cur.execute(
                        """
                        INSERT INTO camp_daily_updates (
                            disaster_id, camp_id, update_date, occupancy,
                            children_count, elderly_count, pregnant_count, disabled_count,
                            damage_level, access_difficulty, updated_by
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 2, %s)
                        ON CONFLICT (disaster_id, camp_id, update_date) DO UPDATE SET
                            occupancy = EXCLUDED.occupancy,
                            children_count = EXCLUDED.children_count,
                            elderly_count = EXCLUDED.elderly_count,
                            pregnant_count = EXCLUDED.pregnant_count,
                            disabled_count = EXCLUDED.disabled_count,
                            damage_level = EXCLUDED.damage_level,
                            access_difficulty = EXCLUDED.access_difficulty,
                            updated_by = EXCLUDED.updated_by,
                            updated_at = now();
                        """,
                        (
                            DEMO_DISASTER_ID,
                            cid,
                            today - timedelta(days=day_offset),
                            hist_occ,
                            children,
                            elderly,
                            pregnant,
                            disabled,
                            min(5, max(1, init_dmg)),
                            upd_by,
                        ),
                    )

            # 7. Run apply_assessment (writes opening_checklist_json, damage_assessment_json,
            #    applied damage_level/access_difficulty, and CURRENT_DATE camp_daily_updates row)
            for spec in DEMO_CAMPS:
                cid = int(spec["camp_id"])
                upd_by = officer1_uid if cid == 1490 else (officer2_uid if cid == 1586 else admin_uid)
                apply_assessment(
                    disaster_id=DEMO_DISASTER_ID,
                    camp_id=cid,
                    answers=spec["answers"],
                    updated_by=upd_by,
                    opening_checklist=spec["checklist"],
                    conn=conn,
                )

            # 8. Enforce exact staff assignments: officer1 -> 1490, officer2 -> 1586 (1 active row each)
            cur.execute(
                "DELETE FROM camp_officer_assignments WHERE disaster_id = %s AND user_id = ANY(%s);",
                (DEMO_DISASTER_ID, [officer1_uid, officer2_uid]),
            )
            cur.execute(
                "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, %s);",
                (DEMO_DISASTER_ID, officer1_uid, 1490),
            )
            cur.execute(
                "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, %s);",
                (DEMO_DISASTER_ID, officer2_uid, 1586),
            )

            hub2_assigned = False
            if "hub2" in user_map:
                hub2_uid = user_map["hub2"]
                cur.execute(
                    "DELETE FROM hub_coordinator_assignments WHERE disaster_id = %s AND user_id = %s;",
                    (DEMO_DISASTER_ID, hub2_uid),
                )
                cur.execute(
                    "INSERT INTO hub_coordinator_assignments (disaster_id, user_id, hub_id) VALUES (%s, %s, %s);",
                    (DEMO_DISASTER_ID, hub2_uid, 2),
                )
                hub2_assigned = True
            else:
                notice = "[NOTICE] User 'hub2' not found in users table (pending Member A); continuing without Hub #2 coordinator assignment."
                notices.append(notice)
                print(notice)

            # 9. Seed limited hub stock + FEFO batches (including expiring perishable batch) + matched stock_movements
            cur.execute("SELECT item_code, item_id FROM items;")
            code_to_id = {str(r[0]): int(r[1]) for r in cur.fetchall()}

            stock_rows_count = 0
            stock_batches_count = 0
            stock_movements_count = 0
            total_stock_units = 0

            for hub_id, item_code, batch_specs in DEMO_HUB_STOCK_SPEC:
                item_id = code_to_id.get(item_code)
                if item_id is None:
                    raise RuntimeError(f"Missing catalog item_code {item_code!r} in items table")
                qty_total = sum(int(q) for q, _ in batch_specs)

                cur.execute(
                    """
                    INSERT INTO stock (hub_id, item_id, qty_available, updated_at)
                    VALUES (%s, %s, %s, now());
                    """,
                    (int(hub_id), item_id, qty_total),
                )
                stock_rows_count += 1
                total_stock_units += qty_total

                for b_qty, offset_days in batch_specs:
                    exp_date = (today + timedelta(days=int(offset_days))) if offset_days is not None else None
                    cur.execute(
                        """
                        INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
                        VALUES (%s, %s, NULL, %s, %s);
                        """,
                        (int(hub_id), item_id, int(b_qty), exp_date),
                    )
                    stock_batches_count += 1

                cur.execute(
                    """
                    INSERT INTO stock_movements (hub_id, item_id, change_qty, reason, created_by)
                    VALUES (%s, %s, %s, 'manual_adjustment', %s);
                    """,
                    (int(hub_id), item_id, qty_total, admin_uid),
                )
                stock_movements_count += 1

        if owns_conn:
            conn.commit()
    except BaseException:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "disaster_id": DEMO_DISASTER_ID,
        "users_seeded": users_seeded,
        "open_camps": len(DEMO_CAMPS),
        "active_hubs": len(DEMO_HUB_OFFICES),
        "daily_updates_rows": len(DEMO_CAMPS) * 3,
        "hub2_assigned": hub2_assigned,
        "stock_rows": stock_rows_count,
        "stock_batches": stock_batches_count,
        "stock_movements": stock_movements_count,
        "total_stock_units": total_stock_units,
        "notices": notices,
        "elapsed_ms": round(elapsed_ms, 2),
    }


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="DisasterReliefMVP 1-Command Demo Scenario Reset")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reset disaster_id=1 operational rows and seed the 8-camp, 3-hub demo state",
    )
    parser.add_argument(
        "--confirm-db",
        metavar="NAME",
        default=None,
        help="Required confirmation database name for --reset (must match current_database() and 'relief_demo')",
    )
    args = parser.parse_args(argv)
    if not args.reset:
        parser.print_help()
        return
    if not args.confirm_db:
        raise SystemExit(
            "Refusing --reset without --confirm-db NAME "
            f"(must equal current_database() and {REQUIRED_DEMO_DB!r})."
        )

    summary = reset_demo_scenario(confirm_db=args.confirm_db)
    print(
        f"[OK] Demo scenario reset cleanly in {summary['elapsed_ms']:.2f} ms: "
        f"disaster_id={summary['disaster_id']}, open_camps={summary['open_camps']}, "
        f"active_hubs={summary['active_hubs']}, daily_updates={summary['daily_updates_rows']}, "
        f"stock_rows={summary['stock_rows']} ({summary['total_stock_units']} units), "
        f"stock_batches={summary['stock_batches']}, stock_movements={summary['stock_movements']}, "
        f"hub2_assigned={summary['hub2_assigned']}"
    )


if __name__ == "__main__":
    main()
