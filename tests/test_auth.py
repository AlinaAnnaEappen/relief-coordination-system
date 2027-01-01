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
from fastapi import Request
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

        # hub2 added (A, Dec 2026)
        mock_cur.fetchone.side_effect = [
            # Run 1: admin1, officer1, officer2 user_ids
            (1,), (2,), (3,),
            # Run 1: officer1 active camp_id, officer2 alternate open camp_id
            (1,), (2,),
            # Run 1: hub1 user_id, hub2 user_id, hub1 active hub_id, hub2 alternate active hub_id
            (4,), (5,), (1,), (2,),
            # Run 1: donor1 district_id, donor1 user_id
            (10,), (6,),
            # Run 2: admin1, officer1, officer2 user_ids
            (1,), (2,), (3,),
            # Run 2: officer1 active camp_id, officer2 alternate open camp_id
            (1,), (2,),
            # Run 2: hub1 user_id, hub2 user_id, hub1 active hub_id, hub2 alternate active hub_id
            (4,), (5,), (1,), (2,),
            # Run 2: donor1 district_id, donor1 user_id
            (10,), (6,),
        ]

        first_count = seed_users(mock_conn)
        second_count = seed_users(mock_conn)

        # hub2 added (A, Dec 2026)
        self.assertEqual(first_count, 6)
        self.assertEqual(second_count, 6)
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
            # hub2 added (A, Dec 2026)
            self.assertEqual(c1, 6)
            self.assertEqual(c2, 6)
            with conn.cursor() as cur:
                # hub2 added (A, Dec 2026)
                cur.execute("SELECT username, password_hash, role FROM users WHERE username IN ('admin1', 'officer1', 'hub1', 'hub2', 'donor1') ORDER BY username;")
                rows = cur.fetchall()
                self.assertEqual(len(rows), 5)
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


class TestDay2AuthAndOTP(unittest.TestCase):
    """Unit tests for Day 2 auth, cookie security, OTP flows, and RBAC (DEV_BYPASS_LOGIN=False)."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        self.orig_smtp_host = config.SMTP_HOST
        config.DEV_BYPASS_LOGIN = False
        config.SMTP_HOST = ""
        self.admin_cookie = serializer.dumps(
            make_session_payload({"user_id": 1, "username": "admin1", "role": "admin"})
        )
        self.officer_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer"})
        )
        self.donor_cookie = serializer.dumps(
            make_session_payload({"user_id": 4, "username": "donor1", "role": "donor"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass
        config.SMTP_HOST = self.orig_smtp_host

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db")
    def test_login_sets_minimal_httponly_samesite_cookie_and_logout_clears_it(
        self, mock_resolver, mock_get_conn
    ):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        pw_hash = hash_password("test1234")
        mock_cur.fetchone.return_value = {
            "user_id": 2,
            "username": "officer1",
            "full_name": "Officer One",
            "password_hash": pw_hash,
            "role": "camp_officer",
            "district_id": 1,
            "district": "Alappuzha",
            "active": True,
        }
        mock_resolver.return_value = {
            "user_id": 2,
            "username": "officer1",
            "full_name": "Officer One",
            "role": "camp_officer",
            "district_id": 1,
            "district": "Alappuzha",
            "disaster_id": 1,
            "camp_id": 1,
            "hub_id": None,
        }

        client = TestClient(app)
        resp = client.post("/auth/login", json={"username": "officer1", "password": "test1234"})
        self.assertEqual(resp.status_code, 200)

        set_cookie = resp.headers.get("set-cookie", "")
        self.assertIn("session_user=", set_cookie)
        self.assertIn("httponly", set_cookie.lower())
        self.assertIn("samesite=lax", set_cookie.lower())

        cookie_val = client.cookies.get("session_user")
        decoded = serializer.loads(cookie_val)
        self.assertEqual(set(decoded.keys()), {"user_id", "username", "role"})
        self.assertEqual(decoded["user_id"], 2)
        self.assertEqual(decoded["username"], "officer1")
        self.assertEqual(decoded["role"], "camp_officer")

        me_resp = client.get("/auth/me")
        self.assertEqual(me_resp.status_code, 200)
        self.assertEqual(me_resp.json()["camp_id"], 1)

        out_resp = client.post("/auth/logout")
        self.assertEqual(out_resp.status_code, 200)
        self.assertEqual(client.get("/auth/me").status_code, 401)

    @patch("routers.auth_router.get_conn")
    def test_wrong_password_returns_401_without_cookie(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = {
            "user_id": 1,
            "username": "admin1",
            "full_name": "Admin",
            "password_hash": hash_password("correct-password"),
            "role": "admin",
            "district_id": None,
            "district": None,
            "active": True,
        }

        client = TestClient(app)
        resp = client.post("/auth/login", json={"username": "admin1", "password": "wrong-password"})
        self.assertEqual(resp.status_code, 401)
        self.assertIsNone(client.cookies.get("session_user"))

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", return_value=None)
    def test_inactive_user_gets_401_on_login_and_me(self, _mock_resolver, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = {
            "user_id": 9,
            "username": "inactive_user",
            "full_name": "Inactive User",
            "password_hash": hash_password("test1234"),
            "role": "camp_officer",
            "district_id": None,
            "district": None,
            "active": False,
        }

        client = TestClient(app)
        login_resp = client.post("/auth/login", json={"username": "inactive_user", "password": "test1234"})
        self.assertEqual(login_resp.status_code, 401)

        stale_cookie = serializer.dumps(
            make_session_payload({"user_id": 9, "username": "inactive_user", "role": "camp_officer"})
        )
        client.cookies.set("session_user", stale_cookie)
        self.assertEqual(client.get("/auth/me").status_code, 401)
        self.assertEqual(client.get("/admin/disasters").status_code, 401)

    @patch("deps._resolve_user_from_db")
    def test_wrong_role_gets_403_on_invite_and_ended_assignment_gives_camp_id_none(self, mock_resolver):
        mock_resolver.side_effect = lambda uid: {
            2: {
                "user_id": 2,
                "username": "officer1",
                "full_name": "Officer",
                "role": "camp_officer",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": None,
            },
            4: {
                "user_id": 4,
                "username": "donor1",
                "full_name": "Donor",
                "role": "donor",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": "Alappuzha",
            },
        }.get(uid)

        client = TestClient(app)
        for cookie in (self.officer_cookie, self.donor_cookie):
            client.cookies.set("session_user", cookie)
            resp = client.post(
                "/admin/users/invite",
                json={"username": "new_off", "full_name": "New Officer", "role": "camp_officer"},
            )
            self.assertEqual(resp.status_code, 403)

        client.cookies.set("session_user", self.officer_cookie)
        me_resp = client.get("/auth/me")
        self.assertEqual(me_resp.status_code, 200)
        self.assertIsNone(me_resp.json()["camp_id"])

    @patch("routers.auth_router.smtplib.SMTP")
    @patch("routers.auth_router.get_conn")
    def test_smtp_delivery_hides_otp_from_response(self, mock_get_conn, mock_smtp):
        config.SMTP_HOST = "smtp.example.local"
        config.SMTP_PORT = 587
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            None,  # username free
            {
                "user_id": 20,
                "username": "donor_smtp",
                "full_name": "Donor SMTP",
                "role": "donor",
                "district_id": None,
                "active": False,
                "created_at": "2026-12-11T09:00:00Z",
            },
            {"otp_id": 50, "expires_at": "2026-12-11T09:15:00Z"},
        ]

        client = TestClient(app)
        resp = client.post(
            "/auth/register-donor",
            json={
                "username": "donor_smtp",
                "password": "donorpass",
                "full_name": "Donor SMTP",
                "email": "donor@example.com",
                "role": "admin",
            },
        )
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["user"]["role"], "donor")
        self.assertEqual(body["delivery"], "smtp")
        self.assertNotIn("otp", body)
        mock_smtp.return_value.__enter__.return_value.send_message.assert_called_once()

    @patch("routers.auth_router.get_conn")
    def test_expired_otp_and_lockout_mocked(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)

        # Expired OTP -> 400
        mock_cur.fetchone.side_effect = [
            {"user_id": 31, "username": "d_exp", "full_name": "D", "role": "donor", "district_id": None, "active": False},
            {
                "otp_id": 101,
                "purpose": "donor_register",
                "otp_hash": hash_password("123456"),
                "expires_at": "2026-12-11T08:00:00Z",
                "attempts": 0,
                "is_expired": True,
            },
        ]
        r_exp = client.post("/auth/verify-otp", json={"username": "d_exp", "otp_code": "123456"})
        self.assertEqual(r_exp.status_code, 400)
        self.assertIn("expired", r_exp.json()["detail"].lower())

        # Attempts >= 5 -> 429 lockout even with matching OTP
        mock_cur.fetchone.side_effect = [
            {"user_id": 32, "username": "d_lock", "full_name": "D", "role": "donor", "district_id": None, "active": False},
            {
                "otp_id": 102,
                "purpose": "donor_register",
                "otp_hash": hash_password("654321"),
                "expires_at": "2026-12-11T09:15:00Z",
                "attempts": 5,
                "is_expired": False,
            },
        ]
        r_lock = client.post("/auth/verify-otp", json={"username": "d_lock", "otp_code": "654321"})
        self.assertEqual(r_lock.status_code, 429)
        self.assertIn("locked", r_lock.json()["detail"].lower())


@unittest.skipUnless(_db_available(), "PostgreSQL database not reachable")
class TestDay2AuthOTPLiveDB(unittest.TestCase):
    """Live PostgreSQL auth, OTP, RBAC, and assignment tests with full rollback."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        self.orig_smtp_host = config.SMTP_HOST
        config.DEV_BYPASS_LOGIN = False
        config.SMTP_HOST = ""

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass
        config.SMTP_HOST = self.orig_smtp_host

    def _admin_cookie(self, conn) -> str:
        seed_users(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, username, role FROM users WHERE username = 'admin1';")
            uid, uname, role = cur.fetchone()
        return serializer.dumps(make_session_payload({"user_id": uid, "username": uname, "role": role}))

    def test_donor_otp_registration_verification_and_login_flow(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            with patch("routers.auth_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)

                # Even if caller passes role='admin', role is forced to 'donor'
                reg_resp = client.post(
                    "/auth/register-donor",
                    json={
                        "username": "day2_donor_otp",
                        "password": "donor_secret",
                        "full_name": "Day Two Donor",
                        "email": "day2donor@example.com",
                        "role": "admin",
                    },
                )
                self.assertEqual(reg_resp.status_code, 201)
                data = reg_resp.json()
                self.assertEqual(data["user"]["role"], "donor")
                self.assertFalse(data["user"]["active"])
                self.assertEqual(data["delivery"], "demo")
                otp_code = data["otp"]
                self.assertRegex(otp_code, r"^\d{6}$")

                # Only hash is stored in otp_tokens, never plaintext OTP
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT otp_hash, purpose, consumed_at FROM otp_tokens WHERE user_id = %s;",
                        (data["user"]["user_id"],),
                    )
                    otp_hash, purpose, consumed_at = cur.fetchone()
                    self.assertEqual(purpose, "donor_register")
                    self.assertNotEqual(otp_hash, otp_code)
                    self.assertNotIn(otp_code, otp_hash)
                    self.assertIsNone(consumed_at)

                # Unverified donor cannot log in yet (inactive -> 401)
                pre_login = client.post(
                    "/auth/login",
                    json={"username": "day2_donor_otp", "password": "donor_secret"},
                )
                self.assertEqual(pre_login.status_code, 401)

                # Verify OTP -> activates account
                ver_resp = client.post(
                    "/auth/verify-otp",
                    json={"username": "day2_donor_otp", "otp_code": otp_code},
                )
                self.assertEqual(ver_resp.status_code, 200)
                self.assertTrue(ver_resp.json()["user"]["active"])

                # Now donor can log in and hit /auth/me
                login_resp = client.post(
                    "/auth/login",
                    json={"username": "day2_donor_otp", "password": "donor_secret"},
                )
                self.assertEqual(login_resp.status_code, 200)
                me_resp = client.get("/auth/me")
                self.assertEqual(me_resp.status_code, 200)
                self.assertEqual(me_resp.json()["role"], "donor")

                # Wrong password fails with 401
                bad_login = client.post(
                    "/auth/login",
                    json={"username": "day2_donor_otp", "password": "not-the-password"},
                )
                self.assertEqual(bad_login.status_code, 401)

                # Donor gets 403 on admin-only invite route
                forb = client.post(
                    "/admin/users/invite",
                    json={"username": "should_fail", "full_name": "Fail", "role": "camp_officer"},
                )
                self.assertEqual(forb.status_code, 403)
            conn.rollback()
        finally:
            conn.close()

    def test_officer_invite_otp_accept_and_login_flow(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            admin_cookie = self._admin_cookie(conn)
            with patch("routers.auth_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)
                client.cookies.set("session_user", admin_cookie)

                inv_resp = client.post(
                    "/admin/users/invite",
                    json={
                        "username": "day2_officer_otp",
                        "full_name": "Day Two Officer",
                        "role": "camp_officer",
                        "email": "officer2@example.com",
                    },
                )
                self.assertEqual(inv_resp.status_code, 201)
                inv_data = inv_resp.json()
                self.assertEqual(inv_data["user"]["role"], "camp_officer")
                self.assertFalse(inv_data["user"]["active"])
                otp_code = inv_data["otp"]
                self.assertRegex(otp_code, r"^\d{6}$")

                client.cookies.clear()
                acc_resp = client.post(
                    "/auth/accept-invite",
                    json={
                        "username": "day2_officer_otp",
                        "otp_code": otp_code,
                        "new_password": "officer_new_password",
                    },
                )
                self.assertEqual(acc_resp.status_code, 200)
                self.assertTrue(acc_resp.json()["user"]["active"])

                login_resp = client.post(
                    "/auth/login",
                    json={"username": "day2_officer_otp", "password": "officer_new_password"},
                )
                self.assertEqual(login_resp.status_code, 200)
                me_resp = client.get("/auth/me")
                self.assertEqual(me_resp.status_code, 200)
                self.assertEqual(me_resp.json()["role"], "camp_officer")
                self.assertIsNone(me_resp.json()["camp_id"])
            conn.rollback()
        finally:
            conn.close()

    def test_expired_otp_and_lockout_against_postgresql(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            with patch("routers.auth_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)

                # 1. Expired OTP test
                reg_exp = client.post(
                    "/auth/register-donor",
                    json={"username": "day2_exp_donor", "password": "pw1234", "full_name": "Exp Donor"},
                )
                self.assertEqual(reg_exp.status_code, 201)
                exp_uid = reg_exp.json()["user"]["user_id"]
                exp_otp = reg_exp.json()["otp"]

                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE otp_tokens SET expires_at = now() - interval '1 minute' WHERE user_id = %s;",
                        (exp_uid,),
                    )

                ver_exp = client.post(
                    "/auth/verify-otp",
                    json={"username": "day2_exp_donor", "otp_code": exp_otp},
                )
                self.assertEqual(ver_exp.status_code, 400)
                self.assertIn("expired", ver_exp.json()["detail"].lower())

                # 2. Lockout after >5 wrong OTP attempts
                reg_lock = client.post(
                    "/auth/register-donor",
                    json={"username": "day2_lock_donor", "password": "pw1234", "full_name": "Lock Donor"},
                )
                self.assertEqual(reg_lock.status_code, 201)
                lock_uid = reg_lock.json()["user"]["user_id"]
                valid_otp = reg_lock.json()["otp"]
                wrong_otp = "000000" if valid_otp != "000000" else "111111"

                for _ in range(5):
                    bad = client.post(
                        "/auth/verify-otp",
                        json={"username": "day2_lock_donor", "otp_code": wrong_otp},
                    )
                    self.assertEqual(bad.status_code, 400)

                # 6th attempt even with valid OTP is locked out (429)
                locked = client.post(
                    "/auth/verify-otp",
                    json={"username": "day2_lock_donor", "otp_code": valid_otp},
                )
                self.assertEqual(locked.status_code, 429)
                with conn.cursor() as cur:
                    cur.execute("SELECT active FROM users WHERE user_id = %s;", (lock_uid,))
                    self.assertFalse(cur.fetchone()[0])
            conn.rollback()
        finally:
            conn.close()

    def test_inactive_user_gets_401_and_ended_assignment_gives_camp_id_none(self):
        conn = get_conn()
        try:
            seed_users(conn)
            proxy = _RollbackConnProxy(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM users WHERE username = 'officer1';")
                officer_uid = cur.fetchone()[0]

                # End all active assignments for officer1 -> should yield camp_id = None
                cur.execute(
                    """
                    UPDATE camp_officer_assignments
                    SET assigned_to = now() - interval '5 minutes'
                    WHERE disaster_id = 1 AND user_id = %s AND assigned_to IS NULL;
                    """,
                    (officer_uid,),
                )

            with patch("routers.auth_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)
                login_resp = client.post("/auth/login", json={"username": "officer1", "password": "test1234"})
                self.assertEqual(login_resp.status_code, 200)

                me_resp = client.get("/auth/me")
                self.assertEqual(me_resp.status_code, 200)
                self.assertIsNone(me_resp.json()["camp_id"])

                # Deactivating the user -> both /auth/me and /auth/login return 401
                with conn.cursor() as cur:
                    cur.execute("UPDATE users SET active = FALSE WHERE user_id = %s;", (officer_uid,))

                self.assertEqual(client.get("/auth/me").status_code, 401)
                self.assertEqual(
                    client.post("/auth/login", json={"username": "officer1", "password": "test1234"}).status_code,
                    401,
                )
            conn.rollback()
        finally:
            conn.close()


class TestDay3HTML401Redirect(unittest.TestCase):
    """Tests for HTML 401 redirect to /login?next=<local_path>&expired=1."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_html_401_redirects_to_login_with_local_next_and_api_keeps_401(self):
        client = TestClient(app)

        # HTML request -> 303 redirect to /login?next=...&expired=1
        html_resp = client.get(
            "/admin/disasters?tab=active",
            headers={"Accept": "text/html,application/xhtml+xml"},
            follow_redirects=False,
        )
        self.assertEqual(html_resp.status_code, 303)
        location = html_resp.headers.get("location", "")
        self.assertEqual(location, "/login?next=/admin/disasters%3Ftab%3Dactive&expired=1")

        # API / JSON requests still receive 401 JSON
        api_default = client.get("/admin/disasters", follow_redirects=False)
        self.assertEqual(api_default.status_code, 401)
        api_json = client.get(
            "/admin/disasters",
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
        self.assertEqual(api_json.status_code, 401)
        api_format = client.get(
            "/admin/disasters?format=json",
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )
        self.assertEqual(api_format.status_code, 401)

    def test_external_next_address_is_rejected(self):
        from main import _sanitize_local_next_path

        self.assertEqual(_sanitize_local_next_path("/camps/1?tab=needs"), "/camps/1?tab=needs")
        self.assertEqual(_sanitize_local_next_path("https://evil.com/phish"), "/")
        self.assertEqual(_sanitize_local_next_path("http://evil.com"), "/")
        self.assertEqual(_sanitize_local_next_path("//evil.com/steal"), "/")
        self.assertEqual(_sanitize_local_next_path("/\\evil.com"), "/")
        self.assertEqual(_sanitize_local_next_path("javascript:alert(1)"), "/")
        self.assertEqual(_sanitize_local_next_path(""), "/")

        # Exercise http_exception_handler directly with a protocol-relative path
        import asyncio
        from starlette.exceptions import HTTPException as StarletteHTTPException
        from main import http_exception_handler

        scope = {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "server": ("testserver", 80),
            "path": "//evil.com/steal",
            "query_string": b"",
            "headers": [(b"accept", b"text/html")],
        }
        fake_req = Request(scope)
        resp = asyncio.run(
            http_exception_handler(fake_req, StarletteHTTPException(status_code=401, detail="Auth required"))
        )
        self.assertEqual(resp.status_code, 303)
        self.assertEqual(resp.headers.get("location"), "/login?next=/&expired=1")


class TestAuthUIShellAndErrorPages(unittest.TestCase):
    """Tests for Phase 2 UI shell, auth GET routes, next sanitization, and HTML 403/404 errors."""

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

    def test_auth_get_routes_return_200_html(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            {"district_id": 1, "name": "Alappuzha"},
            {"district_id": 2, "name": "Ernakulam"},
        ]

        with patch("routers.auth_router.get_conn", return_value=mock_conn):
            client = TestClient(app)

            login_resp = client.get("/login")
            self.assertEqual(login_resp.status_code, 200)
            self.assertIn("text/html", login_resp.headers.get("content-type", ""))
            self.assertIn("Sign In", login_resp.text)
            self.assertNotIn("/auth/switch-role", login_resp.text)
            self.assertNotIn("Official Government Provisioning", login_resp.text)
            self.assertNotIn("Session expired", login_resp.text)

            expired_resp = client.get("/login?expired=1")
            self.assertEqual(expired_resp.status_code, 200)
            self.assertIn("Session expired", expired_resp.text)

            invite_resp = client.get("/auth/accept-invite")
            self.assertEqual(invite_resp.status_code, 200)
            self.assertIn("text/html", invite_resp.headers.get("content-type", ""))
            self.assertIn("Didn't get a code? Ask your administrator to send a new invite.", invite_resp.text)
            self.assertNotIn("Resend OTP", invite_resp.text)
            self.assertNotIn("Official Government Provisioning", invite_resp.text)
            self.assertNotIn("/auth/switch-role", invite_resp.text)

            reg_resp = client.get("/auth/register-donor")
            self.assertEqual(reg_resp.status_code, 200)
            self.assertIn("text/html", reg_resp.headers.get("content-type", ""))
            self.assertIn('id="register-donor-form"', reg_resp.text)
            self.assertIn('id="verify-otp-form"', reg_resp.text)
            self.assertIn("Demo mode: your code is ", reg_resp.text)
            self.assertIn("Alappuzha", reg_resp.text)
            self.assertNotIn('name="phone"', reg_resp.text)

    def test_login_page_rejects_external_next_and_preserves_safe_local_next(self):
        client = TestClient(app)

        for bad_next in (
            "https://evil.com/phish",
            "http://evil.com",
            "//evil.com/steal",
            "/\\evil.com",
            "javascript:alert(1)",
        ):
            resp = client.get("/login", params={"next": bad_next})
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("evil.com", resp.text)
            self.assertNotIn("javascript:alert", resp.text)
            self.assertIn('name="next" value="/"', resp.text)

        safe_resp = client.get("/login", params={"next": "/camps/1?tab=needs"})
        self.assertEqual(safe_resp.status_code, 200)
        self.assertIn('name="next" value="/camps/1?tab=needs"', safe_resp.text)

    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_html_403_and_404_render_error_html_while_json_keeps_json_errors(self, _mock_resolver):
        client = TestClient(app)

        # Unauthenticated HTML 404 -> error.html
        html_404 = client.get("/definitely-not-a-real-route", headers={"Accept": "text/html"})
        self.assertEqual(html_404.status_code, 404)
        self.assertIn("text/html", html_404.headers.get("content-type", ""))
        self.assertIn("Error 404", html_404.text)
        self.assertIn("Page Not Found", html_404.text)
        self.assertIn("Back to Home", html_404.text)

        # JSON / API 404 -> JSONResponse
        json_404_default = client.get("/definitely-not-a-real-route")
        self.assertEqual(json_404_default.status_code, 404)
        self.assertIn("application/json", json_404_default.headers.get("content-type", ""))
        self.assertEqual(json_404_default.json()["detail"], "Not Found")

        json_404_format = client.get("/definitely-not-a-real-route?format=json", headers={"Accept": "text/html"})
        self.assertEqual(json_404_format.status_code, 404)
        self.assertIn("application/json", json_404_format.headers.get("content-type", ""))

        # Authenticated donor hitting admin route -> HTML 403 error.html
        client.cookies.set("session_user", self.donor_cookie)
        html_403 = client.get("/admin/disasters", headers={"Accept": "text/html"})
        self.assertEqual(html_403.status_code, 403)
        self.assertIn("text/html", html_403.headers.get("content-type", ""))
        self.assertIn("Error 403", html_403.text)
        self.assertIn("Access Denied", html_403.text)
        self.assertIn('href="/donor/requirements"', html_403.text)

        # Same 403 with JSON Accept / ?format=json -> JSONResponse
        json_403 = client.get("/admin/disasters", headers={"Accept": "application/json"})
        self.assertEqual(json_403.status_code, 403)
        self.assertIn("application/json", json_403.headers.get("content-type", ""))
        self.assertIn("detail", json_403.json())

        json_403_format = client.get("/admin/disasters?format=json", headers={"Accept": "text/html"})
        self.assertEqual(json_403_format.status_code, 403)
        self.assertIn("application/json", json_403_format.headers.get("content-type", ""))

    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_base_shell_emergency_button_for_camp_officer_only_and_items_renders(self, _mock_resolver):
        client = TestClient(app)

        # Public /items renders cleanly without user in context
        items_resp = client.get("/items")
        self.assertEqual(items_resp.status_code, 200)
        self.assertIn("text/html", items_resp.headers.get("content-type", ""))
        self.assertNotIn("/requests/new?emergency=1", items_resp.text)

        # camp_officer sees Emergency button
        client.cookies.set("session_user", self.officer_cookie)
        officer_page = client.get("/definitely-not-a-real-route", headers={"Accept": "text/html"})
        self.assertEqual(officer_page.status_code, 404)
        self.assertIn("/requests/new?emergency=1", officer_page.text)

        # admin, hub_coordinator, and donor do NOT see Emergency button
        for cookie in (self.admin_cookie, self.hub_cookie, self.donor_cookie):
            client.cookies.set("session_user", cookie)
            resp = client.get("/definitely-not-a-real-route", headers={"Accept": "text/html"})
            self.assertEqual(resp.status_code, 404)
            self.assertNotIn("/requests/new?emergency=1", resp.text)


class TestOfficerRotationIsolation(unittest.TestCase):
    """Day 18 mocked isolation tests for live DB-backed officer rotation across disasters."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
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
    def _mock_conn():
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @staticmethod
    def _camp_row(camp_id: int, name: str, occupancy: int = 40):
        return {
            "camp_id": camp_id,
            "name": name,
            "district_id": 1,
            "district": "Alappuzha",
            "lsg": None,
            "village": None,
            "camp_type": "School",
            "disabled_friendly": True,
            "address": "Main Road",
            "latitude": 9.49,
            "longitude": 76.33,
            "capacity": 200,
            "occupancy": occupancy,
            "children_count": 5,
            "elderly_count": 4,
            "pregnant_count": 1,
            "disabled_count": 1,
            "damage_level": 2,
            "access_difficulty": 1,
            "damage_override": False,
            "opening_checklist_json": None,
            "damage_assessment_json": None,
            "status": "open",
            "last_supply_at": None,
            "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-10T00:00:00Z",
        }

    @patch("routers.camps_router.get_conn")
    @patch("deps.get_conn")
    def test_officer_rotation_across_disasters_uses_live_db_and_isolates_immediately(
        self, mock_deps_get_conn, mock_camps_get_conn
    ):
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)

        # 1) Officer assigned to Disaster #1 camp (#10) can write to it (200)
        deps_conn, deps_cur = self._mock_conn()
        camps_conn, camps_cur = self._mock_conn()
        mock_deps_get_conn.return_value = deps_conn
        mock_camps_get_conn.return_value = camps_conn

        deps_cur.fetchone.side_effect = [
            (2, "officer1", "Officer One", "camp_officer", True, 1, "Alappuzha"),
            (1,),   # active disaster_id = 1
            (10,),  # active assignment in Disaster #1 -> camp 10
        ]
        camps_cur.fetchone.side_effect = [
            self._camp_row(10, "Disaster 1 Camp"),
            self._camp_row(10, "Disaster 1 Camp", occupancy=55),
        ]

        resp_d1 = client.post(
            "/camps/10/update",
            json={"occupancy": 55},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp_d1.status_code, 200)
        self.assertEqual(resp_d1.json()["occupancy"], 55)

        # Verify deps.py queried camp_officer_assignments for (disaster_id=1, user_id=2)
        assignment_queries = [
            c for c in deps_cur.execute.call_args_list
            if "camp_officer_assignments" in c[0][0]
        ]
        self.assertEqual(len(assignment_queries), 1)
        self.assertEqual(assignment_queries[0][0][1], (1, 2))

        # 2) Same session cookie (no logout, no new cookie) after assignment moves to Disaster #2 camp (#20)
        #    gets 403 on Disaster #1's camp (#10)
        deps_conn2, deps_cur2 = self._mock_conn()
        mock_deps_get_conn.return_value = deps_conn2
        mock_camps_get_conn.reset_mock()

        deps_cur2.fetchone.side_effect = [
            (2, "officer1", "Officer One", "camp_officer", True, 1, "Alappuzha"),
            (2,),   # active disaster_id = 2
            (20,),  # active assignment in Disaster #2 -> camp 20
        ]

        resp_old_camp = client.post(
            "/camps/10/update",
            json={"occupancy": 60},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp_old_camp.status_code, 403)
        mock_camps_get_conn.assert_not_called()

        # 3) Same officer session can write to the Disaster #2 camp (#20)
        deps_conn3, deps_cur3 = self._mock_conn()
        camps_conn3, camps_cur3 = self._mock_conn()
        mock_deps_get_conn.return_value = deps_conn3
        mock_camps_get_conn.return_value = camps_conn3

        deps_cur3.fetchone.side_effect = [
            (2, "officer1", "Officer One", "camp_officer", True, 1, "Alappuzha"),
            (2,),   # active disaster_id = 2
            (20,),  # active assignment in Disaster #2 -> camp 20
        ]
        camps_cur3.fetchone.side_effect = [
            self._camp_row(20, "Disaster 2 Camp"),
            self._camp_row(20, "Disaster 2 Camp", occupancy=75),
        ]

        resp_d2 = client.post(
            "/camps/20/update",
            json={"occupancy": 75},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp_d2.status_code, 200)
        self.assertEqual(resp_d2.json()["occupancy"], 75)

        # 5) Ended or inactive assignment (assigned_to IS NOT NULL or camp closed -> fetchone returns None)
        deps_conn4, deps_cur4 = self._mock_conn()
        mock_deps_get_conn.return_value = deps_conn4
        mock_camps_get_conn.reset_mock()

        deps_cur4.fetchone.side_effect = [
            (2, "officer1", "Officer One", "camp_officer", True, 1, "Alappuzha"),
            (2,),   # active disaster_id = 2
            None,   # no active open-camp assignment
        ]

        resp_ended = client.post(
            "/camps/20/update",
            json={"occupancy": 80},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp_ended.status_code, 403)
        mock_camps_get_conn.assert_not_called()

    @patch("routers.camps_router.get_conn")
    @patch("deps.get_conn")
    def test_donor_and_hub_coordinator_receive_403_on_camp_write(
        self, mock_deps_get_conn, mock_camps_get_conn
    ):
        client = TestClient(app)

        # 4a) Donor gets 403
        deps_conn_d, deps_cur_d = self._mock_conn()
        mock_deps_get_conn.return_value = deps_conn_d
        deps_cur_d.fetchone.side_effect = [
            (4, "donor1", "Donor One", "donor", True, 1, "Alappuzha"),
            (1,),
        ]
        client.cookies.set("session_user", self.donor_cookie)
        resp_donor = client.post(
            "/camps/10/update",
            json={"occupancy": 10},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp_donor.status_code, 403)

        # 4b) Hub coordinator gets 403
        deps_conn_h, deps_cur_h = self._mock_conn()
        mock_deps_get_conn.return_value = deps_conn_h
        deps_cur_h.fetchone.side_effect = [
            (3, "hub1", "Hub One", "hub_coordinator", True, 1, "Alappuzha"),
            (1,),
            (1,),
        ]
        client.cookies.set("session_user", self.hub_cookie)
        resp_hub = client.post(
            "/camps/10/update",
            json={"occupancy": 10},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp_hub.status_code, 403)
        mock_camps_get_conn.assert_not_called()


if __name__ == "__main__":
    unittest.main()


