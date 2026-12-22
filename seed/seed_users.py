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
    ("officer2", "Second Camp Officer", "camp_officer", 2, None, None),
    ("hub1", "Alappuzha Hub Coordinator", "hub_coordinator", None, 1, None),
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


def seed_users(conn=None, default_password: str = "test1234") -> int:
    """
    Idempotently seed admin1, officer1, officer2, hub1, and donor1 with bcrypt hashes,
    plus active temporary assignments for officer1 (camp 1), officer2 (camp 2),
    and hub1 (hub 1) under disaster_id = 1.
    """
    owns_conn = conn is None
    if owns_conn:
        conn = get_conn()

    seeded_count = 0
    try:
        with conn.cursor() as cur:
            disaster_id = _ensure_disaster_one(cur)
            password_hash = hash_password(default_password)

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

                if role == "camp_officer" and camp_id is not None:
                    cur.execute(
                        """
                        INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (disaster_id, user_id) WHERE assigned_to IS NULL DO NOTHING;
                        """,
                        (disaster_id, user_id, camp_id),
                    )

                if role == "hub_coordinator" and hub_id is not None:
                    cur.execute(
                        """
                        INSERT INTO hub_coordinator_assignments (disaster_id, user_id, hub_id)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (disaster_id, user_id) WHERE assigned_to IS NULL DO NOTHING;
                        """,
                        (disaster_id, user_id, hub_id),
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
