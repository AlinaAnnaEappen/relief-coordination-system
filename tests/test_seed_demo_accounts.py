"""
test_seed_demo_accounts.py (Owner: Member A - Day 15)
======================================================
Mocked unit tests verifying all six deterministic demo accounts
(admin1, officer1, officer2, hub1, hub2, donor1), idempotent assignments,
single-hub fallback, bcrypt verification, and cross-officer isolation.
Does not touch the real database.
"""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from deps import make_session_payload, serializer
from main import app
from seed.seed_users import seed_users, verify_password


class _FakeDemoSeedCursor:
    """In-memory fake cursor mimicking users, disaster_camps, disaster_hubs, and assignments."""

    def __init__(self, open_camps, active_hubs):
        self.open_camps = sorted(open_camps)
        self.active_hubs = sorted(active_hubs)
        self.users = {}
        self.camp_assignments = []
        self.hub_assignments = []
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
            for row in self.camp_assignments:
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
                for r in self.camp_assignments
            )
            if not exists_active:
                self.camp_assignments.append(
                    {
                        "disaster_id": disaster_id,
                        "user_id": user_id,
                        "camp_id": camp_id,
                        "assigned_to": None,
                    }
                )
            return

        if "SELECT hub_id FROM hub_coordinator_assignments" in sql_norm:
            disaster_id, user_id = params
            for row in self.hub_assignments:
                if (
                    row["disaster_id"] == disaster_id
                    and row["user_id"] == user_id
                    and row["assigned_to"] is None
                ):
                    self._last_result = (row["hub_id"],)
                    return
            return

        if "FROM disaster_hubs dh" in sql_norm and "dh.hub_id <> %s" in sql_norm:
            _disaster_id, excluded_hub_id = params
            candidates = [hid for hid in self.active_hubs if hid != excluded_hub_id]
            if candidates:
                self._last_result = (candidates[0],)
            return

        if "INSERT INTO hub_coordinator_assignments" in sql_norm:
            disaster_id, user_id, hub_id = params
            exists_active = any(
                r["disaster_id"] == disaster_id
                and r["user_id"] == user_id
                and r["assigned_to"] is None
                for r in self.hub_assignments
            )
            if not exists_active:
                self.hub_assignments.append(
                    {
                        "disaster_id": disaster_id,
                        "user_id": user_id,
                        "hub_id": hub_id,
                        "assigned_to": None,
                    }
                )
            return

    def fetchone(self):
        return self._last_result


class TestSeedDemoAccounts(unittest.TestCase):
    """Tests for all six deterministic demo accounts and hub2 assignment behavior."""

    def _run_seed(self, open_camps, active_hubs, runs=2):
        cur = _FakeDemoSeedCursor(open_camps=open_camps, active_hubs=active_hubs)
        conn = MagicMock()
        conn.cursor.return_value = cur
        counts = [seed_users(conn) for _ in range(runs)]
        return conn, cur, counts

    def test_six_demo_accounts_roles_hashes_and_idempotent_assignments(self):
        conn, cur, counts = self._run_seed(open_camps=[1, 3, 5], active_hubs=[1, 2, 3], runs=2)

        self.assertEqual(counts, [6, 6])
        conn.commit.assert_not_called()

        expected_roles = {
            "admin1": "admin",
            "officer1": "camp_officer",
            "officer2": "camp_officer",
            "hub1": "hub_coordinator",
            "hub2": "hub_coordinator",
            "donor1": "donor",
        }
        self.assertEqual(set(cur.users.keys()), set(expected_roles.keys()))
        for username, expected_role in expected_roles.items():
            user = cur.users[username]
            self.assertEqual(user["role"], expected_role)
            self.assertTrue(user["active"])
            self.assertTrue(verify_password("test1234", user["password_hash"]))

        o1_uid = cur.users["officer1"]["user_id"]
        o2_uid = cur.users["officer2"]["user_id"]
        h1_uid = cur.users["hub1"]["user_id"]
        h2_uid = cur.users["hub2"]["user_id"]

        active_camp_assigns = [a for a in cur.camp_assignments if a["assigned_to"] is None]
        active_hub_assigns = [a for a in cur.hub_assignments if a["assigned_to"] is None]
        self.assertEqual(len(active_camp_assigns), 2)
        self.assertEqual(len(active_hub_assigns), 2)

        o1_camp = next(a["camp_id"] for a in active_camp_assigns if a["user_id"] == o1_uid)
        o2_camp = next(a["camp_id"] for a in active_camp_assigns if a["user_id"] == o2_uid)
        h1_hub = next(a["hub_id"] for a in active_hub_assigns if a["user_id"] == h1_uid)
        h2_hub = next(a["hub_id"] for a in active_hub_assigns if a["user_id"] == h2_uid)

        self.assertEqual(o1_camp, 1)
        self.assertEqual(o2_camp, 3)
        self.assertNotEqual(o1_camp, o2_camp)

        self.assertEqual(h1_hub, 1)
        self.assertEqual(h2_hub, 2)
        self.assertNotEqual(h1_hub, h2_hub)

    def test_single_active_hub_skips_hub2_assignment_with_notice_and_preserves_history(self):
        cur = _FakeDemoSeedCursor(open_camps=[1, 2], active_hubs=[1])
        cur.users["hub1"] = {
            "user_id": 30,
            "full_name": "Alappuzha Hub Coordinator",
            "password_hash": "old",
            "role": "hub_coordinator",
            "district_id": None,
            "active": True,
        }
        cur.hub_assignments.append(
            {"disaster_id": 1, "user_id": 30, "hub_id": 1, "assigned_to": "2026-12-10T00:00:00Z"}
        )
        cur.hub_assignments.append(
            {"disaster_id": 1, "user_id": 30, "hub_id": 1, "assigned_to": None}
        )
        conn = MagicMock()
        conn.cursor.return_value = cur

        buf = io.StringIO()
        with redirect_stdout(buf):
            count = seed_users(conn)

        self.assertEqual(count, 6)
        self.assertIn("hub2", cur.users)
        self.assertIn("Only one active hub exists", buf.getvalue())
        h2_uid = cur.users["hub2"]["user_id"]
        self.assertEqual([a for a in cur.hub_assignments if a["user_id"] == h2_uid], [])
        self.assertEqual(len([a for a in cur.hub_assignments if a["user_id"] == 30]), 2)


class TestCrossOfficerIsolation(unittest.TestCase):
    """Mocked RBAC isolation test ensuring officer1 cannot access officer2's camp."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.officer1 = {
            "user_id": 2,
            "username": "officer1",
            "full_name": "Kaithottukonam Camp Officer",
            "role": "camp_officer",
            "disaster_id": 1,
            "camp_id": 1,
            "hub_id": None,
            "district": "Alappuzha",
        }
        self.officer2 = {
            "user_id": 3,
            "username": "officer2",
            "full_name": "Second Camp Officer",
            "role": "camp_officer",
            "disaster_id": 1,
            "camp_id": 2,
            "hub_id": None,
            "district": "Alappuzha",
        }
        self.officer1_cookie = serializer.dumps(make_session_payload(self.officer1))

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_officer1_cookie_requesting_officer2_camp_update_returns_403(self):
        users_by_id = {2: self.officer1, 3: self.officer2}
        with patch("deps._resolve_user_from_db", side_effect=lambda uid: users_by_id.get(uid)):
            client = TestClient(app)
            client.cookies.set("session_user", self.officer1_cookie)
            resp = client.get(f"/camps/{self.officer2['camp_id']}/update")
            self.assertEqual(resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
