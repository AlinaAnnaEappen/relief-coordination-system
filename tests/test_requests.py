"""
test_requests.py (Owner: Member B)
=================================
Unit tests for requests_router.py (Task B3: Requests module).

Validates:
1. Request creation with valid items and escalation (status 'pending').
2. Zero items submitted (fails with error).
3. Zero or negative quantity submitted (fails with error).
4. Duplicate items in a single request (fails with error).
5. Comment length constraint (max 500 characters).
6. Camp active status constraint (closed camp cannot submit request).
7. Authorization boundaries:
   - Officer can only submit and view requests for their own camp.
   - Officer attempting to access another camp receives 403 Forbidden.
   - Admin can view and submit for any camp.
8. Escalation (POST /requests/{id}/escalate) and Cancellation (POST /requests/{id}/cancel):
   - Only permitted for open requests ('pending' or 'partially_allocated').
   - Restricted to the owning camp officer or admin.
"""

import sys
import os
import unittest
from unittest.mock import MagicMock, patch
from fastapi import HTTPException

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Import real database and deps when available so RBAC TestClient tests use real require_role;
# only fall back to mocks in isolated environments without dependencies.
try:
    import database  # noqa: F401
    import deps  # noqa: F401
except ImportError:
    if "database" not in sys.modules:
        sys.modules["database"] = MagicMock()
    if "deps" not in sys.modules:
        mock_deps = MagicMock()
        mock_deps.get_current_user = lambda request: {"role": "camp_officer", "camp_id": 1, "user_id": 2}
        mock_deps.require_role = lambda *roles: (lambda: {"role": "camp_officer", "camp_id": 1})
        sys.modules["deps"] = mock_deps

import config
from fastapi.testclient import TestClient
from main import app
from deps import serializer, make_session_payload

from routers.requests_router import (
    _validate_and_save_request,
    escalate_request,
    cancel_request,
)


class TestRequestsModule(unittest.TestCase):
    """Test suite for relief request validation, storage, and lifecycle."""

    def _get_active_camp(self, camp_id=1):
        return {
            "camp_id": camp_id,
            "name": "St. Mary HSS Relief Camp",
            "district": "Alappuzha",
            "status": "active",
        }

    @patch("routers.requests_router.get_conn")
    def test_officer_submits_valid_request_with_escalation(self, mock_get_conn):
        """
        Guide Done-when: officer1 submits a request with two items and escalation
        -> it appears with status 'pending'.
        """
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        # 1. Check camp active query -> 2. duplicate item check -> 3. requires_approval lookup -> 4. INSERT RETURNING
        mock_cur.fetchone.side_effect = [
            self._get_active_camp(1),
            {
                "request_id": 101,
                "disaster_id": 1,
                "camp_id": 1,
                "submitted_by": 2,
                "status": "pending",
                "escalated": True,
                "emergency_override_approved": False,
                "comment": "Urgent food and bedding required.",
                "created_at": "2026-08-15 10:00:00",
            },
        ]
        mock_cur.fetchall.side_effect = [
            [],  # no same-day duplicate requests
            [{"item_id": 2, "requires_approval": "No"}, {"item_id": 16, "requires_approval": "No"}],
        ]

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2, "username": "officer1"}
        input_data = {
            "camp_id": "1",
            "escalated": "true",
            "emergency_override_approved": "true",  # officer attempt must be stripped
            "comment": "Urgent food and bedding required.",
            "items": [
                {"item_id": 2, "qty": 60},  # 60 kg Rice
                {"item_id": 16, "qty": 30}, # 30 Blankets
            ],
        }

        created_req, form_state, errors = _validate_and_save_request(officer_user, input_data)

        self.assertEqual(errors, [])
        self.assertIsNotNone(created_req)
        self.assertFalse(created_req["emergency_override_approved"])
        self.assertEqual(created_req["request_id"], 101)
        self.assertEqual(created_req["status"], "pending")
        self.assertTrue(created_req["escalated"])
        self.assertEqual(len(created_req["items"]), 2)
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.requests_router.get_conn")
    def test_zero_items_requested_fails_validation(self, mock_get_conn):
        """Submitting 0 items must yield an error: 'At least one item must be requested.'"""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_active_camp(1)

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        input_data = {
            "camp_id": 1,
            "items": [],
        }

        created_req, form_state, errors = _validate_and_save_request(officer_user, input_data)

        self.assertIsNone(created_req)
        self.assertTrue(any("At least one item must be requested" in e for e in errors))

    @patch("routers.requests_router.get_conn")
    def test_zero_or_negative_quantity_fails_validation(self, mock_get_conn):
        """Quantity <= 0 must yield an error."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_active_camp(1)

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        input_data = {
            "camp_id": 1,
            "items": [
                {"item_id": 2, "qty": 0},   # Invalid qty = 0
                {"item_id": 5, "qty": -10}, # Invalid qty < 0
            ],
        }

        created_req, form_state, errors = _validate_and_save_request(officer_user, input_data)

        self.assertIsNone(created_req)
        self.assertTrue(any("must be greater than 0" in e for e in errors))

    @patch("routers.requests_router.get_conn")
    def test_duplicate_items_fail_validation(self, mock_get_conn):
        """Duplicate item_id in request must yield validation error."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_active_camp(1)

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        input_data = {
            "camp_id": 1,
            "items": [
                {"item_id": 2, "qty": 20},
                {"item_id": 2, "qty": 50},  # Duplicate item_id 2
            ],
        }

        created_req, form_state, errors = _validate_and_save_request(officer_user, input_data)

        self.assertIsNone(created_req)
        self.assertTrue(any("Duplicate item found" in e for e in errors))

    @patch("routers.requests_router.get_conn")
    def test_closed_camp_cannot_submit_request(self, mock_get_conn):
        """Closed camp must not be permitted to submit requests."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = {
            "camp_id": 1,
            "name": "Closed Shelter",
            "district": "Kottayam",
            "status": "closed",
        }

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        input_data = {
            "camp_id": 1,
            "items": [{"item_id": 1, "qty": 10}],
        }

        created_req, form_state, errors = _validate_and_save_request(officer_user, input_data)

        self.assertIsNone(created_req)
        self.assertTrue(any("is closed" in e for e in errors))

    @patch("routers.requests_router.get_conn")
    def test_officer_cannot_submit_for_different_camp(self, mock_get_conn):
        """Camp officer assigned to camp 1 cannot submit for camp 2 (403 Forbidden)."""
        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        input_data = {
            "camp_id": 2,  # Different camp
            "items": [{"item_id": 1, "qty": 10}],
        }

        with self.assertRaises(HTTPException) as ctx:
            _validate_and_save_request(officer_user, input_data)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("own assigned camp", ctx.exception.detail)

    @patch("routers.requests_router.get_conn")
    def test_comment_over_500_chars_fails_validation(self, mock_get_conn):
        """Comment exceeding 500 characters must fail validation."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_active_camp(1)

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        long_comment = "A" * 501
        input_data = {
            "camp_id": 1,
            "comment": long_comment,
            "items": [{"item_id": 1, "qty": 10}],
        }

        created_req, form_state, errors = _validate_and_save_request(officer_user, input_data)

        self.assertIsNone(created_req)
        self.assertTrue(any("Comment cannot exceed 500 characters" in e for e in errors))

    @patch("routers.requests_router.get_conn")
    def test_escalate_and_cancel_lifecycle(self, mock_get_conn):
        """Tests that open requests can be escalated and cancelled by the owning officer."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        # Setup mock request belonging to camp 1, currently pending
        mock_req = {
            "request_id": 10,
            "camp_id": 1,
            "status": "pending",
            "escalated": False,
        }
        mock_cur.fetchone.side_effect = [
            mock_req,                         # SELECT before escalate
            {**mock_req, "escalated": True},   # UPDATE escalate RETURNING
            {**mock_req, "escalated": True},   # SELECT before cancel
            {**mock_req, "status": "cancelled"}# UPDATE cancel RETURNING
        ]

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        dummy_req = MagicMock()
        dummy_req.headers = {"accept": "application/json"}

        # 1. Escalate
        import asyncio
        escalated_res = asyncio.run(escalate_request(10, dummy_req, officer_user))
        self.assertEqual(escalated_res.status_code, 200)

        # 2. Cancel
        cancelled_res = asyncio.run(cancel_request(10, dummy_req, officer_user))
        self.assertEqual(cancelled_res.status_code, 200)

    @patch("routers.requests_router.get_conn")
    def test_same_day_duplicate_request_rejected(self, mock_get_conn):
        """Duplicate open request for the same camp & item on the same day must be rejected."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_active_camp(1)
        mock_cur.fetchall.return_value = [{"item_id": 2, "name": "Rice"}]

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        created_req, _, errors = _validate_and_save_request(
            officer_user,
            {"camp_id": 1, "items": [{"item_id": 2, "qty": 30}]},
        )
        self.assertIsNone(created_req)
        self.assertTrue(any("Duplicate open request today" in e for e in errors))

    @patch("routers.requests_router.get_conn")
    def test_restricted_item_marked_pending_approval(self, mock_get_conn):
        """Items with requires_approval='Yes' are stored as pending_approval until admin approves."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.side_effect = [
            self._get_active_camp(1),
            {"request_id": 202, "disaster_id": 1, "camp_id": 1, "submitted_by": 2, "status": "pending", "escalated": False, "emergency_override_approved": False, "comment": None, "created_at": "2026-12-10"},
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 55, "requires_approval": "Yes"}],
        ]
        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        created_req, _, errors = _validate_and_save_request(
            officer_user,
            {"camp_id": 1, "items": [{"item_id": 55, "qty": 2}]},
        )
        self.assertEqual(errors, [])
        self.assertEqual(created_req["items"][0]["approval_status"], "pending_approval")


class TestUnlistedItemRequests(unittest.TestCase):
    """Tests for POST /requests/unlisted and POST /admin/requests/unlisted/{id}/decide."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": None},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer 1", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
        }
        resolve_patcher = patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid))
        resolve_patcher.start()
        self.addCleanup(resolve_patcher.stop)
        self.officer_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer"})
        )
        self.admin_cookie = serializer.dumps(
            make_session_payload({"user_id": 1, "username": "admin1", "role": "admin"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.requests_router.get_conn")
    def test_route_reaches_unlisted_handler_and_saves_pending(self, mock_get_conn):
        """POST /requests/unlisted reaches the new handler, ignores officer body camp_id, and saves pending."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"camp_id": 1, "status": "open"},
            {
                "unlisted_id": 77,
                "disaster_id": 1,
                "camp_id": 1,
                "item_name": "Tarpaulin Sheet",
                "unit": "roll",
                "qty": 25,
                "reason": "Roof leak in Ward 2",
                "status": "pending",
                "created_at": "2026-12-10T09:00:00",
            },
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests/unlisted",
            json={
                "camp_id": 999,  # spoofed camp_id in body must be ignored for officers
                "item_name": "  Tarpaulin Sheet  ",
                "unit": " roll ",
                "qty": 25,
                "reason": "Roof leak in Ward 2",
            },
        )

        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["unlisted_id"], 77)
        self.assertEqual(body["status"], "pending")
        self.assertEqual(body["camp_id"], 1)
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.requests_router.get_conn")
    def test_unlisted_validation_rejects_bad_inputs(self, mock_get_conn):
        """Reject qty <= 0, qty > 100000, empty item_name, and empty unit."""
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)

        bad_payloads = [
            {"item_name": "Torch", "unit": "piece", "qty": 0},
            {"item_name": "Torch", "unit": "piece", "qty": -5},
            {"item_name": "Torch", "unit": "piece", "qty": 100001},
            {"item_name": "   ", "unit": "piece", "qty": 10},
            {"item_name": "Torch", "unit": "   ", "qty": 10},
        ]
        for payload in bad_payloads:
            resp = client.post("/requests/unlisted", json=payload)
            self.assertEqual(resp.status_code, 422, f"Expected 422 for payload {payload}")
        mock_get_conn.assert_not_called()

    @patch("routers.requests_router.get_conn")
    def test_officer_forbidden_from_deciding_unlisted_request(self, mock_get_conn):
        """Real require_role rejects camp_officer with 403 on /admin/requests/unlisted/{id}/decide."""
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post("/admin/requests/unlisted/77/decide", json={"decision": "approve"})
        self.assertEqual(resp.status_code, 403)
        mock_get_conn.assert_not_called()

    @patch("routers.requests_router.get_conn")
    def test_admin_can_approve_and_reject_and_blocks_double_decide(self, mock_get_conn):
        """Admin approves/rejects pending unlisted requests; re-deciding returns 409."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        # 1. Approve pending request (accepts optional note cleanly without writing it)
        mock_cur.fetchone.side_effect = [
            {"unlisted_id": 77, "status": "pending"},
            {"unlisted_id": 77, "status": "approved", "reviewed_by": 1, "reviewed_at": "2026-12-10T09:10:00"},
        ]
        r_approve = client.post(
            "/admin/requests/unlisted/77/decide",
            json={"decision": "approve", "note": "Verified with local depot"},
        )
        self.assertEqual(r_approve.status_code, 200)
        self.assertEqual(r_approve.json()["status"], "approved")
        self.assertEqual(r_approve.json()["reviewed_by"], 1)

        # 2. Reject pending request
        mock_cur.fetchone.side_effect = [
            {"unlisted_id": 78, "status": "pending"},
            {"unlisted_id": 78, "status": "rejected", "reviewed_by": 1, "reviewed_at": "2026-12-10T09:11:00"},
        ]
        r_reject = client.post(
            "/admin/requests/unlisted/78/decide",
            json={"decision": "reject"},
        )
        self.assertEqual(r_reject.status_code, 200)
        self.assertEqual(r_reject.json()["status"], "rejected")

        # 3. Deciding same request twice returns 409 Conflict
        mock_cur.fetchone.side_effect = [
            {"unlisted_id": 77, "status": "approved"},
        ]
        r_twice = client.post(
            "/admin/requests/unlisted/77/decide",
            json={"decision": "reject"},
        )
        self.assertEqual(r_twice.status_code, 409)

    @patch("routers.requests_router.get_conn")
    def test_decide_unknown_unlisted_request_returns_404(self, mock_get_conn):
        """Unknown unlisted_id returns 404 Not Found."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = None

        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        resp = client.post("/admin/requests/unlisted/99999/decide", json={"decision": "approve"})
        self.assertEqual(resp.status_code, 404)


class TestAdminRequestRBACAndAbsurdQty(unittest.TestCase):
    """Negative RBAC (403/401) and absurd/invalid quantity (422) tests for Day 2."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer 1", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
        }
        resolve_patcher = patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid))
        resolve_patcher.start()
        self.addCleanup(resolve_patcher.stop)
        self.officer_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.requests_router.get_conn")
    def test_officer_forbidden_on_admin_override_and_approve_item(self, mock_get_conn):
        """Real require_role rejects camp_officer with 403 on both admin request routes."""
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)

        resp_override = client.post("/admin/requests/101/approve-override")
        self.assertEqual(resp_override.status_code, 403)

        resp_item = client.post("/admin/requests/approve-item/1", params={"decision": "approved"})
        self.assertEqual(resp_item.status_code, 403)

        mock_get_conn.assert_not_called()

    @patch("routers.requests_router.get_conn")
    def test_unauthenticated_rejected_on_admin_override_and_approve_item(self, mock_get_conn):
        """Unauthenticated calls receive 401 on both admin request routes."""
        client = TestClient(app)

        resp_override = client.post("/admin/requests/101/approve-override")
        self.assertEqual(resp_override.status_code, 401)

        resp_item = client.post("/admin/requests/approve-item/1", params={"decision": "approved"})
        self.assertEqual(resp_item.status_code, 401)

        mock_get_conn.assert_not_called()

    @patch("routers.requests_router.get_conn")
    def test_create_request_rejects_absurd_zero_and_negative_qty_with_422(self, mock_get_conn):
        """POST /requests returns 422 for qty = 100001, 0, and -1 without saving a request."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = {
            "camp_id": 1,
            "name": "St. Mary HSS Relief Camp",
            "district": "Alappuzha",
            "status": "open",
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)

        for bad_qty in (100001, 0, -1):
            resp = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 2, "qty": bad_qty}]},
            )
            self.assertEqual(resp.status_code, 422, f"Expected 422 for qty={bad_qty}")
            self.assertTrue(resp.json().get("errors"))

        mock_conn.commit.assert_not_called()


class TestConfirmDraftAndManualAfterDraft(unittest.TestCase):
    """Tests for POST /requests/{id}/confirm-draft and draft-excluded same-day duplicate check."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer 1", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
        }
        resolve_patcher = patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid))
        resolve_patcher.start()
        self.addCleanup(resolve_patcher.stop)
        self.officer_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.requests_router.get_conn")
    def test_same_day_duplicate_check_ignores_open_drafts(self, mock_get_conn):
        """An existing 6 AM draft (is_draft=TRUE) must not block manual requests for the same item today."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"camp_id": 1, "name": "St. Mary HSS", "district": "Alappuzha", "status": "open"},
            {
                "request_id": 301,
                "disaster_id": 1,
                "camp_id": 1,
                "submitted_by": 2,
                "status": "pending",
                "escalated": False,
                "emergency_override_approved": False,
                "comment": None,
                "created_at": "2026-12-14",
            },
        ]
        mock_cur.fetchall.side_effect = [
            [],  # non-draft same-day check returns empty when only a draft exists
            [{"item_id": 1, "requires_approval": "No"}],
        ]
        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "user_id": 2}
        created_req, _, errors = _validate_and_save_request(
            officer_user,
            {"camp_id": 1, "items": [{"item_id": 1, "qty": 50}]},
        )
        self.assertEqual(errors, [])
        self.assertIsNotNone(created_req)
        dup_sql = mock_cur.execute.call_args_list[1][0][0]
        self.assertIn("r.is_draft = FALSE", dup_sql)

    @patch("routers.requests_router.get_conn")
    def test_confirm_draft_own_camp_ok(self, mock_get_conn):
        """Owning officer confirms their camp's open draft -> is_draft flips to FALSE."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            {"request_id": 10, "disaster_id": 1, "camp_id": 1, "status": "pending", "is_draft": True, "auto_generated": True, "draft_date": "2026-12-14"},
            {"request_id": 10, "disaster_id": 1, "camp_id": 1, "status": "pending", "is_draft": False, "auto_generated": True, "draft_date": "2026-12-14", "created_at": "2026-12-14"},
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post("/requests/10/confirm-draft")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["is_draft"])
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.requests_router.get_conn")
    def test_confirm_draft_other_camp_returns_403(self, mock_get_conn):
        """Officer from camp 1 attempting to confirm camp 2's draft receives 403."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = {
            "request_id": 20, "disaster_id": 1, "camp_id": 2, "status": "pending", "is_draft": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post("/requests/20/confirm-draft")
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(mock_conn.rollback.called)

    @patch("routers.requests_router.get_conn")
    def test_confirm_draft_non_draft_or_cancelled_returns_409(self, mock_get_conn):
        """Confirming a non-draft or cancelled request returns 409 Conflict."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)

        mock_cur.fetchone.return_value = {
            "request_id": 30, "disaster_id": 1, "camp_id": 1, "status": "pending", "is_draft": False,
        }
        self.assertEqual(client.post("/requests/30/confirm-draft").status_code, 409)

        mock_cur.fetchone.return_value = {
            "request_id": 31, "disaster_id": 1, "camp_id": 1, "status": "cancelled", "is_draft": True,
        }
        self.assertEqual(client.post("/requests/31/confirm-draft").status_code, 409)

    @patch("routers.requests_router.get_conn")
    def test_confirm_draft_unknown_id_returns_404(self, mock_get_conn):
        """Unknown request_id returns 404 Not Found."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = None

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        self.assertEqual(client.post("/requests/99999/confirm-draft").status_code, 404)


class TestAnomalyTriageAndPagination(unittest.TestCase):
    """Tests for Day 5 non-blocking anomaly triage and GET /requests pagination/filters."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": None},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer 1", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
        }
        resolve_patcher = patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid))
        resolve_patcher.start()
        self.addCleanup(resolve_patcher.stop)
        self.officer_cookie = serializer.dumps(
            make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1})
        )
        self.admin_cookie = serializer.dumps(
            make_session_payload({"user_id": 1, "username": "admin1", "role": "admin", "disaster_id": 1})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    def _camp_with_updates(self, n_updates=5):
        return {
            "camp_id": 1,
            "name": "St. Mary HSS Relief Camp",
            "district": "Alappuzha",
            "status": "open",
            "n_updates": n_updates,
        }

    def _created_row(self, is_anomaly=False, anomaly_reason=None, escalated=False):
        return {
            "request_id": 501,
            "disaster_id": 1,
            "camp_id": 1,
            "submitted_by": 2,
            "status": "pending",
            "escalated": escalated,
            "emergency_override_approved": False,
            "is_anomaly": is_anomaly,
            "anomaly_reason": anomaly_reason,
            "comment": None,
            "created_at": "2026-12-14T10:00:00",
        }

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_in_range_qty_saves_with_is_anomaly_false(self, mock_get_conn, mock_forecast):
        """In-range requested qty saves normally with is_anomaly=FALSE."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=False, anomaly_reason=None),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "items": [{"item_id": 1, "qty": 300}]},
        )
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(resp.json()["is_anomaly"])
        self.assertEqual(mock_forecast.call_count, 1)

        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertEqual(len(insert_calls), 1)
        self.assertFalse(insert_calls[0][0][1][5])  # is_anomaly
        self.assertIsNone(insert_calls[0][0][1][6])  # anomaly_reason

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_out_of_range_without_reason_prompts_calmly_and_saves_nothing(self, mock_get_conn, mock_forecast):
        """Out-of-range qty without reason/ack returns neutral prompt (422) and inserts nothing."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [self._camp_with_updates(5)]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 422)
        errors = resp.json()["errors"]
        self.assertEqual(len(errors), 1)
        prompt_text = errors[0].lower()
        self.assertIn("expected daily range", prompt_text)
        self.assertIn("camp of this size", prompt_text)
        self.assertIn("synthetic data", prompt_text)
        self.assertIn("district office plan", prompt_text)
        for forbidden in ("suspicious", "wrong", "fraud", "invalid"):
            self.assertNotIn(forbidden, prompt_text)

        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertEqual(insert_calls, [])
        self.assertTrue(mock_conn.rollback.called)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_out_of_range_with_reason_saves_is_anomaly_true_and_reason(self, mock_get_conn, mock_forecast):
        """Resubmitting out-of-range request with anomaly_reason saves is_anomaly=TRUE and the reason."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        reason = "200 additional evacuees sheltered overnight"
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=True, anomaly_reason=reason),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "anomaly_reason": f"  {reason}  ", "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 201)
        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertEqual(len(insert_calls), 1)
        self.assertTrue(insert_calls[0][0][1][5])
        self.assertEqual(insert_calls[0][0][1][6], reason)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_out_of_range_with_ack_and_no_reason_saves_is_anomaly_true_null_reason(self, mock_get_conn, mock_forecast):
        """Resubmitting with anomaly_ack=true and no reason saves is_anomaly=TRUE and anomaly_reason=NULL."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=True, anomaly_reason=None),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "anomaly_ack": True, "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 201)
        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertEqual(len(insert_calls), 1)
        self.assertTrue(insert_calls[0][0][1][5])
        self.assertIsNone(insert_calls[0][0][1][6])

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_escalated_request_skips_prompt_and_records_is_anomaly_true(self, mock_get_conn, mock_forecast):
        """Emergency/escalated request out of range is never delayed by prompt and stores is_anomaly=TRUE."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=True, anomaly_reason=None, escalated=True),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "escalated": True, "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 201)
        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertTrue(insert_calls[0][0][1][5])  # is_anomaly=True

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_camp_below_min_updates_never_calls_forecast(self, mock_get_conn, mock_forecast):
        """Performance guard: camp with < COLD_START_MIN_UPDATES (3) updates never calls forecast_camp_item."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(2),
            self._created_row(is_anomaly=False),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 201)
        mock_forecast.assert_not_called()

    @patch("routers.requests_router.ANOMALY_FORECAST_TIMEOUT_SECONDS", 0.05)
    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_forecast_timeout_does_not_block_saving(self, mock_get_conn, mock_forecast):
        """A forecast exceeding ANOMALY_FORECAST_TIMEOUT_SECONDS does not block saving."""
        import threading
        import time

        gate = threading.Event()

        def _slow_forecast(*args, **kwargs):
            gate.wait(timeout=0.5)
            return {"low": 1.0, "median": 2.0, "high": 3.0, "source": "qrf", "interval_available": True}

        mock_forecast.side_effect = _slow_forecast
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=False),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        t0 = time.perf_counter()
        try:
            resp = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
            )
            elapsed = time.perf_counter() - t0
        finally:
            gate.set()

        self.assertEqual(resp.status_code, 201)
        self.assertLess(elapsed, 0.35)
        self.assertFalse(resp.json()["is_anomaly"])

    @patch("routers.requests_router.forecast_camp_item", side_effect=RuntimeError("Model error"))
    @patch("routers.requests_router.get_conn")
    def test_forecast_exception_does_not_block_saving(self, mock_get_conn, mock_forecast):
        """A forecast raising an exception is caught cleanly and never blocks saving."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=False),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(resp.json()["is_anomaly"])

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_baseline_no_norm_and_soap_items_skipped(self, mock_get_conn, mock_forecast):
        """SH01/SH02 are skipped before forecasting; baseline_fallback/no_norm are ignored cleanly."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=False),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [
                {"item_id": 45, "item_code": "SH01", "name": "Bathing soap", "unit": "piece", "requires_approval": "No"},
                {"item_id": 16, "item_code": "CB01", "name": "Blankets", "unit": "piece", "requires_approval": "No"},
                {"item_id": 2, "item_code": "FW02", "name": "Rice", "unit": "kg", "requires_approval": "No"},
            ],
        ]
        mock_forecast.return_value = {
            "low": 40.0,
            "median": 40.0,
            "high": 40.0,
            "source": "baseline_fallback",
            "interval_available": False,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={
                "camp_id": 1,
                "items": [
                    {"item_id": 45, "qty": 100},
                    {"item_id": 16, "qty": 50},
                    {"item_id": 2, "qty": 500},
                ],
            },
        )
        self.assertEqual(resp.status_code, 201)
        # Only FW02 triggered forecast (SH01 skipped, CB01 has no numeric planning rate); FW02 baseline skipped
        self.assertEqual(mock_forecast.call_count, 1)
        self.assertEqual(mock_forecast.call_args[0][3], 2)

    @patch("routers.requests_router.get_conn")
    def test_requests_pagination_math_clamping_cap_and_422(self, mock_get_conn):
        """GET /requests returns paginated JSON, caps per_page at 50, clamps page < 1, and 422s bad ints."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        for total, expected_pages in ((0, 1), (50, 1), (51, 2)):
            mock_cur.fetchone.side_effect = [{"total_count": total}]
            mock_cur.fetchall.side_effect = [[{"request_id": 1, "camp_name": "Camp A", "district": "Alappuzha"}] if total else []]
            r = client.get("/requests?format=json")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["total_count"], total)
            self.assertEqual(body["total_pages"], expected_pages)
            self.assertEqual(body["page"], 1)
            self.assertEqual(body["per_page"], 50)
            self.assertIsInstance(body["requests"], list)

        # Clamping page <= 0 -> 1 and capping per_page > 50 -> 50
        mock_cur.fetchone.side_effect = [{"total_count": 120}]
        mock_cur.fetchall.side_effect = [[]]
        r_clamp = client.get("/requests?page=-4&per_page=999", headers={"Accept": "application/json"})
        self.assertEqual(r_clamp.status_code, 200)
        b_clamp = r_clamp.json()
        self.assertEqual(b_clamp["page"], 1)
        self.assertEqual(b_clamp["per_page"], 50)

        # Out-of-range high page returns empty list with valid totals
        mock_cur.fetchone.side_effect = [{"total_count": 10}]
        mock_cur.fetchall.side_effect = [[]]
        r_high = client.get("/requests?format=json&page=99")
        self.assertEqual(r_high.status_code, 200)
        self.assertEqual(r_high.json()["requests"], [])
        self.assertEqual(r_high.json()["total_count"], 10)
        self.assertEqual(r_high.json()["total_pages"], 1)

        # Non-integer page/per_page return 422
        self.assertEqual(client.get("/requests?page=abc&format=json").status_code, 422)
        self.assertEqual(client.get("/requests?per_page=xyz&format=json").status_code, 422)

    @patch("routers.requests_router.get_conn")
    def test_requests_filters_and_officer_scope_and_html_context(self, mock_get_conn):
        """GET /requests filters by status/district/camp and scopes camp_officer to own camp."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)

        # Admin HTML with filters
        mock_cur.fetchone.side_effect = [{"total_count": 1}]
        mock_cur.fetchall.side_effect = [[
            {
                "request_id": 11,
                "camp_id": 3,
                "camp_name": "Kochi Shelter",
                "district": "Ernakulam",
                "status": "pending",
                "escalated": False,
                "total_items": 2,
                "total_qty_requested": 100,
                "total_qty_allocated": 0,
                "created_at": "2026-12-14 08:00:00",
            }
        ]]
        client.cookies.set("session_user", self.admin_cookie)
        r_html = client.get("/requests?status=pending&district=Ernakulam&camp_id=3")
        self.assertEqual(r_html.status_code, 200)
        self.assertIn("Kochi Shelter", r_html.text)
        count_sql, count_params = mock_cur.execute.call_args_list[-2][0]
        self.assertIn("r.status = %s", count_sql)
        self.assertIn("LOWER(d.name) = LOWER(%s)", count_sql)
        self.assertIn("r.camp_id = %s", count_sql)
        self.assertEqual(count_params, (1, 3, "pending", "Ernakulam"))

        # Camp officer sees only own camp and gets 403 for another camp
        client.cookies.set("session_user", self.officer_cookie)
        self.assertEqual(client.get("/requests?camp_id=2&format=json").status_code, 403)
        mock_cur.fetchone.side_effect = [{"total_count": 1}]
        mock_cur.fetchall.side_effect = [[{"request_id": 12, "camp_id": 1}]]
        r_off = client.get("/requests?format=json")
        self.assertEqual(r_off.status_code, 200)
        self.assertEqual(r_off.json()["camp_id"], 1)

    @patch("routers.requests_router.get_conn")
    def test_requests_blank_camp_id_and_page_zero_and_non_positive_per_page_clamping(self, mock_get_conn):
        """Blank camp_id means no camp filter (while bad ints 422), and page=0 / per_page<=0 clamp cleanly."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)

        # Admin: blank/whitespace camp_id works on both HTML filter submit and JSON without r.camp_id filter
        client.cookies.set("session_user", self.admin_cookie)
        for query in ("status=all&district=&camp_id=", "status=all&district=Ernakulam&camp_id=%20%20"):
            with self.subTest(admin_blank_query=query):
                mock_cur.fetchone.side_effect = [{"total_count": 2}]
                mock_cur.fetchall.side_effect = [[]]
                r_html = client.get(f"/requests?{query}")
                self.assertEqual(r_html.status_code, 200)
                count_sql = mock_cur.execute.call_args_list[-2][0][0]
                self.assertNotIn("r.camp_id = %s", count_sql)

                mock_cur.fetchone.side_effect = [{"total_count": 2}]
                mock_cur.fetchall.side_effect = [[]]
                r_json = client.get(f"/requests?format=json&{query}")
                self.assertEqual(r_json.status_code, 200)
                self.assertIsNone(r_json.json()["camp_id"])

        # Officer: blank camp_id stays scoped to own camp (200), other camp still 403
        client.cookies.set("session_user", self.officer_cookie)
        mock_cur.fetchone.side_effect = [{"total_count": 1}]
        mock_cur.fetchall.side_effect = [[{"request_id": 15, "camp_id": 1}]]
        r_off_blank = client.get("/requests?format=json&camp_id=")
        self.assertEqual(r_off_blank.status_code, 200)
        self.assertEqual(r_off_blank.json()["camp_id"], 1)
        off_sql, off_params = mock_cur.execute.call_args_list[-2][0]
        self.assertIn("r.camp_id = %s", off_sql)
        self.assertEqual(off_params, (1, 1))
        self.assertEqual(client.get("/requests?camp_id=2&format=json").status_code, 403)

        # Non-numeric camp_id still 422s for both admin and officer
        for ck in (self.admin_cookie, self.officer_cookie):
            client.cookies.set("session_user", ck)
            self.assertEqual(client.get("/requests?camp_id=abc").status_code, 422)

        # page=0 and per_page<=0 clamp cleanly on both JSON and HTML without 500
        client.cookies.set("session_user", self.admin_cookie)
        for query in ("page=0&per_page=0", "page=0&per_page=-5"):
            with self.subTest(clamp_query=query):
                mock_cur.fetchone.side_effect = [{"total_count": 4}]
                mock_cur.fetchall.side_effect = [[]]
                r_j = client.get(f"/requests?format=json&{query}")
                self.assertEqual(r_j.status_code, 200)
                self.assertEqual(r_j.json()["page"], 1)
                self.assertEqual(r_j.json()["per_page"], 1)
                page_sql, page_params = mock_cur.execute.call_args_list[-1][0]
                self.assertIn("LIMIT %s OFFSET %s", page_sql)
                self.assertEqual(page_params[-2:], (1, 0))

                mock_cur.fetchone.side_effect = [{"total_count": 4}]
                mock_cur.fetchall.side_effect = [[]]
                r_h = client.get(f"/requests?{query}")
                self.assertEqual(r_h.status_code, 200)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_whitespace_anomaly_reason_without_ack_still_prompts_422(self, mock_get_conn, mock_forecast):
        """Whitespace-only anomaly_reason without anomaly_ack does not bypass the non-blocking prompt."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.side_effect = [self._camp_with_updates(5)]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/requests",
            json={"camp_id": 1, "anomaly_reason": "    ", "items": [{"item_id": 1, "qty": 900}]},
        )
        self.assertEqual(resp.status_code, 422)
        self.assertTrue(resp.json()["errors"])
        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertEqual(insert_calls, [])

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_out_of_range_html_form_prompts_422_and_ack_redirects_303(self, mock_get_conn, mock_forecast):
        """HTML form POST shows calm 422 prompt on first out-of-range try and 303 redirect on anomaly_ack=on."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }

        # 1st HTML POST without ack/reason -> 422 form re-render with neutral prompt
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            {"camp_id": 1, "name": "Camp A", "district": "Alappuzha", "status": "open"},
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "group_code": "FW", "group_name": "Food & Water", "group_kind": "core", "unit": "litre", "requires_approval": "No", "item_type": "Consumable"}],
        ]
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        r_prompt = client.post(
            "/requests",
            data={"camp_id": "1", "qty_1": "900"},
            follow_redirects=False,
        )
        self.assertEqual(r_prompt.status_code, 422)
        self.assertIn("expected daily range", r_prompt.text.lower())

        # 2nd HTML POST with anomaly_ack=on -> saves and redirects 303
        created_row = self._created_row(is_anomaly=True, anomaly_reason=None)
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            created_row,
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]
        r_ack = client.post(
            "/requests",
            data={"camp_id": "1", "anomaly_ack": "on", "qty_1": "900"},
            follow_redirects=False,
        )
        self.assertEqual(r_ack.status_code, 303)
        self.assertEqual(r_ack.headers["location"], f"/requests/{created_row['request_id']}")

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_anomaly_422_json_has_code_and_other_422s_have_no_code(self, mock_get_conn, mock_forecast):
        """JSON 422 includes code='ANOMALY_PROMPT' only for anomaly prompts, not standard validation 422s."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }
        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=officer_user):
            # 1. Anomaly 422 JSON -> has code ANOMALY_PROMPT plus existing errors, detail, and message text
            mock_cur.fetchone.side_effect = [self._camp_with_updates(5)]
            mock_cur.fetchall.side_effect = [
                [],
                [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
            ]
            r_anom = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
            )
            self.assertEqual(r_anom.status_code, 422)
            anom_body = r_anom.json()
            self.assertEqual(anom_body.get("code"), "ANOMALY_PROMPT")
            self.assertEqual(anom_body["errors"], anom_body["detail"])
            self.assertIn("outside the expected daily range", anom_body["errors"][0].lower())
            self.assertIn("helps the district office plan", anom_body["errors"][0].lower())

            # 2. Other 422s (empty items, qty <= 0, duplicate item) -> no "code" key
            bad_payloads = [
                {"camp_id": 1, "items": []},
                {"camp_id": 1, "items": [{"item_id": 1, "qty": 0}]},
                {"camp_id": 1, "items": [{"item_id": 1, "qty": 5}, {"item_id": 1, "qty": 10}]},
            ]
            for payload in bad_payloads:
                mock_cur.fetchone.side_effect = [self._camp_with_updates(5)]
                r_bad = client.post("/requests", json=payload)
                self.assertEqual(r_bad.status_code, 422)
                bad_body = r_bad.json()
                self.assertIn("errors", bad_body)
                self.assertIn("detail", bad_body)
                self.assertNotIn("code", bad_body)

    @patch("routers.requests_router.get_conn")
    def test_get_request_detail_json_includes_extras_and_html_still_works(self, mock_get_conn):
        """GET /requests/{id} JSON returns is_draft, auto_generated, is_anomaly, anomaly_reason; HTML detail works."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        officer_user = {
            "user_id": 2,
            "username": "officer1",
            "full_name": "Officer Camp 1",
            "role": "camp_officer",
            "camp_id": 1,
            "disaster_id": 1,
        }

        base_req = {
            "request_id": 77,
            "disaster_id": 1,
            "camp_id": 1,
            "camp_name": "St. Mary HSS Relief Camp",
            "district": "Alappuzha",
            "camp_status": "open",
            "submitted_by": 2,
            "submitted_by_name": "Officer Camp 1",
            "status": "pending",
            "escalated": False,
            "emergency_override_approved": False,
            "comment": "Standard resupply",
            "created_at": "2026-12-16T06:00:00",
        }
        items_rows = [
            {
                "request_item_id": 10,
                "request_id": 77,
                "item_id": 1,
                "item_code": "FW01",
                "item_name": "Drinking water",
                "unit": "litre",
                "group_code": "FW",
                "emergency_eligible": True,
                "approval_status": "approved",
                "qty_requested": 100,
                "qty_allocated": 0,
                "qty_pending": 100,
            }
        ]

        scenarios = [
            ("normal", {"is_draft": False, "auto_generated": False, "is_anomaly": False, "anomaly_reason": None}),
            ("draft", {"is_draft": True, "auto_generated": True, "is_anomaly": False, "anomaly_reason": None}),
            ("anomaly", {"is_draft": False, "auto_generated": False, "is_anomaly": True, "anomaly_reason": "Boat evacuees arrived"}),
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=officer_user):
            for label, extras in scenarios:
                with self.subTest(scenario=label):
                    mock_cur.fetchone.side_effect = [dict(base_req), dict(extras)]
                    mock_cur.fetchall.side_effect = [list(items_rows)]
                    r_json = client.get("/requests/77", headers={"Accept": "application/json"})
                    self.assertEqual(r_json.status_code, 200)
                    body = r_json.json()
                    self.assertEqual(body["request_id"], 77)
                    self.assertEqual(body["is_draft"], extras["is_draft"])
                    self.assertEqual(body["auto_generated"], extras["auto_generated"])
                    self.assertEqual(body["is_anomaly"], extras["is_anomaly"])
                    self.assertEqual(body["anomaly_reason"], extras["anomaly_reason"])
                    self.assertEqual(len(body["items"]), 1)

            # Verify existing HTML detail rendering still works
            mock_cur.fetchone.side_effect = [
                dict(base_req),
                {"is_draft": True, "auto_generated": True, "is_anomaly": True, "anomaly_reason": "Boat evacuees arrived"},
            ]
            mock_cur.fetchall.side_effect = [list(items_rows)]
            r_html = client.get("/requests/77", headers={"Accept": "text/html"})
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("Request #77", r_html.text)
            self.assertIn("Confirm Draft", r_html.text)
            self.assertIn("Forecast Anomaly Flagged", r_html.text)
            self.assertIn("Boat evacuees arrived", r_html.text)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_restricted_item_and_anomaly_without_reason_prompts_422_and_saves_nothing(self, mock_get_conn, mock_forecast):
        """Out-of-range restricted item (requires_approval='Yes') without reason/ack returns 422 ANOMALY_PROMPT and inserts nothing."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }
        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}

        mock_cur.fetchone.side_effect = [self._camp_with_updates(5)]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "Yes"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=officer_user):
            resp = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
            )
        self.assertEqual(resp.status_code, 422)
        body = resp.json()
        self.assertEqual(body.get("code"), "ANOMALY_PROMPT")
        self.assertIn("outside the expected daily range", body["errors"][0].lower())
        insert_calls = [c for c in mock_cur.execute.call_args_list if "INSERT INTO requests" in c[0][0]]
        self.assertEqual(insert_calls, [])
        self.assertTrue(mock_conn.rollback.called)

    @patch("routers.approvals_router.get_conn")
    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_restricted_item_and_anomaly_with_reason_saves_pending_approval_and_is_anomaly(
        self, mock_req_get_conn, mock_forecast, mock_appr_get_conn
    ):
        """Resubmitting out-of-range restricted item with reason saves is_anomaly=True, pending_approval, and shows in admin approvals."""
        req_conn, req_cur = self._mock_conn()
        mock_req_get_conn.return_value = req_conn
        appr_conn, appr_cur = self._mock_conn()
        mock_appr_get_conn.return_value = appr_conn

        mock_forecast.return_value = {
            "low": 250.0,
            "median": 320.0,
            "high": 420.0,
            "source": "qrf",
            "interval_available": True,
        }
        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}
        admin_user = {"user_id": 1, "username": "admin1", "role": "admin", "camp_id": None, "disaster_id": 1}
        reason = "Damaged tankers nearby; extra reserve needed"

        req_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=True, anomaly_reason=reason),
        ]
        req_cur.fetchall.side_effect = [
            [],
            [
                {"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "Yes"},
                {"item_id": 16, "item_code": "CB01", "name": "Blankets", "unit": "piece", "requires_approval": "No"},
            ],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: officer_user if uid == 2 else admin_user):
            resp = client.post(
                "/requests",
                json={
                    "camp_id": 1,
                    "anomaly_reason": reason,
                    "anomaly_ack": True,
                    "items": [{"item_id": 1, "qty": 900}, {"item_id": 16, "qty": 50}],
                },
            )
            self.assertEqual(resp.status_code, 201)
            created = resp.json()
            self.assertEqual(created["status"], "pending")
            self.assertTrue(created["is_anomaly"])
            self.assertEqual(created["anomaly_reason"], reason)
            statuses_by_item = {it["item_id"]: it["approval_status"] for it in created["items"]}
            self.assertEqual(statuses_by_item[1], "pending_approval")
            self.assertEqual(statuses_by_item[16], "approved")

            # Verify admin approvals queue surfaces the pending_approval item with anomaly info
            appr_cur.fetchone.side_effect = [
                {"disaster_id": 1, "name": "Kerala Floods", "disaster_type": "flood", "status": "active"},
                {"total_count": 1},
                {"total_count": 0},
                {"total_count": 0},
            ]
            appr_cur.fetchall.side_effect = [[
                {
                    "request_item_id": 701,
                    "request_id": created["request_id"],
                    "item_id": 1,
                    "qty_requested": 900,
                    "approval_status": "pending_approval",
                    "item_code": "FW01",
                    "item_name": "Drinking water",
                    "unit": "litre",
                    "group_code": "FW",
                    "camp_id": 1,
                    "escalated": False,
                    "is_anomaly": True,
                    "anomaly_reason": reason,
                    "comment": None,
                    "created_at": "2026-12-14T10:00:00",
                    "camp_name": "St. Mary HSS Relief Camp",
                    "district": "Alappuzha",
                }
            ]]
            client.cookies.set("session_user", self.admin_cookie)
            r_appr = client.get("/admin/approvals?tab=items&format=json")
            self.assertEqual(r_appr.status_code, 200)
            rows = r_appr.json()["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["approval_status"], "pending_approval")
            self.assertTrue(rows[0]["is_anomaly"])
            self.assertEqual(rows[0]["anomaly_reason"], reason)

    @patch("routers.requests_router.get_conn")
    def test_post_requests_non_dict_json_returns_422_without_code(self, mock_get_conn):
        """Non-object JSON bodies ([], null, 'text', 123) on POST /requests return clean 422 without 'code'."""
        import json as _json

        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=officer_user):
            for bad in ([], None, "text", 123):
                with self.subTest(payload=bad):
                    resp = client.post(
                        "/requests",
                        content=_json.dumps(bad),
                        headers={"Content-Type": "application/json", "Accept": "application/json"},
                    )
                    self.assertEqual(resp.status_code, 422)
                    body = resp.json()
                    self.assertEqual(body.get("errors"), ["Request body must be a JSON object."])
                    self.assertEqual(body.get("detail"), ["Request body must be a JSON object."])
                    self.assertNotIn("code", body)
        mock_get_conn.assert_not_called()

    @patch("database.get_conn")
    def test_put_items_non_dict_json_returns_400(self, mock_get_conn):
        """Non-object JSON bodies ([], null, 'text', 123) on PUT /items/{id} return clean 400."""
        import json as _json

        admin_user = {"user_id": 1, "username": "admin1", "role": "admin", "camp_id": None, "disaster_id": 1}
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=admin_user):
            for bad in ([], None, "text", 123):
                with self.subTest(payload=bad):
                    resp = client.put(
                        "/items/1",
                        content=_json.dumps(bad),
                        headers={"Content-Type": "application/json", "Accept": "application/json"},
                    )
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(resp.json().get("detail"), "Request body must be a JSON object.")
        mock_get_conn.assert_not_called()

    @patch("routers.requests_router.get_conn")
    def test_post_requests_unlisted_closed_camp_returns_clean_4xx(self, mock_get_conn):
        """Closed camp on POST /requests/unlisted returns 400 for admin and 403 for unassigned officer."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        admin_user = {"user_id": 1, "username": "admin1", "role": "admin", "camp_id": None, "disaster_id": 1}
        closed_officer = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": None, "disaster_id": 1}

        mock_cur.fetchone.return_value = {"camp_id": 1, "status": "closed"}
        client = TestClient(app)
        with patch.object(
            deps,
            "_resolve_user_from_db",
            side_effect=lambda uid: admin_user if uid == 1 else closed_officer,
        ):
            client.cookies.set("session_user", self.admin_cookie)
            r_admin = client.post(
                "/requests/unlisted",
                json={"camp_id": 1, "item_name": "Tarpaulin", "unit": "roll", "qty": 5},
            )
            self.assertEqual(r_admin.status_code, 400)
            mock_conn.commit.assert_not_called()

            client.cookies.set("session_user", self.officer_cookie)
            r_off = client.post(
                "/requests/unlisted",
                json={"item_name": "Tarpaulin", "unit": "roll", "qty": 5},
            )
            self.assertEqual(r_off.status_code, 403)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_post_requests_normal_valid_json_works(self, mock_get_conn, mock_forecast):
        """Normal valid JSON POST /requests succeeds with 201 after non-dict JSON guard is added."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_forecast.return_value = {"low": 100.0, "median": 200.0, "high": 300.0, "source": "qrf", "interval_available": True}
        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}

        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=False, anomaly_reason=None),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=officer_user):
            resp = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 200}]},
            )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["status"], "pending")
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_conn")
    def test_post_requests_passes_wait_for_model_false(self, mock_get_conn, mock_forecast):
        """POST /requests must call forecast_camp_item with wait_for_model=False."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_forecast.return_value = {"low": 100.0, "median": 200.0, "high": 300.0, "source": "qrf", "interval_available": True}
        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}

        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            self._created_row(is_anomaly=False, anomaly_reason=None),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with patch.object(deps, "_resolve_user_from_db", return_value=officer_user):
            resp = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 200}]},
            )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(mock_forecast.call_count, 1)
        self.assertIs(mock_forecast.call_args.kwargs.get("wait_for_model"), False)

    @patch("routers.requests_router.get_conn")
    def test_cold_model_post_requests_uses_baseline_fallback_saves_non_anomaly_and_warms_once(self, mock_get_conn):
        """When model is cold (no DB/QRF training), POST /requests gets baseline_fallback, saves is_anomaly=False, and warms once."""
        from engines import forecast_engine

        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        officer_user = {"user_id": 2, "username": "officer1", "role": "camp_officer", "camp_id": 1, "disaster_id": 1}

        # Cursor sequence: 1) camp lookup, 2..5) real forecast_camp_item DB reads, 6) INSERT INTO requests RETURNING
        mock_cur.fetchone.side_effect = [
            self._camp_with_updates(5),
            {"item_id": 1, "item_code": "FW01", "group_code": "FW"},
            {"camp_id": 1},
            {"n_updates": 5},
            {
                "occupancy": 180, "children_count": 20, "elderly_count": 15,
                "pregnant_count": 2, "disabled_count": 3,
                "damage_level": 2, "access_difficulty": 1, "update_date": None,
            },
            self._created_row(is_anomaly=False, anomaly_reason=None),
        ]
        mock_cur.fetchall.side_effect = [
            [],
            [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
        ]

        captured_results = []
        orig_forecast_camp_item = forecast_engine.forecast_camp_item

        def _spy_forecast(*args, **kwargs):
            res = orig_forecast_camp_item(*args, **kwargs)
            captured_results.append(res)
            return res

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with (
            patch.object(deps, "_resolve_user_from_db", return_value=officer_user),
            patch("routers.requests_router.forecast_camp_item", side_effect=_spy_forecast),
            patch.object(forecast_engine, "qrf_usable", return_value=True),
            patch.object(forecast_engine, "is_model_ready", return_value=False),
            patch.object(forecast_engine, "warmup_model_async", return_value=True) as spy_warm,
            patch.object(forecast_engine, "train_qrf", side_effect=AssertionError("Must not train QRF synchronously")),
        ):
            resp = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 9999}]},
            )

        self.assertEqual(resp.status_code, 201)
        self.assertFalse(resp.json()["is_anomaly"])
        self.assertEqual(len(captured_results), 1)
        self.assertEqual(captured_results[0]["source"], "baseline_fallback")
        self.assertFalse(captured_results[0]["interval_available"])
        self.assertEqual(spy_warm.call_count, 1)
        self.assertTrue(mock_conn.commit.called)


def _requests_live_db_available() -> bool:
    if not hasattr(database, "get_conn"):
        return False
    try:
        conn = database.get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.unlisted_item_requests');")
                row = cur.fetchone()
                return bool(row and row[0] is not None)
        finally:
            conn.close()
    except Exception:
        return False


class _RequestsSavepointConn:
    """Intercepts router commit()/rollback()/close() via SAVEPOINT so nothing is persisted."""

    def __init__(self, real_conn):
        self._conn = real_conn
        self._set_savepoint()

    def _set_savepoint(self):
        with self._conn.cursor() as cur:
            cur.execute("SAVEPOINT sp_requests_iso_test;")

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        self._set_savepoint()

    def rollback(self):
        with self._conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT sp_requests_iso_test;")

    def close(self):
        pass


@unittest.skipUnless(_requests_live_db_available(), "PostgreSQL requests tables not available")
class TestOfficerCrossCampRequestIsolationPostgres(unittest.TestCase):
    """Rollback-isolated PostgreSQL tests for Day 15 cross-officer request & unlisted isolation."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_officer1_gets_403_on_camp2_requests_and_unlisted_writes_camp1_only_postgres(self):
        """
        Through TestClient on rollback-isolated PostgreSQL data:
        - officer1 (camp 1) gets 403 for camp 2 on create request, view request, escalate, and cancel.
        - officer1 sending camp_id=2 to POST /requests/unlisted creates a row for camp 1 only and none for camp 2.
        """
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for cross-officer request isolation test")
                district_id = int(dist_row[0])

                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(item_type, 'Consumable') <> 'Service' ORDER BY item_id LIMIT 1;"
                )
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active non-service items seeded for cross-officer request isolation test")
                item_id = int(item_row[0])

                cur.execute("SELECT camp_id FROM camps WHERE camp_id IN (1, 2) ORDER BY camp_id;")
                existing_ids = {int(r[0]) for r in cur.fetchall()}
                for cid, cname in ((1, "Req Iso Camp 1"), (2, "Req Iso Camp 2")):
                    if cid not in existing_ids:
                        cur.execute(
                            "INSERT INTO camps (camp_id, name, district_id, latitude, longitude, capacity) VALUES (%s, %s, %s, 9.50, 76.34, 300);",
                            (cid, cname, district_id),
                        )

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Req Iso Disaster {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, 1, 'open', 50), (%s, 2, 'open', 60);",
                    (disaster_id, disaster_id),
                )

                off1_name = f"req_off1_{uuid.uuid4().hex[:8]}"
                off2_name = f"req_off2_{uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Req Officer 1', 'camp_officer', %s, TRUE) RETURNING user_id;",
                    (off1_name, district_id),
                )
                off1_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Req Officer 2', 'camp_officer', %s, TRUE) RETURNING user_id;",
                    (off2_name, district_id),
                )
                off2_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, 1), (%s, %s, 2);",
                    (disaster_id, off1_uid, disaster_id, off2_uid),
                )

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, 2, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, off2_uid),
                )
                camp2_req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 0, 'approved');",
                    (camp2_req_id, item_id),
                )

            test_conn = _RequestsSavepointConn(real_conn)
            off1_cookie = serializer.dumps(
                make_session_payload({"user_id": off1_uid, "username": off1_name, "role": "camp_officer"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", off1_cookie)

            with (
                patch("routers.requests_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                # 1. Cross-camp request routes return 403 for officer1 targeting camp 2
                checks = [
                    ("create request", client.post("/requests", json={"camp_id": 2, "items": [{"item_id": item_id, "qty": 5}]})),
                    ("view request html", client.get(f"/requests/{camp2_req_id}", headers={"Accept": "text/html"})),
                    ("view request json", client.get(f"/requests/{camp2_req_id}", headers={"Accept": "application/json"})),
                    ("escalate request", client.post(f"/requests/{camp2_req_id}/escalate", headers={"Accept": "application/json"})),
                    ("cancel request", client.post(f"/requests/{camp2_req_id}/cancel", headers={"Accept": "application/json"})),
                ]
                for label, resp in checks:
                    with self.subTest(route=label):
                        self.assertEqual(resp.status_code, 403, f"Expected 403 for {label}, got {resp.status_code}: {resp.text}")

                # 2. officer1 sending camp_id=2 to POST /requests/unlisted saves under camp 1 only and none for camp 2
                r_unlisted = client.post(
                    "/requests/unlisted",
                    json={
                        "camp_id": 2,
                        "item_name": "Solar Lantern",
                        "unit": "piece",
                        "qty": 10,
                        "reason": "Cross-camp spoofing check",
                    },
                )
                self.assertEqual(r_unlisted.status_code, 201, msg=r_unlisted.text)
                self.assertEqual(int(r_unlisted.json()["camp_id"]), 1)

            with real_conn.cursor() as cur:
                cur.execute("SELECT status, escalated FROM requests WHERE request_id = %s;", (camp2_req_id,))
                req2_status, req2_esc = cur.fetchone()
                self.assertEqual(req2_status, "pending")
                self.assertFalse(req2_esc)

                cur.execute(
                    "SELECT COUNT(*) FROM requests WHERE disaster_id = %s AND camp_id = 1;",
                    (disaster_id,),
                )
                self.assertEqual(int(cur.fetchone()[0]), 0)

                cur.execute(
                    "SELECT camp_id FROM unlisted_item_requests WHERE disaster_id = %s ORDER BY unlisted_id ASC;",
                    (disaster_id,),
                )
                unlisted_camps = [int(r[0]) for r in cur.fetchall()]
                self.assertEqual(unlisted_camps, [1])
        finally:
            real_conn.rollback()
            real_conn.close()


if __name__ == "__main__":
    unittest.main()
