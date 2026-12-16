"""
test_qr.py (Owner: Member D)
===========================
Mocked FastAPI route and unit tests for stateless QR allocation verification:
- GET /allocation/{id}/qr.png (hub/admin authorization, planned/dispatched status guard, PNG bytes)
- POST /allocation/verify-qr (valid scan, double scan 409, wrong camp 403, cancelled 400, planned 400, tampered/expired/wrong-salt token 400)
- POST /allocation/{id}/deliver (manual fallback with identical camp and status rules)
"""

import os
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient
from itsdangerous import URLSafeTimedSerializer

import config
from deps import get_current_user
from main import app
from routers.allocation_router import create_allocation_qr_token, decode_allocation_qr_token


class TestAllocationQrRoutes(unittest.TestCase):
    """Mocked DB tests using TestClient and app.dependency_overrides[get_current_user]."""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def _mock_conn(self, fetchone_seq=None):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        if fetchone_seq is not None:
            cur.fetchone.side_effect = fetchone_seq
        return conn, cur

    def _sample_alloc(self, **overrides):
        base = {
            "allocation_id": 15,
            "camp_id": 4,
            "hub_id": 2,
            "qty": 50,
            "status": "dispatched",
            "delivered_at": None,
            "delivered_by": None,
            "disaster_id": 1,
        }
        base.update(overrides)
        return base

    def _sample_delivered(self, **overrides):
        base = {
            "allocation_id": 15,
            "camp_id": 4,
            "hub_id": 2,
            "qty": 50,
            "status": "delivered",
            "delivered_at": datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc),
            "delivered_by": 7,
        }
        base.update(overrides)
        return base

    # ------------------------------------------------------------------
    # Six core QR verification cases
    # ------------------------------------------------------------------

    def test_verify_qr_valid_scan_marks_delivered_200(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer_camp4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_alloc(status="dispatched"),
                self._sample_delivered(delivered_by=7),
            ]
        )
        with patch("routers.allocation_router.get_conn", return_value=conn):
            resp = self.client.post("/allocation/verify-qr", json={"token": token})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "delivered")
        self.assertEqual(body["allocation_id"], 15)
        self.assertEqual(body["camp_id"], 4)
        self.assertEqual(body["disaster_id"], 1)
        self.assertEqual(body["delivered_by"], 7)
        self.assertIsNotNone(body["delivered_at"])
        conn.commit.assert_called_once()
        conn.close.assert_called_once()

        executed_sql = " ".join(str(c.args[0]) for c in cur.execute.call_args_list)
        self.assertIn("FOR UPDATE OF a", executed_sql)
        self.assertIn("SET status = 'delivered'", executed_sql)
        self.assertIn("AND status = 'dispatched'", executed_sql)

    def test_verify_qr_double_scan_already_delivered_returns_409(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer_camp4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status="delivered")])
        with patch("routers.allocation_router.get_conn", return_value=conn):
            resp = self.client.post("/allocation/verify-qr", json={"token": token})

        self.assertEqual(resp.status_code, 409)
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_verify_qr_wrong_camp_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 8,
            "username": "officer_camp99",
            "role": "camp_officer",
            "camp_id": 99,
            "hub_id": None,
            "disaster_id": 1,
        }
        token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        with patch("routers.allocation_router.get_conn") as mock_get_conn:
            resp = self.client.post("/allocation/verify-qr", json={"token": token})

        self.assertEqual(resp.status_code, 403)
        mock_get_conn.assert_not_called()

    def test_verify_qr_cancelled_allocation_returns_400(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer_camp4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status="cancelled")])
        with patch("routers.allocation_router.get_conn", return_value=conn):
            resp = self.client.post("/allocation/verify-qr", json={"token": token})

        self.assertEqual(resp.status_code, 400)
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_verify_qr_planned_allocation_returns_400(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer_camp4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status="planned")])
        with patch("routers.allocation_router.get_conn", return_value=conn):
            resp = self.client.post("/allocation/verify-qr", json={"token": token})

        self.assertEqual(resp.status_code, 400)
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_verify_qr_tampered_wrong_salt_or_expired_token_returns_400(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer_camp4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        valid_token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        tampered = valid_token[:-4] + ("AAAA" if not valid_token.endswith("AAAA") else "BBBB")
        session_salted = URLSafeTimedSerializer(config.SECRET_KEY, salt="session").dumps(
            {"allocation_id": 15, "camp_id": 4, "disaster_id": 1}
        )

        with patch("routers.allocation_router.get_conn") as mock_get_conn:
            self.assertEqual(self.client.post("/allocation/verify-qr", json={"token": tampered}).status_code, 400)
            self.assertEqual(self.client.post("/allocation/verify-qr", json={"token": session_salted}).status_code, 400)
            self.assertEqual(self.client.post("/allocation/verify-qr", json={"token": "   "}).status_code, 400)
            mock_get_conn.assert_not_called()

        with patch.object(config, "QR_TOKEN_MAX_AGE_SECONDS", -1):
            with self.assertRaises(Exception) as ctx:
                decode_allocation_qr_token(valid_token)
            self.assertEqual(getattr(ctx.exception, "status_code", None), 400)

    def test_verify_qr_admin_bypasses_camp_check_and_role_guards(self):
        token = create_allocation_qr_token(allocation_id=15, camp_id=4, disaster_id=1)
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "camp_id": None,
            "hub_id": None,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_alloc(status="dispatched"),
                self._sample_delivered(delivered_by=1),
            ]
        )
        with patch("routers.allocation_router.get_conn", return_value=conn):
            resp = self.client.post("/allocation/verify-qr", json={"token": token})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "delivered")

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord1",
            "role": "hub_coordinator",
            "camp_id": None,
            "hub_id": 2,
            "disaster_id": 1,
        }
        self.assertEqual(self.client.post("/allocation/verify-qr", json={"token": token}).status_code, 403)

        app.dependency_overrides[get_current_user] = lambda: None
        self.assertEqual(self.client.post("/allocation/verify-qr", json={"token": token}).status_code, 401)

    # ------------------------------------------------------------------
    # GET /allocation/{id}/qr.png route coverage
    # ------------------------------------------------------------------

    def test_get_qr_png_allows_matching_hub_and_admin_for_planned_or_dispatched(self):
        for role_user, row_status in [
            (
                {"user_id": 1, "username": "admin1", "role": "admin", "hub_id": None, "camp_id": None, "disaster_id": 1},
                "planned",
            ),
            (
                {"user_id": 3, "username": "coord2", "role": "hub_coordinator", "hub_id": 2, "camp_id": None, "disaster_id": 1},
                "dispatched",
            ),
        ]:
            app.dependency_overrides[get_current_user] = lambda u=role_user: u
            conn, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(hub_id=2, status=row_status)])
            with patch("routers.allocation_router.get_conn", return_value=conn):
                resp = self.client.get("/allocation/15/qr.png")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers["content-type"], "image/png")
            self.assertTrue(resp.content.startswith(b"\x89PNG\r\n\x1a\n"))
            conn.close.assert_called_once()

    def test_get_qr_png_rejects_wrong_hub_disallowed_status_missing_or_unauthorized_role(self):
        # Wrong hub_coordinator -> 403
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 9,
            "username": "coord9",
            "role": "hub_coordinator",
            "hub_id": 9,
            "camp_id": None,
            "disaster_id": 1,
        }
        conn_hub, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(hub_id=2, status="dispatched")])
        with patch("routers.allocation_router.get_conn", return_value=conn_hub):
            self.assertEqual(self.client.get("/allocation/15/qr.png").status_code, 403)
        conn_hub.close.assert_called_once()

        # Delivered or cancelled -> 400
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "camp_id": None,
            "disaster_id": 1,
        }
        for bad_status in ("delivered", "cancelled"):
            conn_bad, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status=bad_status)])
            with patch("routers.allocation_router.get_conn", return_value=conn_bad):
                self.assertEqual(self.client.get("/allocation/15/qr.png").status_code, 400)
            conn_bad.close.assert_called_once()

        # Missing allocation -> 404
        conn_404, _ = self._mock_conn(fetchone_seq=[None])
        with patch("routers.allocation_router.get_conn", return_value=conn_404):
            self.assertEqual(self.client.get("/allocation/999/qr.png").status_code, 404)
        conn_404.close.assert_called_once()

        # camp_officer -> 403
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        self.assertEqual(self.client.get("/allocation/15/qr.png").status_code, 403)

    # ------------------------------------------------------------------
    # POST /allocation/{id}/deliver manual fallback coverage
    # ------------------------------------------------------------------

    def test_manual_deliver_valid_wrong_camp_and_status_rules(self):
        # Valid camp_officer -> 200
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 7,
            "username": "officer4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        conn_ok, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_alloc(status="dispatched", camp_id=4),
                self._sample_delivered(delivered_by=7),
            ]
        )
        with patch("routers.allocation_router.get_conn", return_value=conn_ok):
            resp_ok = self.client.post("/allocation/15/deliver")
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.json()["status"], "delivered")
        conn_ok.commit.assert_called_once()

        # Double deliver ('delivered') -> 409
        conn_409, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status="delivered", camp_id=4)])
        with patch("routers.allocation_router.get_conn", return_value=conn_409):
            self.assertEqual(self.client.post("/allocation/15/deliver").status_code, 409)
        conn_409.commit.assert_not_called()

        # 'planned' / 'cancelled' -> 400
        for bad_status in ("planned", "cancelled"):
            conn_400, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status=bad_status, camp_id=4)])
            with patch("routers.allocation_router.get_conn", return_value=conn_400):
                self.assertEqual(self.client.post("/allocation/15/deliver").status_code, 400)
            conn_400.commit.assert_not_called()

        # Wrong camp_officer -> 403
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 8,
            "username": "officer99",
            "role": "camp_officer",
            "camp_id": 99,
            "hub_id": None,
            "disaster_id": 1,
        }
        conn_403, _ = self._mock_conn(fetchone_seq=[self._sample_alloc(status="dispatched", camp_id=4)])
        with patch("routers.allocation_router.get_conn", return_value=conn_403):
            self.assertEqual(self.client.post("/allocation/15/deliver").status_code, 403)
        conn_403.commit.assert_not_called()

        # Admin bypasses camp check -> 200
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "camp_id": None,
            "hub_id": None,
            "disaster_id": 1,
        }
        conn_admin, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_alloc(status="dispatched", camp_id=4),
                self._sample_delivered(delivered_by=1),
            ]
        )
        with patch("routers.allocation_router.get_conn", return_value=conn_admin):
            self.assertEqual(self.client.post("/allocation/15/deliver").status_code, 200)
        conn_admin.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
