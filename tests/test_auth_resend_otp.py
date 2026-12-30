"""
test_auth_resend_otp.py
=======================
All-mocked tests for POST /auth/resend-otp and register_donor.html Resend code UI:
- Success invalidates old tokens and issues a new hash-only OTP in the same transaction
- Old code no longer verifies after a resend
- 60s cooldown returns 429 with retry_after_seconds + Retry-After header
- 6th code in 1 hour returns 429
- Unknown user, already-active user, and user with no pending donor_register token return identical generic 200
- Demo mode returns otp only when SMTP_HOST is empty; SMTP mode never returns otp
- Rollback on _issue_otp_token / SMTP failure keeps previous code unconsumed
- OTP never appears in server-rendered HTML or log output
- Tampered/expired session_user cookie is ignored because the route is public
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from main import app
from seed.seed_users import hash_password


class TestAuthResendOTP(unittest.TestCase):
    def setUp(self):
        self.orig_smtp_host = config.SMTP_HOST
        config.SMTP_HOST = ""

    def tearDown(self):
        config.SMTP_HOST = self.orig_smtp_host

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.auth_router.get_conn")
    def test_resend_success_invalidates_old_and_issues_new_in_demo_mode(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 42, "username": "pending_donor", "role": "donor", "active": False},
            {"target_email": "donor@example.com"},
            {"count_1h": 1, "cooldown_remaining": -5.0},
            {"otp_id": 99, "expires_at": "2026-12-30T11:00:00Z"},
        ]

        client = TestClient(app)
        resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["message"], "If this registration is pending, a new code has been sent.")
        self.assertEqual(data["expires_in_minutes"], config.OTP_EXPIRY_MINUTES)
        self.assertRegex(str(data["otp"]), r"^\d{6}$")

        executed_sql = "\n".join(call[0][0] for call in mock_cur.execute.call_args_list)
        self.assertIn("FOR UPDATE", executed_sql)
        self.assertIn("UPDATE otp_tokens", executed_sql)
        self.assertIn("SET consumed_at = now()", executed_sql)
        self.assertIn("INSERT INTO otp_tokens", executed_sql)
        mock_conn.commit.assert_called_once()

    @patch("routers.auth_router.get_conn")
    def test_old_code_no_longer_verifies_after_resend(self, mock_get_conn):
        tokens = [
            {
                "otp_id": 1,
                "user_id": 42,
                "purpose": "donor_register",
                "target_email": "donor@example.com",
                "otp_hash": hash_password("111111"),
                "attempts": 0,
                "consumed_at": None,
                "is_expired": False,
            }
        ]

        def make_fake_conn():
            conn = MagicMock()
            cur = MagicMock()
            conn.cursor.return_value.__enter__.return_value = cur
            state = {"last_result": None}

            def fake_execute(sql, params=None):
                norm = " ".join(sql.split())
                if "FROM users WHERE username" in norm:
                    state["last_result"] = {
                        "user_id": 42,
                        "username": "pending_donor",
                        "full_name": "Pending Donor",
                        "role": "donor",
                        "district_id": 1,
                        "active": False,
                    }
                elif "SELECT target_email FROM otp_tokens" in norm:
                    state["last_result"] = {"target_email": tokens[-1]["target_email"]}
                elif "COUNT(*) FILTER" in norm:
                    state["last_result"] = {"count_1h": len(tokens), "cooldown_remaining": -10.0}
                elif "UPDATE otp_tokens SET consumed_at = now() WHERE user_id" in norm:
                    for t in tokens:
                        if t["consumed_at"] is None:
                            t["consumed_at"] = "now"
                    state["last_result"] = None
                elif "INSERT INTO otp_tokens" in norm:
                    new_id = len(tokens) + 1
                    tokens.append(
                        {
                            "otp_id": new_id,
                            "user_id": params[0],
                            "purpose": params[1],
                            "target_email": params[2],
                            "otp_hash": params[3],
                            "attempts": 0,
                            "consumed_at": None,
                            "is_expired": False,
                        }
                    )
                    state["last_result"] = {"otp_id": new_id, "expires_at": "2026-12-30T11:00:00Z"}
                elif "SELECT otp_id, purpose, otp_hash" in norm:
                    active = [t for t in tokens if t["consumed_at"] is None]
                    state["last_result"] = active[-1] if active else None
                elif "UPDATE otp_tokens SET attempts = attempts + 1" in norm:
                    for t in tokens:
                        if t["otp_id"] == params[0]:
                            t["attempts"] += 1
                    state["last_result"] = None
                elif "UPDATE otp_tokens SET consumed_at = now(), attempts = attempts + 1" in norm:
                    for t in tokens:
                        if t["otp_id"] == params[0]:
                            t["consumed_at"] = "now"
                            t["attempts"] += 1
                    state["last_result"] = None
                elif "UPDATE users SET active = TRUE" in norm:
                    state["last_result"] = {
                        "user_id": 42,
                        "username": "pending_donor",
                        "full_name": "Pending Donor",
                        "role": "donor",
                        "district_id": 1,
                        "active": True,
                    }

            cur.execute.side_effect = fake_execute
            cur.fetchone.side_effect = lambda: state["last_result"]
            return conn

        mock_get_conn.side_effect = lambda: make_fake_conn()

        client = TestClient(app)
        resend_resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resend_resp.status_code, 200)
        new_otp = resend_resp.json()["otp"]

        # Old code fails
        old_verify = client.post(
            "/auth/verify-otp",
            json={"username": "pending_donor", "otp_code": "111111", "purpose": "donor_register"},
        )
        self.assertEqual(old_verify.status_code, 400)
        self.assertIn("Invalid OTP", old_verify.json()["detail"])

        # New code succeeds
        new_verify = client.post(
            "/auth/verify-otp",
            json={"username": "pending_donor", "otp_code": new_otp, "purpose": "donor_register"},
        )
        self.assertEqual(new_verify.status_code, 200)

    @patch("routers.auth_router.get_conn")
    def test_resend_inside_60s_cooldown_returns_429_with_retry_after(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 42, "username": "pending_donor", "role": "donor", "active": False},
            {"target_email": "donor@example.com"},
            {"count_1h": 1, "cooldown_remaining": 41.2},
        ]

        client = TestClient(app)
        resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.json()["retry_after_seconds"], 42)
        self.assertEqual(resp.headers.get("retry-after"), "42")
        mock_conn.rollback.assert_called_once()
        mock_conn.commit.assert_not_called()

    @patch("routers.auth_router.get_conn")
    def test_resend_sixth_code_in_hour_returns_429(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 42, "username": "pending_donor", "role": "donor", "active": False},
            {"target_email": "donor@example.com"},
            {"count_1h": 5, "cooldown_remaining": -120.0},
        ]

        client = TestClient(app)
        resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.headers.get("retry-after"), "3600")
        mock_conn.rollback.assert_called_once()
        mock_conn.commit.assert_not_called()

    @patch("routers.auth_router.get_conn")
    def test_no_username_enumeration_for_unknown_active_or_non_pending(self, mock_get_conn):
        expected = {
            "status": "ok",
            "message": "If this registration is pending, a new code has been sent.",
            "expires_in_minutes": config.OTP_EXPIRY_MINUTES,
        }
        client = TestClient(app)

        # 1) Unknown user
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [None]
        r1 = client.post("/auth/resend-otp", json={"username": "nobody_here"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json(), expected)
        self.assertNotIn("otp", r1.json())
        mock_conn.commit.assert_not_called()

        # 2) Already active donor
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 5, "username": "active_donor", "role": "donor", "active": True},
        ]
        r2 = client.post("/auth/resend-otp", json={"username": "active_donor"})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json(), expected)
        self.assertNotIn("otp", r2.json())
        mock_conn.commit.assert_not_called()

        # 3) Inactive user without pending donor_register token (e.g. invited official)
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 6, "username": "invited_off", "role": "camp_officer", "active": False},
        ]
        r3 = client.post("/auth/resend-otp", json={"username": "invited_off"})
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json(), expected)
        self.assertNotIn("otp", r3.json())

        # 4) Inactive donor with no donor_register token
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 7, "username": "donor_no_tok", "role": "donor", "active": False},
            None,
        ]
        r4 = client.post("/auth/resend-otp", json={"username": "donor_no_tok"})
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(r4.json(), expected)
        self.assertNotIn("otp", r4.json())

    @patch("routers.auth_router._send_otp_via_smtp")
    @patch("routers.auth_router.get_conn")
    def test_smtp_mode_never_returns_otp_in_response(self, mock_get_conn, mock_send_smtp):
        config.SMTP_HOST = "smtp.example.com"
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 42, "username": "pending_donor", "role": "donor", "active": False},
            {"target_email": "donor@example.com"},
            {"count_1h": 1, "cooldown_remaining": -5.0},
            {"otp_id": 100, "expires_at": "2026-12-30T11:00:00Z"},
        ]

        client = TestClient(app)
        resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("otp", resp.json())
        mock_send_smtp.assert_called_once()
        mock_conn.commit.assert_called_once()

    @patch("routers.auth_router._send_otp_via_smtp")
    @patch("routers.auth_router.get_conn")
    def test_issue_otp_failure_rolls_back_so_previous_code_remains_unconsumed(
        self, mock_get_conn, mock_send_smtp
    ):
        import smtplib

        config.SMTP_HOST = "smtp.example.com"
        mock_send_smtp.side_effect = smtplib.SMTPException("SMTP down")
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"user_id": 42, "username": "pending_donor", "role": "donor", "active": False},
            {"target_email": "donor@example.com"},
            {"count_1h": 1, "cooldown_remaining": -5.0},
            {"otp_id": 101, "expires_at": "2026-12-30T11:00:00Z"},
        ]

        client = TestClient(app)
        resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resp.status_code, 502)
        self.assertIn("SMTP", resp.json()["detail"])
        mock_conn.rollback.assert_called_once()
        mock_conn.commit.assert_not_called()

    @patch("routers.auth_router.get_conn")
    def test_no_otp_in_server_html_or_logs_and_resend_button_present(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchall.return_value = [{"district_id": 1, "name": "Alappuzha"}]

        client = TestClient(app)
        page = client.get("/auth/register-donor")
        self.assertEqual(page.status_code, 200)
        self.assertIn('id="resend-otp-btn"', page.text)
        self.assertIn("Resend code", page.text)
        self.assertIn("min-h-[44px]", page.text)
        self.assertIn("or use Resend code", page.text)
        self.assertNotIn("otp_hash", page.text)

        mock_cur.fetchone.side_effect = [
            {"user_id": 42, "username": "pending_donor", "role": "donor", "active": False},
            {"target_email": "donor@example.com"},
            {"count_1h": 1, "cooldown_remaining": -5.0},
            {"otp_id": 102, "expires_at": "2026-12-30T11:00:00Z"},
        ]
        with self.assertNoLogs("routers.auth_router", level="DEBUG"):
            res = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(res.status_code, 200)

    @patch("routers.auth_router.get_conn")
    def test_tampered_session_cookie_is_ignored_because_route_is_public(self, mock_get_conn):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [None]

        client = TestClient(app)
        client.cookies.set("session_user", "tampered.invalid.cookie")
        resp = client.post("/auth/resend-otp", json={"username": "pending_donor"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json()["message"],
            "If this registration is pending, a new code has been sent.",
        )


if __name__ == "__main__":
    unittest.main()
