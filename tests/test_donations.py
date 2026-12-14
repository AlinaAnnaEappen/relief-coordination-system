"""
test_donations.py (Owner: Member A)
===================================
Phase 2 Day 3 tests for donors_router backend:
  - expire_stale_pledges(cur, disaster_id) called before requirements
  - GET /donor/requirements (priority-ranked open camps + active hubs)
  - POST /donations (open camp OR active hub with surplus; closed camp/hub rejected)
  - Perishable 'Yes' and 'Semi' expiry_date >= today + SAFE_PERISHABLE_MIN_DAYS
  - GET /donor/history & GET /admin/donations RBAC and filtering
"""

from datetime import date, timedelta
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import psycopg2

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from database import get_conn
from deps import make_session_payload, serializer
from main import app
from routers.donors_router import expire_stale_pledges
from seed.seed_users import seed_users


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


class TestDonorsRouterUnit(unittest.TestCase):
    """Mocked unit tests for donors_router rules and RBAC (DEV_BYPASS_LOGIN=False)."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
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

    @staticmethod
    def _mock_user_resolver(user_id: int):
        users = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": None},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": None},
            4: {"user_id": 4, "username": "donor1", "full_name": "Donor", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
        }
        return users.get(user_id)

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    def test_expire_stale_pledges_updates_only_expired_active_pledges(self):
        mock_cur = MagicMock()
        mock_cur.rowcount = 3
        count = expire_stale_pledges(mock_cur, 1)
        self.assertEqual(count, 3)
        sql, params = mock_cur.execute.call_args[0]
        self.assertIn("SET status = 'expired'", sql)
        self.assertIn("expires_at <= now()", sql)
        self.assertEqual(params[0], 1)

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_donor_routes_rbac_boundaries(self, _mock_resolver, mock_get_conn):
        client = TestClient(app)

        # Unauthenticated gets 401
        self.assertEqual(client.get("/donor/requirements").status_code, 401)
        self.assertEqual(client.post("/donations", json={"hub_id": 1, "items": [{"item_id": 1, "qty": 5}]}).status_code, 401)
        self.assertEqual(client.get("/donor/history").status_code, 401)
        self.assertEqual(client.get("/admin/donations").status_code, 401)

        # Camp officer gets 403 on donor & admin donation routes
        client.cookies.set("session_user", self.officer_cookie)
        self.assertEqual(client.get("/donor/requirements").status_code, 403)
        self.assertEqual(client.post("/donations", json={"hub_id": 1, "items": [{"item_id": 1, "qty": 5}]}).status_code, 403)
        self.assertEqual(client.get("/donor/history").status_code, 403)
        self.assertEqual(client.get("/admin/donations").status_code, 403)

        # Donor gets 403 on /admin/donations
        client.cookies.set("session_user", self.donor_cookie)
        self.assertEqual(client.get("/admin/donations").status_code, 403)
        mock_get_conn.assert_not_called()

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_single_destination_and_closed_camp_and_perishable_validation(self, _mock_resolver, mock_get_conn):
        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)

        # Mixing camp_id and hub_id rejected before DB
        both_resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 1, "hub_id": 1, "items": [{"item_id": 1, "qty": 5}]},
        )
        self.assertEqual(both_resp.status_code, 422)
        mock_get_conn.assert_not_called()

        # Closed camp rejected
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            (1,),  # active disaster_id = 1
            {"camp_id": 5, "name": "Closed Camp"},
            {"status": "closed"},
        ]
        closed_resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 5, "items": [{"item_id": 1, "qty": 5}]},
        )
        self.assertEqual(closed_resp.status_code, 400)
        self.assertIn("closed", closed_resp.json()["detail"].lower())

        # Perishable item missing expiry_date or too near expiry rejected
        mock_conn.reset_mock()
        mock_cur.fetchone.side_effect = [
            (1,),  # active disaster_id = 1
            {"hub_id": 1, "disaster_id": 1, "status": "active"},
        ]
        mock_cur.fetchall.return_value = [
            {"item_id": 10, "name": "Fresh Milk", "perishable": "Yes", "active": True},
        ]
        too_soon = (date.today() + timedelta(days=config.SAFE_PERISHABLE_MIN_DAYS - 1)).isoformat()
        near_exp_resp = client.post(
            "/donations",
            json={
                "destination_type": "hub",
                "hub_id": 1,
                "items": [{"item_id": 10, "qty": 5, "expiry_date": too_soon}],
            },
        )
        self.assertEqual(near_exp_resp.status_code, 422)
        self.assertIn("expiry_date", near_exp_resp.json()["detail"].lower())

    @patch("routers.donors_router.expire_stale_pledges", return_value=2)
    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_get_requirements_calls_expire_stale_pledges_first(
        self, _mock_resolver, mock_get_conn, mock_expire
    ):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = (1,)
        mock_cur.fetchall.side_effect = [
            [{"camp_id": 1, "camp_name": "Camp 1", "unmet_qty": 20}],
            [{"hub_id": 1, "hub_name": "Hub Alappuzha", "surplus_allowed": True}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.get("/donor/requirements")
        self.assertEqual(resp.status_code, 200)
        mock_expire.assert_called_once_with(mock_cur, 1)
        data = resp.json()
        self.assertEqual(data["expired_pledges_updated"], 2)
        self.assertEqual(len(data["camp_requirements"]), 1)
        self.assertEqual(len(data["active_hubs"]), 1)


@unittest.skipUnless(_db_available(), "PostgreSQL database not reachable")
class TestDonorsRouterLiveDB(unittest.TestCase):
    """Live PostgreSQL donation rules tests wrapped in rolled-back transactions."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _cookies_for_seeded_users(self, conn) -> tuple[str, str, int]:
        seed_users(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, username, role FROM users WHERE username = 'donor1';")
            d_uid, d_uname, d_role = cur.fetchone()
            cur.execute("SELECT user_id, username, role FROM users WHERE username = 'admin1';")
            a_uid, a_uname, a_role = cur.fetchone()
        donor_cookie = serializer.dumps(make_session_payload({"user_id": d_uid, "username": d_uname, "role": d_role}))
        admin_cookie = serializer.dumps(make_session_payload({"user_id": a_uid, "username": a_uname, "role": a_role}))
        return donor_cookie, admin_cookie, int(d_uid)

    def test_camp_and_hub_surplus_donations_and_closed_camp_rejection(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            donor_cookie, admin_cookie, donor_uid = self._cookies_for_seeded_users(conn)

            with conn.cursor() as cur:
                # Find one non-perishable active item with no open request at camp 1 (for hub surplus)
                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND perishable = 'No' ORDER BY item_id DESC LIMIT 1;"
                )
                non_perishable_id = int(cur.fetchone()[0])

                # Ensure camp 1 is open and camp 2 is closed for this transaction
                cur.execute(
                    """
                    INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy)
                    VALUES (1, 1, 'open', 50)
                    ON CONFLICT (disaster_id, camp_id) DO UPDATE SET status = 'open';
                    """
                )
                cur.execute(
                    """
                    INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy)
                    VALUES (1, 2, 'closed', 0)
                    ON CONFLICT (disaster_id, camp_id) DO UPDATE SET status = 'closed';
                    """
                )
                cur.execute("SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1 AND status = 'active' ORDER BY hub_id LIMIT 1;")
                active_hub_id = int(cur.fetchone()[0])

            with patch("routers.donors_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)
                client.cookies.set("session_user", donor_cookie)

                # 1. Closed camp rejected (400)
                closed_resp = client.post(
                    "/donations",
                    json={"destination_type": "camp", "camp_id": 2, "items": [{"item_id": non_perishable_id, "qty": 10}]},
                )
                self.assertEqual(closed_resp.status_code, 400)

                # 2. Open camp succeeds (201) with assigned_hub_id=None
                open_resp = client.post(
                    "/donations",
                    json={"destination_type": "camp", "camp_id": 1, "items": [{"item_id": non_perishable_id, "qty": 12}]},
                )
                self.assertEqual(open_resp.status_code, 201)
                open_body = open_resp.json()
                self.assertEqual(open_body["destination_type"], "camp")
                self.assertEqual(open_body["assigned_camp_id"], 1)
                self.assertIsNone(open_body["assigned_hub_id"])
                self.assertEqual(open_body["status"], "pledged")

                # 3. Active hub allows surplus donation (201) with assigned_camp_id=None
                hub_resp = client.post(
                    "/donations",
                    json={"destination_type": "hub", "hub_id": active_hub_id, "items": [{"item_id": non_perishable_id, "qty": 25}]},
                )
                self.assertEqual(hub_resp.status_code, 201)
                hub_body = hub_resp.json()
                self.assertEqual(hub_body["destination_type"], "hub")
                self.assertEqual(hub_body["assigned_hub_id"], active_hub_id)
                self.assertIsNone(hub_body["assigned_camp_id"])

                # 4. Donor history returns own pledges; admin donations sees all (donor gets 403)
                hist_resp = client.get("/donor/history")
                self.assertEqual(hist_resp.status_code, 200)
                hist_ids = {d["donation_id"] for d in hist_resp.json()["donations"]}
                self.assertIn(open_body["donation_id"], hist_ids)
                self.assertIn(hub_body["donation_id"], hist_ids)
                self.assertEqual(client.get("/admin/donations").status_code, 403)

                client.cookies.set("session_user", admin_cookie)
                admin_resp = client.get("/admin/donations")
                self.assertEqual(admin_resp.status_code, 200)
                self.assertGreaterEqual(admin_resp.json()["total_count"], 2)
            conn.rollback()
        finally:
            conn.close()

    def test_perishable_min_days_and_expire_stale_pledges_releases_unmet_need(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            donor_cookie, _admin_cookie, donor_uid = self._cookies_for_seeded_users(conn)

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND perishable = 'Yes' ORDER BY item_id LIMIT 1;"
                )
                yes_row = cur.fetchone()
                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND perishable = 'Semi' ORDER BY item_id LIMIT 1;"
                )
                semi_row = cur.fetchone()
                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND perishable = 'No' ORDER BY item_id LIMIT 1;"
                )
                no_row = cur.fetchone()
                if not yes_row or not semi_row or not no_row:
                    self.skipTest("Catalog missing Yes/Semi/No perishable test items")
                yes_item_id = int(yes_row[0])
                semi_item_id = int(semi_row[0])
                no_item_id = int(no_row[0])

                # Create a clean isolated open camp & request so unmet_qty math is exact
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                district_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO camps (name, district_id, latitude, longitude, capacity)
                    VALUES ('Donor Test Camp', %s, 9.500000, 76.340000, 100)
                    RETURNING camp_id;
                    """,
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (1, %s, 'open', 40);",
                    (camp_id,),
                )
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft)
                    VALUES (1, %s, %s, 'pending', FALSE)
                    RETURNING request_id;
                    """,
                    (camp_id, donor_uid),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status)
                    VALUES (%s, %s, 30, 0, 'approved')
                    RETURNING request_item_id;
                    """,
                    (req_id, no_item_id),
                )
                ri_id = int(cur.fetchone()[0])
                cur.execute("SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1 AND status = 'active' ORDER BY hub_id LIMIT 1;")
                hub_id = int(cur.fetchone()[0])

            with patch("routers.donors_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)
                client.cookies.set("session_user", donor_cookie)

                too_soon = (date.today() + timedelta(days=config.SAFE_PERISHABLE_MIN_DAYS - 1)).isoformat()
                safe_day = (date.today() + timedelta(days=config.SAFE_PERISHABLE_MIN_DAYS)).isoformat()

                # Perishable 'Yes' with expiry < today + SAFE_PERISHABLE_MIN_DAYS -> 422
                r_yes_bad = client.post(
                    "/donations",
                    json={"destination_type": "hub", "hub_id": hub_id, "items": [{"item_id": yes_item_id, "qty": 5, "expiry_date": too_soon}]},
                )
                self.assertEqual(r_yes_bad.status_code, 422)

                # Perishable 'Semi' missing expiry_date -> 422
                r_semi_missing = client.post(
                    "/donations",
                    json={"destination_type": "hub", "hub_id": hub_id, "items": [{"item_id": semi_item_id, "qty": 5}]},
                )
                self.assertEqual(r_semi_missing.status_code, 422)

                # Perishable 'Yes' & 'Semi' with expiry >= today + SAFE_PERISHABLE_MIN_DAYS -> 201
                r_perish_ok = client.post(
                    "/donations",
                    json={
                        "destination_type": "hub",
                        "hub_id": hub_id,
                        "items": [
                            {"item_id": yes_item_id, "qty": 5, "expiry_date": safe_day},
                            {"item_id": semi_item_id, "qty": 4, "expiry_date": safe_day},
                        ],
                    },
                )
                self.assertEqual(r_perish_ok.status_code, 201)

                # Direct camp pledge of 20 units reduces unmet_qty from 30 -> 10
                r_pledge = client.post(
                    "/donations",
                    json={
                        "destination_type": "camp",
                        "camp_id": camp_id,
                        "items": [{"item_id": no_item_id, "qty": 20, "request_item_id": ri_id}],
                    },
                )
                self.assertEqual(r_pledge.status_code, 201)
                pledge_id = r_pledge.json()["donation_id"]

                req_before = client.get("/donor/requirements").json()
                row_before = next(r for r in req_before["camp_requirements"] if r["request_item_id"] == ri_id)
                self.assertEqual(row_before["active_pledged_qty"], 20)
                self.assertEqual(row_before["unmet_qty"], 10)

                # Simulate pledge aging past 24h -> GET /donor/requirements expires it and restores unmet_qty=30
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE donations SET expires_at = now() - interval '1 hour' WHERE donation_id = %s;",
                        (pledge_id,),
                    )

                req_after = client.get("/donor/requirements").json()
                self.assertGreaterEqual(req_after["expired_pledges_updated"], 1)
                row_after = next(r for r in req_after["camp_requirements"] if r["request_item_id"] == ri_id)
                self.assertEqual(row_after["active_pledged_qty"], 0)
                self.assertEqual(row_after["unmet_qty"], 30)

                with conn.cursor() as cur:
                    cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (pledge_id,))
                    self.assertEqual(cur.fetchone()[0], "expired")
            conn.rollback()
        finally:
            conn.close()

    def test_single_destination_check_constraint_at_db_level(self):
        conn = get_conn()
        try:
            seed_users(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM users WHERE username = 'donor1';")
                donor_uid = int(cur.fetchone()[0])
                cur.execute("SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1 AND status = 'active' ORDER BY hub_id LIMIT 1;")
                hub_id = int(cur.fetchone()[0])

                # 1. Mixing assigned_hub_id and assigned_camp_id for destination_type='camp' violates chk_donations_destination
                cur.execute("SAVEPOINT sp_mix;")
                with self.assertRaises(psycopg2.IntegrityError):
                    cur.execute(
                        """
                        INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_hub_id, assigned_camp_id)
                        VALUES (1, %s, 'camp', 'pledged', %s, 1);
                        """,
                        (donor_uid, hub_id),
                    )
                cur.execute("ROLLBACK TO SAVEPOINT sp_mix;")

                # 2. destination_type='hub' with assigned_camp_id set violates chk_donations_destination
                cur.execute("SAVEPOINT sp_hub_camp;")
                with self.assertRaises(psycopg2.IntegrityError):
                    cur.execute(
                        """
                        INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_hub_id, assigned_camp_id)
                        VALUES (1, %s, 'hub', 'pledged', %s, 1);
                        """,
                        (donor_uid, hub_id),
                    )
                cur.execute("ROLLBACK TO SAVEPOINT sp_hub_camp;")
            conn.rollback()
        finally:
            conn.close()

    def test_admin_users_toggle_active_and_inactive_login_401_live(self):
        conn = get_conn()
        try:
            proxy = _RollbackConnProxy(conn)
            seed_users(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT user_id, username, role FROM users WHERE username = 'admin1';")
                a_uid, a_uname, a_role = cur.fetchone()
                cur.execute("SELECT user_id FROM users WHERE username = 'officer1';")
                off_uid = int(cur.fetchone()[0])
                # Ensure admin1 is the only active admin inside this rolled-back tx
                cur.execute("UPDATE users SET active = FALSE WHERE role = 'admin' AND user_id <> %s;", (a_uid,))

            admin_cookie = serializer.dumps(make_session_payload({"user_id": a_uid, "username": a_uname, "role": a_role}))
            with patch("routers.auth_router.get_conn", return_value=proxy), patch("deps.get_conn", return_value=proxy):
                client = TestClient(app)
                client.cookies.set("session_user", admin_cookie)

                # Directory JSON list
                list_resp = client.get("/admin/users?format=json")
                self.assertEqual(list_resp.status_code, 200)
                list_data = list_resp.json()
                for key in ("page", "per_page", "total_count", "total_pages", "users"):
                    self.assertIn(key, list_data)
                for row in list_data["users"]:
                    self.assertNotIn("password_hash", row)

                # Admin cannot deactivate self
                self_resp = client.post(f"/admin/users/{a_uid}/toggle-active")
                self.assertEqual(self_resp.status_code, 400)

                # Deactivating officer1 succeeds and preserves row (no delete)
                off_off = client.post(f"/admin/users/{off_uid}/toggle-active")
                self.assertEqual(off_off.status_code, 200)
                self.assertFalse(off_off.json()["user"]["active"])

                # Inactive user still gets 401 on login
                login_inactive = client.post(
                    "/auth/login",
                    json={"username": "officer1", "password": "test1234"},
                )
                self.assertEqual(login_inactive.status_code, 401)
                self.assertIn("inactive", login_inactive.json()["detail"].lower())

                # Reactivating officer1 restores login 200
                off_on = client.post(f"/admin/users/{off_uid}/toggle-active")
                self.assertEqual(off_on.status_code, 200)
                self.assertTrue(off_on.json()["user"]["active"])

                login_active = client.post(
                    "/auth/login",
                    json={"username": "officer1", "password": "test1234"},
                )
                self.assertEqual(login_active.status_code, 200)
            conn.rollback()
        finally:
            conn.close()


class TestDay5DonorsAdminUIAndUsers(unittest.TestCase):
    """Page-render, pagination, RBAC, and toggle-active safeguard tests for Day 5 UI routes."""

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

    @staticmethod
    def _mock_conn():
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_donor_pages_render_html_and_preserve_json(self, _mock_resolver, mock_get_conn):
        from datetime import datetime, timezone

        client = TestClient(app)

        # 1. GET /donations is donor-only
        self.assertEqual(client.get("/donations").status_code, 401)
        for bad_cookie in (self.admin_cookie, self.officer_cookie, self.hub_cookie):
            client.cookies.set("session_user", bad_cookie)
            self.assertEqual(client.get("/donations").status_code, 403)
        mock_get_conn.assert_not_called()

        client.cookies.set("session_user", self.donor_cookie)

        # 2. donor_requirements.html render
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active"},
        ]
        mock_cur.fetchall.side_effect = [
            [
                {
                    "request_id": 10,
                    "request_item_id": 100,
                    "camp_id": 1,
                    "camp_name": "Model HS Camp",
                    "district": "Alappuzha",
                    "occupancy": 120,
                    "escalated": True,
                    "priority_rank": 1,
                    "priority_score": 88.5,
                    "item_id": 1,
                    "item_code": "F-RICE",
                    "item_name": "Rice",
                    "unit": "kg",
                    "perishable": "No",
                    "qty_requested": 100,
                    "qty_allocated": 20,
                    "active_pledged_qty": 10,
                    "unmet_qty": 70,
                }
            ],
            [
                {
                    "hub_id": 1,
                    "disaster_id": 1,
                    "office_id": 1,
                    "hub_name": "Alappuzha Collectorate",
                    "office_type": "Collectorate",
                    "district": "Alappuzha",
                    "assigned_camps_count": 4,
                    "total_stock_units": 500,
                    "total_assigned_need": 120,
                    "surplus_allowed": True,
                }
            ],
            [{"district_id": 1, "name": "Alappuzha"}],
        ]
        req_html = client.get("/donor/requirements", headers={"Accept": "text/html"})
        self.assertEqual(req_html.status_code, 200)
        self.assertIn("text/html", req_html.headers.get("content-type", ""))
        self.assertIn("Model HS Camp", req_html.text)
        self.assertIn("Pledge to This Camp", req_html.text)
        self.assertIn("/donor/history", req_html.text)

        # 3. donor_form.html render (GET /donations)
        mock_conn.reset_mock()
        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active"},
        ]
        mock_cur.fetchall.side_effect = [
            [{"camp_id": 1, "camp_name": "Model HS Camp", "district": "Alappuzha", "occupancy": 120, "capacity": 200}],
            [{"hub_id": 1, "hub_name": "Alappuzha Collectorate", "office_type": "Collectorate", "district": "Alappuzha"}],
            [{"item_id": 2, "item_code": "F-MILK", "name": "Fresh Milk", "unit": "L", "item_type": "Consumable", "perishable": "Yes", "group_name": "Food"}],
            [],
        ]
        form_html = client.get("/donations", headers={"Accept": "text/html"})
        self.assertEqual(form_html.status_code, 200)
        self.assertIn("text/html", form_html.headers.get("content-type", ""))
        self.assertIn("destination_type", form_html.text)
        self.assertIn("Direct to Open Camp", form_html.text)
        self.assertIn("Active Disaster Hub", form_html.text)
        self.assertIn(f"SAFE_MIN_DAYS = {config.SAFE_PERISHABLE_MIN_DAYS}", form_html.text)
        self.assertNotIn("acceptance_rule", form_html.text)

        # 4. donor_history.html render (GET /donor/history)
        mock_conn.reset_mock()
        mock_cur.fetchone.side_effect = [
            (1,),
            {"total": 1},
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active"},
        ]
        mock_cur.fetchall.side_effect = [
            [
                {
                    "donation_id": 55,
                    "disaster_id": 1,
                    "donor_id": 4,
                    "destination_type": "camp",
                    "status": "pledged",
                    "assigned_camp_id": 1,
                    "camp_name": "Model HS Camp",
                    "assigned_hub_id": None,
                    "hub_name": None,
                    "expires_at": datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc),
                    "created_at": datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc),
                    "received_at": None,
                    "hours_left": 18.5,
                }
            ],
            [
                {
                    "donation_item_id": 1,
                    "donation_id": 55,
                    "item_id": 1,
                    "request_item_id": None,
                    "qty": 15,
                    "expiry_date": None,
                    "item_name": "Rice",
                    "unit": "kg",
                    "perishable": "No",
                }
            ],
        ]
        hist_html = client.get("/donor/history", headers={"Accept": "text/html"})
        self.assertEqual(hist_html.status_code, 200)
        self.assertIn("text/html", hist_html.headers.get("content-type", ""))
        self.assertIn("Pledge #55", hist_html.text)
        self.assertIn("18.5h left", hist_html.text)
        self.assertIn("Expired / Cancelled", hist_html.text)

    @patch("routers.donors_router.get_conn")
    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_admin_pages_render_html_and_enforce_rbac(self, _mock_resolver, mock_auth_conn, mock_donor_conn):
        from datetime import datetime, timezone

        client = TestClient(app)

        # Non-admin roles get 403 on all admin pages
        for bad_cookie in (self.officer_cookie, self.hub_cookie, self.donor_cookie):
            client.cookies.set("session_user", bad_cookie)
            self.assertEqual(client.get("/admin/disasters").status_code, 403)
            self.assertEqual(client.get("/admin/users").status_code, 403)
            self.assertEqual(client.get("/admin/donations").status_code, 403)
            self.assertEqual(client.post("/admin/users/2/toggle-active").status_code, 403)

        client.cookies.set("session_user", self.admin_cookie)

        # 1. admin_disasters.html
        a_conn, a_cur = self._mock_conn()
        mock_auth_conn.return_value = a_conn
        a_cur.fetchone.side_effect = [
            {"total": 1},
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active", "started_at": datetime(2026, 12, 10, tzinfo=timezone.utc), "ended_at": None},
        ]
        a_cur.fetchall.side_effect = [
            [{"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active", "started_at": datetime(2026, 12, 10, tzinfo=timezone.utc), "ended_at": None}],
            [], [], [], [], [], [], [],
        ]
        dis_html = client.get("/admin/disasters", headers={"Accept": "text/html"})
        self.assertEqual(dis_html.status_code, 200)
        self.assertIn("text/html", dis_html.headers.get("content-type", ""))
        self.assertIn("Kerala Flood Relief 2026", dis_html.text)
        self.assertIn("Camp -&gt; Hub Links", dis_html.text)

        # ?format=json keeps JSON response with pagination
        a_conn.reset_mock()
        a_cur.fetchone.side_effect = [
            {"total": 1},
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active", "started_at": datetime(2026, 12, 10, tzinfo=timezone.utc), "ended_at": None},
        ]
        a_cur.fetchall.side_effect = [
            [{"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active", "started_at": datetime(2026, 12, 10, tzinfo=timezone.utc), "ended_at": None}],
        ]
        dis_json = client.get("/admin/disasters?format=json", headers={"Accept": "text/html"})
        self.assertEqual(dis_json.status_code, 200)
        self.assertEqual(dis_json.json()["active_disaster_id"], 1)
        self.assertEqual(dis_json.json()["total_pages"], 1)

        # 2. admin_users.html
        a_conn.reset_mock()
        a_cur.fetchone.side_effect = [
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active"},
            {"total": 1},
        ]
        a_cur.fetchall.side_effect = [
            [
                {
                    "user_id": 2,
                    "username": "officer1",
                    "full_name": "Officer One",
                    "role": "camp_officer",
                    "district_id": 1,
                    "district": "Alappuzha",
                    "active": True,
                    "created_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
                    "assigned_camp_id": 1,
                    "assigned_camp_name": "Model HS",
                    "assigned_hub_id": None,
                    "assigned_hub_name": None,
                    "has_pending_otp": False,
                }
            ],
            [{"district_id": 1, "name": "Alappuzha"}],
        ]
        usr_html = client.get("/admin/users", headers={"Accept": "text/html"})
        self.assertEqual(usr_html.status_code, 200)
        self.assertIn("text/html", usr_html.headers.get("content-type", ""))
        self.assertIn("Officer One", usr_html.text)
        self.assertIn("Camp #1 — Model HS", usr_html.text)
        self.assertNotIn("password_hash", usr_html.text)

        # 3. admin_donations.html
        d_conn, d_cur = self._mock_conn()
        mock_donor_conn.return_value = d_conn
        d_cur.fetchone.side_effect = [
            (1,),
            {"total": 1},
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "disaster_type": "flood", "status": "active"},
        ]
        d_cur.fetchall.side_effect = [
            [
                {
                    "donation_id": 77,
                    "disaster_id": 1,
                    "donor_id": 4,
                    "donor_username": "donor1",
                    "donor_name": "Donor One",
                    "destination_type": "hub",
                    "status": "pledged",
                    "assigned_camp_id": None,
                    "camp_name": None,
                    "assigned_hub_id": 1,
                    "hub_name": "Alappuzha Collectorate",
                    "expires_at": datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc),
                    "created_at": datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc),
                    "received_at": None,
                    "received_by": None,
                }
            ],
            [
                {
                    "donation_item_id": 2,
                    "donation_id": 77,
                    "item_id": 1,
                    "request_item_id": None,
                    "qty": 30,
                    "expiry_date": None,
                    "item_name": "Rice",
                    "unit": "kg",
                    "perishable": "No",
                }
            ],
        ]
        don_html = client.get("/admin/donations", headers={"Accept": "text/html"})
        self.assertEqual(don_html.status_code, 200)
        self.assertIn("text/html", don_html.headers.get("content-type", ""))
        self.assertIn("Expire Stale Pledges Now", don_html.text)
        self.assertIn("Alappuzha Collectorate", don_html.text)

    @patch("routers.donors_router.get_conn")
    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_pagination_shape_and_toggle_active_unit_safeguards(
        self, _mock_resolver, mock_auth_conn, mock_donor_conn
    ):
        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)

        # Invalid tab/status rejected cleanly with 422 (never touching SQL)
        self.assertEqual(client.get("/donor/requirements?tab=badtab").status_code, 422)
        self.assertEqual(client.get("/donor/history?tab=badstatus").status_code, 422)
        mock_donor_conn.assert_not_called()

        # /donor/requirements?tab=hubs returns pagination keys at top level
        d_conn, d_cur = self._mock_conn()
        mock_donor_conn.return_value = d_conn
        d_cur.fetchone.return_value = (1,)
        d_cur.fetchall.side_effect = [
            [{"camp_id": 1, "unmet_qty": 10}],
            [{"hub_id": 1}, {"hub_id": 2}],
        ]
        hubs_page = client.get("/donor/requirements?tab=hubs&page=2&per_page=1")
        self.assertEqual(hubs_page.status_code, 200)
        body = hubs_page.json()
        self.assertEqual(body["total_count"], 2)
        self.assertEqual(body["total_pages"], 2)
        self.assertEqual(body["page"], 2)
        self.assertEqual(body["per_page"], 1)
        self.assertEqual(len(body["active_hubs"]), 1)
        self.assertEqual(body["active_hubs"][0]["hub_id"], 2)

        # Admin toggle-active safeguards (self -> 400, unknown -> 404, last admin -> 409)
        client.cookies.set("session_user", self.admin_cookie)
        self.assertEqual(client.post("/admin/users/1/toggle-active").status_code, 400)
        mock_auth_conn.assert_not_called()

        a_conn, a_cur = self._mock_conn()
        mock_auth_conn.return_value = a_conn
        a_cur.fetchone.return_value = None
        self.assertEqual(client.post("/admin/users/999/toggle-active").status_code, 404)

        a_conn.reset_mock()
        a_cur.fetchone.return_value = {
            "user_id": 10,
            "username": "other_admin",
            "full_name": "Other Admin",
            "role": "admin",
            "district_id": None,
            "active": True,
        }
        a_cur.fetchall.return_value = [{"user_id": 10}]  # last active admin
        last_adm_resp = client.post("/admin/users/10/toggle-active")
        self.assertEqual(last_adm_resp.status_code, 409)
        self.assertIn("last active admin", last_adm_resp.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main()
