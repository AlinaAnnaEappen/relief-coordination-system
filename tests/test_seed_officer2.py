"""
test_seed_officer2.py (Owner: Member A)
=======================================
Mocked unit tests verifying that seed_users() idempotently seeds officer2
as role camp_officer and assigns officer2 deterministically to the lowest
open camp in disaster_camps different from officer1's active camp.
Does not touch the real database.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from seed.seed_users import DEMO_USERS, seed_users, verify_password


class _FakeSeedCursor:
    """In-memory fake cursor mimicking users, disaster_camps, and active assignments."""

    def __init__(self, open_camps):
        self.open_camps = sorted(open_camps)
        self.users = {}  # username -> {user_id, full_name, password_hash, role, district_id, active}
        self.assignments = []  # list of {disaster_id, user_id, camp_id, assigned_to}
        self.districts = {"alappuzha": 10}
        self._next_uid = 1
        self._last_result = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        sql_norm = " ".join(sql.split())
        params = params or ()
        self._last_result = None

        if "SELECT district_id FROM districts" in sql_norm:
            key = str(params[0]).lower()
            if key in self.districts:
                self._last_result = (self.districts[key],)
            return

        if "INSERT INTO users" in sql_norm:
            username, full_name, password_hash, role, district_id = params
            if username in self.users:
                uid = self.users[username]["user_id"]
                self.users[username].update(
                    {
                        "full_name": full_name,
                        "password_hash": password_hash,
                        "role": role,
                        "district_id": district_id,
                        "active": True,
                    }
                )
            else:
                uid = self._next_uid
                self._next_uid += 1
                self.users[username] = {
                    "user_id": uid,
                    "full_name": full_name,
                    "password_hash": password_hash,
                    "role": role,
                    "district_id": district_id,
                    "active": True,
                }
            self._last_result = (uid,)
            return

        if "SELECT camp_id FROM camp_officer_assignments" in sql_norm:
            disaster_id, user_id = params
            for row in self.assignments:
                if (
                    row["disaster_id"] == disaster_id
                    and row["user_id"] == user_id
                    and row["assigned_to"] is None
                ):
                    self._last_result = (row["camp_id"],)
                    return
            return

        if "FROM disaster_camps dc" in sql_norm and "dc.camp_id <> %s" in sql_norm:
            _disaster_id, excluded_camp_id = params
            candidates = [cid for cid in self.open_camps if cid != excluded_camp_id]
            if candidates:
                self._last_result = (candidates[0],)
            return

        if "INSERT INTO camp_officer_assignments" in sql_norm:
            disaster_id, user_id, camp_id = params
            exists_active = any(
                r["disaster_id"] == disaster_id
                and r["user_id"] == user_id
                and r["assigned_to"] is None
                for r in self.assignments
            )
            if not exists_active:
                self.assignments.append(
                    {
                        "disaster_id": disaster_id,
                        "user_id": user_id,
                        "camp_id": camp_id,
                        "assigned_to": None,
                    }
                )
            return

    def fetchone(self):
        return self._last_result


class TestSeedOfficer2(unittest.TestCase):
    """Tests for dynamic, idempotent seeding of officer2."""

    def _run_with_fake_db(self, open_camps, seed_runs=2):
        cur = _FakeSeedCursor(open_camps)
        conn = MagicMock()
        conn.cursor.return_value = cur
        counts = [seed_users(conn) for _ in range(seed_runs)]
        return conn, cur, counts

    def test_demo_users_does_not_hardcode_officer2_camp_id(self):
        by_username = {row[0]: row for row in DEMO_USERS}
        self.assertIn("officer1", by_username)
        self.assertIn("officer2", by_username)
        _, full_name, role, camp_id, hub_id, district = by_username["officer2"]
        self.assertEqual(full_name, "Second Camp Officer")
        self.assertEqual(role, "camp_officer")
        self.assertIsNone(camp_id)
        self.assertIsNone(hub_id)
        self.assertIsNone(district)

    def test_officer2_gets_lowest_open_camp_different_from_officer1_and_is_idempotent(self):
        conn, cur, counts = self._run_with_fake_db(open_camps=[1, 4, 2, 7], seed_runs=2)

        self.assertEqual(counts, [5, 5])
        conn.commit.assert_not_called()

        # Exactly one officer2 user row with camp_officer role and valid demo password hash
        officer2_rows = [u for name, u in cur.users.items() if name == "officer2"]
        self.assertEqual(len(officer2_rows), 1)
        officer2 = officer2_rows[0]
        self.assertEqual(officer2["role"], "camp_officer")
        self.assertTrue(officer2["active"])
        self.assertTrue(verify_password("test1234", officer2["password_hash"]))

        # Exactly one active assignment each for officer1 and officer2, on different camps
        o1_uid = cur.users["officer1"]["user_id"]
        o2_uid = officer2["user_id"]
        o1_assigns = [a for a in cur.assignments if a["user_id"] == o1_uid and a["assigned_to"] is None]
        o2_assigns = [a for a in cur.assignments if a["user_id"] == o2_uid and a["assigned_to"] is None]
        self.assertEqual(len(o1_assigns), 1)
        self.assertEqual(len(o2_assigns), 1)
        self.assertEqual(o1_assigns[0]["camp_id"], 1)
        self.assertEqual(o2_assigns[0]["camp_id"], 2)
        self.assertNotEqual(o1_assigns[0]["camp_id"], o2_assigns[0]["camp_id"])

    def test_officer2_picks_next_available_open_camp_when_camp2_missing(self):
        _conn, cur, counts = self._run_with_fake_db(open_camps=[1, 5, 9], seed_runs=2)
        self.assertEqual(counts, [5, 5])
        o2_uid = cur.users["officer2"]["user_id"]
        o2_assigns = [a for a in cur.assignments if a["user_id"] == o2_uid]
        self.assertEqual(len(o2_assigns), 1)
        self.assertEqual(o2_assigns[0]["camp_id"], 5)

    def test_officer2_avoids_officer1_reassigned_camp_and_preserves_history(self):
        cur = _FakeSeedCursor(open_camps=[1, 2, 3])
        # Pre-seed officer1 rotated from camp 1 (closed history) to camp 2 (active)
        cur.users["officer1"] = {
            "user_id": 20,
            "full_name": "Kaithottukonam Camp Officer",
            "password_hash": "old",
            "role": "camp_officer",
            "district_id": None,
            "active": True,
        }
        cur.assignments.extend(
            [
                {"disaster_id": 1, "user_id": 20, "camp_id": 1, "assigned_to": "2026-12-10T00:00:00Z"},
                {"disaster_id": 1, "user_id": 20, "camp_id": 2, "assigned_to": None},
            ]
        )
        conn = MagicMock()
        conn.cursor.return_value = cur

        seed_users(conn)
        seed_users(conn)

        o1_history = [a for a in cur.assignments if a["user_id"] == 20]
        self.assertEqual(len(o1_history), 2)  # history preserved, no duplicate active row
        o2_uid = cur.users["officer2"]["user_id"]
        o2_active = [a for a in cur.assignments if a["user_id"] == o2_uid and a["assigned_to"] is None]
        self.assertEqual(len(o2_active), 1)
        self.assertEqual(o2_active[0]["camp_id"], 1)  # lowest open camp != officer1's active camp (2)


if __name__ == "__main__":
    unittest.main()
