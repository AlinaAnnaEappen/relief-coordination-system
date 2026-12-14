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


if __name__ == "__main__":
    unittest.main()
