"""
test_session_expiry_forms.py (Owner: Member A)
==============================================
Tests missing, tampered, and expired `session_user` cookies across
state-changing POST routes for both:
  (a) HTML form POSTs (Accept: text/html)
  (b) JSON/API POSTs (Accept: application/json / Content-Type: application/json)

Verifies current auth-failure behavior, confirms no database connection/write
occurs, and confirms no HTTP 500 is raised. Does not touch the real database.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from deps import make_session_payload, serializer
from main import app


# State-changing POST routes requiring authentication:
# (path, minimal form data dict, minimal json body dict)
POST_ROUTES = [
    ("/requests", {"camp_id": "1", "comment": "test"}, {"camp_id": 1, "items": []}),
    ("/requests/unlisted", {"item_name": "Rope", "unit": "m", "qty": "5"}, {"item_name": "Rope", "unit": "m", "qty": 5}),
    ("/requests/1/confirm-draft", {}, {}),
    ("/requests/1/escalate", {}, {}),
    ("/requests/1/cancel", {}, {}),
    ("/camps/1/update", {"occupancy": "10"}, {"occupancy": 10}),
    ("/camps/1/block-hub", {"hub_id": "1"}, {"hub_id": 1}),
    ("/camps/1/unblock-hub", {"hub_id": "1"}, {"hub_id": 1}),
    ("/camps/1/donations/1/receive", {}, {}),
    ("/donations", {"destination_type": "hub"}, {"destination_type": "hub", "items": []}),
    ("/transfers/suggest", {}, {}),
    ("/transfers/1/approve", {}, {}),
    ("/transfers/1/dispatch", {}, {}),
    ("/transfers/1/confirm", {}, {}),
    ("/transfers/1/cancel", {}, {}),
    ("/items", {"item_code": "ZZ99", "name": "Test", "group_code": "FW", "unit": "kg"}, {"item_code": "ZZ99"}),
    ("/stock/adjust", {"hub_id": "1", "item_id": "1", "change_qty": "1"}, {"hub_id": 1, "item_id": 1, "change_qty": 1}),
    ("/offices", {"name": "Test Office", "district": "Alappuzha", "latitude": "9.5", "longitude": "76.3"}, {"name": "Test Office"}),
    ("/hubs/activate", {"office_id": "1"}, {"office_id": 1}),
    ("/hubs", {"name": "Test Hub", "district": "Alappuzha", "latitude": "9.5", "longitude": "76.3"}, {"name": "Test Hub"}),
    ("/allocation/run", {}, {}),
    ("/allocation/verify-qr", {"qr_token": "dummy"}, {"qr_token": "dummy"}),
    ("/automation/run-now", {}, {}),
]


def _make_expired_cookie() -> str:
    """Create a cookie signed with real SECRET_KEY & salt='session', but past max_age."""
    old_ts = time.time() - (config.SESSION_MAX_AGE_SECONDS + 3600)
    with patch("time.time", return_value=old_ts):
        return serializer.dumps(
            make_session_payload(
                {"user_id": 2, "username": "officer1", "role": "camp_officer"}
            )
        )


def _make_tampered_cookie() -> str:
    """Create a validly formatted session cookie with an invalid signature."""
    valid = serializer.dumps(
        make_session_payload(
            {"user_id": 2, "username": "officer1", "role": "camp_officer"}
        )
    )
    payload_part, sig_part = valid.rsplit(".", 1)
    flipped = ("A" if sig_part[0] != "A" else "B") + sig_part[1:]
    return f"{payload_part}.{flipped}"


class TestSessionExpiryOnPostRoutes(unittest.TestCase):
    """Verify missing, tampered, and expired cookies fail closed with no DB writes."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.client = TestClient(app, raise_server_exceptions=False)
        self.bad_cookies = {
            "missing": None,
            "tampered": _make_tampered_cookie(),
            "expired": _make_expired_cookie(),
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_get_current_user_rejects_expired_and_tampered_without_db(self):
        with (
            patch("database.get_conn", side_effect=AssertionError("DB must not be called")),
            patch.object(deps, "_resolve_user_from_db", side_effect=AssertionError("DB resolver must not be called")),
        ):
            for label, cookie_val in self.bad_cookies.items():
                with self.subTest(cookie=label):
                    self.client.cookies.clear()
                    if cookie_val is not None:
                        self.client.cookies.set("session_user", cookie_val)
                    # Check through /auth/me (JSON)
                    resp = self.client.get("/auth/me", headers={"Accept": "application/json"})
                    self.assertEqual(resp.status_code, 401)
                    self.assertEqual(resp.json().get("detail"), "Authentication required")

    def test_html_form_posts_redirect_303_to_login_without_db_writes(self):
        with (
            patch("database.get_conn", side_effect=AssertionError("DB must not be called")),
            patch.object(deps, "_resolve_user_from_db", side_effect=AssertionError("DB resolver must not be called")),
            patch("routers.auth_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.requests_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.camps_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.donors_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.hubs_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.stock_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.allocation_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.automation_router.run_daily_draft_job", side_effect=AssertionError("Job must not run")),
        ):
            for path, form_data, _json_data in POST_ROUTES:
                for label, cookie_val in self.bad_cookies.items():
                    with self.subTest(mode="html_form", path=path, cookie=label):
                        self.client.cookies.clear()
                        if cookie_val is not None:
                            self.client.cookies.set("session_user", cookie_val)
                        resp = self.client.post(
                            path,
                            data=form_data,
                            headers={"Accept": "text/html,application/xhtml+xml"},
                            follow_redirects=False,
                        )
                        self.assertNotEqual(resp.status_code, 500, f"Unexpected 500 on POST {path} ({label})")
                        self.assertEqual(
                            resp.status_code,
                            303,
                            f"Expected 303 on HTML POST {path} ({label}), got {resp.status_code}: {resp.text[:200]}",
                        )
                        expected_loc = f"/login?next={quote(path, safe='/')}&expired=1"
                        self.assertEqual(resp.headers.get("location"), expected_loc)

    def test_json_api_posts_return_401_without_db_writes(self):
        with (
            patch("database.get_conn", side_effect=AssertionError("DB must not be called")),
            patch.object(deps, "_resolve_user_from_db", side_effect=AssertionError("DB resolver must not be called")),
            patch("routers.auth_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.requests_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.camps_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.donors_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.hubs_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.stock_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.allocation_router.get_conn", side_effect=AssertionError("DB must not be called")),
            patch("routers.automation_router.run_daily_draft_job", side_effect=AssertionError("Job must not run")),
        ):
            for path, _form_data, json_data in POST_ROUTES:
                for label, cookie_val in self.bad_cookies.items():
                    with self.subTest(mode="json_api", path=path, cookie=label):
                        self.client.cookies.clear()
                        if cookie_val is not None:
                            self.client.cookies.set("session_user", cookie_val)
                        resp = self.client.post(
                            path,
                            json=json_data,
                            headers={"Accept": "application/json"},
                            follow_redirects=False,
                        )
                        self.assertNotEqual(resp.status_code, 500, f"Unexpected 500 on JSON POST {path} ({label})")
                        self.assertEqual(
                            resp.status_code,
                            401,
                            f"Expected 401 on JSON POST {path} ({label}), got {resp.status_code}: {resp.text[:200]}",
                        )
                        self.assertEqual(resp.json().get("detail"), "Authentication required")


if __name__ == "__main__":
    unittest.main()
