"""
test_transfers.py (Owner: Member D)
===================================
Unit and database-backed tests for engines/transfer_engine.py:
- Pure planner (plan_transfers): surplus strictly above assigned camp needs,
  nearest-hub matching, tie-breaking, and in-transit deduplication.
- Transactional suggest_transfers, dispatch_transfer, and confirm_transfer.
- TransferError(code, message) validation for closed disasters, inactive hubs,
  cross-disaster transfers, wrong hub coordinators, and invalid state transitions.
"""

import copy
import os
import sys
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient

from database import get_conn
from deps import get_current_user
from engines.allocation_engine import run_allocation
from engines.transfer_engine import (
    TransferError,
    approve_transfer,
    cancel_transfer,
    confirm_transfer,
    dispatch_transfer,
    plan_transfers,
    suggest_transfers,
)
from main import app
from routers.hubs_router import _compute_transfer_allowed_actions


def _db_available() -> bool:
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT to_regclass('public.disasters'), to_regclass('public.hub_transfers'), to_regclass('public.hub_transfer_batches');"
                )
                row = cur.fetchone()
                return bool(row and row[0] is not None and row[1] is not None and row[2] is not None)
        finally:
            conn.close()
    except Exception:
        return False


class _SavepointTestConn:
    """
    Wraps a psycopg2 connection so engine calls to commit()/rollback() use
    SAVEPOINTs instead of permanently committing test data.
    """

    def __init__(self, real_conn) -> None:
        self._conn = real_conn
        self._set_savepoint()

    def _set_savepoint(self) -> None:
        with self._conn.cursor() as cur:
            cur.execute("SAVEPOINT sp_transfer_test;")

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self) -> None:
        self._set_savepoint()

    def rollback(self) -> None:
        with self._conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT sp_transfer_test;")

    def close(self) -> None:
        # Keep underlying connection open until the test's finally block rolls back.
        pass


class TestPlanTransfersPure(unittest.TestCase):
    """Pure unit tests for deterministic surplus/deficit transfer matching."""

    def test_transfer_error_attributes(self):
        err = TransferError(400, "Cannot dispatch suggested transfer.")
        self.assertEqual(err.code, 400)
        self.assertEqual(err.message, "Cannot dispatch suggested transfer.")
        self.assertEqual(str(err), "Cannot dispatch suggested transfer.")

    def test_surplus_strictly_above_assigned_needs(self):
        """
        Hub 1 has 100 units and assigned camp needs of 60 -> only 40 surplus available.
        Hub 2 has 10 units and assigned camp needs of 70 -> 60 deficit.
        Suggested transfer must be capped at Hub 1's 40 surplus (never dipping into 60 needed).
        """
        hub_coords = {
            1: (9.4981, 76.3388),
            2: (9.5916, 76.5222),
        }
        hub_stock = {1: {1: 100}, 2: {1: 10}}
        assigned_needs = {1: {1: 60}, 2: {1: 70}}

        suggestions = plan_transfers(hub_coords, hub_stock, assigned_needs)
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]["from_hub_id"], 1)
        self.assertEqual(suggestions[0]["to_hub_id"], 2)
        self.assertEqual(suggestions[0]["item_id"], 1)
        self.assertEqual(suggestions[0]["qty"], 40)

    def test_nearest_surplus_hub_matched_first(self):
        """
        Hub 2 (deficit 50) is near Hub 1 (~22 km) and far from Hub 3 (~110 km).
        Hub 1 has surplus 30, Hub 3 has surplus 40.
        Planner matches Hub 1 -> Hub 2 (30) first, then Hub 3 -> Hub 2 (20).
        """
        hub_coords = {
            1: (9.4981, 76.3388),   # Alappuzha
            2: (9.5916, 76.5222),   # Kottayam (~22 km from 1)
            3: (10.5276, 76.2144),  # Thrissur (~110 km from 2)
        }
        hub_stock = {1: {5: 30}, 2: {5: 0}, 3: {5: 40}}
        assigned_needs = {2: {5: 50}}

        suggestions = plan_transfers(hub_coords, hub_stock, assigned_needs)
        self.assertEqual(len(suggestions), 2)
        self.assertEqual(suggestions[0]["from_hub_id"], 1)
        self.assertEqual(suggestions[0]["to_hub_id"], 2)
        self.assertEqual(suggestions[0]["qty"], 30)
        self.assertEqual(suggestions[1]["from_hub_id"], 3)
        self.assertEqual(suggestions[1]["to_hub_id"], 2)
        self.assertEqual(suggestions[1]["qty"], 20)

    def test_equal_distance_tie_break_lowest_hub_id(self):
        hub_coords = {
            1: (9.5000, 76.2500),
            2: (9.5000, 76.7500),
            3: (9.5000, 76.5000),  # Exact equidistant from 1 and 2 (delta = 0.25)
        }
        hub_stock = {1: {1: 20}, 2: {1: 20}}
        assigned_needs = {3: {1: 15}}

        suggestions = plan_transfers(hub_coords, hub_stock, assigned_needs)
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]["from_hub_id"], 1)
        self.assertEqual(suggestions[0]["to_hub_id"], 3)
        self.assertEqual(suggestions[0]["qty"], 15)

    def test_pending_transfers_prevent_duplicate_suggestions(self):
        hub_coords = {1: (9.49, 76.33), 2: (9.59, 76.52)}
        hub_stock = {1: {1: 50}, 2: {1: 0}}
        assigned_needs = {2: {1: 30}}

        # Existing suggested transfer already covers 30 from Hub 1 -> Hub 2
        suggestions = plan_transfers(
            hub_coords,
            hub_stock,
            assigned_needs,
            pending_suggested_out={1: {1: 30}},
            pending_incoming={2: {1: 30}},
        )
        self.assertEqual(suggestions, [])

    def test_pure_function_does_not_mutate_inputs(self):
        hub_coords = {1: (9.49, 76.33), 2: (9.59, 76.52)}
        hub_stock = {1: {1: 40}}
        assigned_needs = {2: {1: 25}}
        stock_copy = copy.deepcopy(hub_stock)
        needs_copy = copy.deepcopy(assigned_needs)

        _ = plan_transfers(hub_coords, hub_stock, assigned_needs)
        self.assertEqual(hub_stock, stock_copy)
        self.assertEqual(assigned_needs, needs_copy)

    def test_single_hub_produces_no_transfers(self):
        suggestions = plan_transfers({1: (9.49, 76.33)}, {1: {1: 100}}, {1: {1: 10}})
        self.assertEqual(suggestions, [])


class TestTransferLifecycleMocked(unittest.TestCase):
    """Mocked DB unit tests for error handling and state machine guards."""

    def _mock_conn(self, fetchone_seq=None, fetchall_seq=None):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        if fetchone_seq is not None:
            cur.fetchone.side_effect = fetchone_seq
        if fetchall_seq is not None:
            cur.fetchall.side_effect = fetchall_seq
        return conn, cur

    def _sample_transfer(self, **overrides):
        base = {
            "transfer_id": 10,
            "disaster_id": 1,
            "from_hub_id": 1,
            "to_hub_id": 2,
            "item_id": 5,
            "qty": 25,
            "status": "approved",
            "reason": "Rebalance",
            "suggested_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "approved_by": 1,
            "approved_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "dispatched_by": None,
            "dispatched_at": None,
            "completed_by": None,
            "completed_at": None,
            "disaster_status": "active",
            "from_hub_status": "active",
            "from_hub_disaster_id": 1,
            "to_hub_status": "active",
            "to_hub_disaster_id": 1,
        }
        base.update(overrides)
        return base

    def test_suggest_transfers_rejects_missing_or_closed_disaster(self):
        conn, _ = self._mock_conn(fetchone_seq=[None])
        with self.assertRaises(TransferError) as ctx:
            suggest_transfers(conn, disaster_id=999)
        self.assertEqual(ctx.exception.code, 404)
        conn.rollback.assert_called_once()

        conn2, _ = self._mock_conn(fetchone_seq=[{"disaster_id": 2, "status": "closed"}])
        with self.assertRaises(TransferError) as ctx2:
            suggest_transfers(conn2, disaster_id=2)
        self.assertEqual(ctx2.exception.code, 400)
        conn2.rollback.assert_called_once()

    def test_dispatch_transfer_rejects_not_found(self):
        conn, _ = self._mock_conn(fetchone_seq=[None])
        with self.assertRaises(TransferError) as ctx:
            dispatch_transfer(conn, transfer_id=999, user_id=1)
        self.assertEqual(ctx.exception.code, 404)
        conn.rollback.assert_called_once()

    def test_dispatch_transfer_rejects_closed_disaster(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(disaster_status="closed")])
        with self.assertRaises(TransferError) as ctx:
            dispatch_transfer(conn, transfer_id=10, user_id=1)
        self.assertEqual(ctx.exception.code, 400)
        conn.rollback.assert_called_once()

    def test_dispatch_transfer_rejects_disaster_mismatch(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(disaster_id=1)])
        with self.assertRaises(TransferError) as ctx:
            dispatch_transfer(conn, transfer_id=10, user_id=1, disaster_id=2)
        self.assertEqual(ctx.exception.code, 400)

    def test_dispatch_transfer_rejects_cross_disaster_hubs(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(to_hub_disaster_id=2)])
        with self.assertRaises(TransferError) as ctx:
            dispatch_transfer(conn, transfer_id=10, user_id=1)
        self.assertEqual(ctx.exception.code, 400)

    def test_dispatch_transfer_rejects_inactive_hub(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(to_hub_status="closed")])
        with self.assertRaises(TransferError) as ctx:
            dispatch_transfer(conn, transfer_id=10, user_id=1)
        self.assertEqual(ctx.exception.code, 400)

    def test_dispatch_transfer_rejects_wrong_hub_coordinator_and_role(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1)])
        with self.assertRaises(TransferError) as ctx:
            dispatch_transfer(conn, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(ctx.exception.code, 403)

        conn2, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1)])
        with self.assertRaises(TransferError) as ctx2:
            dispatch_transfer(conn2, transfer_id=10, user_id=4, actor_role="camp_officer")
        self.assertEqual(ctx2.exception.code, 403)

        conn3, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1)])
        with self.assertRaises(TransferError) as ctx3:
            dispatch_transfer(conn3, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx3.exception.code, 403)

        conn4, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="dispatched", to_hub_id=2)])
        with self.assertRaises(TransferError) as ctx4:
            confirm_transfer(conn4, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx4.exception.code, 403)

    def test_dispatch_transfer_rejects_invalid_statuses(self):
        expected_codes = {
            "suggested": 400,
            "dispatched": 409,
            "completed": 400,
            "cancelled": 400,
        }
        for bad_status, expected_code in expected_codes.items():
            conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status=bad_status)])
            with self.assertRaises(TransferError) as ctx:
                dispatch_transfer(conn, transfer_id=10, user_id=1)
            self.assertEqual(ctx.exception.code, expected_code)

    def test_dispatch_transfer_success(self):
        dispatched_row = self._sample_transfer(
            status="dispatched",
            dispatched_by=3,
            dispatched_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
        )
        conn, cur = self._mock_conn(fetchone_seq=[self._sample_transfer(status="approved"), dispatched_row])
        result = dispatch_transfer(conn, transfer_id=10, user_id=3, actor_hub_id=1, actor_role="hub_coordinator")
        self.assertEqual(result["status"], "dispatched")
        self.assertEqual(result["dispatched_by"], 3)
        conn.commit.assert_called_once()
        # Dispatch must not insert into stock_movements or modify stock
        executed_sql = " ".join(str(call.args[0]) for call in cur.execute.call_args_list)
        self.assertNotIn("stock_movements", executed_sql)
        self.assertNotIn("UPDATE stock ", executed_sql)

    def test_confirm_transfer_rejects_wrong_hub_coordinator(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="dispatched", to_hub_id=2)])
        with self.assertRaises(TransferError) as ctx:
            confirm_transfer(conn, transfer_id=10, user_id=3, actor_hub_id=1, actor_role="hub_coordinator")
        self.assertEqual(ctx.exception.code, 403)

    def test_confirm_transfer_rejects_inactive_destination_hub(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="dispatched", to_hub_status="closed")])
        with self.assertRaises(TransferError) as ctx:
            confirm_transfer(conn, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(ctx.exception.code, 400)

    def test_confirm_transfer_rejects_already_completed_and_invalid_status(self):
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="completed")])
        with self.assertRaises(TransferError) as ctx:
            confirm_transfer(conn, transfer_id=10, user_id=4)
        self.assertEqual(ctx.exception.code, 409)

        for bad_status in ("suggested", "approved", "cancelled"):
            conn2, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status=bad_status)])
            with self.assertRaises(TransferError) as ctx2:
                confirm_transfer(conn2, transfer_id=10, user_id=4)
            self.assertEqual(ctx2.exception.code, 400)

    def test_confirm_transfer_success_credits_stock_and_logs_transfer_in(self):
        exp = date(2027, 1, 15)
        completed_row = self._sample_transfer(
            status="completed",
            completed_by=4,
            completed_at=datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc),
        )
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="dispatched", to_hub_id=2, item_id=5, qty=25),
                {"qty_available": 10},  # locked destination stock row
                completed_row,
            ],
            fetchall_seq=[
                [
                    {
                        "transfer_batch_id": 1,
                        "batch_id": 7,
                        "donation_id": 12,
                        "expiry_date": exp,
                        "qty": 25,
                    }
                ]
            ],
        )
        result = confirm_transfer(conn, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["completed_by"], 4)
        conn.commit.assert_called_once()

        executed_sql = " ".join(str(call.args[0]) for call in cur.execute.call_args_list)
        self.assertIn("FROM hub_transfer_batches", executed_sql)
        self.assertIn("INSERT INTO stock_batches", executed_sql)
        self.assertIn("INSERT INTO stock ", executed_sql)
        self.assertIn("INSERT INTO stock_movements", executed_sql)
        self.assertIn("'transfer_in'", executed_sql)

        batch_insert_calls = [c for c in cur.execute.call_args_list if "INSERT INTO stock_batches" in str(c.args[0])]
        self.assertEqual(len(batch_insert_calls), 1)
        self.assertEqual(batch_insert_calls[0].args[1], (2, 5, 12, 25, exp))

    def test_confirm_transfer_rejects_missing_or_mismatched_batch_rows(self):
        conn_empty, _ = self._mock_conn(
            fetchone_seq=[self._sample_transfer(status="dispatched", to_hub_id=2, item_id=5, qty=25)],
            fetchall_seq=[[]],
        )
        with self.assertRaises(TransferError) as ctx:
            confirm_transfer(conn_empty, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(ctx.exception.code, 400)
        conn_empty.commit.assert_not_called()

        conn_mismatch, _ = self._mock_conn(
            fetchone_seq=[self._sample_transfer(status="dispatched", to_hub_id=2, item_id=5, qty=25)],
            fetchall_seq=[[{"transfer_batch_id": 1, "batch_id": 7, "donation_id": None, "expiry_date": None, "qty": 20}]],
        )
        with self.assertRaises(TransferError) as ctx2:
            confirm_transfer(conn_mismatch, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(ctx2.exception.code, 400)
        conn_mismatch.commit.assert_not_called()

    def test_approve_transfer_reserves_fefo_batches_and_logs_transfer_reserve(self):
        exp1 = date(2027, 1, 10)
        exp2 = date(2027, 3, 1)
        approved_row = self._sample_transfer(
            status="approved",
            approved_by=1,
            approved_at=datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc),
        )
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested", from_hub_id=1, to_hub_id=2, item_id=5, qty=25),
                {"qty_available": 80},
                approved_row,
            ],
            fetchall_seq=[
                [
                    {"batch_id": 101, "donation_id": 5, "expiry_date": exp1, "qty_remaining": 10},
                    {"batch_id": 102, "donation_id": 6, "expiry_date": exp2, "qty_remaining": 20},
                    {"batch_id": 103, "donation_id": None, "expiry_date": None, "qty_remaining": 50},
                ]
            ],
        )
        result = approve_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(result["status"], "approved")
        conn.commit.assert_called_once()

        batch_updates = [c for c in cur.execute.call_args_list if "UPDATE stock_batches" in str(c.args[0])]
        self.assertEqual(len(batch_updates), 2)
        self.assertEqual(batch_updates[0].args[1], (10, 101))
        self.assertEqual(batch_updates[1].args[1], (15, 102))

        htb_inserts = [c for c in cur.execute.call_args_list if "INSERT INTO hub_transfer_batches" in str(c.args[0])]
        self.assertEqual(len(htb_inserts), 2)
        self.assertEqual(htb_inserts[0].args[1], (10, 101, 5, exp1, 10))
        self.assertEqual(htb_inserts[1].args[1], (10, 102, 6, exp2, 15))

        mv_inserts = [c for c in cur.execute.call_args_list if "INSERT INTO stock_movements" in str(c.args[0])]
        self.assertEqual(len(mv_inserts), 1)
        self.assertIn("'transfer_reserve'", str(mv_inserts[0].args[0]))
        self.assertEqual(mv_inserts[0].args[1], (1, 5, -25, 10, 1))

    def test_approve_transfer_insufficient_batched_stock_returns_400_no_changes(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested", from_hub_id=1, to_hub_id=2, item_id=5, qty=25),
                {"qty_available": 100},
            ],
            fetchall_seq=[[{"batch_id": 101, "donation_id": None, "expiry_date": None, "qty_remaining": 10}]],
        )
        with self.assertRaises(TransferError) as ctx:
            approve_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx.exception.code, 400)
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()

        executed_sql = " ".join(str(call.args[0]) for call in cur.execute.call_args_list)
        self.assertNotIn("UPDATE stock", executed_sql)
        self.assertNotIn("INSERT INTO hub_transfer_batches", executed_sql)
        self.assertNotIn("INSERT INTO stock_movements", executed_sql)

    def test_approve_transfer_status_and_role_guards(self):
        conn_dup, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="approved")])
        with self.assertRaises(TransferError) as ctx_dup:
            approve_transfer(conn_dup, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx_dup.exception.code, 409)

        for bad_status in ("dispatched", "completed", "cancelled"):
            conn_bad, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status=bad_status)])
            with self.assertRaises(TransferError) as ctx_bad:
                approve_transfer(conn_bad, transfer_id=10, user_id=1, actor_role="admin")
            self.assertEqual(ctx_bad.exception.code, 400)

        conn_role, _ = self._mock_conn()
        with self.assertRaises(TransferError) as ctx_role:
            approve_transfer(conn_role, transfer_id=10, user_id=3, actor_role="hub_coordinator")
        self.assertEqual(ctx_role.exception.code, 403)

    def test_approve_transfer_rejects_inactive_hub(self):
        for field in ("from_hub_status", "to_hub_status"):
            conn, _ = self._mock_conn(
                fetchone_seq=[self._sample_transfer(status="suggested", **{field: "closed"})]
            )
            with self.assertRaises(TransferError) as ctx:
                approve_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
            self.assertEqual(ctx.exception.code, 400)
            conn.rollback.assert_called_once()

    def test_cancel_transfer_from_suggested_sets_cancelled_no_stock_change(self):
        cancelled_row = self._sample_transfer(status="cancelled")
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested"),
                cancelled_row,
            ]
        )
        result = cancel_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(result["status"], "cancelled")
        conn.commit.assert_called_once()
        executed_sql = " ".join(str(call.args[0]) for call in cur.execute.call_args_list)
        self.assertNotIn("stock_batches", executed_sql)
        self.assertNotIn("stock_movements", executed_sql)

    def test_cancel_transfer_from_approved_restores_batches_and_logs_refund(self):
        cancelled_row = self._sample_transfer(status="cancelled")
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="approved", from_hub_id=1, item_id=5, qty=25),
                {"qty_available": 55},
                cancelled_row,
            ],
            fetchall_seq=[
                [{"batch_id": 101, "qty": 10}, {"batch_id": 102, "qty": 15}],
                [{"batch_id": 101}, {"batch_id": 102}],
            ],
        )
        result = cancel_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(result["status"], "cancelled")
        conn.commit.assert_called_once()

        batch_restores = [c for c in cur.execute.call_args_list if "UPDATE stock_batches" in str(c.args[0])]
        self.assertEqual(len(batch_restores), 2)
        self.assertEqual(batch_restores[0].args[1], (10, 101))
        self.assertEqual(batch_restores[1].args[1], (15, 102))

        mv_inserts = [c for c in cur.execute.call_args_list if "INSERT INTO stock_movements" in str(c.args[0])]
        self.assertEqual(len(mv_inserts), 1)
        self.assertIn("'transfer_cancel_refund'", str(mv_inserts[0].args[0]))
        self.assertEqual(mv_inserts[0].args[1], (1, 5, 25, 10, 1))

        executed_sql = " ".join(str(call.args[0]) for call in cur.execute.call_args_list)
        self.assertNotIn("DELETE FROM hub_transfer_batches", executed_sql)

    def test_cancel_transfer_status_and_role_guards(self):
        conn_dup, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="cancelled")])
        with self.assertRaises(TransferError) as ctx_dup:
            cancel_transfer(conn_dup, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx_dup.exception.code, 409)

        for bad_status in ("dispatched", "completed"):
            conn_bad, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status=bad_status)])
            with self.assertRaises(TransferError) as ctx_bad:
                cancel_transfer(conn_bad, transfer_id=10, user_id=1, actor_role="admin")
            self.assertEqual(ctx_bad.exception.code, 400)

        conn_role, _ = self._mock_conn()
        with self.assertRaises(TransferError) as ctx_role:
            cancel_transfer(conn_role, transfer_id=10, user_id=3, actor_role="hub_coordinator")
        self.assertEqual(ctx_role.exception.code, 403)

    def test_suggest_transfers_excludes_expired_batches_in_stock_query(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1, "status": "active"}],
            fetchall_seq=[
                [
                    {"hub_id": 1, "latitude": 9.4981, "longitude": 76.3388},
                    {"hub_id": 2, "latitude": 9.5916, "longitude": 76.5222},
                ],
                [],  # usable stock after expired batch deduction
                [{"hub_id": 2, "item_id": 5, "assigned_need": 20}],
                [],
                [],
            ],
        )
        created = suggest_transfers(conn, disaster_id=1)
        self.assertEqual(created, [])
        stock_sql = str(cur.execute.call_args_list[2].args[0])
        self.assertIn("expired_per_hub_item", stock_sql)
        self.assertIn("expiry_date < CURRENT_DATE", stock_sql)
        self.assertIn("eligible_per_hub_item", stock_sql)
        self.assertIn("LEAST(", stock_sql)

    def test_approve_and_cancel_final_update_rowcount_zero_returns_409_no_commit(self):
        # approve_transfer: force cur.rowcount = 0 on the final UPDATE hub_transfers
        conn_app, cur_app = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested", from_hub_id=1, to_hub_id=2, item_id=5, qty=25),
                {"qty_available": 80},
                self._sample_transfer(status="approved", approved_by=1),
            ],
            fetchall_seq=[
                [{"batch_id": 101, "donation_id": 5, "expiry_date": None, "qty_remaining": 25}]
            ],
        )

        def _app_execute(sql, params=None):
            cur_app.rowcount = 0 if "UPDATE hub_transfers" in str(sql) else 1

        cur_app.execute.side_effect = _app_execute

        with self.assertRaises(TransferError) as ctx_app:
            approve_transfer(conn_app, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx_app.exception.code, 409)
        conn_app.commit.assert_not_called()
        conn_app.rollback.assert_called_once()

        app_update_sql = [
            str(c.args[0]) for c in cur_app.execute.call_args_list if "UPDATE hub_transfers" in str(c.args[0])
        ]
        self.assertEqual(len(app_update_sql), 1)
        self.assertIn("AND status = 'suggested'", app_update_sql[0])

        # cancel_transfer: force cur.rowcount = 0 on the final UPDATE hub_transfers
        conn_can, cur_can = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested"),
                self._sample_transfer(status="cancelled"),
            ],
        )

        def _can_execute(sql, params=None):
            cur_can.rowcount = 0 if "UPDATE hub_transfers" in str(sql) else 1

        cur_can.execute.side_effect = _can_execute

        with self.assertRaises(TransferError) as ctx_can:
            cancel_transfer(conn_can, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx_can.exception.code, 409)
        conn_can.commit.assert_not_called()
        conn_can.rollback.assert_called_once()

        can_update_calls = [
            c for c in cur_can.execute.call_args_list if "UPDATE hub_transfers" in str(c.args[0])
        ]
        self.assertEqual(len(can_update_calls), 1)
        self.assertIn("AND status = %s", str(can_update_calls[0].args[0]))
        self.assertEqual(can_update_calls[0].args[1], (10, "suggested"))

    def test_approve_transfer_rejects_cross_disaster_hubs(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[self._sample_transfer(status="suggested", to_hub_disaster_id=2)]
        )
        with self.assertRaises(TransferError) as ctx:
            approve_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("disaster", str(ctx.exception).lower())
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        self.assertTrue(any("FOR UPDATE OF ht" in str(c.args[0]) for c in cur.execute.call_args_list))

    def test_cancel_transfer_rejects_cross_disaster_hubs(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[self._sample_transfer(status="suggested", from_hub_disaster_id=2)]
        )
        with self.assertRaises(TransferError) as ctx:
            cancel_transfer(conn, transfer_id=10, user_id=1, actor_role="admin")
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("disaster", str(ctx.exception).lower())
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        self.assertTrue(any("FOR UPDATE OF ht" in str(c.args[0]) for c in cur.execute.call_args_list))

    def test_confirm_transfer_rejects_cross_disaster_hubs(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[self._sample_transfer(status="dispatched", to_hub_disaster_id=2)]
        )
        with self.assertRaises(TransferError) as ctx:
            confirm_transfer(conn, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("disaster", str(ctx.exception).lower())
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        self.assertTrue(any("FOR UPDATE OF ht" in str(c.args[0]) for c in cur.execute.call_args_list))


@unittest.skipUnless(_db_available(), "Phase 2 database schema not applied or PostgreSQL not reachable")
class TestTransferEnginePostgres(unittest.TestCase):
    """Live PostgreSQL integration tests rolled back via savepoints (no DB pollution)."""

    def test_suggest_dispatch_and_confirm_end_to_end(self):
        real_conn = get_conn()
        try:
            with real_conn.cursor() as cur:
                # 1. Record current active disaster_id (if any)
                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' LIMIT 1;")
                orig_active_row = cur.fetchone()
                orig_active_disaster_id = int(orig_active_row[0]) if orig_active_row else None

                # Verify required reference rows exist before modifying transaction state
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded; reference data required for live transfer test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded; reference data required for live transfer test")
                item_id = int(item_row[0])

                cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
                u_row = cur.fetchone()
                if not u_row:
                    self.skipTest("No users seeded; reference data required for live transfer test")
                user_id = int(u_row[0])

                # Insert two isolated offices inside the same transaction (rolled back at end)
                office_a_name = f"Test Depot A {uuid.uuid4().hex[:8]}"
                office_b_name = f"Test Depot B {uuid.uuid4().hex[:8]}"
                cur.execute(
                    """
                    INSERT INTO offices (name, office_type, district_id, latitude, longitude, active)
                    VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE)
                    RETURNING office_id;
                    """,
                    (office_a_name, district_id),
                )
                office_a_row = cur.fetchone()
                self.assertIsNotNone(office_a_row)
                office_a = int(office_a_row[0])

                cur.execute(
                    """
                    INSERT INTO offices (name, office_type, district_id, latitude, longitude, active)
                    VALUES (%s, 'Depot', %s, 9.591600, 76.522200, TRUE)
                    RETURNING office_id;
                    """,
                    (office_b_name, district_id),
                )
                office_b_row = cur.fetchone()
                self.assertIsNotNone(office_b_row)
                office_b = int(office_b_row[0])

                # 2. Temporarily close existing active disaster (rolled back at end)
                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")

                # 3. Insert an isolated active test disaster
                unique_name = f"Transfer Test Disaster {uuid.uuid4().hex[:8]}"
                cur.execute(
                    """
                    INSERT INTO disasters (name, disaster_type, status)
                    VALUES (%s, 'test', 'active')
                    RETURNING disaster_id;
                    """,
                    (unique_name,),
                )
                d_row = cur.fetchone()
                self.assertIsNotNone(d_row)
                disaster_id = int(d_row[0])
                if orig_active_disaster_id is not None:
                    self.assertNotEqual(disaster_id, orig_active_disaster_id)

                # 4. Create hub_a and hub_b in disaster_hubs for this isolated disaster
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_a),
                )
                hub_a_row = cur.fetchone()
                self.assertIsNotNone(hub_a_row)
                hub_a = int(hub_a_row[0])

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_b),
                )
                hub_b_row = cur.fetchone()
                self.assertIsNotNone(hub_b_row)
                hub_b = int(hub_b_row[0])

                # Create an isolated camp assigned to hub_b with an approved open request for 45 units
                cur.execute(
                    """
                    INSERT INTO camps (name, district_id, latitude, longitude, capacity)
                    VALUES ('Test Transfer Camp', %s, 9.592000, 76.523000, 200)
                    RETURNING camp_id;
                    """,
                    (district_id,),
                )
                camp_row = cur.fetchone()
                self.assertIsNotNone(camp_row)
                camp_id = int(camp_row[0])

                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_id, hub_b),
                )
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft)
                    VALUES (%s, %s, %s, 'pending', FALSE)
                    RETURNING request_id;
                    """,
                    (disaster_id, camp_id, user_id),
                )
                req_row = cur.fetchone()
                self.assertIsNotNone(req_row)
                req_id = int(req_row[0])
                cur.execute(
                    """
                    INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status)
                    VALUES (%s, %s, 45, 0, 'approved');
                    """,
                    (req_id, item_id),
                )

                # 5. Create stock and matching batch rows for both hubs (30 surplus at hub_a, 5 at hub_b -> 40 deficit)
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);",
                    (hub_a, item_id),
                )
                cur.execute(
                    """
                    INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
                    VALUES (%s, %s, NULL, 30, CURRENT_DATE + 30)
                    RETURNING batch_id, expiry_date;
                    """,
                    (hub_a, item_id),
                )
                src_batch_id, src_expiry = cur.fetchone()
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 5);",
                    (hub_b, item_id),
                )
                cur.execute(
                    """
                    INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
                    VALUES (%s, %s, NULL, 5, CURRENT_DATE + 60);
                    """,
                    (hub_b, item_id),
                )

            test_conn = _SavepointTestConn(real_conn)

            # 6. Run transfer workflow strictly against this isolated disaster's rows
            created = suggest_transfers(test_conn, disaster_id=disaster_id)
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0]["from_hub_id"], hub_a)
            self.assertEqual(created[0]["to_hub_id"], hub_b)
            self.assertEqual(created[0]["item_id"], item_id)
            self.assertEqual(created[0]["status"], "suggested")
            self.assertEqual(created[0]["qty"], 30)
            transfer_id = int(created[0]["transfer_id"])

            # Running suggest_transfers again must not duplicate the suggestion
            created_again = suggest_transfers(test_conn, disaster_id=disaster_id)
            self.assertEqual(created_again, [])

            # 2. Cannot dispatch while status is 'suggested'
            with self.assertRaises(TransferError) as ctx_sug:
                dispatch_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_hub_id=hub_a, actor_role="hub_coordinator")
            self.assertEqual(ctx_sug.exception.code, 400)

            # Admin approves transfer -> reserves source batch into hub_transfer_batches & logs transfer_reserve
            approved = approve_transfer(
                test_conn,
                transfer_id=transfer_id,
                user_id=user_id,
                actor_role="admin",
                disaster_id=disaster_id,
            )
            self.assertEqual(approved["status"], "approved")

            # Double-approve rejected with 409
            with self.assertRaises(TransferError) as ctx_double_app:
                approve_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_role="admin", disaster_id=disaster_id)
            self.assertEqual(ctx_double_app.exception.code, 409)

            # Wrong hub coordinator cannot dispatch
            with self.assertRaises(TransferError) as ctx_wrong_disp:
                dispatch_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_hub_id=hub_b, actor_role="hub_coordinator")
            self.assertEqual(ctx_wrong_disp.exception.code, 403)

            # Source hub coordinator dispatches successfully
            dispatched = dispatch_transfer(
                test_conn,
                transfer_id=transfer_id,
                user_id=user_id,
                actor_hub_id=hub_a,
                actor_role="hub_coordinator",
                disaster_id=disaster_id,
            )
            self.assertEqual(dispatched["status"], "dispatched")
            self.assertIsNotNone(dispatched["dispatched_at"])

            # Source hub coordinator cannot confirm receipt at destination
            with self.assertRaises(TransferError) as ctx_wrong_conf:
                confirm_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_hub_id=hub_a, actor_role="hub_coordinator")
            self.assertEqual(ctx_wrong_conf.exception.code, 403)

            # Destination hub coordinator confirms receipt -> destination stock +30, batch copied with expiry, transfer_in logged
            completed = confirm_transfer(
                test_conn,
                transfer_id=transfer_id,
                user_id=user_id,
                actor_hub_id=hub_b,
                actor_role="hub_coordinator",
                disaster_id=disaster_id,
            )
            self.assertEqual(completed["status"], "completed")
            self.assertIsNotNone(completed["completed_at"])

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;",
                    (hub_b, item_id),
                )
                self.assertEqual(int(cur.fetchone()[0]), 35)  # 5 + 30

                cur.execute(
                    "SELECT qty_remaining, expiry_date FROM stock_batches WHERE hub_id = %s AND item_id = %s AND qty_remaining = 30;",
                    (hub_b, item_id),
                )
                dest_batch = cur.fetchone()
                self.assertIsNotNone(dest_batch)
                self.assertEqual(int(dest_batch[0]), 30)
                self.assertEqual(dest_batch[1], src_expiry)

                cur.execute(
                    """
                    SELECT change_qty, reason, transfer_id, donation_id, allocation_id
                    FROM stock_movements
                    WHERE hub_id = %s AND item_id = %s AND transfer_id = %s;
                    """,
                    (hub_b, item_id, transfer_id),
                )
                mv = cur.fetchone()
                self.assertIsNotNone(mv)
                self.assertEqual(mv[0], 30)
                self.assertEqual(mv[1], "transfer_in")
                self.assertEqual(mv[2], transfer_id)
                self.assertIsNone(mv[3])
                self.assertIsNone(mv[4])

            # Double-confirm rejected
            with self.assertRaises(TransferError) as ctx_double:
                confirm_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_hub_id=hub_b, actor_role="hub_coordinator")
            self.assertEqual(ctx_double.exception.code, 409)

            # Cancel from completed rejected with 400
            with self.assertRaises(TransferError) as ctx_cancel_comp:
                cancel_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_role="admin", disaster_id=disaster_id)
            self.assertEqual(ctx_cancel_comp.exception.code, 400)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_batched_approve_cancel_and_run_allocation_exclusion_live(self):
        real_conn = get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded; reference data required for live transfer test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded; reference data required for live transfer test")
                item_id = int(item_row[0])

                cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
                u_row = cur.fetchone()
                if not u_row:
                    self.skipTest("No users seeded; reference data required for live transfer test")
                user_id = int(u_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'test', 'active') RETURNING disaster_id;",
                    (f"Batch Allocation Isolation {uuid.uuid4().hex[:8]}",),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
                    (f"Test Batch Depot A {uuid.uuid4().hex[:8]}", district_id),
                )
                office_a = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.591600, 76.522200, TRUE) RETURNING office_id;",
                    (f"Test Batch Depot B {uuid.uuid4().hex[:8]}", district_id),
                )
                office_b = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_a),
                )
                hub_a = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_b),
                )
                hub_b = int(cur.fetchone()[0])

                # Camp assigned to hub_a requesting 30 units; priority run exists
                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('Test Alloc Camp', %s, 9.500000, 76.340000, 200) RETURNING camp_id;",
                    (district_id,),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_id, hub_a),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, user_id),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 30, 0, 'approved');",
                    (req_id, item_id),
                )
                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (disaster_id, user_id),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 80.00, 1, '{}'::jsonb);",
                    (p_run_id, camp_id),
                )

                # hub_a has 30 units across 2 FEFO batches (10 early, 20 late)
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);",
                    (hub_a, item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 10, CURRENT_DATE + 10) RETURNING batch_id;",
                    (hub_a, item_id),
                )
                b_early = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 20, CURRENT_DATE + 40) RETURNING batch_id;",
                    (hub_a, item_id),
                )
                b_late = int(cur.fetchone()[0])

                # Insert suggested transfer of 20 from hub_a -> hub_b
                cur.execute(
                    "INSERT INTO hub_transfers (disaster_id, from_hub_id, to_hub_id, item_id, qty, status) VALUES (%s, %s, %s, %s, 20, 'suggested') RETURNING transfer_id;",
                    (disaster_id, hub_a, hub_b, item_id),
                )
                transfer_id = int(cur.fetchone()[0])

            test_conn = _SavepointTestConn(real_conn)
            approve_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_role="admin")

            # Reserved 20 units (10 from b_early, 10 from b_late) -> only 10 remain for run_allocation()
            alloc_summary = run_allocation(test_conn, priority_run_id=p_run_id, user_id=user_id, disaster_id=disaster_id)
            self.assertEqual(sum(a["qty"] for a in alloc_summary["allocations"]), 10)

            with real_conn.cursor() as cur:
                cur.execute("SELECT qty_remaining FROM stock_batches WHERE batch_id = %s;", (b_early,))
                self.assertEqual(int(cur.fetchone()[0]), 0)
                cur.execute("SELECT qty_remaining FROM stock_batches WHERE batch_id = %s;", (b_late,))
                self.assertEqual(int(cur.fetchone()[0]), 0)

            # Cancel approved transfer -> restores 10 to b_early and 10 to b_late (leaving history in hub_transfer_batches)
            cancelled = cancel_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_role="admin")
            self.assertEqual(cancelled["status"], "cancelled")

            with real_conn.cursor() as cur:
                cur.execute("SELECT qty_remaining FROM stock_batches WHERE batch_id = %s;", (b_early,))
                self.assertEqual(int(cur.fetchone()[0]), 10)
                cur.execute("SELECT qty_remaining FROM stock_batches WHERE batch_id = %s;", (b_late,))
                self.assertEqual(int(cur.fetchone()[0]), 10)
                cur.execute("SELECT COUNT(*) FROM hub_transfer_batches WHERE transfer_id = %s;", (transfer_id,))
                self.assertEqual(int(cur.fetchone()[0]), 2)
                cur.execute(
                    "SELECT change_qty FROM stock_movements WHERE transfer_id = %s AND reason = 'transfer_cancel_refund';",
                    (transfer_id,),
                )
                self.assertEqual(int(cur.fetchone()[0]), 20)

            # Cancel twice -> 409
            with self.assertRaises(TransferError) as ctx_cancel_twice:
                cancel_transfer(test_conn, transfer_id=transfer_id, user_id=user_id, actor_role="admin")
            self.assertEqual(ctx_cancel_twice.exception.code, 409)
        finally:
            real_conn.rollback()
            real_conn.close()

    def _create_isolated_two_hub_context(self, cur, label: str):
        cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
        dist_row = cur.fetchone()
        if not dist_row:
            self.skipTest("No districts seeded; reference data required for live transfer test")
        district_id = int(dist_row[0])

        cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
        item_row = cur.fetchone()
        if not item_row:
            self.skipTest("No active items seeded; reference data required for live transfer test")
        item_id = int(item_row[0])

        cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
        u_row = cur.fetchone()
        if not u_row:
            self.skipTest("No users seeded; reference data required for live transfer test")
        user_id = int(u_row[0])

        cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")

        tag = uuid.uuid4().hex[:8]
        cur.execute(
            "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'test', 'active') RETURNING disaster_id;",
            (f"{label} Disaster {tag}",),
        )
        disaster_id = int(cur.fetchone()[0])

        cur.execute(
            "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
            (f"{label} Depot A {tag}", district_id),
        )
        office_a = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.591600, 76.522200, TRUE) RETURNING office_id;",
            (f"{label} Depot B {tag}", district_id),
        )
        office_b = int(cur.fetchone()[0])

        cur.execute(
            "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
            (disaster_id, office_a),
        )
        hub_a = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
            (disaster_id, office_b),
        )
        hub_b = int(cur.fetchone()[0])

        return {
            "district_id": district_id,
            "item_id": item_id,
            "user_id": user_id,
            "disaster_id": disaster_id,
            "hub_a": hub_a,
            "hub_b": hub_b,
        }

    def test_two_approve_calls_same_connection_second_409_single_deduction(self):
        real_conn = get_conn()
        try:
            with real_conn.cursor() as cur:
                ctx = self._create_isolated_two_hub_context(cur, "DoubleApprove")
                disaster_id = ctx["disaster_id"]
                hub_a = ctx["hub_a"]
                hub_b = ctx["hub_b"]
                item_id = ctx["item_id"]
                user_id = ctx["user_id"]

                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);",
                    (hub_a, item_id),
                )
                cur.execute(
                    """
                    INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
                    VALUES (%s, %s, NULL, 30, CURRENT_DATE + 30)
                    RETURNING batch_id;
                    """,
                    (hub_a, item_id),
                )
                batch_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO hub_transfers (disaster_id, from_hub_id, to_hub_id, item_id, qty, status)
                    VALUES (%s, %s, %s, %s, 20, 'suggested')
                    RETURNING transfer_id;
                    """,
                    (disaster_id, hub_a, hub_b, item_id),
                )
                transfer_id = int(cur.fetchone()[0])

            test_conn = _SavepointTestConn(real_conn)
            first = approve_transfer(
                test_conn,
                transfer_id=transfer_id,
                user_id=user_id,
                actor_role="admin",
                disaster_id=disaster_id,
            )
            self.assertEqual(first["status"], "approved")

            with self.assertRaises(TransferError) as ctx_second:
                approve_transfer(
                    test_conn,
                    transfer_id=transfer_id,
                    user_id=user_id,
                    actor_role="admin",
                    disaster_id=disaster_id,
                )
            self.assertEqual(ctx_second.exception.code, 409)

            with real_conn.cursor() as cur:
                cur.execute("SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;", (hub_a, item_id))
                self.assertEqual(int(cur.fetchone()[0]), 10)
                cur.execute("SELECT qty_remaining FROM stock_batches WHERE batch_id = %s;", (batch_id,))
                self.assertEqual(int(cur.fetchone()[0]), 10)
                cur.execute("SELECT COUNT(*), COALESCE(SUM(qty), 0) FROM hub_transfer_batches WHERE transfer_id = %s;", (transfer_id,))
                htb_count, htb_sum = cur.fetchone()
                self.assertEqual(int(htb_count), 1)
                self.assertEqual(int(htb_sum), 20)
                cur.execute(
                    "SELECT COUNT(*), COALESCE(SUM(change_qty), 0) FROM stock_movements WHERE transfer_id = %s AND reason = 'transfer_reserve';",
                    (transfer_id,),
                )
                mv_count, mv_sum = cur.fetchone()
                self.assertEqual(int(mv_count), 1)
                self.assertEqual(int(mv_sum), -20)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_suggest_transfers_ignores_unbatched_stock_and_caps_by_eligible_batches(self):
        real_conn = get_conn()
        try:
            with real_conn.cursor() as cur:
                ctx = self._create_isolated_two_hub_context(cur, "UnbatchedSuggest")
                disaster_id = ctx["disaster_id"]
                district_id = ctx["district_id"]
                hub_a = ctx["hub_a"]
                hub_b = ctx["hub_b"]
                item_id = ctx["item_id"]
                user_id = ctx["user_id"]

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.592000, 76.523000, 200) RETURNING camp_id;",
                    (f"Unbatched Suggest Camp {uuid.uuid4().hex[:6]}", district_id),
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_id, hub_b),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, user_id),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 40, 0, 'approved');",
                    (req_id, item_id),
                )

                # hub_a has qty_available = 50 with NO stock_batches rows at all
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 50);",
                    (hub_a, item_id),
                )
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 0);",
                    (hub_b, item_id),
                )

            test_conn = _SavepointTestConn(real_conn)
            created_none = suggest_transfers(test_conn, disaster_id=disaster_id)
            self.assertEqual(created_none, [])

            # Add 10 expired + 15 eligible batch units -> usable is LEAST(50 - 10, 15) = 15
            with real_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 10, CURRENT_DATE - 1);",
                    (hub_a, item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 15, CURRENT_DATE + 15);",
                    (hub_a, item_id),
                )

            created_capped = suggest_transfers(test_conn, disaster_id=disaster_id)
            self.assertEqual(len(created_capped), 1)
            self.assertEqual(created_capped[0]["from_hub_id"], hub_a)
            self.assertEqual(created_capped[0]["to_hub_id"], hub_b)
            self.assertEqual(created_capped[0]["qty"], 15)

            approved = approve_transfer(
                test_conn,
                transfer_id=int(created_capped[0]["transfer_id"]),
                user_id=user_id,
                actor_role="admin",
                disaster_id=disaster_id,
            )
            self.assertEqual(approved["status"], "approved")
        finally:
            real_conn.rollback()
            real_conn.close()


class TestTransferRoutesMocked(unittest.TestCase):
    """FastAPI TestClient route tests using mocked connections and dependency overrides."""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def _mock_conn(self, fetchone_seq=None, fetchall_seq=None):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        if fetchone_seq is not None:
            cur.fetchone.side_effect = fetchone_seq
        if fetchall_seq is not None:
            cur.fetchall.side_effect = fetchall_seq
        return conn, cur

    def _sample_transfer(self, **overrides):
        base = {
            "transfer_id": 10,
            "disaster_id": 1,
            "from_hub_id": 1,
            "to_hub_id": 2,
            "item_id": 5,
            "qty": 25,
            "status": "approved",
            "reason": "Rebalance",
            "suggested_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "approved_by": 1,
            "approved_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "dispatched_by": None,
            "dispatched_at": None,
            "completed_by": None,
            "completed_at": None,
            "disaster_status": "active",
            "from_hub_status": "active",
            "from_hub_disaster_id": 1,
            "to_hub_status": "active",
            "to_hub_disaster_id": 1,
        }
        base.update(overrides)
        return base

    def test_route_wrong_hub_coordinator_dispatch_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 4,
            "username": "coord_hub2",
            "role": "hub_coordinator",
            "hub_id": 2,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1, to_hub_id=2, status="approved")])
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.post("/transfers/10/dispatch")
        self.assertEqual(resp.status_code, 403)
        conn.close.assert_called_once()

    def test_route_wrong_hub_coordinator_confirm_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord_hub1",
            "role": "hub_coordinator",
            "hub_id": 1,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1, to_hub_id=2, status="dispatched")])
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.post("/transfers/10/confirm")
        self.assertEqual(resp.status_code, 403)
        conn.close.assert_called_once()

    def test_route_cross_disaster_transfer_returns_400(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord_hub1",
            "role": "hub_coordinator",
            "hub_id": 1,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(
            fetchone_seq=[self._sample_transfer(from_hub_id=1, to_hub_id=2, to_hub_disaster_id=2, status="approved")]
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.post("/transfers/10/dispatch")
        self.assertEqual(resp.status_code, 400)
        conn.close.assert_called_once()

    def test_route_admin_suggest_transfers_returns_200(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn()
        sample_created = [
            {
                "transfer_id": 11,
                "disaster_id": 1,
                "from_hub_id": 1,
                "to_hub_id": 2,
                "item_id": 5,
                "qty": 20,
                "status": "suggested",
            }
        ]
        with patch("routers.hubs_router.get_conn", return_value=conn), patch(
            "routers.hubs_router.suggest_transfers", return_value=sample_created
        ) as mock_suggest:
            resp = self.client.post("/transfers/suggest")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), sample_created)
        mock_suggest.assert_called_once_with(conn, disaster_id=None)
        conn.close.assert_called_once()

    def test_route_no_session_get_transfers_returns_401(self):
        app.dependency_overrides[get_current_user] = lambda: None
        resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 401)

    def test_route_camp_officer_get_transfers_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 2,
            "username": "officer1",
            "role": "camp_officer",
            "camp_id": 1,
            "hub_id": None,
            "disaster_id": 1,
        }
        resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 403)

    def test_route_donor_get_transfers_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 5,
            "username": "donor1",
            "role": "donor",
            "hub_id": None,
            "disaster_id": 1,
        }
        resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 403)

    def test_route_admin_get_transfers_returns_200_with_total_count(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        sample_row = {
            "transfer_id": 10,
            "disaster_id": 1,
            "from_hub_id": 1,
            "to_hub_id": 2,
            "item_id": 5,
            "qty": 25,
            "status": "suggested",
            "reason": "Rebalance",
            "suggested_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "approved_by": None,
            "approved_at": None,
            "dispatched_by": None,
            "dispatched_at": None,
            "completed_by": None,
            "completed_at": None,
            "from_hub_name": "Hub A",
            "to_hub_name": "Hub B",
            "item_code": "FW02",
            "item_name": "Rice",
            "unit": "kg",
        }
        conn1, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 75}],
            fetchall_seq=[[sample_row]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn1):
            resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total_count"], 75)
        self.assertEqual(body["total_pages"], 2)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["per_page"], 50)
        self.assertIsNone(body["status"])
        self.assertEqual(len(body["transfers"]), 1)
        conn1.close.assert_called_once()

        conn2, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 75}],
            fetchall_seq=[[sample_row]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn2):
            resp_json = self.client.get("/transfers?format=json")
        self.assertEqual(resp_json.status_code, 200)
        body_json = resp_json.json()
        self.assertIsInstance(body_json, dict)
        self.assertEqual(body_json["total_count"], 75)
        self.assertEqual(body_json["total_pages"], 2)
        self.assertEqual(body_json["page"], 1)
        self.assertEqual(body_json["per_page"], 50)
        self.assertIsNone(body_json["status"])
        self.assertEqual(len(body_json["transfers"]), 1)
        conn2.close.assert_called_once()

    def test_route_admin_dispatch_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        resp = self.client.post("/transfers/1/dispatch")
        self.assertEqual(resp.status_code, 403)

    def test_route_hub_coordinator_without_hub_id_dispatch_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 4,
            "username": "coord_unassigned",
            "role": "hub_coordinator",
            "hub_id": None,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1, to_hub_id=2, status="approved")])
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.post("/transfers/1/dispatch")
        self.assertEqual(resp.status_code, 403)
        conn.close.assert_called_once()

    def test_route_hub_coordinator_without_hub_id_confirm_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 4,
            "username": "coord_unassigned",
            "role": "hub_coordinator",
            "hub_id": None,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(from_hub_id=1, to_hub_id=2, status="dispatched")])
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.post("/transfers/1/confirm")
        self.assertEqual(resp.status_code, 403)
        conn.close.assert_called_once()

    def test_route_hub_coordinator_without_hub_id_get_transfers_returns_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 4,
            "username": "coord_unassigned",
            "role": "hub_coordinator",
            "hub_id": None,
            "disaster_id": 1,
        }
        with patch("routers.hubs_router.get_conn") as mock_get_conn:
            resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 403)
        mock_get_conn.assert_not_called()

    def test_route_hub_coordinator_get_transfers_filters_by_hub_id_in_count_and_select(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 4,
            "username": "coord_hub2",
            "role": "hub_coordinator",
            "hub_id": 2,
            "disaster_id": 1,
        }
        conn, cur = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 1}],
            fetchall_seq=[[]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["total_count"], 1)
        conn.close.assert_called_once()

        self.assertEqual(len(cur.execute.call_args_list), 3)
        count_sql, count_params = cur.execute.call_args_list[1].args
        select_sql, select_params = cur.execute.call_args_list[2].args
        self.assertIn("COUNT(*)", count_sql)
        self.assertIn("ht.from_hub_id = %s OR ht.to_hub_id = %s", count_sql)
        self.assertIn(2, count_params)
        self.assertEqual(count_params, (1, 2, 2))
        self.assertIn("FROM hub_transfers ht", select_sql)
        self.assertIn("ht.from_hub_id = %s OR ht.to_hub_id = %s", select_sql)
        self.assertIn(2, select_params)
        self.assertEqual(select_params, (1, 2, 2, 50, 0))

    def test_route_admin_approve_returns_200_and_non_admin_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        conn, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested", from_hub_id=1, to_hub_id=2, item_id=5, qty=20),
                {"qty_available": 50},
                self._sample_transfer(status="approved", approved_by=1),
            ],
            fetchall_seq=[[{"batch_id": 11, "donation_id": None, "expiry_date": None, "qty_remaining": 20}]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.post("/transfers/10/approve")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "approved")
        conn.close.assert_called_once()

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord1",
            "role": "hub_coordinator",
            "hub_id": 1,
            "disaster_id": 1,
        }
        resp_forbidden = self.client.post("/transfers/10/approve")
        self.assertEqual(resp_forbidden.status_code, 403)

    def test_route_approve_maps_400_and_409(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        conn_400, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested", from_hub_id=1, to_hub_id=2, item_id=5, qty=25),
                {"qty_available": 25},
            ],
            fetchall_seq=[[]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn_400):
            resp_400 = self.client.post("/transfers/10/approve")
        self.assertEqual(resp_400.status_code, 400)

        conn_409, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="approved")])
        with patch("routers.hubs_router.get_conn", return_value=conn_409):
            resp_409 = self.client.post("/transfers/10/approve")
        self.assertEqual(resp_409.status_code, 409)

    def test_route_admin_cancel_returns_200_and_maps_400_409_and_non_admin_403(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        conn_ok, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_transfer(status="suggested"),
                self._sample_transfer(status="cancelled"),
            ]
        )
        with patch("routers.hubs_router.get_conn", return_value=conn_ok):
            resp_ok = self.client.post("/transfers/10/cancel")
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.json()["status"], "cancelled")
        conn_ok.close.assert_called_once()

        conn_400, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="completed")])
        with patch("routers.hubs_router.get_conn", return_value=conn_400):
            self.assertEqual(self.client.post("/transfers/10/cancel").status_code, 400)

        conn_409, _ = self._mock_conn(fetchone_seq=[self._sample_transfer(status="cancelled")])
        with patch("routers.hubs_router.get_conn", return_value=conn_409):
            self.assertEqual(self.client.post("/transfers/10/cancel").status_code, 409)

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord1",
            "role": "hub_coordinator",
            "hub_id": 1,
            "disaster_id": 1,
        }
        self.assertEqual(self.client.post("/transfers/10/cancel").status_code, 403)

    def _sample_transfer_view_row(self, **overrides):
        base = {
            "transfer_id": 10,
            "disaster_id": 1,
            "from_hub_id": 1,
            "to_hub_id": 2,
            "item_id": 5,
            "qty": 25,
            "status": "suggested",
            "reason": "Rebalance",
            "suggested_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "approved_by": None,
            "approved_at": None,
            "dispatched_by": None,
            "dispatched_at": None,
            "completed_by": None,
            "completed_at": None,
            "from_hub_name": "Hub A",
            "to_hub_name": "Hub B",
            "item_code": "FW02",
            "item_name": "Rice",
            "unit": "kg",
        }
        base.update(overrides)
        return base

    def test_route_get_transfers_admin_allowed_actions_and_viewer_keys(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        rows = [
            self._sample_transfer_view_row(transfer_id=101, status="suggested"),
            self._sample_transfer_view_row(transfer_id=102, status="approved"),
            self._sample_transfer_view_row(transfer_id=103, status="dispatched"),
            self._sample_transfer_view_row(transfer_id=104, status="completed"),
            self._sample_transfer_view_row(transfer_id=105, status="cancelled"),
        ]
        for path in ("/transfers", "/transfers?format=json"):
            conn, _ = self._mock_conn(
                fetchone_seq=[{"disaster_id": 1}, {"total_count": len(rows)}],
                fetchall_seq=[rows],
            )
            with patch("routers.hubs_router.get_conn", return_value=conn):
                resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body["user_role"], "admin")
            self.assertIn("user_hub_id", body)
            self.assertIsNone(body["user_hub_id"])

            by_id = {r["transfer_id"]: r["allowed_actions"] for r in body["transfers"]}
            self.assertIn("approve", by_id[101])
            self.assertIn("cancel", by_id[101])
            self.assertEqual(by_id[102], ["cancel"])
            self.assertEqual(by_id[103], [])
            self.assertEqual(by_id[104], [])
            self.assertEqual(by_id[105], [])
            for actions in by_id.values():
                self.assertNotIn("dispatch", actions)
                self.assertNotIn("confirm", actions)
            conn.close.assert_called_once()

    def test_route_get_transfers_source_coordinator_sees_dispatch_on_approved_only(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord_hub1",
            "role": "hub_coordinator",
            "hub_id": 1,
            "disaster_id": 1,
        }
        rows = [
            self._sample_transfer_view_row(transfer_id=201, from_hub_id=1, to_hub_id=2, status="suggested"),
            self._sample_transfer_view_row(transfer_id=202, from_hub_id=1, to_hub_id=2, status="approved"),
            self._sample_transfer_view_row(transfer_id=203, from_hub_id=1, to_hub_id=2, status="dispatched"),
            self._sample_transfer_view_row(transfer_id=204, from_hub_id=1, to_hub_id=2, status="completed"),
            self._sample_transfer_view_row(transfer_id=205, from_hub_id=2, to_hub_id=1, status="approved"),
        ]
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": len(rows)}],
            fetchall_seq=[rows],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/transfers")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["user_role"], "hub_coordinator")
        self.assertEqual(body["user_hub_id"], 1)

        by_id = {r["transfer_id"]: r["allowed_actions"] for r in body["transfers"]}
        self.assertEqual(by_id[201], [])
        self.assertEqual(by_id[202], ["dispatch"])
        self.assertEqual(by_id[203], [])
        self.assertEqual(by_id[204], [])
        self.assertEqual(by_id[205], [])
        conn.close.assert_called_once()

    def test_route_get_transfers_dest_coordinator_sees_confirm_on_dispatched_only(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 4,
            "username": "coord_hub2",
            "role": "hub_coordinator",
            "hub_id": 2,
            "disaster_id": 1,
        }
        rows = [
            self._sample_transfer_view_row(transfer_id=301, from_hub_id=1, to_hub_id=2, status="suggested"),
            self._sample_transfer_view_row(transfer_id=302, from_hub_id=1, to_hub_id=2, status="approved"),
            self._sample_transfer_view_row(transfer_id=303, from_hub_id=1, to_hub_id=2, status="dispatched"),
            self._sample_transfer_view_row(transfer_id=304, from_hub_id=1, to_hub_id=2, status="completed"),
            self._sample_transfer_view_row(transfer_id=305, from_hub_id=2, to_hub_id=3, status="dispatched"),
        ]
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": len(rows)}],
            fetchall_seq=[rows],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/transfers?format=json")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["user_role"], "hub_coordinator")
        self.assertEqual(body["user_hub_id"], 2)

        by_id = {r["transfer_id"]: r["allowed_actions"] for r in body["transfers"]}
        self.assertEqual(by_id[301], [])
        self.assertEqual(by_id[302], [])
        self.assertEqual(by_id[303], ["confirm"])
        self.assertEqual(by_id[304], [])
        self.assertEqual(by_id[305], [])
        conn.close.assert_called_once()

    def test_compute_allowed_actions_coordinator_with_no_hub_returns_empty_list(self):
        for st in ("suggested", "approved", "dispatched", "completed", "cancelled"):
            row = self._sample_transfer_view_row(from_hub_id=1, to_hub_id=2, status=st)
            self.assertEqual(_compute_transfer_allowed_actions(row, "hub_coordinator", None), [])
            edge_row = self._sample_transfer_view_row(from_hub_id=None, to_hub_id=None, status=st)
            self.assertEqual(_compute_transfer_allowed_actions(edge_row, "hub_coordinator", None), [])

    def test_route_get_transfers_pagination_bounds_page_beyond_range_and_422_bad_params(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "disaster_id": 1,
        }
        sample_row = self._sample_transfer_view_row()

        # Explicit page/per_page slicing -> LIMIT 25 OFFSET 25
        conn_slice, cur_slice = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 75}],
            fetchall_seq=[[sample_row]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn_slice):
            resp_slice = self.client.get("/transfers?format=json&page=2&per_page=25")
        self.assertEqual(resp_slice.status_code, 200)
        body_slice = resp_slice.json()
        self.assertEqual(body_slice["total_count"], 75)
        self.assertEqual(body_slice["total_pages"], 3)
        self.assertEqual(body_slice["page"], 2)
        self.assertEqual(body_slice["per_page"], 25)
        self.assertEqual(len(body_slice["transfers"]), 1)
        select_sql, select_params = cur_slice.execute.call_args_list[2].args
        self.assertIn("LIMIT %s OFFSET %s", select_sql)
        self.assertEqual(select_params, (1, 25, 25))
        conn_slice.close.assert_called_once()

        # Page beyond range -> 200 with empty list
        conn_empty, cur_empty = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 5}],
            fetchall_seq=[[]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn_empty):
            resp_empty = self.client.get("/transfers?format=json&page=9999")
        self.assertEqual(resp_empty.status_code, 200)
        body_empty = resp_empty.json()
        self.assertEqual(body_empty["transfers"], [])
        self.assertEqual(body_empty["total_count"], 5)
        self.assertEqual(body_empty["total_pages"], 1)
        self.assertEqual(body_empty["page"], 9999)
        self.assertEqual(body_empty["per_page"], 50)
        self.assertEqual(cur_empty.execute.call_args_list[2].args[1], (1, 50, 499900))
        conn_empty.close.assert_called_once()

        # Invalid pagination parameters -> 422
        with patch("routers.hubs_router.get_conn") as mock_get_conn:
            for bad_qs in ("page=0", "per_page=0", "per_page=51"):
                bad_resp = self.client.get(f"/transfers?{bad_qs}")
                self.assertEqual(bad_resp.status_code, 422)
            mock_get_conn.assert_not_called()


@unittest.skipUnless(_db_available(), "Phase 2 database schema not applied or PostgreSQL not reachable")
class TestTransferRoutesLive(unittest.TestCase):
    """Live savepoint-isolated FastAPI route tests against PostgreSQL."""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_route_confirm_twice_returns_409_no_second_credit(self):
        real_conn = get_conn()
        try:
            with real_conn.cursor() as cur:
                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded; reference data required for live transfer route test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded; reference data required for live transfer route test")
                item_id = int(item_row[0])

                cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
                u_row = cur.fetchone()
                if not u_row:
                    self.skipTest("No users seeded; reference data required for live transfer route test")
                user_id = int(u_row[0])

                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                unique_name = f"Route Test Disaster {uuid.uuid4().hex[:8]}"
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'test', 'active') RETURNING disaster_id;",
                    (unique_name,),
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
                    (f"Route Depot A {uuid.uuid4().hex[:8]}", district_id),
                )
                office_a = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.591600, 76.522200, TRUE) RETURNING office_id;",
                    (f"Route Depot B {uuid.uuid4().hex[:8]}", district_id),
                )
                office_b = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_a),
                )
                hub_a = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_b),
                )
                hub_b = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 5);",
                    (hub_b, item_id),
                )
                cur.execute(
                    """
                    INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
                    VALUES (%s, %s, NULL, 0, CURRENT_DATE + 20)
                    RETURNING batch_id, expiry_date;
                    """,
                    (hub_a, item_id),
                )
                src_batch_id, src_expiry = cur.fetchone()
                cur.execute(
                    """
                    INSERT INTO hub_transfers (
                        disaster_id, from_hub_id, to_hub_id, item_id, qty, status,
                        approved_by, approved_at, dispatched_by, dispatched_at
                    )
                    VALUES (%s, %s, %s, %s, 30, 'dispatched', %s, now(), %s, now())
                    RETURNING transfer_id;
                    """,
                    (disaster_id, hub_a, hub_b, item_id, user_id, user_id),
                )
                transfer_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO hub_transfer_batches (transfer_id, batch_id, donation_id, expiry_date, qty)
                    VALUES (%s, %s, NULL, %s, 30);
                    """,
                    (transfer_id, int(src_batch_id), src_expiry),
                )

            test_conn = _SavepointTestConn(real_conn)
            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": user_id,
                "username": "coord_b",
                "role": "hub_coordinator",
                "hub_id": hub_b,
                "disaster_id": disaster_id,
            }

            with patch("routers.hubs_router.get_conn", return_value=test_conn):
                first = self.client.post(f"/transfers/{transfer_id}/confirm")
                self.assertEqual(first.status_code, 200)
                self.assertEqual(first.json()["status"], "completed")

                second = self.client.post(f"/transfers/{transfer_id}/confirm")
                self.assertEqual(second.status_code, 409)

            with real_conn.cursor() as cur:
                cur.execute(
                    "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;",
                    (hub_b, item_id),
                )
                self.assertEqual(int(cur.fetchone()[0]), 35)

                cur.execute(
                    "SELECT COUNT(*) FROM stock_movements WHERE transfer_id = %s AND reason = 'transfer_in';",
                    (transfer_id,),
                )
                self.assertEqual(int(cur.fetchone()[0]), 1)
        finally:
            real_conn.rollback()
            real_conn.close()

    def test_route_get_transfers_page_beyond_range_returns_200_empty_list(self):
        real_conn = get_conn()
        try:
            test_conn = _SavepointTestConn(real_conn)
            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": 1,
                "username": "admin1",
                "role": "admin",
                "hub_id": None,
                "disaster_id": 1,
            }

            with patch("routers.hubs_router.get_conn", return_value=test_conn):
                resp_json = self.client.get("/transfers?page=9999&format=json")
                self.assertEqual(resp_json.status_code, 200)
                body_json = resp_json.json()
                self.assertIsInstance(body_json, dict)
                self.assertEqual(body_json["transfers"], [])
                self.assertEqual(body_json["page"], 9999)
                self.assertEqual(body_json["per_page"], 50)
                self.assertIn("total_count", body_json)
                self.assertGreaterEqual(body_json["total_pages"], 1)

                resp_default = self.client.get("/transfers?page=9999")
                self.assertEqual(resp_default.status_code, 200)
                body_default = resp_default.json()
                self.assertEqual(body_default["transfers"], [])
                self.assertIn("total_count", body_default)
                self.assertGreaterEqual(body_default["total_pages"], 1)
        finally:
            real_conn.rollback()
            real_conn.close()


if __name__ == "__main__":
    unittest.main()
