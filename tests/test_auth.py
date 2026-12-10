"""
test_auth.py (Owner: Member A)
=============================
Phase 2 Day 1 tests for seed/seed_users.py, disaster management endpoints,
temporary assignment rotation history, single-active-disaster enforcement,
and admin-only RBAC boundaries.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import psycopg2
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from database import get_conn
from deps import make_session_payload, serializer
from main import app
from seed.seed_users import hash_password, seed_users, verify_password


def _db_available() -> bool:
    try:
        conn = get_conn()
        conn.close()
        return True
    except Exception:
        return False


class _RollbackConnProxy:
    """Forwards DB operations to a real psycopg2 connection while keeping commits rolled back."""

    def __init__(self, real_conn):
        self._conn = real_conn

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class TestSeedUsers(unittest.TestCase):
    """Tests for bcrypt password hashing and idempotent user/assignment seeding."""

    def test_hash_and_verify_password_uses_real_bcrypt(self):
        hashed = hash_password("test1234")
        self.assertTrue(hashed.startswith("$2"))
        self.assertTrue(verify_password("test1234", hashed))
        self.assertFalse(verify_password("wrong-password", hashed))
        self.assertFalse(verify_password("test1234", "not-a-valid-hash"))

    def test_seed_users_is_idempotent_with_mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        # For each of 2 runs: donor district lookup + 4 user RETURNING user_id rows
        mock_cur.fetchone.side_effect = [
            (10,), (1,), (2,), (3,), (4,),
            (10,), (1,), (2,), (3,), (4,),
        ]

        first_count = seed_users(mock_conn)
        second_count = seed_users(mock_conn)

        self.assertEqual(first_count, 4)
        self.assertEqual(second_count, 4)
        mock_conn.commit.assert_not_called()

        queries = [c[0][0] for c in mock_cur.execute.call_args_list]
        self.assertTrue(any("ON CONFLICT (username) DO UPDATE" in q for q in queries))
        self.assertTrue(any("ON CONFLICT (disaster_id, user_id) WHERE assigned_to IS NULL DO NOTHING" in q for q in queries))


class TestDay1AdminEndpoints(unittest.TestCase):
    """Tests for /admin/disasters and temporary assignment endpoints."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.admin_cookie = serializer.dumps(
            make_session_payload({"user_id": 1, "username": "admin1", "role": "admin"})
        )
        self.officer_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer"})
        )
        self.hub_cookie = serializer.dumps(
            make_session_payload({"user_id": 3, "username": "hub1", "role": "hub_coordinator"})
        )
        self.donor_cookie = serializer.dumps(
            make_session_payload({"user_id": 4, "username": "donor1", "role": "donor"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    @staticmethod
    def _mock_user_resolver(user_id: int):
        users = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": None},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": None},
            3: {"user_id": 3, "username": "hub1", "full_name": "Hub", "role": "hub_coordinator", "disaster_id": 1, "camp_id": None, "hub_id": 1, "district": None},
            4: {"user_id": 4, "username": "donor1", "full_name": "Donor", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
        }
        return users.get(user_id)

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_non_admin_receives_403_on_all_day1_routes(self, _mock_resolver, mock_get_conn):
        client = TestClient(app)
        routes = [
            ("GET", "/admin/disasters", None),
            ("POST", "/admin/disasters", {"name": "Flood 2027", "disaster_type": "flood"}),
            ("POST", "/admin/disasters/2/activate", None),
            ("POST", "/admin/disasters/1/close", None),
            ("GET", "/admin/camp-hub-assign", None),
            ("POST", "/admin/camp-hub-assign", {"camp_id": 1, "hub_id": 1}),
            ("GET", "/admin/assign-officer", None),
            ("POST", "/admin/assign-officer", {"user_id": 2, "camp_id": 1}),
            ("GET", "/admin/assign-hub-coordinator", None),
            ("POST", "/admin/assign-hub-coordinator", {"user_id": 3, "hub_id": 1}),
        ]

        # Unauthenticated request gets 401
        resp_unauth = client.post("/admin/disasters", json={"name": "Flood 2027"})
        self.assertEqual(resp_unauth.status_code, 401)

        # Non-admin roles get 403
        for cookie in (self.officer_cookie, self.hub_cookie, self.donor_cookie):
            client.cookies.set("session_user", cookie)
            for method, path, payload in routes:
                if method == "GET":
                    resp = client.get(path)
                else:
                    resp = client.post(path, json=payload) if payload is not None else client.post(path)
                self.assertEqual(resp.status_code, 403, f"Expected 403 for {method} {path}")

        mock_get_conn.assert_not_called()

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_create_and_activate_disaster_rejects_two_active_with_409(self, _mock_resolver, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        # 1. Creating an active disaster when disaster #1 is already active -> 409 (not 500)
        mock_cur.fetchone.side_effect = [{"disaster_id": 1, "name": "Kerala Flood Relief 2026"}]
        resp_create_conflict = client.post(
            "/admin/disasters",
            json={"name": "Second Flood", "disaster_type": "flood", "status": "active"},
        )
        self.assertEqual(resp_create_conflict.status_code, 409)
        self.assertIn("already active", resp_create_conflict.json()["detail"].lower())
        self.assertTrue(mock_conn.rollback.called)

        # 2. Creating a closed disaster succeeds with 201
        mock_conn.reset_mock()
        mock_cur.fetchone.side_effect = [
            {
                "disaster_id": 2,
                "name": "Wayanad Landslide 2026",
                "disaster_type": "landslide",
                "status": "closed",
                "started_at": "2026-12-10T10:00:00Z",
                "ended_at": "2026-12-10T10:00:00Z",
            }
        ]
        resp_create_closed = client.post(
            "/admin/disasters",
            json={"name": "Wayanad Landslide 2026", "disaster_type": "landslide", "status": "closed"},
        )
        self.assertEqual(resp_create_closed.status_code, 201)
        self.assertEqual(resp_create_closed.json()["disaster_id"], 2)
        self.assertEqual(resp_create_closed.json()["status"], "closed")
        self.assertTrue(mock_conn.commit.called)

        # 3. Activating disaster #2 while disaster #1 is still active -> 409 (not 500)
        mock_conn.reset_mock()
        mock_cur.fetchone.side_effect = [
            {"disaster_id": 2, "name": "Wayanad Landslide 2026", "disaster_type": "landslide", "status": "closed", "started_at": "2026-12-10T10:00:00Z", "ended_at": "2026-12-10T10:00:00Z"},
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026"},
        ]
        resp_activate_conflict = client.post("/admin/disasters/2/activate")
        self.assertEqual(resp_activate_conflict.status_code, 409)
        self.assertIn("already active", resp_activate_conflict.json()["detail"].lower())

        # 4. Concurrent DB-level uq_disasters_single_active IntegrityError -> 409 (not 500)
        mock_conn.reset_mock()
        mock_cur.fetchone.side_effect = [
            {"disaster_id": 2, "name": "Wayanad Landslide 2026", "disaster_type": "landslide", "status": "closed", "started_at": "2026-12-10T10:00:00Z", "ended_at": "2026-12-10T10:00:00Z"},
            None,
        ]
        mock_cur.execute.side_effect = [
            None,
            None,
            psycopg2.IntegrityError('duplicate key value violates unique constraint "uq_disasters_single_active"'),
        ]
        resp_db_conflict = client.post("/admin/disasters/2/activate")
        self.assertEqual(resp_db_conflict.status_code, 409)
        self.assertIn("already active", resp_db_conflict.json()["detail"].lower())
        self.assertTrue(mock_conn.rollback.called)

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_reassign_officer_closes_old_then_inserts_in_one_transaction(self, _mock_resolver, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.rowcount = 1
        mock_cur.fetchone.side_effect = [
            (1,),  # active disaster_id = 1
            {"disaster_id": 1},  # disaster exists
            {"user_id": 2, "username": "officer1", "role": "camp_officer", "active": True},
            {"camp_id": 2},
            {
                "assignment_id": 12,
                "disaster_id": 1,
                "user_id": 2,
                "camp_id": 2,
                "assigned_from": "2026-12-10T11:00:00Z",
                "assigned_to": None,
            },
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        resp = client.post("/admin/assign-officer", json={"user_id": 2, "camp_id": 2})

        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["camp_id"], 2)
        self.assertEqual(data["previous_closed"], 1)
        mock_conn.commit.assert_called_once()

        queries = [c[0][0] for c in mock_cur.execute.call_args_list]
        update_idx = next(i for i, q in enumerate(queries) if "UPDATE camp_officer_assignments" in q)
        insert_idx = next(i for i, q in enumerate(queries) if "INSERT INTO camp_officer_assignments" in q)
        self.assertLess(update_idx, insert_idx)
        self.assertIn("SET assigned_to = now()", queries[update_idx])
        self.assertFalse(any("DELETE" in q.upper() for q in queries))

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_reassign_camp_hub_and_hub_coordinator(self, _mock_resolver, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        # Camp -> Hub assignment
        mock_cur.rowcount = 1
        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1},
            {"camp_id": 1},
            {"hub_id": 2, "disaster_id": 1, "status": "active"},
            {
                "assignment_id": 21,
                "disaster_id": 1,
                "camp_id": 1,
                "hub_id": 2,
                "assigned_from": "2026-12-10T11:05:00Z",
                "assigned_to": None,
            },
        ]
        r_ch = client.post("/admin/camp-hub-assign", json={"camp_id": 1, "hub_id": 2})
        self.assertEqual(r_ch.status_code, 201)
        self.assertEqual(r_ch.json()["hub_id"], 2)
        self.assertEqual(r_ch.json()["previous_closed"], 1)

        # Hub coordinator assignment
        mock_cur.reset_mock()
        mock_cur.rowcount = 1
        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1},
            {"user_id": 3, "username": "hub1", "role": "hub_coordinator", "active": True},
            {"hub_id": 2, "disaster_id": 1, "status": "active"},
            {
                "assignment_id": 31,
                "disaster_id": 1,
                "user_id": 3,
                "hub_id": 2,
                "assigned_from": "2026-12-10T11:10:00Z",
                "assigned_to": None,
            },
        ]
        r_hc = client.post("/admin/assign-hub-coordinator", json={"user_id": 3, "hub_id": 2})
        self.assertEqual(r_hc.status_code, 201)
        self.assertEqual(r_hc.json()["hub_id"], 2)
        self.assertEqual(r_hc.json()["previous_closed"], 1)


@unittest.skipUnless(_db_available(), "PostgreSQL database not reachable")
class TestDay1LiveDBIntegration(unittest.TestCase):
    """Real PostgreSQL constraint & history checks wrapped in rolled-back transactions."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        self.orig_role = config.DEV_FAKE_ROLE
        config.DEV_BYPASS_LOGIN = True
        config.DEV_FAKE_ROLE = "admin"

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass
        config.DEV_FAKE_ROLE = self.orig_role

    def test_seed_users_twice_creates_no_duplicates_or_errors(self):
        conn = get_conn()
        try:
            c1 = seed_users(conn)
            c2 = seed_users(conn)
            self.assertEqual(c1, 4)
            self.assertEqual(c2, 4)
            with conn.cursor() as cur:
                cur.execute("SELECT username, password_hash, role FROM users WHERE username IN ('admin1', 'officer1', 'hub1', 'donor1') ORDER BY username;")
                rows = cur.fetchall()
                self.assertEqual(len(rows), 4)
                for username, pw_hash, _ in rows:
                    self.assertTrue(verify_password("test1234", pw_hash), f"Bad bcrypt hash for {username}")

                cur.execute(
                    """
                    SELECT COUNT(*) FROM camp_officer_assignments coa
                    JOIN users u ON coa.user_id = u.user_id
                    WHERE u.username = 'officer1' AND coa.disaster_id = 1 AND coa.assigned_to IS NULL;
                    """
                )
                self.assertEqual(cur.fetchone()[0], 1)

                cur.execute(
                    """
                    SELECT COUNT(*) FROM hub_coordinator_assignments hca
                    JOIN users u ON hca.user_id = u.user_id
                    WHERE u.username = 'hub1' AND hca.disaster_id = 1 AND hca.assigned_to IS NULL;
                    """
                )
                self.assertEqual(cur.fetchone()[0], 1)
            conn.rollback()
        finally:
            conn.close()

    def test_reassign_officer_keeps_history_in_postgresql(self):
        conn = get_conn()
        try:
            seed_users(conn)
            proxy = _RollbackConnProxy(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM users WHERE username = 'officer1';")
                officer_uid = cur.fetchone()[0]

            with patch("routers.auth_router.get_conn", return_value=proxy):
                client = TestClient(app)
                r1 = client.post("/admin/assign-officer", json={"user_id": officer_uid, "camp_id": 2, "disaster_id": 1})
                self.assertEqual(r1.status_code, 201)

                r2 = client.post("/admin/assign-officer", json={"user_id": officer_uid, "camp_id": 3, "disaster_id": 1})
                self.assertEqual(r2.status_code, 201)

            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT camp_id, assigned_to
                    FROM camp_officer_assignments
                    WHERE disaster_id = 1 AND user_id = %s
                    ORDER BY assignment_id ASC;
                    """,
                    (officer_uid,),
                )
                history = cur.fetchall()
                self.assertGreaterEqual(len(history), 3)
                # All previous rows have assigned_to populated; only latest row is active (NULL)
                for _, assigned_to in history[:-1]:
                    self.assertIsNotNone(assigned_to)
                self.assertEqual(history[-1][0], 3)
                self.assertIsNone(history[-1][1])
            conn.rollback()
        finally:
            conn.close()

    def test_single_active_disaster_enforced_against_postgresql(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            with patch("routers.auth_router.get_conn", return_value=proxy):
                client = TestClient(app)
                # Ensure active disaster exists -> creating another active one returns 409
                r_dup = client.post(
                    "/admin/disasters",
                    json={"name": "Duplicate Active Flood", "disaster_type": "flood", "status": "active"},
                )
                self.assertEqual(r_dup.status_code, 409)

                # Creating a closed disaster succeeds, and trying to activate it while #1 is active returns 409
                r_closed = client.post(
                    "/admin/disasters",
                    json={"name": "Standby Landslide", "disaster_type": "landslide", "status": "closed"},
                )
                self.assertEqual(r_closed.status_code, 201)
                new_id = r_closed.json()["disaster_id"]

                r_act = client.post(f"/admin/disasters/{new_id}/activate")
                self.assertEqual(r_act.status_code, 409)

                # Closing disaster #1 allows activating the new disaster cleanly
                r_close1 = client.post("/admin/disasters/1/close")
                self.assertEqual(r_close1.status_code, 200)

                r_act_ok = client.post(f"/admin/disasters/{new_id}/activate")
                self.assertEqual(r_act_ok.status_code, 200)
                self.assertEqual(r_act_ok.json()["status"], "active")
            conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
