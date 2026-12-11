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
import unittest
from unittest.mock import MagicMock, patch
from decimal import Decimal
from fastapi import HTTPException

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Mock database and deps if not available in environment
if "database" not in sys.modules:
    sys.modules["database"] = MagicMock()
if "deps" not in sys.modules:
    mock_deps = MagicMock()
    mock_deps.get_current_user = lambda request: {"role": "admin", "camp_id": None}
    mock_deps.require_role = lambda *roles: (lambda: {"role": "admin"})
    sys.modules["deps"] = mock_deps

import asyncio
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
        mock_cur.fetchall.return_value = [
            {"allocation_id": 7, "hub_id": 1, "item_id": 2, "qty": 25, "request_item_id": 9}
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
    def test_officer_confirms_direct_camp_donation(self, mock_get_conn):
        """Camp officer confirms receipt of pledged direct-to-camp donation atomically."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchone.side_effect = [
            {"donation_id": 5, "disaster_id": 1, "destination_type": "camp", "assigned_camp_id": 1, "status": "pledged", "expires_at": None},
            {"request_id": 12},
        ]
        mock_cur.fetchall.side_effect = [
            [{"item_id": 2, "request_item_id": 10, "qty": 15}],
            [{"qty_requested": 15, "qty_allocated": 15}],
        ]
        officer_user = {"role": "camp_officer", "user_id": 2, "camp_id": 1, "disaster_id": 1}
        dummy_req = MagicMock()
        dummy_req.headers = {"accept": "application/json"}
        res = asyncio.run(confirm_direct_camp_donation(camp_id=1, donation_id=5, request=dummy_req, user=officer_user))
        self.assertEqual(res.status_code, 200)
        self.assertTrue(mock_conn.commit.called)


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


if __name__ == "__main__":
    unittest.main()

