"""
test_ui_donor_polish.py
=======================
Mocked UI and safety tests for Day 16 donor & OTP UX polish:
- Live MM:SS OTP expiry countdowns on register_donor.html and accept_invite.html
- No OTP or hash leaked in server-rendered HTML or template logging
- Perishable min-date attribute & helper copy on donor_form.html
- 24-hour pledge window banner, 375px break-words hub card, and >=44px tap targets on donor_requirements.html
- >=44px Close/Activate buttons on admin_disasters.html
- Mocked expire_stale_pledges() invocation before /donor/requirements
"""

import os
import sys
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from deps import make_session_payload, serializer
from main import app
from routers.donors_router import expire_stale_pledges


def _mock_user_resolver(user_id: int):
    users = {
        1: {
            "user_id": 1,
            "username": "admin1",
            "full_name": "Admin User",
            "role": "admin",
            "district_id": 1,
            "active": True,
            "camp_id": None,
            "hub_id": None,
        },
        2: {
            "user_id": 2,
            "username": "donor1",
            "full_name": "Test Donor",
            "role": "donor",
            "district_id": 1,
            "active": True,
            "camp_id": None,
            "hub_id": None,
        },
    }
    return users.get(int(user_id))


class TestUIDonorAndOTPPolish(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.admin_cookie = serializer.dumps(
            make_session_payload({"user_id": 1, "username": "admin1", "role": "admin"})
        )
        self.donor_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "donor1", "role": "donor"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.auth_router.get_conn")
    def test_register_donor_countdown_and_no_otp_in_html(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchall.return_value = [{"district_id": 1, "name": "Alappuzha"}]

        client = TestClient(app)
        resp = client.get("/auth/register-donor")
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        self.assertIn('id="otp-countdown"', html)
        self.assertIn("Expires in about", html)
        self.assertIn("This code has expired. Please register again with a new username.", html)
        self.assertNotIn("verifyBtn.disabled = true", html.split("remainingSec <= 0")[1].split("}")[0])
        # No OTP value or hash rendered in server HTML
        self.assertNotIn("otp_hash", html)
        self.assertNotIn("Demo mode: your code is 1", html)

    def test_accept_invite_countdown_and_no_otp_in_html(self):
        client = TestClient(app)
        resp = client.get("/auth/accept-invite")
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        self.assertIn('id="invite-otp-countdown"', html)
        self.assertIn("Expires in about", html)
        self.assertIn("This code has expired. Ask your administrator to send a new invite.", html)
        self.assertNotIn("submitBtn.disabled = true", html.split("remainingSec <= 0")[1].split("}")[0])
        self.assertNotIn("otp_hash", html)

    def test_templates_do_not_console_log_otp(self):
        for fname in ("register_donor.html", "accept_invite.html"):
            path = os.path.join(PROJECT_ROOT, "templates", fname)
            with open(path, "r", encoding="utf-8") as fh:
                content = fh.read().lower()
            self.assertNotIn("console.log", content, f"{fname} must not console.log")

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver)
    def test_donor_form_perishable_min_date_and_copy(self, _mock_resolver, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "status": "active"},
        ]
        mock_cur.fetchall.side_effect = [
            [{"camp_id": 1490, "camp_name": "Purakkad Camp", "district": "Alappuzha", "occupancy": 100, "capacity": 500}],
            [{"hub_id": 1, "hub_name": "Alappuzha Hub", "district": "Alappuzha", "office_type": "district"}],
            [{"item_id": 10, "item_code": "MF02", "name": "Milk", "unit": "L", "perishable": "Yes", "group_name": "Food"}],
            [],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.get("/donations", headers={"Accept": "text/html"})
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        expected_min_date = (date.today() + timedelta(days=config.SAFE_PERISHABLE_MIN_DAYS)).isoformat()
        self.assertIn(expected_min_date, html)
        self.assertIn('min="${MIN_EXPIRY_DATE}"', html)
        self.assertIn(f"at least {config.SAFE_PERISHABLE_MIN_DAYS} days from today", html)
        self.assertIn("24-Hour Pledge Window:", html)

    @patch("routers.donors_router.expire_stale_pledges", return_value=1)
    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver)
    def test_donor_requirements_banner_break_words_and_44px_targets(
        self, _mock_resolver, mock_get_conn, mock_expire
    ):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn

        camp_row = {
            "request_id": 1,
            "request_item_id": 11,
            "camp_id": 1490,
            "camp_name": "Purakkad Camp",
            "district": "Alappuzha",
            "occupancy": 200,
            "escalated": True,
            "priority_rank": 1,
            "priority_score": 90.0,
            "item_id": 10,
            "item_code": "FW01",
            "item_name": "Drinking Water",
            "unit": "L",
            "perishable": "No",
            "qty_requested": 100,
            "qty_allocated": 20,
            "active_pledged_qty": 10,
            "unmet_qty": 70,
        }
        hub_row = {
            "hub_id": 1,
            "hub_name": "VeryLongDistrictReliefHubWithoutBreaks",
            "district": "Alappuzha",
            "office_type": "district",
            "assigned_camps_count": 2,
            "total_stock_units": 300,
            "total_assigned_need": 70,
            "surplus_allowed": True,
        }
        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "status": "active"},
        ]
        mock_cur.fetchall.side_effect = [
            [camp_row],
            [hub_row],
            [{"district_id": 1, "name": "Alappuzha"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp_camps = client.get("/donor/requirements?tab=camps", headers={"Accept": "text/html"})
        self.assertEqual(resp_camps.status_code, 200)
        self.assertIn('id="pledge-window-banner"', resp_camps.text)
        self.assertIn("24-Hour Pledge Window:", resp_camps.text)
        self.assertIn("min-h-[44px]", resp_camps.text)
        self.assertNotIn("min-h-[40px]", resp_camps.text)
        mock_expire.assert_called_once_with(mock_cur, 1)

        mock_cur.fetchone.side_effect = [
            (1,),
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "status": "active"},
        ]
        mock_cur.fetchall.side_effect = [
            [camp_row],
            [hub_row],
            [{"district_id": 1, "name": "Alappuzha"}],
        ]
        resp_hubs = client.get("/donor/requirements?tab=hubs", headers={"Accept": "text/html"})
        self.assertEqual(resp_hubs.status_code, 200)
        self.assertIn("break-words", resp_hubs.text)
        self.assertIn("min-w-0", resp_hubs.text)
        self.assertNotIn("min-h-[40px]", resp_hubs.text)

    @patch("routers.auth_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver)
    def test_admin_disasters_44px_buttons(self, _mock_resolver, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"total": 2},
            {"disaster_id": 1, "name": "Kerala Flood Relief 2026", "status": "active"},
        ]
        mock_cur.fetchall.return_value = [
            {
                "disaster_id": 1,
                "name": "Kerala Flood Relief 2026",
                "disaster_type": "flood",
                "status": "active",
                "started_at": datetime(2026, 12, 28, 9, 0),
                "ended_at": None,
            },
            {
                "disaster_id": 2,
                "name": "Standby Relief",
                "disaster_type": "cyclone",
                "status": "closed",
                "started_at": None,
                "ended_at": None,
            },
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        resp = client.get("/admin/disasters?tab=disasters", headers={"Accept": "text/html"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("min-h-[44px]", resp.text)
        self.assertNotIn("min-h-[40px]", resp.text)

    @patch("routers.donors_router.expire_stale_pledges", return_value=2)
    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver)
    def test_expired_pledge_path_with_mocks(self, _mock_resolver, mock_get_conn, mock_expire):
        mock_cur_unit = MagicMock()
        mock_cur_unit.rowcount = 2
        self.assertEqual(expire_stale_pledges(mock_cur_unit, 1), 2)
        sql, params = mock_cur_unit.execute.call_args[0]
        self.assertIn("SET status = 'expired'", sql)
        self.assertIn("expires_at <= now()", sql)
        self.assertEqual(params[0], 1)

        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = (1,)
        mock_cur.fetchall.side_effect = [
            [{"camp_id": 1490, "camp_name": "Purakkad Camp", "unmet_qty": 30, "active_pledged_qty": 0}],
            [],
        ]
        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.get("/donor/requirements")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["expired_pledges_updated"], 2)
        self.assertEqual(data["camp_requirements"][0]["unmet_qty"], 30)
        mock_expire.assert_called_once_with(mock_cur, 1)


if __name__ == "__main__":
    unittest.main()
