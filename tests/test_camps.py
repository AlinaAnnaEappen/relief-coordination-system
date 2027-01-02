"""
test_camps.py (Owner: Member B)
==============================
Unit tests for camps_router.py (Task B2: Camp list, view, creation, and updates).

Validates:
1. Authorization boundaries (Officer own camp vs other camp 403, Admin privileges, Donor forbidden).
2. Operational field validation (occupancy non-negative, vulnerable counts <= occupancy, damage & access in 1..5).
3. Admin-only fields (officers cannot modify name, district, capacity, status, coordinates).
4. HTML update endpoints and API PUT responses.
"""

import sys
import os
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse
from typing import Optional
from decimal import Decimal
from fastapi import HTTPException

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Import real database and deps when available so TestClient route tests use real require_role;
# only fall back to mocks in isolated environments without dependencies.
try:
    import database  # noqa: F401
    import deps  # noqa: F401
except ImportError:
    if "database" not in sys.modules:
        sys.modules["database"] = MagicMock()
    if "deps" not in sys.modules:
        mock_deps = MagicMock()
        mock_deps.get_current_user = lambda request: {"role": "admin", "camp_id": None}
        mock_deps.require_role = lambda *roles: (lambda: {"role": "admin"})
        sys.modules["deps"] = mock_deps

import asyncio
import config
from fastapi.testclient import TestClient
from main import app
from deps import serializer, make_session_payload
from routers.camps_router import (
    _validate_and_save_camp_update,
    get_camp_allocations,
    close_camp_for_disaster,
    confirm_direct_camp_donation,
)


class TestCampUpdates(unittest.TestCase):
    """Test suite for camp update validation and authorization logic."""

    def _get_sample_camp(self, camp_id=1):
        return {
            "camp_id": camp_id,
            "name": "St. Mary HSS Camp",
            "district": "Alappuzha",
            "address": "Near Boat Jetty, Kuttanad",
            "latitude": Decimal("9.498100"),
            "longitude": Decimal("76.338800"),
            "capacity": 500,
            "occupancy": 200,
            "children_count": 40,
            "elderly_count": 30,
            "pregnant_count": 5,
            "disabled_count": 8,
            "damage_level": 3,
            "access_difficulty": 4,
            "status": "active",
            "last_supply_at": None,
            "created_at": "2026-08-10 10:00:00",
            "updated_at": "2026-08-10 10:00:00",
        }

    @patch("routers.camps_router.get_conn")
    def test_officer_can_update_own_camp(self, mock_get_conn):
        """Camp officer should successfully update operational fields of their assigned camp."""
        sample_camp = self._get_sample_camp(1)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.side_effect = [sample_camp, {**sample_camp, "occupancy": 250}]

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "username": "officer1"}
        input_data = {
            "occupancy": "250",
            "children_count": "50",
            "elderly_count": "35",
            "pregnant_count": "6",
            "disabled_count": "10",
            "damage_level": "4",
            "access_difficulty": "5",
        }

        updated_camp, form_state, errors = _validate_and_save_camp_update(
            camp_id=1,
            user=officer_user,
            input_data=input_data,
        )

        self.assertEqual(errors, [])
        self.assertIsNotNone(updated_camp)
        # Verify disaster_camps upsert and disaster-scoped camp_daily_updates insert were executed
        executed_queries = [c[0][0] for c in mock_cur.execute.call_args_list]
        self.assertTrue(any("INSERT INTO disaster_camps" in q for q in executed_queries))
        self.assertTrue(any("INSERT INTO camp_daily_updates" in q for q in executed_queries))
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.camps_router.get_conn")
    def test_occupancy_exceeding_capacity_fails_validation(self, mock_get_conn):
        """Occupancy strictly exceeding positive camp capacity must yield a validation error."""
        sample_camp = self._get_sample_camp(1)  # capacity=500
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = sample_camp

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "username": "officer1"}
        input_data = {
            "occupancy": "600",
            "children_count": "40",
            "elderly_count": "30",
            "pregnant_count": "5",
            "disabled_count": "8",
            "damage_level": "3",
            "access_difficulty": "4",
        }

        updated_camp, form_state, errors = _validate_and_save_camp_update(
            camp_id=1,
            user=officer_user,
            input_data=input_data,
        )

        self.assertIsNone(updated_camp)
        self.assertTrue(any("cannot exceed camp capacity" in e for e in errors))

    @patch("routers.camps_router.get_conn")
    def test_officer_cannot_update_other_camp(self, mock_get_conn):
        """Camp officer attempting to update a different camp must receive 403 Forbidden."""
        officer_user = {"role": "camp_officer", "camp_id": 1, "username": "officer1"}
        with self.assertRaises(HTTPException) as ctx:
            _validate_and_save_camp_update(
                camp_id=2,  # Camp 2, but officer is assigned to Camp 1
                user=officer_user,
                input_data={"occupancy": "100"},
            )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("own assigned camp", ctx.exception.detail)

    @patch("routers.camps_router.get_conn")
    def test_donor_cannot_update_camp(self, mock_get_conn):
        """Donors attempting to update any camp must receive 403 Forbidden."""
        donor_user = {"role": "donor", "username": "donor1"}
        with self.assertRaises(HTTPException) as ctx:
            _validate_and_save_camp_update(
                camp_id=1,
                user=donor_user,
                input_data={"occupancy": "100"},
            )
        self.assertEqual(ctx.exception.status_code, 403)

    @patch("routers.camps_router.get_conn")
    def test_subgroup_exceeding_occupancy_fails_validation(self, mock_get_conn):
        """Any vulnerable count strictly exceeding occupancy must yield a validation error."""
        sample_camp = self._get_sample_camp(1)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = sample_camp

        admin_user = {"role": "admin", "disaster_id": 1, "username": "admin1"}
        input_data = {
            "occupancy": "50",
            "children_count": "60",  # Greater than occupancy (50)
            "elderly_count": "10",
            "pregnant_count": "2",
            "disabled_count": "5",
            "damage_level": "2",
            "access_difficulty": "2",
        }

        updated_camp, form_state, errors = _validate_and_save_camp_update(
            camp_id=1,
            user=admin_user,
            input_data=input_data,
        )

        self.assertIsNone(updated_camp)
        self.assertTrue(any("Children count cannot be greater than occupancy" in e for e in errors))

    @patch("routers.camps_router.get_conn")
    def test_damage_and_access_out_of_bounds_fail_validation(self, mock_get_conn):
        """Damage level and access difficulty outside 1..5 must yield validation errors."""
        sample_camp = self._get_sample_camp(1)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = sample_camp

        admin_user = {"role": "admin", "disaster_id": 1, "username": "admin1"}
        input_data = {
            "occupancy": "100",
            "children_count": "20",
            "elderly_count": "10",
            "pregnant_count": "2",
            "disabled_count": "5",
            "damage_level": "6",       # Invalid: must be 1..5
            "access_difficulty": "0",  # Invalid: must be 1..5
        }

        updated_camp, form_state, errors = _validate_and_save_camp_update(
            camp_id=1,
            user=admin_user,
            input_data=input_data,
        )

        self.assertIsNone(updated_camp)
        self.assertTrue(any("Damage level must be between 1 and 5" in e for e in errors))
        self.assertTrue(any("Access difficulty must be between 1 and 5" in e for e in errors))

    @patch("routers.camps_router.get_conn")
    def test_admin_fields_silently_ignored_for_officers(self, mock_get_conn):
        """If an officer submits administrative fields (name, district, status), they are ignored."""
        sample_camp = self._get_sample_camp(1)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.side_effect = [sample_camp, sample_camp]

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1, "username": "officer1"}
        input_data = {
            "name": "Tampered Name",
            "status": "closed",
            "district": "Kottayam",
            "occupancy": "200",
            "children_count": "40",
            "elderly_count": "30",
            "pregnant_count": "5",
            "disabled_count": "8",
            "damage_level": "3",
            "access_difficulty": "4",
        }

        updated_camp, form_state, errors = _validate_and_save_camp_update(
            camp_id=1,
            user=officer_user,
            input_data=input_data,
        )

        self.assertEqual(errors, [])
        # Officer update must NOT execute UPDATE camps (admin metadata is ignored)
        executed_queries = [c[0][0] for c in mock_cur.execute.call_args_list]
        self.assertFalse(any("UPDATE camps" in q for q in executed_queries))
        self.assertTrue(any("INSERT INTO disaster_camps" in q for q in executed_queries))

    @patch("routers.camps_router.get_conn")
    def test_close_camp_cancels_requests_pledges_and_refunds_planned_allocations(self, mock_get_conn):
        """Closing a camp cancels open requests/pledges and refunds planned allocations to hub stock."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = {"camp_id": 1, "status": "open"}
        mock_cur.fetchall.side_effect = [
            [{"allocation_id": 7, "hub_id": 1, "item_id": 2, "qty": 25, "request_item_id": 9}],
            [],
        ]

        admin_user = {"role": "admin", "user_id": 1, "disaster_id": 1}
        dummy_req = MagicMock()
        dummy_req.headers = {"accept": "application/json"}
        res = asyncio.run(close_camp_for_disaster(camp_id=1, request=dummy_req, user=admin_user))
        self.assertEqual(res.status_code, 200)
        queries = [c[0][0] for c in mock_cur.execute.call_args_list]
        self.assertTrue(any("allocation_cancel_refund" in q for q in queries))
        self.assertTrue(any("UPDATE requests" in q and "cancelled" in q for q in queries))
        self.assertTrue(any("UPDATE donations" in q and "cancelled" in q for q in queries))
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.camps_router.get_conn")
    def test_close_camp_locks_stock_in_sorted_order_and_skips_movement_when_no_stock_change(self, mock_get_conn):
        """close_camp locks stock in sorted (hub_id, item_id) order, upserts stock, and skips movement if allocation already changed."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        # Simulate unsorted fetch order (hub 2, item 10) then (hub 1, item 5), plus empty allocation_batches
        mock_cur.fetchall.side_effect = [
            [
                {"allocation_id": 8, "hub_id": 2, "item_id": 10, "qty": 15, "request_item_id": None},
                {"allocation_id": 7, "hub_id": 1, "item_id": 5, "qty": 20, "request_item_id": None},
            ],
            [],
        ]
        # fetchone sequence:
        # 1) disaster_camps FOR UPDATE
        # 2) stock FOR UPDATE lock (1, 5) -> None (missing stock row)
        # 3) stock FOR UPDATE lock (2, 10) -> {"qty_available": 50}
        # 4) UPDATE allocations (id=8) RETURNING -> {"allocation_id": 8}
        # 5) INSERT INTO stock ... ON CONFLICT RETURNING -> {"qty_available": 65}
        # 6) UPDATE allocations (id=7) RETURNING -> None (already cancelled concurrently; skip stock & movement)
        mock_cur.fetchone.side_effect = [
            {"camp_id": 1, "status": "open"},
            None,
            {"qty_available": 50},
            {"allocation_id": 8},
            {"qty_available": 65},
            None,
        ]

        admin_user = {"role": "admin", "user_id": 1, "disaster_id": 1}
        dummy_req = MagicMock()
        dummy_req.headers = {"accept": "application/json"}
        res = asyncio.run(close_camp_for_disaster(camp_id=1, request=dummy_req, user=admin_user))
        self.assertEqual(res.status_code, 200)

        calls = [(c[0][0], c[0][1] if len(c[0]) > 1 else ()) for c in mock_cur.execute.call_args_list]
        planned_q = next(q for q, _ in calls if "FROM allocations a" in q)
        self.assertIn("ORDER BY a.hub_id ASC, a.item_id ASC, a.allocation_id ASC", planned_q)

        lock_idx_pairs = [
            (idx, params)
            for idx, (q, params) in enumerate(calls)
            if "FROM stock" in q and "FOR UPDATE" in q
        ]
        self.assertEqual([p for _, p in lock_idx_pairs], [(1, 5), (2, 10)])
        first_alloc_update_idx = next(idx for idx, (q, _) in enumerate(calls) if "UPDATE allocations" in q)
        self.assertTrue(all(idx < first_alloc_update_idx for idx, _ in lock_idx_pairs))

        stock_upserts = [(q, p) for q, p in calls if "INSERT INTO stock (" in q]
        self.assertEqual(len(stock_upserts), 1)
        self.assertIn("ON CONFLICT (hub_id, item_id)", stock_upserts[0][0])
        self.assertEqual(stock_upserts[0][1], (2, 10, 15))

        mv_inserts = [p for q, p in calls if "INSERT INTO stock_movements" in q]
        self.assertEqual(len(mv_inserts), 1)
        self.assertEqual(mv_inserts[0], (2, 10, 15, 8, 1))
        self.assertTrue(mock_conn.commit.called)

    @patch("routers.camps_router.get_conn")
    def test_officer_confirms_direct_camp_donation(self, mock_get_conn):
        """Camp officer confirms receipt of pledged direct-to-camp donation atomically with lock order & no LEAST clamp."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.side_effect = [
            {"donation_id": 5, "disaster_id": 1, "destination_type": "camp", "assigned_camp_id": 1, "status": "pledged"},
            {"status": "open"},
            {"request_id": 12},
        ]
        mock_cur.fetchall.side_effect = [
            [{"item_id": 2, "request_item_id": 10, "qty": 15}],
            [{"request_item_id": 10, "request_id": 12, "item_id": 2, "qty_requested": 15, "qty_allocated": 0}],
            [{"donation_id": 5, "disaster_id": 1, "destination_type": "camp", "assigned_camp_id": 1, "status": "pledged", "expires_at": None, "is_expired": False}],
            [{"qty_requested": 15, "qty_allocated": 15, "approval_status": "approved"}],
        ]
        officer_user = {"role": "camp_officer", "user_id": 2, "camp_id": 1, "disaster_id": 1}
        dummy_req = MagicMock()
        dummy_req.headers = {"accept": "application/json"}
        res = asyncio.run(confirm_direct_camp_donation(camp_id=1, donation_id=5, request=dummy_req, user=officer_user))
        self.assertEqual(res.status_code, 200)
        self.assertTrue(mock_conn.commit.called)

        queries = [c[0][0] for c in mock_cur.execute.call_args_list]
        adv_idx = next(i for i, q in enumerate(queries) if "pg_advisory_xact_lock" in q)
        ri_lock_idx = next(i for i, q in enumerate(queries) if "FOR UPDATE OF ri" in q)
        don_lock_idx = next(i for i, q in enumerate(queries) if "FOR UPDATE OF d" in q)
        self.assertLess(adv_idx, ri_lock_idx)
        self.assertLess(ri_lock_idx, don_lock_idx)

        ri_updates = [q for q in queries if "UPDATE request_items" in q]
        self.assertEqual(len(ri_updates), 1)
        self.assertNotIn("LEAST", ri_updates[0].upper())
        self.assertIn("qty_allocated = qty_allocated + %s", ri_updates[0])
        self.assertTrue(any("UPDATE donations SET status = 'received'" in q for q in queries))


class TestCampAllocations(unittest.TestCase):
    """Test suite for Task B4: What is coming (Camp Allocations & Supplies)."""

    def _get_sample_camp(self, camp_id=1):
        return {
            "camp_id": camp_id,
            "name": "St. Mary HSS Camp",
            "district": "Alappuzha",
            "status": "active",
            "last_supply_at": None,
        }

    def _get_sample_allocations(self):
        return [
            {
                "allocation_id": 10,
                "run_id": 1,
                "camp_id": 1,
                "hub_id": 1,
                "item_id": 2,
                "request_item_id": 5,
                "qty": 50,
                "allocation_status": "dispatched",
                "allocated_at": "2026-08-15 12:00:00",
                "item_code": "FW01",
                "item_name": "Rice",
                "group_code": "FW",
                "unit": "kg",
                "emergency_eligible": False,
                "hub_name": "Test Hub Alappuzha",
                "hub_district": "Alappuzha",
                "request_id": 101,
                "request_status": "partially_allocated",
            }
        ]

    @patch("routers.camps_router.get_conn")
    def test_officer_can_view_own_camp_allocations(self, mock_get_conn):
        """Camp officer can view allocations for their assigned camp."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_sample_camp(1)
        mock_cur.fetchall.return_value = self._get_sample_allocations()

        officer_user = {"role": "camp_officer", "camp_id": 1, "disaster_id": 1}
        dummy_req = MagicMock()

        res = asyncio.run(
            get_camp_allocations(camp_id=1, request=dummy_req, format="json", user=officer_user)
        )
        self.assertEqual(res.status_code, 200)

    @patch("routers.camps_router.get_conn")
    def test_officer_cannot_view_other_camp_allocations(self, mock_get_conn):
        """Camp officer requesting another camp's allocations must receive 403 Forbidden."""
        officer_user = {"role": "camp_officer", "camp_id": 1}
        dummy_req = MagicMock()

        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(
                get_camp_allocations(camp_id=2, request=dummy_req, user=officer_user)
            )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("own assigned camp", ctx.exception.detail)

    @patch("routers.camps_router.get_conn")
    def test_admin_can_view_any_camp_allocations(self, mock_get_conn):
        """Admin can view allocations for any camp."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = self._get_sample_camp(2)
        mock_cur.fetchall.return_value = []

        admin_user = {"role": "admin", "camp_id": None, "disaster_id": 1}
        dummy_req = MagicMock()

        res = asyncio.run(
            get_camp_allocations(camp_id=2, request=dummy_req, format="json", user=admin_user)
        )
        self.assertEqual(res.status_code, 200)

    @patch("routers.camps_router.get_conn")
    def test_donor_forbidden_from_allocations(self, mock_get_conn):
        """Donors must not have permission to view camp allocations (403 Forbidden)."""
        donor_user = {"role": "donor"}
        dummy_req = MagicMock()

        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(
                get_camp_allocations(camp_id=1, request=dummy_req, user=donor_user)
            )
        self.assertEqual(ctx.exception.status_code, 403)


class TestCampAssessmentEngineAndMigration004(unittest.TestCase):
    """Tests for engines/assessment_engine.py and migrations/004_scale_and_camp_assessment.sql."""

    def test_all_zero_and_all_max_scores(self):
        """All-zero answers yield 0 Minor; all-max answers yield 16 Severe."""
        from engines.assessment_engine import score_assessment

        zero_res = score_assessment(
            {"q1": 0, "q2": 0, "q3": 0, "q4": 0, "q5": 0, "q6": 0, "q7": 0, "q8": 0}
        )
        self.assertEqual(zero_res, {"part_a": 0, "part_b": 0, "total": 0, "tier": "Minor"})

        max_res = score_assessment(
            {"q1": 2, "q2": 2, "q3": 2, "q4": 2, "q5": 2, "q6": 2, "q7": 2, "q8": 2}
        )
        self.assertEqual(max_res, {"part_a": 8, "part_b": 8, "total": 16, "tier": "Severe"})

    def test_tier_boundaries_and_subtotals(self):
        """Boundary totals (5, 6, 11, 12) and Part A/B subtotals are exact."""
        from engines.assessment_engine import score_assessment

        # total=5 (Part A=3, Part B=2) -> Minor
        b5 = score_assessment(
            {"q1": 2, "q2": 1, "q3": 0, "q4": 0, "q5": 1, "q6": 1, "q7": 0, "q8": 0}
        )
        self.assertEqual(b5, {"part_a": 3, "part_b": 2, "total": 5, "tier": "Minor"})

        # total=6 (Part A=4, Part B=2) -> Moderate
        b6 = score_assessment(
            {"q1": 2, "q2": 0, "q3": 2, "q4": 0, "q5": 1, "q6": 1, "q7": 0, "q8": 0}
        )
        self.assertEqual(b6, {"part_a": 4, "part_b": 2, "total": 6, "tier": "Moderate"})

        # total=11 (Part A=5, Part B=6) -> Moderate
        b11 = score_assessment(
            {"q1": 2, "q2": 2, "q3": 0, "q4": 1, "q5": 2, "q6": 2, "q7": 1, "q8": 1}
        )
        self.assertEqual(b11, {"part_a": 5, "part_b": 6, "total": 11, "tier": "Moderate"})

        # total=12 (Part A=6, Part B=6) -> Severe
        b12 = score_assessment(
            {"q1": 2, "q2": 1, "q3": 2, "q4": 1, "q5": 2, "q6": 2, "q7": 1, "q8": 1}
        )
        self.assertEqual(b12, {"part_a": 6, "part_b": 6, "total": 12, "tier": "Severe"})

    def test_missing_unknown_value_and_unknown_key_raise_value_error(self):
        """Missing questions, invalid option scores (e.g. q3=1), and unknown keys raise ValueError."""
        from engines.assessment_engine import score_assessment

        valid = {"q1": 0, "q2": 1, "q3": 2, "q4": 1, "q5": 0, "q6": 1, "q7": 2, "q8": 1}

        missing = {k: v for k, v in valid.items() if k != "q8"}
        with self.assertRaises(ValueError):
            score_assessment(missing)

        bad_q3 = {**valid, "q3": 1}  # Q3 allows only 0 or 2
        with self.assertRaises(ValueError):
            score_assessment(bad_q3)

        bad_val = {**valid, "q1": 5}
        with self.assertRaises(ValueError):
            score_assessment(bad_val)

        unknown_key = {**valid, "q9": 1}
        with self.assertRaises(ValueError):
            score_assessment(unknown_key)

    @patch("engines.assessment_engine.get_conn")
    def test_apply_assessment_respects_damage_override(self, mock_get_conn):
        """When damage_override is TRUE, manual damage_level is preserved across disaster_camps & camp_daily_updates."""
        from engines.assessment_engine import apply_assessment

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = {
            "camp_id": 1,
            "occupancy": 120,
            "children_count": 20,
            "elderly_count": 15,
            "pregnant_count": 2,
            "disabled_count": 4,
            "damage_level": 5,         # Manual admin override set to 5
            "access_difficulty": 2,
            "damage_override": True,
        }

        # Answers score total=0 (Minor -> computed damage_level=1), but override must preserve 5
        result = apply_assessment(
            disaster_id=1,
            camp_id=1,
            answers={"q1": 0, "q2": 0, "q3": 0, "q4": 0, "q5": 0, "q6": 0, "q7": 0, "q8": 0},
            updated_by=2,
        )

        self.assertTrue(result["damage_override"])
        self.assertTrue(result["manual_damage_preserved"])
        self.assertEqual(result["computed_levels"]["damage_level"], 1)
        self.assertEqual(result["applied_damage_level"], 5)

        update_dc_params = mock_cur.execute.call_args_list[1][0][1]
        self.assertEqual(update_dc_params[2], 5)  # disaster_camps.damage_level stays 5

        upsert_daily_params = mock_cur.execute.call_args_list[2][0][1]
        self.assertEqual(upsert_daily_params[7], 5)  # camp_daily_updates.damage_level stays 5
        self.assertTrue(mock_conn.commit.called)

    def test_migration_004_is_non_destructive_and_idempotent(self):
        """004 SQL file has no DROP/TRUNCATE/DELETE and uses IF NOT EXISTS on every ALTER and CREATE INDEX."""
        import re

        sql_path = os.path.join(PROJECT_ROOT, "migrations", "004_scale_and_camp_assessment.sql")
        with open(sql_path, encoding="utf-8") as fh:
            sql_text = fh.read()

        upper_sql = sql_text.upper()
        for forbidden in ("DROP", "TRUNCATE", "DELETE"):
            self.assertIsNone(
                re.search(rf"\b{forbidden}\b", upper_sql),
                f"Forbidden keyword {forbidden} found in 004 migration.",
            )

        # Verify every ALTER TABLE block has ADD COLUMN IF NOT EXISTS
        statements = [s.strip() for s in sql_text.split(";") if s.strip()]
        alter_stmts = [s for s in statements if "ALTER TABLE" in s.upper()]
        index_stmts = [s for s in statements if "CREATE INDEX" in s.upper()]
        self.assertTrue(len(alter_stmts) >= 3)
        self.assertEqual(len(index_stmts), 4)
        for stmt in alter_stmts:
            self.assertIn("ADD COLUMN IF NOT EXISTS", stmt.upper())
        for stmt in index_stmts:
            self.assertIn("CREATE INDEX IF NOT EXISTS", stmt.upper())


class TestCampSetupAssessmentRoutes(unittest.TestCase):
    """Route tests for /camps/{id}/update, /camps/{id}/setup, and PUT /camps/{id} with 8-Q assessment & checklist."""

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

    def _sample_camp(self, damage_override=False, damage_level=1):
        return {
            "camp_id": 1,
            "name": "St. Mary HSS Camp",
            "district_id": 4,
            "district": "Alappuzha",
            "lsg": "Ambalapuzha",
            "village": "Ambalapuzha",
            "camp_type": "School",
            "disabled_friendly": True,
            "address": "Near Boat Jetty",
            "latitude": Decimal("9.498100"),
            "longitude": Decimal("76.338800"),
            "capacity": 500,
            "occupancy": 200,
            "children_count": 40,
            "elderly_count": 30,
            "pregnant_count": 5,
            "disabled_count": 8,
            "damage_level": damage_level,
            "access_difficulty": 1,
            "damage_override": damage_override,
            "opening_checklist_json": None,
            "damage_assessment_json": None,
            "status": "open",
            "last_supply_at": None,
            "created_at": "2026-12-10 10:00:00",
            "updated_at": "2026-12-10 10:00:00",
        }

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    @patch("routers.camps_router.get_conn")
    def test_full_8_answers_via_setup_and_put_computes_and_saves_levels(self, mock_get_conn):
        """POST /camps/{id}/setup and PUT /camps/{id} with all 8 answers compute and persist assessment."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        base_camp = self._sample_camp(damage_override=False, damage_level=1)
        mock_cur.fetchone.side_effect = [
            base_camp,
            {**base_camp, "occupancy": 180},
            base_camp,  # apply_assessment FOR UPDATE read
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/camps/1/setup",
            json={
                "occupancy": 180,
                "q1": 2, "q2": 2, "q3": 2, "q4": 2,  # Part A = 8
                "q5": 2, "q6": 2, "q7": 2, "q8": 2,  # Part B = 8 -> Total 16 -> dmg=5, acc=5
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["damage_level"], 5)
        self.assertEqual(body["access_difficulty"], 5)
        self.assertEqual(body["assessment"]["scores"], {"part_a": 8, "part_b": 8, "total": 16, "tier": "Severe"})
        self.assertTrue(mock_conn.commit.called)

        # Also verify HTML form submission via POST /camps/{id}/update with fields q1..q8
        mock_cur.fetchone.side_effect = [
            base_camp,
            {**base_camp, "occupancy": 180},
            base_camp,
        ]
        resp_form = client.post(
            "/camps/1/update",
            data={
                "occupancy": "180",
                "q1": "0", "q2": "1", "q3": "0", "q4": "1",
                "q5": "1", "q6": "0", "q7": "1", "q8": "0",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp_form.status_code, 303)

    @patch("routers.camps_router.get_conn")
    def test_partial_8_answers_return_422(self, mock_get_conn):
        """Submitting fewer than all 8 answers returns 422 without guessing or committing."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = self._sample_camp()

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/camps/1/setup",
            json={"occupancy": 180, "q1": 1, "q2": 1, "q3": 0},
        )
        self.assertEqual(resp.status_code, 422)
        self.assertTrue(any("Missing assessment question" in e for e in resp.json()["errors"]))
        mock_conn.commit.assert_not_called()

    @patch("routers.camps_router.get_conn")
    def test_officer_cannot_set_damage_override_or_manual_damage_when_answers_present(self, mock_get_conn):
        """Officer sending damage_override=True and manual damage_level=5 is silently ignored."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        base_camp = self._sample_camp(damage_override=False, damage_level=1)
        mock_cur.fetchone.side_effect = [
            base_camp,
            {**base_camp, "damage_override": False},
            {**base_camp, "damage_override": False},  # apply_assessment FOR UPDATE sees damage_override=False
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/camps/1/setup",
            json={
                "occupancy": 150,
                "damage_override": True,  # must be ignored for camp_officer
                "damage_level": 5,        # must not override computed level=1 from all-zero q1..q8
                "q1": 0, "q2": 0, "q3": 0, "q4": 0,
                "q5": 0, "q6": 0, "q7": 0, "q8": 0,
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertFalse(body["damage_override"])
        self.assertEqual(body["damage_level"], 1)

    @patch("routers.camps_router.get_conn")
    def test_admin_can_set_damage_override_and_preserve_manual_damage_level(self, mock_get_conn):
        """Admin setting damage_override=True preserves manual damage_level even when 8 answers compute lower."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        base_camp = self._sample_camp(damage_override=False, damage_level=1)
        mock_cur.fetchone.side_effect = [
            base_camp,
            {**base_camp, "damage_override": True, "damage_level": 5},
            {**base_camp, "damage_override": True, "damage_level": 5},  # apply_assessment sees override=True, dmg=5
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        resp = client.put(
            "/camps/1",
            json={
                "occupancy": 150,
                "damage_override": True,
                "damage_level": 5,
                "q1": 0, "q2": 0, "q3": 0, "q4": 0,
                "q5": 0, "q6": 0, "q7": 0, "q8": 0,
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["damage_override"])
        self.assertEqual(body["damage_level"], 5)
        self.assertTrue(body["assessment"]["manual_damage_preserved"])

    @patch("routers.camps_router.get_conn")
    def test_no_answers_submitted_preserves_existing_update_behavior(self, mock_get_conn):
        """Submitting /camps/{id}/update without q1..q8 keeps manual damage_level & access_difficulty."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        base_camp = self._sample_camp(damage_override=False, damage_level=1)
        mock_cur.fetchone.side_effect = [
            base_camp,
            {**base_camp, "occupancy": 210, "damage_level": 3, "access_difficulty": 4},
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.put(
            "/camps/1",
            json={"occupancy": 210, "damage_level": 3, "access_difficulty": 4},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["damage_level"], 3)
        self.assertEqual(body["access_difficulty"], 4)
        self.assertNotIn("assessment", body)

    @patch("routers.camps_router.get_conn")
    def test_opening_checklist_saved_and_non_object_returns_422(self, mock_get_conn):
        """Dict opening checklist is saved; non-object checklist payloads return 422."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        base_camp = self._sample_camp()
        checklist = {"water_available": True, "toilets_functional": True, "power_working": False}
        mock_cur.fetchone.side_effect = [
            base_camp,
            {**base_camp, "opening_checklist_json": checklist},
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp_ok = client.post(
            "/camps/1/setup",
            json={"occupancy": 100, "opening_checklist": checklist},
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.json()["opening_checklist_json"], checklist)

        # Non-object checklist (list) must fail with 422
        mock_cur.fetchone.side_effect = None
        mock_cur.fetchone.return_value = base_camp
        resp_bad = client.post(
            "/camps/1/setup",
            json={"occupancy": 100, "opening_checklist": ["water_available"]},
        )
        self.assertEqual(resp_bad.status_code, 422)
        self.assertTrue(any("JSON object" in e for e in resp_bad.json()["errors"]))


class TestCampsPaginationAndFilters(unittest.TestCase):
    """Tests for Day 5 GET /camps pagination, open-default, filtering, and ?format=json compatibility."""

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

    def _sample_row(self, camp_id=1, name="St. Mary Camp", district="Alappuzha", status="active"):
        return {
            "camp_id": camp_id,
            "name": name,
            "district": district,
            "capacity": 400,
            "occupancy": 120,
            "damage_level": 2,
            "access_difficulty": 1,
            "status": status,
        }

    @patch("routers.camps_router.get_conn")
    def test_camps_pagination_math_clamping_cap_and_422(self, mock_get_conn):
        """Verify total_pages math, per_page cap at 50, page < 1 clamping, out-of-range page, and 422."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        for total, expected_pages in ((0, 1), (50, 1), (51, 2)):
            mock_cur.fetchone.side_effect = [{"total_count": total}]
            mock_cur.fetchall.side_effect = [[self._sample_row()] if total else []]
            r = client.get("/camps?format=json&page=1")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["total_count"], total)
            self.assertEqual(body["total_pages"], expected_pages)
            self.assertEqual(body["page"], 1)
            self.assertEqual(body["per_page"], 50)
            self.assertIsInstance(body["camps"], list)

        # Clamping & cap
        mock_cur.fetchone.side_effect = [{"total_count": 75}]
        mock_cur.fetchall.side_effect = [[]]
        r_clamp = client.get("/camps?format=json&page=0&per_page=200")
        self.assertEqual(r_clamp.status_code, 200)
        self.assertEqual(r_clamp.json()["page"], 1)
        self.assertEqual(r_clamp.json()["per_page"], 50)

        # Out-of-range high page returns empty camps without 500
        mock_cur.fetchone.side_effect = [{"total_count": 6}]
        mock_cur.fetchall.side_effect = [[]]
        r_high = client.get("/camps?format=json&page=999")
        self.assertEqual(r_high.status_code, 200)
        self.assertEqual(r_high.json()["camps"], [])
        self.assertEqual(r_high.json()["total_count"], 6)
        self.assertEqual(r_high.json()["total_pages"], 1)

        # Non-integer query params yield 422
        self.assertEqual(client.get("/camps?page=abc&format=json").status_code, 422)
        self.assertEqual(client.get("/camps?per_page=xyz&format=json").status_code, 422)

    @patch("routers.camps_router.get_conn")
    def test_camps_default_open_and_status_filters_and_like_escape(self, mock_get_conn):
        """HTML defaults to status=open, status=all drops status filter, and q escapes % and _ literally."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        # Default HTML GET /camps -> dc.status = 'open', LIMIT 50
        mock_cur.fetchone.side_effect = [{"total_count": 1}]
        mock_cur.fetchall.side_effect = [[self._sample_row()]]
        r_html = client.get("/camps")
        self.assertEqual(r_html.status_code, 200)
        self.assertIn("St. Mary Camp", r_html.text)
        count_sql = mock_cur.execute.call_args_list[-2][0][0]
        page_sql, page_params = mock_cur.execute.call_args_list[-1][0]
        self.assertIn("dc.status = 'open'", count_sql)
        self.assertIn("LIMIT %s OFFSET %s", page_sql)
        self.assertEqual(page_params[-2:], (50, 0))

        # ?status=all -> omits dc.status filter
        mock_cur.fetchone.side_effect = [{"total_count": 6377}]
        mock_cur.fetchall.side_effect = [[self._sample_row()]]
        r_all = client.get("/camps?format=json&status=all")
        self.assertEqual(r_all.status_code, 200)
        all_sql = mock_cur.execute.call_args_list[-2][0][0]
        self.assertNotIn("dc.status", all_sql)
        self.assertEqual(r_all.json()["status"], "all")

        # ?district= and ?q= with % and _ escaped literally
        mock_cur.fetchone.side_effect = [{"total_count": 1}]
        mock_cur.fetchall.side_effect = [[self._sample_row(name="100%_School", district="Ernakulam")]]
        r_search = client.get("/camps?format=json&district=Ernakulam&q=100%25_School")
        self.assertEqual(r_search.status_code, 200)
        search_sql, search_params = mock_cur.execute.call_args_list[-2][0]
        self.assertIn("LOWER(d.name) = LOWER(%s)", search_sql)
        self.assertIn("c.name ILIKE %s ESCAPE", search_sql)
        self.assertIn("Ernakulam", search_params)
        self.assertIn(r"%100\%\_School%", search_params)

    @patch("routers.camps_router.get_conn")
    def test_camps_officer_always_sees_own_camp_unless_status_explicit(self, mock_get_conn):
        """Camp officer sees own camp without default dc.status='open' unless ?status= is passed."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)

        mock_cur.fetchone.side_effect = [{"total_count": 1}]
        mock_cur.fetchall.side_effect = [[self._sample_row(camp_id=1, status="closed")]]
        r_default = client.get("/camps")
        self.assertEqual(r_default.status_code, 200)
        sql_default, params_default = mock_cur.execute.call_args_list[-2][0]
        self.assertIn("c.camp_id = %s", sql_default)
        self.assertNotIn("dc.status = 'open'", sql_default)
        self.assertEqual(params_default, (1, 1))

        # Explicit ?status=open adds filter
        mock_cur.fetchone.side_effect = [{"total_count": 0}]
        mock_cur.fetchall.side_effect = [[]]
        r_open = client.get("/camps?format=json&status=open")
        self.assertEqual(r_open.status_code, 200)
        sql_open = mock_cur.execute.call_args_list[-2][0][0]
        self.assertIn("dc.status = 'open'", sql_open)

    @patch("routers.camps_router.get_conn")
    def test_camps_format_json_bare_list_when_unfiltered_vs_paginated_object(self, mock_get_conn):
        """GET /camps?format=json returns bare list when no page/per_page/status/district/q is given."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        mock_cur.fetchall.side_effect = [[self._sample_row(1), self._sample_row(2)]]
        r_legacy = client.get("/camps?format=json")
        self.assertEqual(r_legacy.status_code, 200)
        self.assertIsInstance(r_legacy.json(), list)
        self.assertEqual(len(r_legacy.json()), 2)

        mock_cur.fetchone.side_effect = [{"total_count": 2}]
        mock_cur.fetchall.side_effect = [[self._sample_row(1)]]
        r_paginated = client.get("/camps?format=json&per_page=1")
        self.assertEqual(r_paginated.status_code, 200)
        self.assertIsInstance(r_paginated.json(), dict)
        self.assertEqual(r_paginated.json()["total_pages"], 2)

    @patch("routers.camps_router.get_conn")
    def test_setup_route_rejects_invalid_q3_score_with_422(self, mock_get_conn):
        """POST /camps/{id}/setup with invalid Q3 value (1, when Q3 allows 0 or 2) returns 422 without commit."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cur.fetchone.return_value = {
            **self._sample_row(camp_id=1),
            "district_id": 4,
            "lsg": "Ambalapuzha",
            "village": "Ambalapuzha",
            "camp_type": "School",
            "disabled_friendly": True,
            "address": "Near Boat Jetty",
            "latitude": Decimal("9.498100"),
            "longitude": Decimal("76.338800"),
            "capacity": 400,
            "children_count": 10,
            "elderly_count": 5,
            "pregnant_count": 2,
            "disabled_count": 3,
            "damage_override": False,
            "opening_checklist_json": None,
            "damage_assessment_json": None,
            "last_supply_at": None,
            "created_at": "2026-12-10 10:00:00",
            "updated_at": "2026-12-10 10:00:00",
        }

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        resp = client.post(
            "/camps/1/setup",
            json={
                "occupancy": 120,
                "q1": 1, "q2": 1, "q3": 1, "q4": 0,
                "q5": 1, "q6": 0, "q7": 1, "q8": 0,
            },
        )
        self.assertEqual(resp.status_code, 422)
        self.assertTrue(any("Invalid answer value" in e for e in resp.json()["errors"]))
        mock_conn.commit.assert_not_called()

    @patch("routers.camps_router.get_conn")
    def test_camps_district_filter_with_pagination_and_status(self, mock_get_conn):
        """GET /camps combines ?district=, ?status=all, ?page=, and ?per_page= cleanly."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        mock_cur.fetchone.side_effect = [{"total_count": 25}]
        mock_cur.fetchall.side_effect = [[self._sample_row(camp_id=11, district="Alappuzha")]]
        resp = client.get("/camps?format=json&district=Alappuzha&status=all&page=2&per_page=10")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total_count"], 25)
        self.assertEqual(body["total_pages"], 3)
        self.assertEqual(body["page"], 2)
        self.assertEqual(body["per_page"], 10)
        self.assertEqual(body["district"], "Alappuzha")
        count_sql, count_params = mock_cur.execute.call_args_list[-2][0]
        page_sql, page_params = mock_cur.execute.call_args_list[-1][0]
        self.assertIn("LOWER(d.name) = LOWER(%s)", count_sql)
        self.assertNotIn("dc.status", count_sql)
        self.assertEqual(count_params, (1, "Alappuzha"))
        self.assertIn("LIMIT %s OFFSET %s", page_sql)
        self.assertEqual(page_params[-2:], (10, 10))

    @patch("routers.camps_router.get_conn")
    def test_camps_negative_page_and_non_positive_per_page_clamped(self, mock_get_conn):
        """GET /camps clamps negative page and per_page <= 0 on both JSON and HTML without 500 or 422."""
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)

        for query in ("page=-3&per_page=0", "page=-1&per_page=-10"):
            with self.subTest(query=query):
                mock_cur.fetchone.side_effect = [{"total_count": 12}]
                mock_cur.fetchall.side_effect = [[self._sample_row(1)]]
                r_json = client.get(f"/camps?format=json&status=all&{query}")
                self.assertEqual(r_json.status_code, 200)
                body = r_json.json()
                self.assertEqual(body["page"], 1)
                self.assertEqual(body["per_page"], 1)
                page_sql, page_params = mock_cur.execute.call_args_list[-1][0]
                self.assertIn("LIMIT %s OFFSET %s", page_sql)
                self.assertEqual(page_params[-2:], (1, 0))

                mock_cur.fetchone.side_effect = [{"total_count": 12}]
                mock_cur.fetchall.side_effect = [[self._sample_row(1)]]
                r_html = client.get(f"/camps?status=all&{query}")
                self.assertEqual(r_html.status_code, 200)


def _live_db_available() -> bool:
    try:
        conn = database.get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.camp_hub_blocks');")
                row = cur.fetchone()
                return bool(row and row[0] is not None)
        finally:
            conn.close()
    except Exception:
        return False


class _CampBlockSavepointConn:
    """Intercepts router commit()/rollback()/close() via SAVEPOINT so nothing is persisted."""

    def __init__(self, real_conn):
        self._conn = real_conn
        self._set_savepoint()

    def _set_savepoint(self):
        with self._conn.cursor() as cur:
            cur.execute("SAVEPOINT sp_camp_block_test;")

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        self._set_savepoint()

    def rollback(self):
        with self._conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT sp_camp_block_test;")

    def close(self):
        pass


class TestCampHubBlockRoutesMocked(unittest.TestCase):
    """Mocked route, RBAC, validation, and idempotency tests for /block-hub and /unblock-hub."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer 1", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None},
            3: {"user_id": 3, "username": "officer2", "full_name": "Officer 2", "role": "camp_officer", "disaster_id": 1, "camp_id": 2, "hub_id": None},
            4: {"user_id": 4, "username": "donor1", "full_name": "Donor", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None},
            5: {"user_id": 5, "username": "hub1", "full_name": "Hub Coord", "role": "hub_coordinator", "disaster_id": 1, "camp_id": None, "hub_id": 1},
        }
        self.cookies = {
            uid: serializer.dumps(make_session_payload(u))
            for uid, u in self.users.items()
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    def test_block_hub_admin_and_assigned_officer_creates_block_and_html_redirects(self):
        """Admin and the camp's own assigned officer can block a hub via JSON or HTML form."""
        mock_conn, mock_cur = self._mock_conn()
        mock_cur.fetchone.side_effect = [
            {"camp_id": 1, "status": "open"},
            {"hub_id": 3, "status": "active"},
            {"block_id": 91, "disaster_id": 1, "camp_id": 1, "hub_id": 3, "reason": "Bridge flooded", "blocked_at": "2026-12-15T08:00:00Z", "cleared_at": None},
            # Second call: assigned camp_officer HTML form post
            {"camp_id": 1, "status": "open"},
            {"hub_id": 3, "status": "active"},
            {"block_id": 92, "disaster_id": 1, "camp_id": 1, "hub_id": 3, "reason": "Landslide", "blocked_at": "2026-12-15T08:05:00Z", "cleared_at": None},
        ]

        client = TestClient(app)
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            client.cookies.set("session_user", self.cookies[1])
            r_json = client.post("/camps/1/block-hub", json={"hub_id": 3, "reason": "Bridge flooded"})
            self.assertEqual(r_json.status_code, 200)
            body = r_json.json()
            self.assertTrue(body["blocked"])
            self.assertFalse(body["already_blocked"])
            self.assertEqual(body["block_id"], 91)
            self.assertEqual(body["camp_id"], 1)
            self.assertEqual(body["hub_id"], 3)

            client.cookies.set("session_user", self.cookies[2])
            r_html = client.post(
                "/camps/1/block-hub",
                data={"hub_id": "3", "reason": "Landslide"},
                follow_redirects=False,
            )
            self.assertEqual(r_html.status_code, 303)
            self.assertEqual(r_html.headers["location"], "/camps/1/update")
        self.assertEqual(mock_conn.commit.call_count, 2)

    def test_block_hub_and_unblock_hub_rbac_401_403(self):
        """Unauthenticated gets 401; wrong camp officer, donor, and hub coordinator get 403."""
        client = TestClient(app)
        for path in ("/camps/1/block-hub", "/camps/1/unblock-hub"):
            r_unauth = client.post(path, json={"hub_id": 1})
            self.assertEqual(r_unauth.status_code, 401)

        with (
            patch("routers.camps_router.get_conn") as mock_get_conn,
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            for uid in (3, 4, 5):  # officer for camp 2, donor, hub_coordinator
                client.cookies.set("session_user", self.cookies[uid])
                for path in ("/camps/1/block-hub", "/camps/1/unblock-hub"):
                    r = client.post(path, json={"hub_id": 1})
                    self.assertEqual(r.status_code, 403, f"Expected 403 for uid={uid} on {path}")
            mock_get_conn.assert_not_called()

    def test_block_hub_unknown_camp_or_hub_404_inactive_hub_400_and_invalid_hub_422(self):
        """Unknown camp/hub returns 404, inactive hub on block returns 400, non-int hub_id returns 422."""
        mock_conn, mock_cur = self._mock_conn()
        client = TestClient(app)
        client.cookies.set("session_user", self.cookies[1])

        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Missing / invalid hub_id -> 422 without opening DB
            self.assertEqual(client.post("/camps/1/block-hub", json={"hub_id": "abc"}).status_code, 422)
            self.assertEqual(client.post("/camps/1/block-hub", json={"hub_id": 0}).status_code, 422)

            # Camp not in disaster_camps -> 404
            mock_cur.fetchone.side_effect = [None]
            r_no_camp = client.post("/camps/999/block-hub", json={"hub_id": 1})
            self.assertEqual(r_no_camp.status_code, 404)

            # Hub not in disaster_hubs -> 404
            mock_cur.fetchone.side_effect = [{"camp_id": 1, "status": "open"}, None]
            r_no_hub = client.post("/camps/1/block-hub", json={"hub_id": 999})
            self.assertEqual(r_no_hub.status_code, 404)

            # Inactive/closed hub on block -> 400
            mock_cur.fetchone.side_effect = [{"camp_id": 1, "status": "open"}, {"hub_id": 2, "status": "closed"}]
            r_inactive = client.post("/camps/1/block-hub", json={"hub_id": 2})
            self.assertEqual(r_inactive.status_code, 400)
        mock_conn.commit.assert_not_called()

    def test_block_hub_double_block_and_unblock_not_blocked_return_200_idempotent(self):
        """Double block and unblocking a non-blocked pair both succeed idempotently with 200."""
        mock_conn, mock_cur = self._mock_conn()
        mock_cur.fetchone.side_effect = [
            # Double block: INSERT ON CONFLICT ... DO NOTHING returns None, then SELECT finds existing row
            {"camp_id": 1, "status": "open"},
            {"hub_id": 1, "status": "active"},
            None,
            {"block_id": 55, "disaster_id": 1, "camp_id": 1, "hub_id": 1, "reason": "Already out", "blocked_at": "2026-12-15T08:00:00Z", "cleared_at": None},
            # Unblock when not blocked: UPDATE returns None
            {"camp_id": 1, "status": "open"},
            {"hub_id": 1, "status": "active"},
            None,
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.cookies[1])
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            r_dup = client.post("/camps/1/block-hub", json={"hub_id": 1, "reason": "Retry"})
            self.assertEqual(r_dup.status_code, 200)
            self.assertTrue(r_dup.json()["blocked"])
            self.assertTrue(r_dup.json()["already_blocked"])
            self.assertEqual(r_dup.json()["block_id"], 55)

            r_unb = client.post("/camps/1/unblock-hub", json={"hub_id": 1})
            self.assertEqual(r_unb.status_code, 200)
            self.assertFalse(r_unb.json()["blocked"])
            self.assertTrue(r_unb.json()["already_unblocked"])

    def test_unblock_hub_succeeds_even_when_hub_is_inactive(self):
        """POST /camps/{id}/unblock-hub clears active block even if hub status is closed/inactive."""
        mock_conn, mock_cur = self._mock_conn()
        mock_cur.fetchone.side_effect = [
            {"camp_id": 1, "status": "open"},
            {"hub_id": 2, "status": "closed"},
            {"block_id": 77, "disaster_id": 1, "camp_id": 1, "hub_id": 2, "reason": "Flood", "blocked_at": "2026-12-15T07:00:00Z", "cleared_at": "2026-12-15T09:00:00Z"},
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.cookies[1])
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            resp = client.post("/camps/1/unblock-hub", json={"hub_id": 2})
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(resp.json()["blocked"])
            self.assertFalse(resp.json()["already_unblocked"])
            self.assertEqual(resp.json()["block_id"], 77)

    def test_closed_camp_update_block_unblock_and_receive_do_not_500(self):
        """Closed camp gives 403 for unassigned officer, 400 on cancelled donation receive, and never 500."""
        mock_conn, mock_cur = self._mock_conn()
        closed_officer = {"user_id": 6, "username": "off_closed", "role": "camp_officer", "camp_id": None, "disaster_id": 1}
        closed_officer_cookie = serializer.dumps(make_session_payload({"user_id": 6, "username": "off_closed", "role": "camp_officer"}))
        user_map = {**self.users, 6: closed_officer}
        client = TestClient(app)

        closed_camp = {
            "camp_id": 1, "name": "Closed Relief Camp", "district_id": 1, "district": "Alappuzha",
            "lsg": None, "village": None, "camp_type": None, "disabled_friendly": None,
            "address": "Kuttanad", "latitude": Decimal("9.5"), "longitude": Decimal("76.3"),
            "capacity": 200, "occupancy": 0, "children_count": 0, "elderly_count": 0,
            "pregnant_count": 0, "disabled_count": 0, "damage_level": 1, "access_difficulty": 1,
            "damage_override": False, "opening_checklist_json": None, "damage_assessment_json": None,
            "status": "closed", "last_supply_at": None, "created_at": None, "updated_at": None,
        }

        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: user_map.get(uid)),
        ):
            # 1. Officer with closed camp (camp_id=None) gets clean 403 on update, block-hub, unblock-hub, receive
            client.cookies.set("session_user", closed_officer_cookie)
            for path, payload in (
                ("/camps/1/update", {"occupancy": 0}),
                ("/camps/1/block-hub", {"hub_id": 1}),
                ("/camps/1/unblock-hub", {"hub_id": 1}),
                ("/camps/1/donations/5/receive", None),
            ):
                with self.subTest(officer_closed_path=path):
                    r = client.post(path, json=payload) if payload is not None else client.post(path, headers={"Accept": "application/json"})
                    self.assertEqual(r.status_code, 403)

            # 2. Admin calling update on a closed camp succeeds cleanly without 500 and preserves closed status
            client.cookies.set("session_user", self.cookies[1])
            mock_cur.fetchone.side_effect = [
                closed_camp,
                {"district_id": 1, "name": "Alappuzha"},
                {**closed_camp, "occupancy": 0},
            ]
            r_upd = client.post(
                "/camps/1/update",
                json={"occupancy": 0, "damage_level": 1, "access_difficulty": 1},
            )
            self.assertEqual(r_upd.status_code, 200)
            self.assertEqual(r_upd.json()["status"], "closed")

            # 3. Admin calling block-hub and unblock-hub on a closed camp row does not 500
            mock_cur.fetchone.side_effect = [
                {"camp_id": 1, "status": "closed"},
                {"hub_id": 1, "status": "active"},
                {"block_id": 88, "disaster_id": 1, "camp_id": 1, "hub_id": 1, "reason": "Audit", "blocked_at": "2026-12-19", "cleared_at": None},
            ]
            r_blk = client.post("/camps/1/block-hub", json={"hub_id": 1, "reason": "Audit"})
            self.assertEqual(r_blk.status_code, 200)

            mock_cur.fetchone.side_effect = [
                {"camp_id": 1, "status": "closed"},
                {"hub_id": 1, "status": "active"},
                {"block_id": 88, "disaster_id": 1, "camp_id": 1, "hub_id": 1, "reason": "Audit", "blocked_at": "2026-12-19", "cleared_at": "2026-12-19"},
            ]
            r_unblk = client.post("/camps/1/unblock-hub", json={"hub_id": 1})
            self.assertEqual(r_unblk.status_code, 200)

            # 4. Receiving a camp donation cancelled by camp close returns 400 cleanly
            mock_cur.fetchone.side_effect = [
                {"donation_id": 5, "disaster_id": 1, "destination_type": "camp", "assigned_camp_id": 1, "status": "cancelled", "expires_at": None},
            ]
            r_rec = client.post("/camps/1/donations/5/receive", headers={"Accept": "application/json"})
            self.assertEqual(r_rec.status_code, 400)
            self.assertIn("cancelled", r_rec.json()["detail"])


@unittest.skipUnless(_live_db_available(), "PostgreSQL camp_hub_blocks table not available")
class TestCampHubBlocksPostgres(unittest.TestCase):
    """Rollback-isolated PostgreSQL tests for camp_hub_blocks lifecycle and Camp 1 vs Camp 2 isolation."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_blocking_hub1_for_camp1_does_not_affect_camp2_and_block_unblock_block(self):
        """
        Real PostgreSQL (savepoint-rolled-back) verification:
        - Blocking Hub 1 for Camp 1 leaves Camp 2 unblocked and allocatable from Hub 1.
        - Double block & idle unblock are 200 idempotent.
        - block -> unblock -> block preserves 2 audit rows with partial unique index respected.
        - Unblocking still works if hub becomes inactive.
        """
        import uuid
        from engines.allocation_engine import plan_allocation

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for live camp_hub_blocks test")
                district_id = int(dist_row[0])

                # Isolate active disaster inside this uncommitted transaction
                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Block Test Disaster {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Block Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (f"blk_admin_{uuid.uuid4().hex[:8]}", district_id),
                )
                admin_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                    (f"Blk Office 1 {uuid.uuid4().hex[:8]}", district_id),
                )
                off1 = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.5916, 76.5222, TRUE) RETURNING office_id;",
                    (f"Blk Office 2 {uuid.uuid4().hex[:8]}", district_id),
                )
                off2 = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, off1),
                )
                hub1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, off2),
                )
                hub2_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Blk Camp 1', %s, 9.5000, 76.3400, 200) RETURNING camp_id;",
                    (district_id,),
                )
                camp1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Blk Camp 2', %s, 9.5050, 76.3450, 200) RETURNING camp_id;",
                    (district_id,),
                )
                camp2_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100), (%s, %s, 'open', 80);",
                    (disaster_id, camp1_id, disaster_id, camp2_id),
                )

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": "blk_admin", "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                # 1. Block Hub 1 for Camp 1
                r1 = client.post(f"/camps/{camp1_id}/block-hub", json={"hub_id": hub1_id, "reason": "Culvert washed out"})
                self.assertEqual(r1.status_code, 200)
                b1 = r1.json()
                self.assertTrue(b1["blocked"])
                self.assertFalse(b1["already_blocked"])
                first_block_id = b1["block_id"]

                # Confirm active block pairs in Postgres affect Camp 1 only, NOT Camp 2
                with real_conn.cursor() as cur:
                    cur.execute(
                        "SELECT camp_id, hub_id FROM camp_hub_blocks WHERE disaster_id = %s AND cleared_at IS NULL;",
                        (disaster_id,),
                    )
                    blocked_pairs = {(int(r[0]), int(r[1])) for r in cur.fetchall()}
                self.assertEqual(blocked_pairs, {(camp1_id, hub1_id)})

                # Verify allocation isolates Camp 1 from Hub 1 while Hub 1 still serves Camp 2
                allocs = plan_allocation(
                    ranked_camp_ids=[camp1_id, camp2_id],
                    open_needs={camp1_id: {1: 60}, camp2_id: {1: 40}},
                    hub_stock={hub1_id: {1: 100}},
                    distances={(camp1_id, hub1_id): 500.0, (camp2_id, hub1_id): 800.0},
                    blocked_pairs=blocked_pairs,
                )
                self.assertEqual(allocs, [{"camp_id": camp2_id, "hub_id": hub1_id, "item_id": 1, "qty": 40}])

                # 2. Double block returns 200 idempotently with same block_id
                r_dup = client.post(f"/camps/{camp1_id}/block-hub", json={"hub_id": hub1_id, "reason": "Retry"})
                self.assertEqual(r_dup.status_code, 200)
                self.assertTrue(r_dup.json()["already_blocked"])
                self.assertEqual(r_dup.json()["block_id"], first_block_id)

                # 3. Unblock sets cleared_at; second unblock is idempotent
                r_unb = client.post(f"/camps/{camp1_id}/unblock-hub", json={"hub_id": hub1_id})
                self.assertEqual(r_unb.status_code, 200)
                self.assertFalse(r_unb.json()["blocked"])
                self.assertFalse(r_unb.json()["already_unblocked"])

                r_unb2 = client.post(f"/camps/{camp1_id}/unblock-hub", json={"hub_id": hub1_id})
                self.assertEqual(r_unb2.status_code, 200)
                self.assertFalse(r_unb2.json()["blocked"])
                self.assertTrue(r_unb2.json()["already_unblocked"])

                # 4. Re-block creates a second row while preserving cleared audit row (block -> unblock -> block)
                r_re = client.post(f"/camps/{camp1_id}/block-hub", json={"hub_id": hub1_id, "reason": "Bridge closed again"})
                self.assertEqual(r_re.status_code, 200)
                self.assertTrue(r_re.json()["blocked"])
                self.assertFalse(r_re.json()["already_blocked"])
                self.assertNotEqual(r_re.json()["block_id"], first_block_id)

                with real_conn.cursor() as cur:
                    cur.execute(
                        "SELECT COUNT(*), COUNT(*) FILTER (WHERE cleared_at IS NULL) FROM camp_hub_blocks WHERE disaster_id = %s AND camp_id = %s AND hub_id = %s;",
                        (disaster_id, camp1_id, hub1_id),
                    )
                    total_rows, active_rows = cur.fetchone()
                self.assertEqual((total_rows, active_rows), (2, 1))

                # 5. Deactivate Hub 2 (status='closed'): block fails with 400, whereas unblocking an existing block still succeeds
                r_blk2 = client.post(f"/camps/{camp1_id}/block-hub", json={"hub_id": hub2_id, "reason": "Landslide"})
                self.assertEqual(r_blk2.status_code, 200)
                with real_conn.cursor() as cur:
                    cur.execute("UPDATE disaster_hubs SET status = 'closed' WHERE hub_id = %s;", (hub2_id,))
                test_conn.commit()
                self.assertEqual(
                    client.post(f"/camps/{camp2_id}/block-hub", json={"hub_id": hub2_id}).status_code,
                    400,
                )
                r_unb_inact = client.post(f"/camps/{camp1_id}/unblock-hub", json={"hub_id": hub2_id})
                self.assertEqual(r_unb_inact.status_code, 200)
                self.assertFalse(r_unb_inact.json()["blocked"])
        finally:
            real_conn.rollback()
            real_conn.close()


@unittest.skipUnless(_live_db_available(), "PostgreSQL Phase 2 tables not available")
class TestCampClosePostgres(unittest.TestCase):
    """Rollback-isolated PostgreSQL test for close_camp_for_disaster combined cleanup & refunds."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_close_camp_refunds_planned_cancels_fulfilled_only_if_refunded_and_preserves_dispatched_and_donor_history(self):
        """
        Real PostgreSQL (savepoint-rolled-back, no commit) check for POST /camps/{id}/close:
        - planned allocations -> cancelled, stock.qty_available restored, stock_movements has allocation_cancel_refund,
          request_items.qty_allocated restored
        - dispatched and delivered allocations stay untouched
        - fulfilled request with planned allocation refunded and qty_allocated < qty_requested becomes cancelled
        - fulfilled requests backed only by dispatched/delivered allocations remain fulfilled
        - pledged direct camp donations become cancelled; received camp donations & hub donations stay unchanged
        """
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for live camp close test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 2;")
                item_rows = cur.fetchall()
                if len(item_rows) < 2:
                    self.skipTest("Need at least 2 active catalog items for live camp close test")
                item1_id = int(item_rows[0][0])
                item2_id = int(item_rows[1][0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Close Test Disaster {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Close Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (f"cls_admin_{uuid.uuid4().hex[:8]}", district_id),
                )
                admin_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Close Donor', 'donor', %s, TRUE) RETURNING user_id;",
                    (f"cls_donor_{uuid.uuid4().hex[:8]}", district_id),
                )
                donor_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                    (f"Close Office {uuid.uuid4().hex[:8]}", district_id),
                )
                office_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_id),
                )
                hub_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Close Test Camp', %s, 9.5000, 76.3400, 200) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )

                # Hub initial post-allocation stock (50 for item1, 40 for item2)
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 50), (%s, %s, 40);",
                    (hub_id, item1_id, hub_id, item2_id),
                )

                # Create requests covering planned-fulfilled, dispatched-fulfilled, delivered-fulfilled, partial, pending
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'fulfilled') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_planned_fulfilled = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 30, 30, 'approved') RETURNING request_item_id;",
                    (req_planned_fulfilled, item1_id),
                )
                ri_planned_fulfilled = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'fulfilled') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_dispatched_fulfilled = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 20, 20, 'approved') RETURNING request_item_id;",
                    (req_dispatched_fulfilled, item1_id),
                )
                ri_dispatched_fulfilled = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'fulfilled') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_delivered_fulfilled = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 10, 'approved') RETURNING request_item_id;",
                    (req_delivered_fulfilled, item2_id),
                )
                ri_delivered_fulfilled = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'partially_allocated') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_partial = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 25, 10, 'approved') RETURNING request_item_id;",
                    (req_partial, item2_id),
                )
                ri_partial = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'pending') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_pending = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 15, 0, 'approved');",
                    (req_pending, item2_id),
                )

                # Allocation run + planned, dispatched, and delivered allocations
                cur.execute(
                    "INSERT INTO allocation_runs (disaster_id, run_by, note) VALUES (%s, %s, 'close test run') RETURNING run_id;",
                    (disaster_id, admin_uid),
                )
                alloc_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status) VALUES (%s, %s, %s, %s, %s, 30, 'planned') RETURNING allocation_id;",
                    (alloc_run_id, camp_id, hub_id, item1_id, ri_planned_fulfilled),
                )
                alloc_planned_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status) VALUES (%s, %s, %s, %s, %s, 20, 'dispatched') RETURNING allocation_id;",
                    (alloc_run_id, camp_id, hub_id, item1_id, ri_dispatched_fulfilled),
                )
                alloc_dispatched_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status) VALUES (%s, %s, %s, %s, %s, 10, 'delivered') RETURNING allocation_id;",
                    (alloc_run_id, camp_id, hub_id, item2_id, ri_delivered_fulfilled),
                )
                alloc_delivered_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status) VALUES (%s, %s, %s, %s, %s, 10, 'planned') RETURNING allocation_id;",
                    (alloc_run_id, camp_id, hub_id, item2_id, ri_partial),
                )
                alloc_partial_id = int(cur.fetchone()[0])

                # Pre-006 / legacy test allocations without allocation_batches rows; batch restore paths are tested separately below.

                # Donations: pledged camp, received camp, pledged hub
                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id) VALUES (%s, %s, 'camp', 'pledged', %s, NULL) RETURNING donation_id;",
                    (disaster_id, donor_uid, camp_id),
                )
                don_camp_pledged = int(cur.fetchone()[0])
                cur.execute("INSERT INTO donation_items (donation_id, item_id, qty) VALUES (%s, %s, 12);", (don_camp_pledged, item1_id))

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id) VALUES (%s, %s, 'camp', 'received', %s, NULL) RETURNING donation_id;",
                    (disaster_id, donor_uid, camp_id),
                )
                don_camp_received = int(cur.fetchone()[0])
                cur.execute("INSERT INTO donation_items (donation_id, item_id, qty) VALUES (%s, %s, 8);", (don_camp_received, item2_id))

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id) VALUES (%s, %s, 'hub', 'pledged', NULL, %s) RETURNING donation_id;",
                    (disaster_id, donor_uid, hub_id),
                )
                don_hub_pledged = int(cur.fetchone()[0])
                cur.execute("INSERT INTO donation_items (donation_id, item_id, qty) VALUES (%s, %s, 25);", (don_hub_pledged, item1_id))

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": "cls_admin", "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(
                    f"/camps/{camp_id}/close",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json()["status"], "closed")
                self.assertEqual(resp.json()["refunded_allocations"], 2)

            with real_conn.cursor() as cur:
                # 1. Camp closed in disaster_camps
                cur.execute("SELECT status FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;", (disaster_id, camp_id))
                self.assertEqual(cur.fetchone()[0], "closed")

                # 2. Planned allocations cancelled; dispatched and delivered untouched
                cur.execute(
                    "SELECT allocation_id, status FROM allocations WHERE allocation_id = ANY(%s);",
                    ([alloc_planned_id, alloc_partial_id, alloc_dispatched_id, alloc_delivered_id],),
                )
                alloc_statuses = {int(r[0]): r[1] for r in cur.fetchall()}
                self.assertEqual(alloc_statuses[alloc_planned_id], "cancelled")
                self.assertEqual(alloc_statuses[alloc_partial_id], "cancelled")
                self.assertEqual(alloc_statuses[alloc_dispatched_id], "dispatched")
                self.assertEqual(alloc_statuses[alloc_delivered_id], "delivered")

                # 3. stock.qty_available restored (50 + 30 = 80; 40 + 10 = 50)
                cur.execute("SELECT item_id, qty_available FROM stock WHERE hub_id = %s;", (hub_id,))
                stock_map = {int(r[0]): int(r[1]) for r in cur.fetchall()}
                self.assertEqual(stock_map[item1_id], 80)
                self.assertEqual(stock_map[item2_id], 50)

                # 4. stock_movements has allocation_cancel_refund rows
                cur.execute(
                    "SELECT allocation_id, change_qty, reason FROM stock_movements WHERE allocation_id = ANY(%s);",
                    ([alloc_planned_id, alloc_partial_id],),
                )
                movements = {int(r[0]): (int(r[1]), r[2]) for r in cur.fetchall()}
                self.assertEqual(movements[alloc_planned_id], (30, "allocation_cancel_refund"))
                self.assertEqual(movements[alloc_partial_id], (10, "allocation_cancel_refund"))

                # 5. request_items.qty_allocated restored for refunded lines, untouched for dispatched/delivered
                cur.execute(
                    "SELECT request_item_id, qty_allocated FROM request_items WHERE request_item_id = ANY(%s);",
                    ([ri_planned_fulfilled, ri_partial, ri_dispatched_fulfilled, ri_delivered_fulfilled],),
                )
                ri_allocs = {int(r[0]): int(r[1]) for r in cur.fetchall()}
                self.assertEqual(ri_allocs[ri_planned_fulfilled], 0)
                self.assertEqual(ri_allocs[ri_partial], 0)
                self.assertEqual(ri_allocs[ri_dispatched_fulfilled], 20)
                self.assertEqual(ri_allocs[ri_delivered_fulfilled], 10)

                # 6. Fulfilled-request fix: planned-fulfilled, partial, pending cancelled; dispatched/delivered fulfilled remain fulfilled
                cur.execute(
                    "SELECT request_id, status FROM requests WHERE request_id = ANY(%s);",
                    ([req_planned_fulfilled, req_partial, req_pending, req_dispatched_fulfilled, req_delivered_fulfilled],),
                )
                req_statuses = {int(r[0]): r[1] for r in cur.fetchall()}
                self.assertEqual(req_statuses[req_planned_fulfilled], "cancelled")
                self.assertEqual(req_statuses[req_partial], "cancelled")
                self.assertEqual(req_statuses[req_pending], "cancelled")
                self.assertEqual(req_statuses[req_dispatched_fulfilled], "fulfilled")
                self.assertEqual(req_statuses[req_delivered_fulfilled], "fulfilled")

                # 7. Pledged camp donations become cancelled; received camp donations & hub donations stay unchanged; history kept
                cur.execute(
                    "SELECT donation_id, status FROM donations WHERE donation_id = ANY(%s);",
                    ([don_camp_pledged, don_camp_received, don_hub_pledged],),
                )
                don_statuses = {int(r[0]): r[1] for r in cur.fetchall()}
                self.assertEqual(don_statuses[don_camp_pledged], "cancelled")
                self.assertEqual(don_statuses[don_camp_received], "received")
                self.assertEqual(don_statuses[don_hub_pledged], "pledged")
                cur.execute(
                    "SELECT COUNT(*) FROM donation_items WHERE donation_id = ANY(%s);",
                    ([don_camp_pledged, don_camp_received, don_hub_pledged],),
                )
                self.assertEqual(int(cur.fetchone()[0]), 3)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_close_camp_upserts_missing_stock_row_and_logs_movement_postgres(self):
        """Live savepoint-rolled-back PostgreSQL check: close_camp upserts stock when the stock row is absent."""
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for live missing-stock close test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded for live missing-stock close test")
                item_id = int(item_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Missing Stock Disaster {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Close Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (f"cls_stock_{uuid.uuid4().hex[:8]}", district_id),
                )
                admin_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                    (f"Close Office {uuid.uuid4().hex[:8]}", district_id),
                )
                office_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_id),
                )
                hub_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Missing Stock Close Camp', %s, 9.5000, 76.3400, 150) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 80);",
                    (disaster_id, camp_id),
                )

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'fulfilled') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 25, 25, 'approved') RETURNING request_item_id;",
                    (req_id, item_id),
                )
                ri_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO allocation_runs (disaster_id, run_by, note) VALUES (%s, %s, 'missing stock close test') RETURNING run_id;",
                    (disaster_id, admin_uid),
                )
                run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status) VALUES (%s, %s, %s, %s, %s, 25, 'planned') RETURNING allocation_id;",
                    (run_id, camp_id, hub_id, item_id, ri_id),
                )
                alloc_id = int(cur.fetchone()[0])

                # Confirm stock row does not exist before closing
                cur.execute("SELECT COUNT(*) FROM stock WHERE hub_id = %s AND item_id = %s;", (hub_id, item_id))
                self.assertEqual(int(cur.fetchone()[0]), 0)

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": "cls_stock", "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(f"/camps/{camp_id}/close", headers={"Accept": "application/json"})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json()["refunded_allocations"], 1)

            with real_conn.cursor() as cur:
                cur.execute("SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;", (hub_id, item_id))
                row = cur.fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(int(row[0]), 25)

                cur.execute(
                    "SELECT change_qty, reason FROM stock_movements WHERE allocation_id = %s;",
                    (alloc_id,),
                )
                mv = cur.fetchone()
                self.assertEqual((int(mv[0]), mv[1]), (25, "allocation_cancel_refund"))

                cur.execute("SELECT status FROM allocations WHERE allocation_id = %s;", (alloc_id,))
                self.assertEqual(cur.fetchone()[0], "cancelled")
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (ri_id,))
                self.assertEqual(int(cur.fetchone()[0]), 0)
                cur.execute("SELECT status FROM requests WHERE request_id = %s;", (req_id,))
                self.assertEqual(cur.fetchone()[0], "cancelled")
        finally:
            real_conn.rollback()
            real_conn.close()

    def _run_close_batch_case(
        self,
        *,
        initial_stock: int,
        alloc_qty: int,
        batches: list[tuple[int, int]],
        close_twice: bool = False,
    ) -> tuple[int, list[int], int, str, int]:
        """
        Seed one open camp + hub + stock + planned allocation + stock_batches/allocation_batches
        inside an uncommitted rollback transaction, close the camp, and return:
        (stock_after, batch_qtys_after, movement_count, alloc_status_after, second_refunded_count).
        Each ``batches`` entry is ``(qty_remaining_before, linked_alloc_batch_qty)``.
        """
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for live close-camp batch test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded for live close-camp batch test")
                item_id = int(item_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Batch Close Disaster {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Batch Close Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (f"cls_batch_{uuid.uuid4().hex[:8]}", district_id),
                )
                admin_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                    (f"Batch Close Office {uuid.uuid4().hex[:8]}", district_id),
                )
                office_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_id),
                )
                hub_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Batch Close Camp', %s, 9.5000, 76.3400, 200) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )

                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, %s);",
                    (hub_id, item_id, initial_stock),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) VALUES (%s, %s, %s, 'fulfilled') RETURNING request_id;",
                    (disaster_id, camp_id, admin_uid),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, %s, %s, 'approved') RETURNING request_item_id;",
                    (req_id, item_id, alloc_qty, alloc_qty),
                )
                ri_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocation_runs (disaster_id, run_by, note) VALUES (%s, %s, 'batch close test') RETURNING run_id;",
                    (disaster_id, admin_uid),
                )
                run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status) VALUES (%s, %s, %s, %s, %s, %s, 'planned') RETURNING allocation_id;",
                    (run_id, camp_id, hub_id, item_id, ri_id, alloc_qty),
                )
                alloc_id = int(cur.fetchone()[0])

                batch_ids: list[int] = []
                for idx, (qty_rem, linked_qty) in enumerate(batches):
                    cur.execute(
                        "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, %s, CURRENT_DATE + %s) RETURNING batch_id;",
                        (hub_id, item_id, qty_rem, 10 + idx),
                    )
                    bid = int(cur.fetchone()[0])
                    batch_ids.append(bid)
                    if linked_qty > 0:
                        cur.execute(
                            "INSERT INTO allocation_batches (allocation_id, batch_id, donation_id, expiry_date, qty) VALUES (%s, %s, NULL, CURRENT_DATE + %s, %s);",
                            (alloc_id, bid, 10 + idx, linked_qty),
                        )

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": "cls_batch", "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            second_refunded_count = 0
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                r1 = client.post(f"/camps/{camp_id}/close", headers={"Accept": "application/json"})
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.json()["refunded_allocations"], 1)
                if close_twice:
                    r2 = client.post(f"/camps/{camp_id}/close", headers={"Accept": "application/json"})
                    self.assertEqual(r2.status_code, 200)
                    second_refunded_count = int(r2.json()["refunded_allocations"])

            with real_conn.cursor() as cur:
                cur.execute("SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;", (hub_id, item_id))
                stock_after = int(cur.fetchone()[0])
                batch_qtys_after: list[int] = []
                for bid in batch_ids:
                    cur.execute("SELECT qty_remaining FROM stock_batches WHERE batch_id = %s;", (bid,))
                    batch_qtys_after.append(int(cur.fetchone()[0]))
                cur.execute(
                    "SELECT COUNT(*) FROM stock_movements WHERE allocation_id = %s AND reason = 'allocation_cancel_refund';",
                    (alloc_id,),
                )
                movement_count = int(cur.fetchone()[0])
                cur.execute("SELECT status FROM allocations WHERE allocation_id = %s;", (alloc_id,))
                alloc_status_after = str(cur.fetchone()[0])
                cur.execute("SELECT status FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;", (disaster_id, camp_id))
                self.assertEqual(cur.fetchone()[0], "closed")

            return stock_after, batch_qtys_after, movement_count, alloc_status_after, second_refunded_count
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_close_camp_fully_batched_allocation_restores_stock_and_batches_postgres(self):
        """Fully batched planned allocation restores full qty to stock and each batch's exact qty from allocation_batches."""
        stock_after, batch_qtys_after, mv_count, alloc_status, _ = self._run_close_batch_case(
            initial_stock=20,
            alloc_qty=25,
            batches=[(10, 15), (10, 10)],
        )
        self.assertEqual(stock_after, 45)
        self.assertEqual(batch_qtys_after, [25, 20])
        self.assertEqual(mv_count, 1)
        self.assertEqual(alloc_status, "cancelled")

    def test_close_camp_partly_batched_allocation_restores_only_linked_batch_qty_postgres(self):
        """Partly batched allocation restores full alloc qty to stock, but only linked allocation_batches qty to stock_batches."""
        stock_after, batch_qtys_after, mv_count, alloc_status, _ = self._run_close_batch_case(
            initial_stock=5,
            alloc_qty=20,
            batches=[(5, 8)],
        )
        self.assertEqual(stock_after, 25)
        self.assertEqual(batch_qtys_after, [13])
        self.assertEqual(mv_count, 1)
        self.assertEqual(alloc_status, "cancelled")

    def test_close_camp_no_allocation_batches_still_closes_and_restores_stock_postgres(self):
        """Allocation with no allocation_batches rows still closes the camp and restores stock without modifying stock_batches."""
        stock_after, batch_qtys_after, mv_count, alloc_status, _ = self._run_close_batch_case(
            initial_stock=10,
            alloc_qty=15,
            batches=[(10, 0)],
        )
        self.assertEqual(stock_after, 25)
        self.assertEqual(batch_qtys_after, [10])
        self.assertEqual(mv_count, 1)
        self.assertEqual(alloc_status, "cancelled")

    def test_close_camp_twice_does_not_double_restore_stock_or_batches_postgres(self):
        """Closing a camp twice does not double-restore stock, stock_batches, or stock_movements."""
        stock_after, batch_qtys_after, mv_count, alloc_status, second_refunded = self._run_close_batch_case(
            initial_stock=30,
            alloc_qty=20,
            batches=[(10, 20)],
            close_twice=True,
        )
        self.assertEqual(second_refunded, 0)
        self.assertEqual(stock_after, 50)
        self.assertEqual(batch_qtys_after, [30])
        self.assertEqual(mv_count, 1)
        self.assertEqual(alloc_status, "cancelled")


@unittest.skipUnless(_live_db_available(), "PostgreSQL Phase 2 tables not available")
class TestCrossDisasterAndOfficerIsolationPostgres(unittest.TestCase):
    """Rollback-isolated PostgreSQL tests for Day 14/15 per-disaster camp reset and cross-officer 403 isolation."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_per_disaster_isolation_resets_camp_and_preserves_d1_history_postgres(self):
        """
        Give a camp occupancy, 8-Q assessment, checklist, and a request in Disaster 1;
        close Disaster 1, activate Disaster 2, and open the same camp ->
        occupancy=0, both JSON fields empty, no requests in Disaster 2, Disaster 1 history unchanged.
        """
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for per-disaster isolation test")
                district_id = int(dist_row[0])

                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(item_type, 'Consumable') <> 'Service' ORDER BY item_id LIMIT 1;"
                )
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active non-service items seeded for per-disaster isolation test")
                item_id = int(item_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Iso Disaster 1 {uuid.uuid4().hex[:8]}",),
                )
                d1_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'landslide', 'closed') RETURNING disaster_id;",
                    (f"Iso Disaster 2 {uuid.uuid4().hex[:8]}",),
                )
                d2_id = int(cur.fetchone()[0])

                admin_username = f"iso_adm_{uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Iso Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (admin_username, district_id),
                )
                admin_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Per-Disaster Isolation Camp', %s, 9.5100, 76.3500, 300) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": admin_username, "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            checklist = {"water_available": True, "toilets_functional": True, "power_working": False}
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("routers.auth_router.get_conn", return_value=test_conn),
                patch("routers.requests_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                # 1. Open camp in Disaster 1 and save occupancy, 8-Q assessment, checklist, and a request
                self.assertEqual(
                    client.post(f"/camps/{camp_id}/open", headers={"Accept": "application/json"}).status_code,
                    200,
                )
                r_setup = client.post(
                    f"/camps/{camp_id}/setup",
                    json={
                        "occupancy": 120,
                        "opening_checklist": checklist,
                        "q1": 1, "q2": 1, "q3": 2, "q4": 1,
                        "q5": 1, "q6": 1, "q7": 1, "q8": 1,
                    },
                )
                self.assertEqual(r_setup.status_code, 200, msg=r_setup.text)

                r_req = client.post(
                    "/requests",
                    json={"camp_id": camp_id, "items": [{"item_id": item_id, "qty": 15}]},
                )
                self.assertEqual(r_req.status_code, 201, msg=r_req.text)
                d1_request_id = int(r_req.json()["request_id"])

                # Snapshot Disaster 1 state directly before closing Disaster 1
                with real_conn.cursor() as cur:
                    cur.execute(
                        "SELECT occupancy, opening_checklist_json, damage_assessment_json FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                        (d1_id, camp_id),
                    )
                    d1_occ_before, d1_chk_before, d1_dmg_before = cur.fetchone()
                self.assertEqual(int(d1_occ_before), 120)
                self.assertEqual(d1_chk_before, checklist)
                self.assertIsNotNone(d1_dmg_before)

                # 2. Close Disaster 1, activate Disaster 2, and open the same camp in Disaster 2
                self.assertEqual(client.post(f"/admin/disasters/{d1_id}/close").status_code, 200)
                self.assertEqual(client.post(f"/admin/disasters/{d2_id}/activate").status_code, 200)
                r_open_d2 = client.post(f"/camps/{camp_id}/open", headers={"Accept": "application/json"})
                self.assertEqual(r_open_d2.status_code, 200)
                self.assertEqual(r_open_d2.json()["disaster_id"], d2_id)

                # 3. Verify Disaster 2 view of same camp starts clean
                r_camp_d2 = client.get(f"/camps/{camp_id}?format=json")
                self.assertEqual(r_camp_d2.status_code, 200)
                camp_d2 = r_camp_d2.json()
                self.assertEqual(int(camp_d2["occupancy"]), 0)
                self.assertFalse(camp_d2["damage_assessment_json"])
                self.assertFalse(camp_d2["opening_checklist_json"])

                r_reqs_d2 = client.get(f"/requests?format=json&camp_id={camp_id}")
                self.assertEqual(r_reqs_d2.status_code, 200)
                self.assertEqual(r_reqs_d2.json()["total_count"], 0)
                self.assertEqual(r_reqs_d2.json()["requests"], [])

            with real_conn.cursor() as cur:
                # 4. Verify Disaster 2 DB row is clean and Disaster 1 history is completely unchanged
                cur.execute(
                    "SELECT occupancy, opening_checklist_json, damage_assessment_json FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                    (d2_id, camp_id),
                )
                d2_occ, d2_chk, d2_dmg = cur.fetchone()
                self.assertEqual(int(d2_occ), 0)
                self.assertIsNone(d2_chk)
                self.assertIsNone(d2_dmg)

                cur.execute("SELECT COUNT(*) FROM requests WHERE disaster_id = %s AND camp_id = %s;", (d2_id, camp_id))
                self.assertEqual(int(cur.fetchone()[0]), 0)

                cur.execute(
                    "SELECT occupancy, opening_checklist_json, damage_assessment_json FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                    (d1_id, camp_id),
                )
                d1_occ_after, d1_chk_after, d1_dmg_after = cur.fetchone()
                self.assertEqual(int(d1_occ_after), 120)
                self.assertEqual(d1_chk_after, checklist)
                self.assertEqual(d1_dmg_after, d1_dmg_before)

                cur.execute("SELECT status FROM requests WHERE request_id = %s AND disaster_id = %s;", (d1_request_id, d1_id))
                req_row = cur.fetchone()
                self.assertIsNotNone(req_row)
                self.assertEqual(req_row[0], "pending")
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_officer1_gets_403_on_officer2_camp_routes_postgres(self):
        """officer1 (camp 1) gets 403 for camp 2 on view, update, setup, PUT, allocations, and donation receive."""
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for cross-officer isolation test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded for cross-officer isolation test")
                item_id = int(item_row[0])

                cur.execute("SELECT camp_id FROM camps WHERE camp_id IN (1, 2) ORDER BY camp_id;")
                existing_ids = {int(r[0]) for r in cur.fetchall()}
                for cid, cname in ((1, "Iso Camp 1"), (2, "Iso Camp 2")):
                    if cid not in existing_ids:
                        cur.execute(
                            "INSERT INTO camps (camp_id, name, district_id, latitude, longitude, capacity) VALUES (%s, %s, %s, 9.50, 76.34, 300);",
                            (cid, cname, district_id),
                        )

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Officer Iso Disaster {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, 1, 'open', 50), (%s, 2, 'open', 60);",
                    (disaster_id, disaster_id),
                )

                off1_name = f"iso_off1_{uuid.uuid4().hex[:8]}"
                off2_name = f"iso_off2_{uuid.uuid4().hex[:8]}"
                donor_name = f"iso_don_{uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Officer One', 'camp_officer', %s, TRUE) RETURNING user_id;",
                    (off1_name, district_id),
                )
                off1_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Officer Two', 'camp_officer', %s, TRUE) RETURNING user_id;",
                    (off2_name, district_id),
                )
                off2_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Iso Donor', 'donor', %s, TRUE) RETURNING user_id;",
                    (donor_name, district_id),
                )
                donor_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, 1), (%s, %s, 2);",
                    (disaster_id, off1_uid, disaster_id, off2_uid),
                )

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id) VALUES (%s, %s, 'camp', 'pledged', 2, NULL) RETURNING donation_id;",
                    (disaster_id, donor_uid),
                )
                don_camp2_id = int(cur.fetchone()[0])
                cur.execute("INSERT INTO donation_items (donation_id, item_id, qty) VALUES (%s, %s, 10);", (don_camp2_id, item_id))

            test_conn = _CampBlockSavepointConn(real_conn)
            off1_cookie = serializer.dumps(
                make_session_payload({"user_id": off1_uid, "username": off1_name, "role": "camp_officer"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", off1_cookie)

            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                checks = [
                    ("view html", client.get("/camps/2", headers={"Accept": "text/html"})),
                    ("view json", client.get("/camps/2?format=json")),
                    ("update get", client.get("/camps/2/update", headers={"Accept": "text/html"})),
                    ("update post", client.post("/camps/2/update", json={"occupancy": 70})),
                    ("setup post", client.post("/camps/2/setup", json={"occupancy": 70})),
                    ("put camp", client.put("/camps/2", json={"occupancy": 70})),
                    ("allocations html", client.get("/camps/2/allocations", headers={"Accept": "text/html"})),
                    ("allocations json", client.get("/camps/2/allocations?format=json")),
                    ("donation receive", client.post(f"/camps/2/donations/{don_camp2_id}/receive", headers={"Accept": "application/json"})),
                ]
                for label, resp in checks:
                    with self.subTest(route=label):
                        self.assertEqual(resp.status_code, 403, f"Expected 403 for {label}, got {resp.status_code}: {resp.text}")

            with real_conn.cursor() as cur:
                cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (don_camp2_id,))
                self.assertEqual(cur.fetchone()[0], "pledged")
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_camp_daily_updates_separate_rows_across_dates_and_disasters_postgres(self):
        """camp_daily_updates keeps distinct rows per (disaster_id, camp_id, update_date); updating one preserves others."""
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for camp_daily_updates history test")
                district_id = int(dist_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"History Disaster 1 {uuid.uuid4().hex[:8]}",),
                )
                d1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'cyclone', 'closed') RETURNING disaster_id;",
                    (f"History Disaster 2 {uuid.uuid4().hex[:8]}",),
                )
                d2_id = int(cur.fetchone()[0])

                admin_username = f"cdu_adm_{uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'CDU Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (admin_username, district_id),
                )
                admin_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Daily History Camp', %s, 9.5200, 76.3600, 300) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": admin_username, "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("routers.auth_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                # 1. Open camp in Disaster 1, seed yesterday's snapshot, and post today's update
                self.assertEqual(
                    client.post(f"/camps/{camp_id}/open", headers={"Accept": "application/json"}).status_code,
                    200,
                )
                with real_conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO camp_daily_updates (disaster_id, camp_id, update_date, occupancy, damage_level, access_difficulty, updated_by)
                        VALUES (%s, %s, CURRENT_DATE - 1, 45, 2, 2, %s);
                        """,
                        (d1_id, camp_id, admin_uid),
                    )
                test_conn.commit()

                r_d1_today = client.post(
                    f"/camps/{camp_id}/update",
                    json={"occupancy": 90, "children_count": 10, "damage_level": 3, "access_difficulty": 2},
                )
                self.assertEqual(r_d1_today.status_code, 200, msg=r_d1_today.text)

                # 2. Close Disaster 1, activate Disaster 2, open camp in Disaster 2, seed yesterday, post today twice
                self.assertEqual(client.post(f"/admin/disasters/{d1_id}/close").status_code, 200)
                self.assertEqual(client.post(f"/admin/disasters/{d2_id}/activate").status_code, 200)
                self.assertEqual(
                    client.post(f"/camps/{camp_id}/open", headers={"Accept": "application/json"}).status_code,
                    200,
                )
                with real_conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO camp_daily_updates (disaster_id, camp_id, update_date, occupancy, damage_level, access_difficulty, updated_by)
                        VALUES (%s, %s, CURRENT_DATE - 1, 15, 1, 1, %s);
                        """,
                        (d2_id, camp_id, admin_uid),
                    )
                test_conn.commit()

                r_d2_first = client.post(
                    f"/camps/{camp_id}/update",
                    json={"occupancy": 60, "damage_level": 4, "access_difficulty": 3},
                )
                self.assertEqual(r_d2_first.status_code, 200, msg=r_d2_first.text)
                r_d2_second = client.post(
                    f"/camps/{camp_id}/update",
                    json={"occupancy": 75, "damage_level": 5, "access_difficulty": 4},
                )
                self.assertEqual(r_d2_second.status_code, 200, msg=r_d2_second.text)

            with real_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT disaster_id, (CURRENT_DATE - update_date) AS days_ago, occupancy, damage_level
                    FROM camp_daily_updates
                    WHERE camp_id = %s
                    ORDER BY disaster_id ASC, update_date ASC;
                    """,
                    (camp_id,),
                )
                rows = cur.fetchall()
            self.assertEqual(
                rows,
                [
                    (d1_id, 1, 45, 2),
                    (d1_id, 0, 90, 3),
                    (d2_id, 1, 15, 1),
                    (d2_id, 0, 75, 5),
                ],
            )
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_reopen_previously_closed_camp_in_new_disaster_postgres(self):
        """Open a camp in Disaster 1, close the camp itself, activate Disaster 2, and open it again cleanly."""
        import uuid

        real_conn = database.get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded for closed-camp reopen test")
                district_id = int(dist_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"Reopen Disaster 1 {uuid.uuid4().hex[:8]}",),
                )
                d1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'landslide', 'closed') RETURNING disaster_id;",
                    (f"Reopen Disaster 2 {uuid.uuid4().hex[:8]}",),
                )
                d2_id = int(cur.fetchone()[0])

                admin_username = f"reopen_adm_{uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Reopen Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (admin_username, district_id),
                )
                admin_uid = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Previously Closed Camp', %s, 9.5300, 76.3700, 250) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])

            test_conn = _CampBlockSavepointConn(real_conn)
            admin_cookie = serializer.dumps(
                make_session_payload({"user_id": admin_uid, "username": admin_username, "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", admin_cookie)

            checklist = {"water_available": True, "toilets_functional": True}
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("routers.auth_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                # 1. Open and configure camp in Disaster 1
                self.assertEqual(
                    client.post(f"/camps/{camp_id}/open", headers={"Accept": "application/json"}).status_code,
                    200,
                )
                r_setup = client.post(
                    f"/camps/{camp_id}/setup",
                    json={
                        "occupancy": 110,
                        "opening_checklist": checklist,
                        "q1": 1, "q2": 1, "q3": 2, "q4": 1,
                        "q5": 1, "q6": 1, "q7": 1, "q8": 1,
                    },
                )
                self.assertEqual(r_setup.status_code, 200, msg=r_setup.text)

                # 2. Explicitly close the camp itself in Disaster 1
                r_close_camp = client.post(f"/camps/{camp_id}/close", headers={"Accept": "application/json"})
                self.assertEqual(r_close_camp.status_code, 200, msg=r_close_camp.text)
                self.assertEqual(r_close_camp.json()["status"], "closed")

                # 3. Close Disaster 1, activate Disaster 2, and open the previously closed camp in Disaster 2
                self.assertEqual(client.post(f"/admin/disasters/{d1_id}/close").status_code, 200)
                self.assertEqual(client.post(f"/admin/disasters/{d2_id}/activate").status_code, 200)
                r_open_d2 = client.post(f"/camps/{camp_id}/open", headers={"Accept": "application/json"})
                self.assertEqual(r_open_d2.status_code, 200, msg=r_open_d2.text)
                self.assertEqual(r_open_d2.json()["status"], "open")
                self.assertEqual(r_open_d2.json()["disaster_id"], d2_id)

                r_camp_d2 = client.get(f"/camps/{camp_id}?format=json")
                self.assertEqual(r_camp_d2.status_code, 200)
                d2_payload = r_camp_d2.json()
                self.assertEqual(d2_payload["status"], "active")
                self.assertEqual(int(d2_payload["occupancy"]), 0)
                self.assertFalse(d2_payload["damage_assessment_json"])
                self.assertFalse(d2_payload["opening_checklist_json"])

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT status, occupancy, opening_checklist_json, damage_assessment_json FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                    (d2_id, camp_id),
                )
                self.assertEqual(cur.fetchone(), ("open", 0, None, None))

                cur.execute(
                    "SELECT status, occupancy, opening_checklist_json FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                    (d1_id, camp_id),
                )
                d1_status, d1_occ, d1_chk = cur.fetchone()
                self.assertEqual(d1_status, "closed")
                self.assertEqual(int(d1_occ), 110)
                self.assertEqual(d1_chk, checklist)
        finally:
            real_conn.rollback()
            real_conn.close()


class TestCampQrScanRoute(unittest.TestCase):
    """Route, RBAC, ordering, and regression tests for GET /camps/qr-scan."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            1: {"user_id": 1, "username": "admin1", "full_name": "State Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": None},
            2: {"user_id": 2, "username": "officer1", "full_name": "Camp Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
            3: {"user_id": 3, "username": "donor1", "full_name": "Donor User", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": None},
            4: {"user_id": 4, "username": "hub1", "full_name": "Hub Coord", "role": "hub_coordinator", "disaster_id": 1, "camp_id": None, "hub_id": 1, "district": "Alappuzha"},
            5: {"user_id": 5, "username": "off_closed", "full_name": "Closed Camp Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
        }
        self.cookies = {
            uid: serializer.dumps(make_session_payload(u))
            for uid, u in self.users.items()
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    @patch("routers.camps_router.get_conn")
    def test_qr_scan_route_allows_officer_and_admin_with_200_and_no_db(self, mock_get_conn):
        client = TestClient(app)
        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)):
            for uid, expected_text in ((2, "Camp #1"), (1, "at the receiving relief camp")):
                with self.subTest(uid=uid):
                    client.cookies.set("session_user", self.cookies[uid])
                    resp = client.get("/camps/qr-scan", headers={"Accept": "text/html"})
                    self.assertEqual(resp.status_code, 200)
                    self.assertIn("/allocation/verify-qr", resp.text)
                    self.assertIn("/static/jsQR.js", resp.text)
                    self.assertIn(expected_text, resp.text)
        mock_get_conn.assert_not_called()

    @patch("routers.camps_router.get_conn")
    def test_qr_scan_route_officer_without_open_camp_gets_clean_200(self, mock_get_conn):
        client = TestClient(app)
        client.cookies.set("session_user", self.cookies[5])
        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)):
            resp = client.get("/camps/qr-scan", headers={"Accept": "text/html"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("at the receiving relief camp", resp.text)
        self.assertIn("Unassigned Camp", resp.text)
        mock_get_conn.assert_not_called()

    @patch("routers.camps_router.get_conn")
    def test_qr_scan_route_forbids_donor_and_hub_coordinator_with_403(self, mock_get_conn):
        client = TestClient(app)
        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)):
            for uid in (3, 4):
                client.cookies.set("session_user", self.cookies[uid])
                for accept in ("text/html", "application/json"):
                    with self.subTest(uid=uid, accept=accept):
                        resp = client.get("/camps/qr-scan", headers={"Accept": accept})
                        self.assertEqual(resp.status_code, 403)
        mock_get_conn.assert_not_called()

    def test_qr_scan_route_unauthenticated_matches_other_html_pages(self):
        client = TestClient(app)
        r_html = client.get("/camps/qr-scan", headers={"Accept": "text/html"}, follow_redirects=False)
        r_new_html = client.get("/camps/new", headers={"Accept": "text/html"}, follow_redirects=False)
        self.assertEqual(r_html.status_code, r_new_html.status_code)
        self.assertEqual(r_html.status_code, 303)
        self.assertEqual(r_html.headers.get("location"), "/login?next=/camps/qr-scan&expired=1")
        self.assertEqual(r_new_html.headers.get("location"), "/login?next=/camps/new&expired=1")

        r_json = client.get("/camps/qr-scan", headers={"Accept": "application/json"}, follow_redirects=False)
        self.assertEqual(r_json.status_code, 401)

    @patch("routers.camps_router.get_conn")
    def test_qr_scan_not_caught_by_camp_id_and_camps_1_and_new_still_work(self, mock_get_conn):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = {
            "camp_id": 1, "name": "St. Mary HSS Camp", "district": "Alappuzha",
            "lsg": "Ambalapuzha", "village": "Ambalapuzha", "camp_type": "School",
            "disabled_friendly": True, "address": "Near Boat Jetty",
            "latitude": Decimal("9.4981"), "longitude": Decimal("76.3388"),
            "capacity": 400, "occupancy": 120, "children_count": 20, "elderly_count": 15,
            "pregnant_count": 2, "disabled_count": 4, "damage_level": 2, "access_difficulty": 1,
            "damage_override": False, "opening_checklist_json": None, "damage_assessment_json": None,
            "status": "active", "last_supply_at": None, "created_at": None, "updated_at": None,
        }

        client = TestClient(app)
        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)):
            # /camps/qr-scan does not fail with 422 int parsing
            client.cookies.set("session_user", self.cookies[2])
            r_qr = client.get("/camps/qr-scan", headers={"Accept": "text/html"})
            self.assertEqual(r_qr.status_code, 200)
            self.assertNotEqual(r_qr.status_code, 422)

            # /camps/1 still works for officer
            r_camp1 = client.get("/camps/1", headers={"Accept": "text/html"})
            self.assertEqual(r_camp1.status_code, 200)
            self.assertIn("St. Mary HSS Camp", r_camp1.text)

            # /camps/new still works for admin
            client.cookies.set("session_user", self.cookies[1])
            r_new = client.get("/camps/new", headers={"Accept": "text/html"})
            self.assertEqual(r_new.status_code, 200)


@unittest.skipUnless(_live_db_available(), "PostgreSQL Phase 2 tables not available")
class TestDirectCampDonationDoubleAllocPostgres(unittest.TestCase):
    """Rollback-isolated PostgreSQL tests for direct camp donation validation, pledge subtraction, and locking."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _seed_donation_fixture(
        self,
        real_conn,
        *,
        req_lines: list[tuple[int, int]],
        pledges: list[tuple[str, Optional[str], list[tuple[Optional[int], int]]]],
        camp_status: str = "open",
    ) -> dict:
        """
        Create isolated active disaster, open/closed camp, officer + donor, request + request_items,
        and pledged donations inside an uncommitted rollback transaction.

        ``req_lines``: list of ``(qty_requested, qty_allocated)`` for the same item_id.
        ``pledges``: list of ``(status, expires_sql_or_none, [(req_line_index_or_none, qty), ...])``.
        """
        import uuid

        with real_conn.cursor() as cur:
            cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
            dist_row = cur.fetchone()
            if not dist_row:
                self.skipTest("No districts seeded for direct camp donation tests")
            district_id = int(dist_row[0])

            cur.execute(
                "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(item_type, 'Consumable') <> 'Service' ORDER BY item_id LIMIT 1;"
            )
            item_row = cur.fetchone()
            if not item_row:
                self.skipTest("No active items seeded for direct camp donation tests")
            item_id = int(item_row[0])

            cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
            cur.execute(
                "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                (f"Don Lock Disaster {uuid.uuid4().hex[:8]}",),
            )
            disaster_id = int(cur.fetchone()[0])

            off_name = f"don_off_{uuid.uuid4().hex[:8]}"
            don_name = f"don_usr_{uuid.uuid4().hex[:8]}"
            cur.execute(
                "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Don Officer', 'camp_officer', %s, TRUE) RETURNING user_id;",
                (off_name, district_id),
            )
            off_uid = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Don Donor', 'donor', %s, TRUE) RETURNING user_id;",
                (don_name, district_id),
            )
            donor_uid = int(cur.fetchone()[0])

            cur.execute(
                "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Don Lock Camp', %s, 9.5000, 76.3400, 200) RETURNING camp_id;",
                (district_id,),
            )
            camp_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, %s, 100);",
                (disaster_id, camp_id, camp_status),
            )
            if camp_status == "open":
                cur.execute(
                    "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, %s);",
                    (disaster_id, off_uid, camp_id),
                )

            req_ids: list[int] = []
            ri_ids: list[int] = []
            for q_req, q_alloc in req_lines:
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, off_uid),
                )
                req_id = int(cur.fetchone()[0])
                req_ids.append(req_id)
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, %s, %s, 'approved') RETURNING request_item_id;",
                    (req_id, item_id, q_req, q_alloc),
                )
                ri_ids.append(int(cur.fetchone()[0]))

            donation_ids: list[int] = []
            for p_status, expires_sql, lines in pledges:
                exp_expr = expires_sql if expires_sql is not None else "NULL"
                cur.execute(
                    f"""
                    INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id, expires_at)
                    VALUES (%s, %s, 'camp', %s, %s, NULL, {exp_expr})
                    RETURNING donation_id;
                    """,
                    (disaster_id, donor_uid, p_status, camp_id),
                )
                did = int(cur.fetchone()[0])
                donation_ids.append(did)
                for line_idx, line_qty in lines:
                    linked_ri = ri_ids[line_idx] if line_idx is not None else None
                    cur.execute(
                        "INSERT INTO donation_items (donation_id, item_id, request_item_id, qty) VALUES (%s, %s, %s, %s);",
                        (did, item_id, linked_ri, line_qty),
                    )

        return {
            "disaster_id": disaster_id,
            "camp_id": camp_id,
            "item_id": item_id,
            "off_uid": off_uid,
            "off_name": off_name,
            "donor_uid": donor_uid,
            "don_name": don_name,
            "req_ids": req_ids,
            "ri_ids": ri_ids,
            "donation_ids": donation_ids,
        }

    def _receive_client(self, real_conn, fixture: dict, role_override: str = "camp_officer") -> TestClient:
        test_conn = _CampBlockSavepointConn(real_conn)
        cookie = serializer.dumps(
            make_session_payload({"user_id": fixture["off_uid"], "username": fixture["off_name"], "role": role_override})
        )
        client = TestClient(app)
        client.cookies.set("session_user", cookie)
        return test_conn, client

    def test_expired_pledge_rejected_400_and_rolled_back_postgres(self):
        """Expired direct camp pledge (expires_at <= now()) returns 400 and rolls back."""
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(20, 0)],
                pledges=[("pledged", "now() - interval '1 hour'", [(0, 10)])],
            )
            test_conn, client = self._receive_client(real_conn, fx)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 400)
            self.assertIn("expired", resp.json()["detail"].lower())
            with real_conn.cursor() as cur:
                cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                self.assertEqual(cur.fetchone()[0], "pledged")
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                self.assertEqual(int(cur.fetchone()[0]), 0)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_self_exclusion_allows_full_linked_and_unlinked_pledge_postgres(self):
        """Receiving the sole active linked or unlinked pledge matching 100% of need succeeds without blocking itself."""
        for label, req_lines, pledge_lines in (
            ("linked_full", [(20, 0)], [(0, 20)]),
            ("unlinked_full_across_two_ris", [(12, 0), (8, 0)], [(None, 20)]),
        ):
            with self.subTest(case=label):
                real_conn = database.get_conn()
                try:
                    fx = self._seed_donation_fixture(
                        real_conn,
                        req_lines=req_lines,
                        pledges=[("pledged", "now() + interval '12 hours'", pledge_lines)],
                    )
                    test_conn, client = self._receive_client(real_conn, fx)
                    with (
                        patch("routers.camps_router.get_conn", return_value=test_conn),
                        patch("deps.get_conn", return_value=test_conn),
                    ):
                        resp = client.post(
                            f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                            headers={"Accept": "application/json"},
                        )
                    self.assertEqual(resp.status_code, 200, msg=resp.text)
                    self.assertEqual(resp.json()["status"], "received")
                    with real_conn.cursor() as cur:
                        cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                        self.assertEqual(cur.fetchone()[0], "received")
                        cur.execute("SELECT status FROM requests WHERE request_id = ANY(%s);", (fx["req_ids"],))
                        self.assertEqual([r[0] for r in cur.fetchall()], ["fulfilled"] * len(fx["req_ids"]))
                        cur.execute(
                            "SELECT qty_allocated FROM request_items WHERE request_item_id = ANY(%s) ORDER BY request_item_id ASC;",
                            (fx["ri_ids"],),
                        )
                        allocs = [int(r[0]) for r in cur.fetchall()]
                        self.assertEqual(allocs, [q for q, _ in req_lines])
                finally:
                    real_conn.rollback()
                    real_conn.close()

    def test_linked_pledge_over_remaining_need_returns_409_no_least_clamp_postgres(self):
        """Over-need linked pledge returns 409 and cancels the excess donation, while other pending pledges do not block receipt."""
        for label, init_alloc, extra_pledges, expected_status, expected_don_status, expected_alloc in (
            ("already_allocated", 15, [], 409, "cancelled", 15),
            ("not_blocked_by_other_pending_linked_pledge", 0, [("pledged", "now() + interval '6 hours'", [(0, 12)])], 200, "received", 10),
        ):
            with self.subTest(case=label):
                real_conn = database.get_conn()
                try:
                    fx = self._seed_donation_fixture(
                        real_conn,
                        req_lines=[(20, init_alloc)],
                        pledges=[("pledged", "now() + interval '6 hours'", [(0, 10)])] + extra_pledges,
                    )
                    test_conn, client = self._receive_client(real_conn, fx)
                    with (
                        patch("routers.camps_router.get_conn", return_value=test_conn),
                        patch("deps.get_conn", return_value=test_conn),
                    ):
                        resp = client.post(
                            f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                            headers={"Accept": "application/json"},
                        )
                    self.assertEqual(resp.status_code, expected_status, msg=resp.text)
                    if expected_status == 409:
                        self.assertIn("cancelled", resp.json()["detail"].lower())
                    with real_conn.cursor() as cur:
                        cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                        self.assertEqual(cur.fetchone()[0], expected_don_status)
                        cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                        self.assertEqual(int(cur.fetchone()[0]), expected_alloc)
                finally:
                    real_conn.rollback()
                    real_conn.close()

    def test_unlinked_pledge_ignores_pending_pledges_and_checks_allocated_need_postgres(self):
        """Other active unlinked pledges do not reduce remaining need on receipt: <= 20 succeeds (200), > 20 cancels donation (409)."""
        for target_lines, expected_status, expected_alloc, expected_don_status in (
            ([(0, 10)], 200, 10, "received"),
            ([(None, 10)], 200, 10, "received"),
            ([(None, 8)], 200, 8, "received"),
            ([(None, 21)], 409, 0, "cancelled"),
        ):
            with self.subTest(target_lines=target_lines, expected=expected_status):
                real_conn = database.get_conn()
                try:
                    fx = self._seed_donation_fixture(
                        real_conn,
                        req_lines=[(20, 0)],
                        pledges=[
                            ("pledged", "now() + interval '6 hours'", target_lines),
                            ("pledged", "now() + interval '6 hours'", [(None, 12)]),
                        ],
                    )
                    test_conn, client = self._receive_client(real_conn, fx)
                    with (
                        patch("routers.camps_router.get_conn", return_value=test_conn),
                        patch("deps.get_conn", return_value=test_conn),
                    ):
                        resp = client.post(
                            f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                            headers={"Accept": "application/json"},
                        )
                    self.assertEqual(resp.status_code, expected_status, msg=resp.text)
                    if expected_status == 409:
                        self.assertIn("cancelled", resp.json()["detail"].lower())
                    with real_conn.cursor() as cur:
                        cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                        self.assertEqual(cur.fetchone()[0], expected_don_status)
                        cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                        self.assertEqual(int(cur.fetchone()[0]), expected_alloc)
                finally:
                    real_conn.rollback()
                    real_conn.close()

    def test_two_pledges_of_15_against_need_20_first_succeeds_second_409_postgres(self):
        """Need 20 with two active pledges of 15: P1 succeeds (200, qty_allocated=15), P2 gets 409 (cancelled, qty_allocated=15)."""
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(20, 0)],
                pledges=[
                    ("pledged", "now() + interval '6 hours'", [(0, 15)]),
                    ("pledged", "now() + interval '6 hours'", [(0, 15)]),
                ],
            )
            test_conn, client = self._receive_client(real_conn, fx)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                r1 = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(r1.status_code, 200, msg=r1.text)

                r2 = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][1]}/receive",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(r2.status_code, 409, msg=r2.text)
                self.assertIn("cancelled", r2.json()["detail"].lower())

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM donations WHERE donation_id = ANY(%s) ORDER BY donation_id ASC;",
                    (fx["donation_ids"],),
                )
                self.assertEqual([r[0] for r in cur.fetchall()], ["received", "cancelled"])
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                self.assertEqual(int(cur.fetchone()[0]), 15)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_cancelled_409_pledge_unblocks_hub_run_allocation_for_remaining_5_postgres(self):
        """Need 20, two pledges of 15, hub stock >= 5: receive P1 (200), receive P2 (409, cancelled) -> run_allocation allocates 5, total=20."""
        import uuid
        from engines.allocation_engine import run_allocation

        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(20, 0)],
                pledges=[
                    ("pledged", "now() + interval '6 hours'", [(0, 15)]),
                    ("pledged", "now() + interval '6 hours'", [(0, 15)]),
                ],
            )
            with real_conn.cursor() as cur:
                did = fx["disaster_id"]
                cid = fx["camp_id"]
                iid = fx["item_id"]
                uid = fx["off_uid"]

                cur.execute("SELECT district_id FROM camps WHERE camp_id = %s;", (cid,))
                dist_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.49, 76.33, TRUE) RETURNING office_id;",
                    (f"HubFallback_{uuid.uuid4().hex[:8]}", dist_id),
                )
                office_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (did, office_id),
                )
                hub_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (did, cid, hub_id),
                )
                cur.execute("INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 10);", (hub_id, iid))
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 10, NULL);",
                    (hub_id, iid),
                )
                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (did, uid),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 90.00, 1, '{}'::jsonb);",
                    (p_run_id, cid),
                )

            test_conn, client = self._receive_client(real_conn, fx)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                r1 = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(r1.status_code, 200, msg=r1.text)

                r2 = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][1]}/receive",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(r2.status_code, 409, msg=r2.text)
                self.assertIn("cancelled", r2.json()["detail"].lower())

                alloc_summary = run_allocation(
                    test_conn,
                    priority_run_id=p_run_id,
                    user_id=uid,
                    disaster_id=did,
                )
                self.assertEqual(alloc_summary["allocations_count"], 1)

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM donations WHERE donation_id = ANY(%s) ORDER BY donation_id ASC;",
                    (fx["donation_ids"],),
                )
                self.assertEqual([r[0] for r in cur.fetchall()], ["received", "cancelled"])

                cur.execute(
                    "SELECT a.qty, a.status FROM allocations a JOIN allocation_runs ar ON a.run_id = ar.run_id WHERE ar.disaster_id = %s AND a.camp_id = %s;",
                    (did, cid),
                )
                alloc_rows = cur.fetchall()
                self.assertEqual(len(alloc_rows), 1)
                self.assertEqual(int(alloc_rows[0][0]), 5)
                self.assertEqual(alloc_rows[0][1], "planned")

                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                self.assertEqual(int(cur.fetchone()[0]), 20)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_unlinked_donation_apportions_escalated_then_oldest_created_at_then_ids_postgres(self):
        """Unlinked lines lock by request_item_id ASC but apportion by escalated DESC, created_at ASC, request_id ASC (then request_item_id)."""
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[],
                pledges=[],
            )
            with real_conn.cursor() as cur:
                did = fx["disaster_id"]
                cid = fx["camp_id"]
                uid = fx["off_uid"]
                iid = fx["item_id"]

                # R1 (non-escalated, t0+20m, smaller request_id than R2)
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, created_at) VALUES (%s, %s, %s, 'pending', FALSE, FALSE, TIMESTAMPTZ '2027-01-01 08:20:00+00') RETURNING request_id;",
                    (did, cid, uid),
                )
                r1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 0, 'approved') RETURNING request_item_id;",
                    (r1_id, iid),
                )
                ri1_id = int(cur.fetchone()[0])

                # R2 (non-escalated, same t0+20m as R1, higher request_id)
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, created_at) VALUES (%s, %s, %s, 'pending', FALSE, FALSE, TIMESTAMPTZ '2027-01-01 08:20:00+00') RETURNING request_id;",
                    (did, cid, uid),
                )
                r2_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 0, 'approved') RETURNING request_item_id;",
                    (r2_id, iid),
                )
                ri2_id = int(cur.fetchone()[0])

                # R3 (non-escalated, older t0+5m despite higher request_id)
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, created_at) VALUES (%s, %s, %s, 'pending', FALSE, FALSE, TIMESTAMPTZ '2027-01-01 08:05:00+00') RETURNING request_id;",
                    (did, cid, uid),
                )
                r3_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 0, 'approved') RETURNING request_item_id;",
                    (r3_id, iid),
                )
                ri3_id = int(cur.fetchone()[0])

                # R4 (escalated=TRUE, newest t0+60m and highest request_id -> must go FIRST)
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, created_at) VALUES (%s, %s, %s, 'pending', FALSE, TRUE, TIMESTAMPTZ '2027-01-01 09:00:00+00') RETURNING request_id;",
                    (did, cid, uid),
                )
                r4_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 0, 'approved') RETURNING request_item_id;",
                    (r4_id, iid),
                )
                ri4_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id, expires_at) VALUES (%s, %s, 'camp', 'pledged', %s, NULL, now() + interval '6 hours') RETURNING donation_id;",
                    (did, uid, cid),
                )
                don_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donation_items (donation_id, item_id, request_item_id, qty) VALUES (%s, %s, NULL, 25);",
                    (don_id, iid),
                )

            test_conn, client = self._receive_client(real_conn, fx)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(
                    f"/camps/{cid}/donations/{don_id}/receive",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 200, msg=resp.text)

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT request_item_id, qty_allocated FROM request_items WHERE request_item_id = ANY(%s) ORDER BY request_item_id ASC;",
                    ([ri1_id, ri2_id, ri3_id, ri4_id],),
                )
                allocs = dict(cur.fetchall())
                # Order: R4(10) -> R3(10) -> R1(5) -> R2(0); total = 25
                self.assertEqual(allocs, {ri1_id: 5, ri2_id: 0, ri3_id: 10, ri4_id: 10})

                cur.execute(
                    "SELECT request_id, status FROM requests WHERE request_id = ANY(%s) ORDER BY request_id ASC;",
                    ([r1_id, r2_id, r3_id, r4_id],),
                )
                req_statuses = dict(cur.fetchall())
                self.assertEqual(
                    req_statuses,
                    {r1_id: "partially_allocated", r2_id: "pending", r3_id: "fulfilled", r4_id: "fulfilled"},
                )
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_two_lines_same_item_in_one_donation_cannot_exceed_need_returns_409_postgres(self):
        """A single donation with two donation_items lines for the same item exceeding need (6+6 > 10) returns 409 and rolls back."""
        for label, two_lines in (
            ("two_linked_lines", [(0, 6), (0, 6)]),
            ("two_unlinked_lines", [(None, 6), (None, 6)]),
            ("mixed_linked_and_unlinked", [(0, 6), (None, 6)]),
        ):
            with self.subTest(case=label):
                real_conn = database.get_conn()
                try:
                    fx = self._seed_donation_fixture(
                        real_conn,
                        req_lines=[(10, 0)],
                        pledges=[("pledged", "now() + interval '6 hours'", two_lines)],
                    )
                    test_conn, client = self._receive_client(real_conn, fx)
                    with (
                        patch("routers.camps_router.get_conn", return_value=test_conn),
                        patch("deps.get_conn", return_value=test_conn),
                    ):
                        resp = client.post(
                            f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                            headers={"Accept": "application/json"},
                        )
                    self.assertEqual(resp.status_code, 409, msg=resp.text)
                    self.assertIn("cancelled", resp.json()["detail"].lower())
                    with real_conn.cursor() as cur:
                        cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                        self.assertEqual(cur.fetchone()[0], "cancelled")
                        cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                        self.assertEqual(int(cur.fetchone()[0]), 0)
                finally:
                    real_conn.rollback()
                    real_conn.close()

    def test_receiving_after_camp_closed_is_rejected_400_even_with_concurrent_close_postgres(self):
        """Receiving against a closed camp (including camp closed between pre-read and post-lock check) rejects 400 cleanly."""
        # Case 1: camp already closed in disaster_camps while donation still 'pledged'
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(15, 0)],
                pledges=[("pledged", "now() + interval '6 hours'", [(0, 10)])],
                camp_status="closed",
            )
            with real_conn.cursor() as cur:
                # Simulate admin override or officer check passing into DB check
                cur.execute("UPDATE users SET role = 'admin' WHERE user_id = %s;", (fx["off_uid"],))
            test_conn = _CampBlockSavepointConn(real_conn)
            adm_cookie = serializer.dumps(
                make_session_payload({"user_id": fx["off_uid"], "username": fx["off_name"], "role": "admin"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", adm_cookie)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 400)
            self.assertIn("not open", resp.json()["detail"].lower())
        finally:
            real_conn.rollback()
            real_conn.close()

        # Case 2: camp closes between unlocked pre-read and post-lock re-check
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(15, 0)],
                pledges=[("pledged", "now() + interval '6 hours'", [(0, 10)])],
                camp_status="open",
            )
            test_conn = _CampBlockSavepointConn(real_conn)

            class _CloseMidwayConn:
                def __init__(self, inner):
                    self._inner = inner
                    self._closed_flipped = False

                def cursor(self, *args, **kwargs):
                    real_cur = self._inner.cursor(*args, **kwargs)
                    parent = self

                    class _CurWrap:
                        def __enter__(self_c):
                            real_cur.__enter__()
                            return self_c

                        def __exit__(self_c, *exc):
                            return real_cur.__exit__(*exc)

                        def execute(self_c, sql, params=None):
                            res = real_cur.execute(sql, params)
                            if "pg_advisory_xact_lock" in sql and not parent._closed_flipped:
                                parent._closed_flipped = True
                                real_cur.execute(
                                    "UPDATE disaster_camps SET status = 'closed' WHERE disaster_id = %s AND camp_id = %s;",
                                    (fx["disaster_id"], fx["camp_id"]),
                                )
                            return res

                        def fetchone(self_c):
                            return real_cur.fetchone()

                        def fetchall(self_c):
                            return real_cur.fetchall()

                    return _CurWrap()

                def commit(self):
                    return self._inner.commit()

                def rollback(self):
                    return self._inner.rollback()

                def close(self):
                    pass

            off_cookie = serializer.dumps(
                make_session_payload({"user_id": fx["off_uid"], "username": fx["off_name"], "role": "camp_officer"})
            )
            client = TestClient(app)
            client.cookies.set("session_user", off_cookie)
            wrapped_conn = _CloseMidwayConn(test_conn)
            with (
                patch("routers.camps_router.get_conn", return_value=wrapped_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 400)
            self.assertIn("not open", resp.json()["detail"].lower())
            with real_conn.cursor() as cur:
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                self.assertEqual(int(cur.fetchone()[0]), 0)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_successful_direct_receipt_sets_last_supply_at_postgres(self):
        """Successful direct camp donation receipt sets disaster_camps.last_supply_at alongside qty_allocated and request status."""
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(20, 0)],
                pledges=[("pledged", "now() + interval '6 hours'", [(0, 20)])],
            )
            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT last_supply_at FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                    (fx["disaster_id"], fx["camp_id"]),
                )
                self.assertIsNone(cur.fetchone()[0])

            test_conn, client = self._receive_client(real_conn, fx)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                resp = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 200, msg=resp.text)

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT last_supply_at FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                    (fx["disaster_id"], fx["camp_id"]),
                )
                self.assertIsNotNone(cur.fetchone()[0])
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                self.assertEqual(int(cur.fetchone()[0]), 20)
                cur.execute("SELECT status FROM requests WHERE request_id = %s;", (fx["req_ids"][0],))
                self.assertEqual(cur.fetchone()[0], "fulfilled")
                cur.execute("SELECT status FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                self.assertEqual(cur.fetchone()[0], "received")
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_closed_camp_donor_history_still_returns_cancelled_pledge_postgres(self):
        """After closing a camp, GET /donor/history still returns the cancelled camp pledge cleanly."""
        import uuid

        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(20, 0)],
                pledges=[("pledged", "now() + interval '6 hours'", [(0, 10)])],
            )
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM camps WHERE camp_id = %s;", (fx["camp_id"],))
                dist_id = int(cur.fetchone()[0])
                adm_name = f"don_hist_adm_{uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'hash', 'Hist Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (adm_name, dist_id),
                )
                adm_uid = int(cur.fetchone()[0])

            test_conn = _CampBlockSavepointConn(real_conn)
            adm_cookie = serializer.dumps(make_session_payload({"user_id": adm_uid, "username": adm_name, "role": "admin"}))
            donor_cookie = serializer.dumps(
                make_session_payload({"user_id": fx["donor_uid"], "username": fx["don_name"], "role": "donor"})
            )
            client = TestClient(app)

            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("routers.donors_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                client.cookies.set("session_user", adm_cookie)
                close_resp = client.post(
                    f"/camps/{fx['camp_id']}/close",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(close_resp.status_code, 200, msg=close_resp.text)

                client.cookies.set("session_user", donor_cookie)
                hist_json = client.get("/donor/history", headers={"Accept": "application/json"})
                self.assertEqual(hist_json.status_code, 200, msg=hist_json.text)
                body = hist_json.json()
                matched = [d for d in body["donations"] if int(d["donation_id"]) == fx["donation_ids"][0]]
                self.assertEqual(len(matched), 1)
                self.assertEqual(matched[0]["status"], "cancelled")
                self.assertEqual(int(matched[0]["assigned_camp_id"]), fx["camp_id"])
                self.assertEqual(matched[0]["camp_name"], "Don Lock Camp")
                self.assertEqual(int(matched[0]["items"][0]["qty"]), 10)

                hist_html = client.get("/donor/history?tab=cancelled", headers={"Accept": "text/html"})
                self.assertEqual(hist_html.status_code, 200, msg=hist_html.text)
                self.assertIn(f"Pledge #{fx['donation_ids'][0]}", hist_html.text)
                self.assertIn("Cancelled", hist_html.text)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_double_receive_same_donation_returns_303_and_changes_nothing_postgres(self):
        """Receiving the same donation a second time returns 303 and leaves qty_allocated, request, donation, and last_supply_at unchanged."""
        real_conn = database.get_conn()
        try:
            fx = self._seed_donation_fixture(
                real_conn,
                req_lines=[(20, 0)],
                pledges=[("pledged", "now() + interval '6 hours'", [(0, 12)])],
            )
            test_conn, client = self._receive_client(real_conn, fx)
            with (
                patch("routers.camps_router.get_conn", return_value=test_conn),
                patch("deps.get_conn", return_value=test_conn),
            ):
                r1 = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                    follow_redirects=False,
                )
                self.assertEqual(r1.status_code, 200, msg=r1.text)

                with real_conn.cursor() as cur:
                    cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                    alloc_1 = int(cur.fetchone()[0])
                    cur.execute("SELECT status FROM requests WHERE request_id = %s;", (fx["req_ids"][0],))
                    req_status_1 = cur.fetchone()[0]
                    cur.execute("SELECT status, received_at FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                    don_status_1, recv_at_1 = cur.fetchone()
                    cur.execute(
                        "SELECT last_supply_at FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                        (fx["disaster_id"], fx["camp_id"]),
                    )
                    last_supply_1 = cur.fetchone()[0]

                self.assertEqual(alloc_1, 12)
                self.assertEqual(req_status_1, "partially_allocated")
                self.assertEqual(don_status_1, "received")
                self.assertIsNotNone(last_supply_1)

                r2 = client.post(
                    f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                    headers={"Accept": "application/json"},
                    follow_redirects=False,
                )
                self.assertEqual(r2.status_code, 303, msg=r2.text)
                self.assertEqual(r2.headers.get("location"), f"/camps/{fx['camp_id']}/allocations")

                with real_conn.cursor() as cur:
                    cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                    self.assertEqual(int(cur.fetchone()[0]), alloc_1)
                    cur.execute("SELECT status FROM requests WHERE request_id = %s;", (fx["req_ids"][0],))
                    self.assertEqual(cur.fetchone()[0], req_status_1)
                    cur.execute("SELECT status, received_at FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                    self.assertEqual(cur.fetchone(), (don_status_1, recv_at_1))
                    cur.execute(
                        "SELECT last_supply_at FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                        (fx["disaster_id"], fx["camp_id"]),
                    )
                    self.assertEqual(cur.fetchone()[0], last_supply_1)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_cancelled_or_expired_status_donation_cannot_be_received_returns_400_postgres(self):
        """Receiving a donation with status 'cancelled' or 'expired' returns 400 and changes nothing."""
        for bad_status in ("cancelled", "expired"):
            with self.subTest(bad_status=bad_status):
                real_conn = database.get_conn()
                try:
                    fx = self._seed_donation_fixture(
                        real_conn,
                        req_lines=[(20, 0)],
                        pledges=[(bad_status, "now() + interval '6 hours'", [(0, 10)])],
                    )
                    test_conn, client = self._receive_client(real_conn, fx)
                    with (
                        patch("routers.camps_router.get_conn", return_value=test_conn),
                        patch("deps.get_conn", return_value=test_conn),
                    ):
                        resp = client.post(
                            f"/camps/{fx['camp_id']}/donations/{fx['donation_ids'][0]}/receive",
                            headers={"Accept": "application/json"},
                        )
                    self.assertEqual(resp.status_code, 400, msg=resp.text)
                    self.assertIn(bad_status, resp.json()["detail"].lower())

                    with real_conn.cursor() as cur:
                        cur.execute("SELECT status, received_at FROM donations WHERE donation_id = %s;", (fx["donation_ids"][0],))
                        self.assertEqual(cur.fetchone(), (bad_status, None))
                        cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (fx["ri_ids"][0],))
                        self.assertEqual(int(cur.fetchone()[0]), 0)
                        cur.execute("SELECT status FROM requests WHERE request_id = %s;", (fx["req_ids"][0],))
                        self.assertEqual(cur.fetchone()[0], "pending")
                        cur.execute(
                            "SELECT last_supply_at FROM disaster_camps WHERE disaster_id = %s AND camp_id = %s;",
                            (fx["disaster_id"], fx["camp_id"]),
                        )
                        self.assertIsNone(cur.fetchone()[0])
                finally:
                    real_conn.rollback()
                    real_conn.close()


def _is_disposable_test_db_name(db_name: Optional[str]) -> bool:
    """Allow only disposable test databases ending with '_test_db' or starting with 'relief_conc_test_'."""
    cleaned = (db_name or "").strip()
    return bool(cleaned) and (cleaned.endswith("_test_db") or cleaned.startswith("relief_conc_test_"))


def _require_disposable_test_db_url(test_url: str) -> str:
    """Validate TEST_DATABASE_URL points to a disposable test database before opening any connection."""
    target_db = urlparse((test_url or "").strip()).path.lstrip("/")
    if not _is_disposable_test_db_name(target_db):
        raise AssertionError(
            f"Refusing to run concurrency test against '{target_db}'; "
            "database name must end with '_test_db' or start with 'relief_conc_test_'."
        )
    return target_db


class TestConcurrencyDatabaseGuard(unittest.TestCase):
    """Ensure scratch concurrency tests refuse non-disposable databases without opening connections."""

    def test_refuses_non_disposable_databases_without_connecting(self):
        self.assertTrue(_is_disposable_test_db_name("relief_test_db"))
        self.assertTrue(_is_disposable_test_db_name("relief_conc_test_01"))

        runner = TestDirectCampDonationConcurrencyScratchDB(
            "test_concurrent_confirm_direct_donation_and_run_allocation_on_scratch_db"
        )
        runner2 = TestDirectCampDonationConcurrencyScratchDB(
            "test_concurrent_two_different_donations_race_one_succeeds_one_409_on_scratch_db"
        )
        for bad_db in ("relief_db", "relief_phase2", "relief_demo"):
            bad_url = f"postgresql://user:pass@localhost:5432/{bad_db}"
            with self.subTest(bad_db=bad_db):
                with self.assertRaises(AssertionError):
                    _require_disposable_test_db_url(bad_url)
                with (
                    patch.dict(os.environ, {"TEST_DATABASE_URL": bad_url}),
                    patch("psycopg2.connect") as mock_connect,
                ):
                    with self.assertRaises(AssertionError):
                        runner.test_concurrent_confirm_direct_donation_and_run_allocation_on_scratch_db()
                    with self.assertRaises(AssertionError):
                        runner2.test_concurrent_two_different_donations_race_one_succeeds_one_409_on_scratch_db()
                    mock_connect.assert_not_called()


@unittest.skipUnless(
    bool(os.getenv("TEST_DATABASE_URL", "").strip()),
    "Scratch TEST_DATABASE_URL not set; skipping multi-connection concurrency test",
)
class TestDirectCampDonationConcurrencyScratchDB(unittest.TestCase):
    """Two-connection PostgreSQL concurrency test against a dedicated disposable TEST_DATABASE_URL."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def test_concurrent_confirm_direct_donation_and_run_allocation_on_scratch_db(self):
        """
        Verify using two real committed connections on TEST_DATABASE_URL (disposable DB only):
        1. confirm_direct_camp_donation (6 units) and run_allocation (10 hub units available) race safely
           on open need 10 -> total qty_allocated == 10 (never over-allocated, no deadlock).
        2. Two concurrent confirm_direct_camp_donation calls racing on the same pledged donation (4 units
           against remaining need 4) never double-allocate -> final qty_allocated == 14 (on req limit 14),
           one succeeds (200) and the second sees received (303) or 409, with full row cleanup in finally.
        """
        import psycopg2
        import uuid
        from engines.allocation_engine import run_allocation

        test_url = os.environ["TEST_DATABASE_URL"].strip()
        _require_disposable_test_db_url(test_url)

        tag = f"CONC_DON_{uuid.uuid4().hex[:8]}"
        setup_conn = psycopg2.connect(test_url)
        setup_conn.autocommit = False

        disaster_id = None
        prior_active_disaster_id = None
        camp_id = None
        office_id = None
        hub_id = None
        user_ids: list[int] = []
        created_item_id = None
        created_dist_id = None

        try:
            with setup_conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                connected_db = cur.fetchone()[0]
                if not _is_disposable_test_db_name(connected_db):
                    self.fail(
                        f"Refusing to run concurrency test against connected database '{connected_db}'; "
                        "name must end with '_test_db' or start with 'relief_conc_test_'."
                    )

                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if dist_row:
                    district_id = int(dist_row[0])
                else:
                    cur.execute(
                        "INSERT INTO districts (name) VALUES (%s) RETURNING district_id;",
                        (f"{tag}_District",),
                    )
                    district_id = int(cur.fetchone()[0])
                    created_dist_id = district_id

                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(item_type, 'Consumable') <> 'Service' ORDER BY item_id LIMIT 1;"
                )
                item_row = cur.fetchone()
                if item_row:
                    item_id = int(item_row[0])
                else:
                    cur.execute(
                        "INSERT INTO item_groups (group_code, name, kind) VALUES ('ZZ', 'Scratch Group', 'core') ON CONFLICT (group_code) DO NOTHING;"
                    )
                    cur.execute(
                        """
                        INSERT INTO items (item_code, name, group_code, unit, item_type, perishable, requires_approval, emergency_eligible, active)
                        VALUES (%s, 'Scratch Water', 'ZZ', 'litre', 'Consumable', 'No', 'No', 'Yes', TRUE)
                        RETURNING item_id;
                        """,
                        (f"{tag[:12]}",),
                    )
                    item_id = int(cur.fetchone()[0])
                    created_item_id = item_id

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' LIMIT 1;")
                prior_row = cur.fetchone()
                if prior_row:
                    prior_active_disaster_id = int(prior_row[0])
                    cur.execute("UPDATE disasters SET status = 'closed' WHERE disaster_id = %s;", (prior_active_disaster_id,))

                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"{tag}_disaster",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'h', 'Conc Admin', 'admin', %s, TRUE) RETURNING user_id;",
                    (f"{tag}_adm", district_id),
                )
                admin_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'h', 'Conc Officer', 'camp_officer', %s, TRUE) RETURNING user_id;",
                    (f"{tag}_off", district_id),
                )
                off_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'h', 'Conc Donor', 'donor', %s, TRUE) RETURNING user_id;",
                    (f"{tag}_don", district_id),
                )
                donor_uid = int(cur.fetchone()[0])
                user_ids.extend([admin_uid, off_uid, donor_uid])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.49, 76.33, TRUE) RETURNING office_id;",
                    (f"{tag}_office", district_id),
                )
                office_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_id),
                )
                hub_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.50, 76.34, 300) RETURNING camp_id;",
                    (f"{tag}_camp", district_id),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, %s);",
                    (disaster_id, off_uid, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_id, hub_id),
                )
                cur.execute("INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 10);", (hub_id, item_id))
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 10, NULL);",
                    (hub_id, item_id),
                )

                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (disaster_id, admin_uid),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 90.00, 1, '{}'::jsonb);",
                    (p_run_id, camp_id),
                )

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, off_uid),
                )
                req1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 10, 0, 'approved') RETURNING request_item_id;",
                    (req1_id, item_id),
                )
                ri1_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id, expires_at) VALUES (%s, %s, 'camp', 'pledged', %s, NULL, now() + interval '6 hours') RETURNING donation_id;",
                    (disaster_id, donor_uid, camp_id),
                )
                don1_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donation_items (donation_id, item_id, request_item_id, qty) VALUES (%s, %s, %s, 6);",
                    (don1_id, item_id, ri1_id),
                )
            setup_conn.commit()

            # Race 1: confirm_direct_camp_donation(don1=6) vs run_allocation(stock=10) on two separate real connections
            conn_a = psycopg2.connect(test_url)
            conn_b = psycopg2.connect(test_url)
            barrier = threading.Barrier(2)
            results_1: list[tuple[str, object]] = []
            officer_user = {"role": "camp_officer", "user_id": off_uid, "camp_id": camp_id, "disaster_id": disaster_id}

            def _make_req():
                r = MagicMock()
                r.headers = {"accept": "application/json"}
                return r

            def _worker_don():
                try:
                    barrier.wait(timeout=10)
                    with patch("routers.camps_router.get_conn", return_value=conn_a):
                        res = asyncio.run(confirm_direct_camp_donation(camp_id, don1_id, _make_req(), officer_user))
                    results_1.append(("don", res.status_code))
                except Exception as exc:
                    results_1.append(("don_err", repr(exc)))

            def _worker_alloc():
                try:
                    barrier.wait(timeout=10)
                    summary = run_allocation(conn_b, priority_run_id=p_run_id, user_id=admin_uid, disaster_id=disaster_id)
                    results_1.append(("alloc", summary["allocations_count"]))
                except Exception as exc:
                    results_1.append(("alloc_err", repr(exc)))

            try:
                t1 = threading.Thread(target=_worker_don)
                t2 = threading.Thread(target=_worker_alloc)
                t1.start()
                t2.start()
                t1.join(timeout=20)
                t2.join(timeout=20)
            finally:
                conn_a.close()
                conn_b.close()

            self.assertEqual(dict(results_1), {"don": 200, "alloc": 1}, msg=f"Race 1 unexpected results: {results_1}")

            with setup_conn.cursor() as cur:
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (ri1_id,))
                self.assertEqual(int(cur.fetchone()[0]), 10)
                cur.execute("SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;", (hub_id, item_id))
                self.assertEqual(int(cur.fetchone()[0]), 6)

                # Set up Race 2: two connections racing confirm_direct_camp_donation on the same 4-unit pledge
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, off_uid),
                )
                req2_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 4, 0, 'approved') RETURNING request_item_id;",
                    (req2_id, item_id),
                )
                ri2_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id, expires_at) VALUES (%s, %s, 'camp', 'pledged', %s, NULL, now() + interval '6 hours') RETURNING donation_id;",
                    (disaster_id, donor_uid, camp_id),
                )
                don2_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donation_items (donation_id, item_id, request_item_id, qty) VALUES (%s, %s, %s, 4);",
                    (don2_id, item_id, ri2_id),
                )
            setup_conn.commit()

            tls = threading.local()
            conn_c = psycopg2.connect(test_url)
            conn_d = psycopg2.connect(test_url)
            barrier2 = threading.Barrier(2)
            results_2: list[int] = []
            errors_2: list[str] = []

            def _worker_same_don(worker_conn):
                tls.conn = worker_conn
                try:
                    barrier2.wait(timeout=10)
                    res = asyncio.run(confirm_direct_camp_donation(camp_id, don2_id, _make_req(), officer_user))
                    results_2.append(res.status_code)
                except Exception as exc:
                    errors_2.append(repr(exc))

            try:
                with patch("routers.camps_router.get_conn", side_effect=lambda: tls.conn):
                    t3 = threading.Thread(target=_worker_same_don, args=(conn_c,))
                    t4 = threading.Thread(target=_worker_same_don, args=(conn_d,))
                    t3.start()
                    t4.start()
                    t3.join(timeout=20)
                    t4.join(timeout=20)
            finally:
                conn_c.close()
                conn_d.close()

            self.assertEqual(errors_2, [])
            self.assertEqual(sorted(results_2), [200, 303])
            with setup_conn.cursor() as cur:
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (ri2_id,))
                self.assertEqual(int(cur.fetchone()[0]), 4)
        finally:
            setup_conn.rollback()
            try:
                with setup_conn.cursor() as cur:
                    if disaster_id is not None:
                        cur.execute("DELETE FROM stock_movements WHERE hub_id = %s;", (hub_id,))
                        cur.execute("DELETE FROM allocation_batches WHERE allocation_id IN (SELECT allocation_id FROM allocations WHERE run_id IN (SELECT run_id FROM allocation_runs WHERE disaster_id = %s));", (disaster_id,))
                        cur.execute("DELETE FROM allocations WHERE run_id IN (SELECT run_id FROM allocation_runs WHERE disaster_id = %s);", (disaster_id,))
                        cur.execute("DELETE FROM allocation_runs WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM priority_scores WHERE run_id IN (SELECT run_id FROM priority_runs WHERE disaster_id = %s);", (disaster_id,))
                        cur.execute("DELETE FROM priority_runs WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM donation_items WHERE donation_id IN (SELECT donation_id FROM donations WHERE disaster_id = %s);", (disaster_id,))
                        cur.execute("DELETE FROM donations WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM request_items WHERE request_id IN (SELECT request_id FROM requests WHERE disaster_id = %s);", (disaster_id,))
                        cur.execute("DELETE FROM requests WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM stock_batches WHERE hub_id = %s;", (hub_id,))
                        cur.execute("DELETE FROM stock WHERE hub_id = %s;", (hub_id,))
                        cur.execute("DELETE FROM camp_hub_assignments WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM camp_officer_assignments WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM disaster_camps WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM disaster_hubs WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM disasters WHERE disaster_id = %s;", (disaster_id,))
                    if camp_id is not None:
                        cur.execute("DELETE FROM camps WHERE camp_id = %s;", (camp_id,))
                    if office_id is not None:
                        cur.execute("DELETE FROM offices WHERE office_id = %s;", (office_id,))
                    if user_ids:
                        cur.execute("DELETE FROM users WHERE user_id = ANY(%s);", (user_ids,))
                    if created_item_id is not None:
                        cur.execute("DELETE FROM items WHERE item_id = %s;", (created_item_id,))
                    if created_dist_id is not None:
                        cur.execute("DELETE FROM districts WHERE district_id = %s;", (created_dist_id,))
                    if prior_active_disaster_id is not None:
                        cur.execute("UPDATE disasters SET status = 'active' WHERE disaster_id = %s;", (prior_active_disaster_id,))
                setup_conn.commit()
            finally:
                setup_conn.close()

    def test_concurrent_two_different_donations_race_one_succeeds_one_409_on_scratch_db(self):
        """
        Verify using two real committed connections on TEST_DATABASE_URL (disposable DB only):
        Two concurrent confirm_direct_camp_donation calls for two different donations (15 each) against
        need 20 serialize cleanly -> one succeeds (200), one rejects (409), final qty_allocated == 15.
        """
        import psycopg2
        import uuid

        test_url = os.environ["TEST_DATABASE_URL"].strip()
        _require_disposable_test_db_url(test_url)

        tag = f"CONC_2DON_{uuid.uuid4().hex[:8]}"
        setup_conn = psycopg2.connect(test_url)
        setup_conn.autocommit = False

        disaster_id = None
        prior_active_disaster_id = None
        camp_id = None
        user_ids: list[int] = []
        created_item_id = None
        created_dist_id = None

        try:
            with setup_conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                connected_db = cur.fetchone()[0]
                if not _is_disposable_test_db_name(connected_db):
                    self.fail(
                        f"Refusing to run concurrency test against connected database '{connected_db}'; "
                        "name must end with '_test_db' or start with 'relief_conc_test_'."
                    )

                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if dist_row:
                    district_id = int(dist_row[0])
                else:
                    cur.execute("INSERT INTO districts (name) VALUES (%s) RETURNING district_id;", (f"{tag}_District",))
                    district_id = int(cur.fetchone()[0])
                    created_dist_id = district_id

                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(item_type, 'Consumable') <> 'Service' ORDER BY item_id LIMIT 1;"
                )
                item_row = cur.fetchone()
                if item_row:
                    item_id = int(item_row[0])
                else:
                    cur.execute(
                        "INSERT INTO item_groups (group_code, name, kind) VALUES ('ZZ', 'Scratch Group', 'core') ON CONFLICT (group_code) DO NOTHING;"
                    )
                    cur.execute(
                        """
                        INSERT INTO items (item_code, name, group_code, unit, item_type, perishable, requires_approval, emergency_eligible, active)
                        VALUES (%s, 'Scratch Water', 'ZZ', 'litre', 'Consumable', 'No', 'No', 'Yes', TRUE)
                        RETURNING item_id;
                        """,
                        (f"{tag[:12]}",),
                    )
                    item_id = int(cur.fetchone()[0])
                    created_item_id = item_id

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' LIMIT 1;")
                prior_row = cur.fetchone()
                if prior_row:
                    prior_active_disaster_id = int(prior_row[0])
                    cur.execute("UPDATE disasters SET status = 'closed' WHERE disaster_id = %s;", (prior_active_disaster_id,))

                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'flood', 'active') RETURNING disaster_id;",
                    (f"{tag}_disaster",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'h', 'Conc2 Officer', 'camp_officer', %s, TRUE) RETURNING user_id;",
                    (f"{tag}_off", district_id),
                )
                off_uid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, district_id, active) VALUES (%s, 'h', 'Conc2 Donor', 'donor', %s, TRUE) RETURNING user_id;",
                    (f"{tag}_don", district_id),
                )
                donor_uid = int(cur.fetchone()[0])
                user_ids.extend([off_uid, donor_uid])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.51, 76.35, 300) RETURNING camp_id;",
                    (f"{tag}_camp", district_id),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id) VALUES (%s, %s, %s);",
                    (disaster_id, off_uid, camp_id),
                )

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, off_uid),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 20, 0, 'approved') RETURNING request_item_id;",
                    (req_id, item_id),
                )
                ri_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id, expires_at) VALUES (%s, %s, 'camp', 'pledged', %s, NULL, now() + interval '6 hours') RETURNING donation_id;",
                    (disaster_id, donor_uid, camp_id),
                )
                don_a_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donation_items (donation_id, item_id, request_item_id, qty) VALUES (%s, %s, %s, 15);",
                    (don_a_id, item_id, ri_id),
                )

                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id, assigned_hub_id, expires_at) VALUES (%s, %s, 'camp', 'pledged', %s, NULL, now() + interval '6 hours') RETURNING donation_id;",
                    (disaster_id, donor_uid, camp_id),
                )
                don_b_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donation_items (donation_id, item_id, request_item_id, qty) VALUES (%s, %s, %s, 15);",
                    (don_b_id, item_id, ri_id),
                )
            setup_conn.commit()

            tls = threading.local()
            conn_a = psycopg2.connect(test_url)
            conn_b = psycopg2.connect(test_url)
            barrier = threading.Barrier(2)
            statuses: list[int] = []
            unexpected_errors: list[str] = []
            officer_user = {"role": "camp_officer", "user_id": off_uid, "camp_id": camp_id, "disaster_id": disaster_id}

            def _make_req():
                r = MagicMock()
                r.headers = {"accept": "application/json"}
                return r

            def _worker(worker_conn, target_don_id):
                tls.conn = worker_conn
                try:
                    barrier.wait(timeout=10)
                    res = asyncio.run(confirm_direct_camp_donation(camp_id, target_don_id, _make_req(), officer_user))
                    statuses.append(res.status_code)
                except HTTPException as http_exc:
                    statuses.append(http_exc.status_code)
                    self.assertIn("cancelled", str(http_exc.detail).lower())
                except Exception as exc:
                    unexpected_errors.append(repr(exc))

            try:
                with patch("routers.camps_router.get_conn", side_effect=lambda: tls.conn):
                    ta = threading.Thread(target=_worker, args=(conn_a, don_a_id))
                    tb = threading.Thread(target=_worker, args=(conn_b, don_b_id))
                    ta.start()
                    tb.start()
                    ta.join(timeout=20)
                    tb.join(timeout=20)
            finally:
                conn_a.close()
                conn_b.close()

            self.assertEqual(unexpected_errors, [])
            self.assertEqual(sorted(statuses), [200, 409], msg=f"Concurrent two-donation statuses: {statuses}")

            with setup_conn.cursor() as cur:
                cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (ri_id,))
                self.assertEqual(int(cur.fetchone()[0]), 15)
                cur.execute(
                    "SELECT status FROM donations WHERE donation_id = ANY(%s) ORDER BY donation_id ASC;",
                    ([don_a_id, don_b_id],),
                )
                don_statuses = [r[0] for r in cur.fetchall()]
                self.assertEqual(sorted(don_statuses), ["cancelled", "received"])
        finally:
            setup_conn.rollback()
            try:
                with setup_conn.cursor() as cur:
                    if disaster_id is not None:
                        cur.execute("DELETE FROM donation_items WHERE donation_id IN (SELECT donation_id FROM donations WHERE disaster_id = %s);", (disaster_id,))
                        cur.execute("DELETE FROM donations WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM request_items WHERE request_id IN (SELECT request_id FROM requests WHERE disaster_id = %s);", (disaster_id,))
                        cur.execute("DELETE FROM requests WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM camp_officer_assignments WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM disaster_camps WHERE disaster_id = %s;", (disaster_id,))
                        cur.execute("DELETE FROM disasters WHERE disaster_id = %s;", (disaster_id,))
                    if camp_id is not None:
                        cur.execute("DELETE FROM camps WHERE camp_id = %s;", (camp_id,))
                    if user_ids:
                        cur.execute("DELETE FROM users WHERE user_id = ANY(%s);", (user_ids,))
                    if created_item_id is not None:
                        cur.execute("DELETE FROM items WHERE item_id = %s;", (created_item_id,))
                    if created_dist_id is not None:
                        cur.execute("DELETE FROM districts WHERE district_id = %s;", (created_dist_id,))
                    if prior_active_disaster_id is not None:
                        cur.execute("UPDATE disasters SET status = 'active' WHERE disaster_id = %s;", (prior_active_disaster_id,))
                setup_conn.commit()
            finally:
                setup_conn.close()


if __name__ == "__main__":
    unittest.main()

