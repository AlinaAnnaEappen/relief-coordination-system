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
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient

from database import get_conn
from deps import get_current_user
from engines.transfer_engine import (
    TransferError,
    confirm_transfer,
    dispatch_transfer,
    plan_transfers,
    suggest_transfers,
)
from main import app


def _db_available() -> bool:
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT to_regclass('public.disasters'), to_regclass('public.hub_transfers');"
                )
                row = cur.fetchone()
                return bool(row and row[0] is not None and row[1] is not None)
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
            ]
        )
        result = confirm_transfer(conn, transfer_id=10, user_id=4, actor_hub_id=2, actor_role="hub_coordinator")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["completed_by"], 4)
        conn.commit.assert_called_once()

        executed_sql = " ".join(str(call.args[0]) for call in cur.execute.call_args_list)
        self.assertIn("INSERT INTO stock ", executed_sql)
        self.assertIn("INSERT INTO stock_movements", executed_sql)
        self.assertIn("'transfer_in'", executed_sql)
        self.assertNotIn("stock_batches", executed_sql)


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

                # 5. Create stock rows for both hubs for item_id (30 surplus at hub_a, 5 at hub_b -> 40 deficit)
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);",
                    (hub_a, item_id),
                )
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 5);",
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

            # Simulate approved state directly via SQL (approve_transfer is intentionally deferred)
            with real_conn.cursor() as cur:
                cur.execute(
                    "UPDATE hub_transfers SET status = 'approved', approved_by = %s, approved_at = now() WHERE transfer_id = %s;",
                    (user_id, transfer_id),
                )
            test_conn.commit()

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

            # Destination hub coordinator confirms receipt -> destination stock +30 and transfer_in movement logged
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

                cur.execute("SELECT office_id FROM offices ORDER BY office_id LIMIT 2;")
                office_rows = cur.fetchall()
                if len(office_rows) < 2:
                    self.skipTest("At least two offices required in offices table for live transfer route test")
                office_a = int(office_rows[0][0])
                office_b = int(office_rows[1][0])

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
