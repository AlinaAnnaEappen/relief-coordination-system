"""
seed_users.py (Owner: Member A)
================================
Password hashing/verification utilities and idempotent demo user seeding.
Uses bcrypt directly to avoid passlib 1.7.4 / bcrypt 4.x compatibility bugs.
"""

import os
import sys
from typing import Optional

import bcrypt

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn

DEMO_USERS = [
    ("admin1", "District Admin Control Room", "admin", None, None, None),
    ("officer1", "Kaithottukonam Camp Officer", "camp_officer", 1, None, None),
    # Local demo only: officer2 uses default password "test1234", which MUST be changed before any non-local demo.
    # camp_id is None here so seed_users() picks the lowest open camp != officer1's camp deterministically.
    ("officer2", "Second Camp Officer", "camp_officer", None, None, None),
    ("hub1", "Alappuzha Hub Coordinator", "hub_coordinator", None, 1, None),
    # Local demo only: hub2 uses default password "test1234", which MUST be changed before any non-local demo.
    # hub_id is None here so seed_users() picks the lowest active hub != hub1's hub deterministically.
    ("hub2", "Second Hub Coordinator", "hub_coordinator", None, None, None),
    ("donor1", "Test Relief Donor", "donor", None, None, "Alappuzha"),
]


def hash_password(plain: str) -> str:
    """Hash a plain-text password and return the bcrypt hash string."""
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Return True if plain matches the hashed password."""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def _ensure_disaster_one(cur) -> int:
    """Ensure disaster_id = 1 exists without violating uq_disasters_single_active."""
    cur.execute(
        """
        INSERT INTO disasters (disaster_id, name, disaster_type, status)
        SELECT
            1,
            'Kerala Flood Relief 2026',
            'flood',
            CASE WHEN EXISTS (SELECT 1 FROM disasters WHERE status = 'active') THEN 'closed' ELSE 'active' END
        WHERE NOT EXISTS (SELECT 1 FROM disasters WHERE disaster_id = 1);
        """
    )
    cur.execute(
        "SELECT setval(pg_get_serial_sequence('disasters', 'disaster_id'), COALESCE((SELECT MAX(disaster_id) FROM disasters), 1));"
    )
    return 1


def _resolve_district_id(cur, district_name: Optional[str]) -> Optional[int]:
    if not district_name:
        return None
    cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = LOWER(%s);", (district_name,))
    row = cur.fetchone()
    if row:
        return row["district_id"] if isinstance(row, dict) else row[0]
    cur.execute(
        """
        INSERT INTO districts (name)
        VALUES (%s)
        ON CONFLICT (name) DO NOTHING
        RETURNING district_id;
        """,
        (district_name,),
    )
    inserted = cur.fetchone()
    if inserted:
        return inserted["district_id"] if isinstance(inserted, dict) else inserted[0]
    cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = LOWER(%s);", (district_name,))
    row = cur.fetchone()
    return (row["district_id"] if isinstance(row, dict) else row[0]) if row else None


def _get_active_officer_camp(cur, disaster_id: int, user_id: int) -> Optional[int]:
    """Return the active (assigned_to IS NULL) camp_id for user_id in disaster_id, if any."""
    cur.execute(
        """
        SELECT camp_id
        FROM camp_officer_assignments
        WHERE disaster_id = %s
          AND user_id = %s
          AND assigned_to IS NULL
        LIMIT 1;
        """,
        (disaster_id, user_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    val = row["camp_id"] if isinstance(row, dict) else row[0]
    return int(val) if val is not None else None


def _resolve_alternate_open_camp(cur, disaster_id: int, excluded_camp_id: int) -> Optional[int]:
    """Return the lowest open camp_id for disaster_id that is not excluded_camp_id."""
    cur.execute(
        """
        SELECT dc.camp_id
        FROM disaster_camps dc
        WHERE dc.disaster_id = %s
          AND dc.status = 'open'
          AND dc.camp_id <> %s
        ORDER BY dc.camp_id ASC
        LIMIT 1;
        """,
        (disaster_id, excluded_camp_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    val = row["camp_id"] if isinstance(row, dict) else row[0]
    return int(val) if val is not None else None


def _get_active_coordinator_hub(cur, disaster_id: int, user_id: int) -> Optional[int]:
    """Return the active (assigned_to IS NULL) hub_id for user_id in disaster_id, if any."""
    cur.execute(
        """
        SELECT hub_id
        FROM hub_coordinator_assignments
        WHERE disaster_id = %s
          AND user_id = %s
          AND assigned_to IS NULL
        LIMIT 1;
        """,
        (disaster_id, user_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    val = row["hub_id"] if isinstance(row, dict) else row[0]
    return int(val) if val is not None else None


def _resolve_alternate_active_hub(cur, disaster_id: int, excluded_hub_id: int) -> Optional[int]:
    """Return the lowest active hub_id for disaster_id that is not excluded_hub_id."""
    cur.execute(
        """
        SELECT dh.hub_id
        FROM disaster_hubs dh
        WHERE dh.disaster_id = %s
          AND dh.status = 'active'
          AND dh.hub_id <> %s
        ORDER BY dh.hub_id ASC
        LIMIT 1;
        """,
        (disaster_id, excluded_hub_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    val = row["hub_id"] if isinstance(row, dict) else row[0]
    return int(val) if val is not None else None


# default_password is for local demo only and MUST be changed before any non-local demo.
def seed_users(conn=None, default_password: str = "test1234") -> int:
    """
    Idempotently seed admin1, officer1, officer2, hub1, hub2, and donor1 with bcrypt hashes,
    plus active temporary assignments for officer1 (camp 1), officer2 (lowest open
    camp other than officer1's active camp), hub1 (hub 1), and hub2 (lowest active hub
    other than hub1's active hub) under disaster_id = 1.
    """
    owns_conn = conn is None
    if owns_conn:
        conn = get_conn()

    seeded_count = 0
    try:
        with conn.cursor() as cur:
            disaster_id = _ensure_disaster_one(cur)
            password_hash = hash_password(default_password)
            officer1_user_id: Optional[int] = None
            officer1_default_camp_id: int = 1
            hub1_user_id: Optional[int] = None
            hub1_default_hub_id: int = 1

            for username, full_name, role, camp_id, hub_id, district_name in DEMO_USERS:
                district_id = _resolve_district_id(cur, district_name)
                cur.execute(
                    """
                    INSERT INTO users (username, full_name, password_hash, role, district_id, active)
                    VALUES (%s, %s, %s, %s, %s, TRUE)
                    ON CONFLICT (username) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        password_hash = EXCLUDED.password_hash,
                        role = EXCLUDED.role,
                        district_id = EXCLUDED.district_id,
                        active = TRUE
                    RETURNING user_id;
                    """,
                    (username, full_name, password_hash, role, district_id),
                )
                uid_row = cur.fetchone()
                user_id = uid_row["user_id"] if isinstance(uid_row, dict) else uid_row[0]

                if username == "officer1":
                    officer1_user_id = int(user_id)
                    if camp_id is not None:
                        officer1_default_camp_id = int(camp_id)

                assigned_camp_id = camp_id
                if username == "officer2" and role == "camp_officer":
                    excluded_camp = (
                        _get_active_officer_camp(cur, disaster_id, officer1_user_id)
                        if officer1_user_id is not None
                        else None
                    )
                    if excluded_camp is None:
                        excluded_camp = officer1_default_camp_id
                    assigned_camp_id = _resolve_alternate_open_camp(cur, disaster_id, excluded_camp)

                if role == "camp_officer" and assigned_camp_id is not None:
                    cur.execute(
                        """
                        INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (disaster_id, user_id) WHERE assigned_to IS NULL DO NOTHING;
                        """,
                        (disaster_id, user_id, assigned_camp_id),
                    )

                if username == "hub1":
                    hub1_user_id = int(user_id)
                    if hub_id is not None:
                        hub1_default_hub_id = int(hub_id)

                assigned_hub_id = hub_id
                if username == "hub2" and role == "hub_coordinator":
                    excluded_hub = (
                        _get_active_coordinator_hub(cur, disaster_id, hub1_user_id)
                        if hub1_user_id is not None
                        else None
                    )
                    if excluded_hub is None:
                        excluded_hub = hub1_default_hub_id
                    assigned_hub_id = _resolve_alternate_active_hub(cur, disaster_id, excluded_hub)
                    if assigned_hub_id is None:
                        print(
                            f"[INFO] Only one active hub exists for disaster_id={disaster_id}; "
                            "skipping hub2 hub_coordinator_assignments."
                        )

                if role == "hub_coordinator" and assigned_hub_id is not None:
                    cur.execute(
                        """
                        INSERT INTO hub_coordinator_assignments (disaster_id, user_id, hub_id)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (disaster_id, user_id) WHERE assigned_to IS NULL DO NOTHING;
                        """,
                        (disaster_id, user_id, assigned_hub_id),
                    )

                seeded_count += 1

        if owns_conn:
            conn.commit()
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()

    return seeded_count


if __name__ == "__main__":
    count = seed_users()
    print(f"[OK] Seeded {count} demo users and active disaster_id=1 temporary assignments.")
