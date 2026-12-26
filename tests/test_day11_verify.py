"""
test_day11_verify.py (Owner: Member D)
======================================
Mocked unit/route verification suite for Day 11 items (a) through (f):
  (a) Connection pool stress (50 sequential get_conn/close cycles, no leak)
  (b) run_allocation advisory lock SQL ordering across two threads
  (c) Own-camp protected allocation before competing hubs/camps
  (d) Unreachable blocked hub fallback to next reachable hub
  (e) QR double-scan returning 200 then 409 with a single UPDATE allocations
  (f) Expired perishable batch excluded from candidate_batches & allocation_batches
"""

import os
import sys
import threading
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient

import database
from deps import get_current_user
from engines.allocation_engine import plan_allocation, run_allocation
from main import app
from routers.allocation_router import create_allocation_qr_token


class _TrackingFakePool:
    """Fake ThreadedConnectionPool tracking active checked-out count and returns."""

    def __init__(self, maxconn: int = 10) -> None:
        self.closed = False
        self.maxconn = maxconn
        self.checked_out = 0
        self.max_checked_out = 0
        self.get_calls = 0
        self.put_calls = 0
        self.raw_conn = MagicMock()
        self.raw_conn.closed = 0

    def getconn(self):
        self.get_calls += 1
        self.checked_out += 1
        if self.checked_out > self.max_checked_out:
            self.max_checked_out = self.checked_out
        return self.raw_conn

    def putconn(self, conn, close: bool = False):
        self.put_calls += 1
        if close:
            raise AssertionError("Healthy pooled connection unexpectedly closed on putconn")
        self.checked_out -= 1


class TestDay11Verification(unittest.TestCase):
    """Day 11 mocked verification checks (a)-(f)."""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    @staticmethod
    def _build_run_allocation_mock():
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"qty_available": 30},
            {"run_id": 77},
            {"allocation_id": 901},
        ]
        cur.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],
            [{"camp_id": 1, "item_id": 5, "still_needed": 30, "has_emergency": False, "has_override": False}],
            [{"hub_id": 1, "item_id": 5, "qty_usable": 30}],
            [{"camp_id": 1, "hub_id": 1}],
            [],
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
            [{"batch_id": 11, "donation_id": 4, "expiry_date": None, "qty_remaining": 30}],
            [{"request_id": 50, "request_item_id": 500, "qty_requested": 30, "qty_allocated": 0}],
            [{"qty_requested": 30, "qty_allocated": 30, "approval_status": "approved"}],
        ]
        return conn, cur

    def test_pool_stress_50_cycles_no_leak(self):
        fake_pool = _TrackingFakePool(maxconn=10)
        starting_count = fake_pool.checked_out
        with patch.object(database, "_pool", None), patch(
            "database.ThreadedConnectionPool", return_value=fake_pool
        ):
            try:
                for _ in range(50):
                    conn = database.get_conn()
                    self.assertEqual(fake_pool.checked_out, starting_count + 1)
                    conn.close()
                    self.assertEqual(fake_pool.checked_out, starting_count)
            finally:
                database._pool = None

        self.assertEqual(fake_pool.checked_out, starting_count)
        self.assertEqual(fake_pool.get_calls, 50)
        self.assertEqual(fake_pool.put_calls, 50)
        self.assertEqual(fake_pool.max_checked_out, 1)
        self.assertEqual(fake_pool.raw_conn.rollback.call_count, 50)
        fake_pool.raw_conn.close.assert_not_called()

    def test_run_allocation_lock_emitted_before_stock_update_sql_order(self):
        """
        Checks SQL statement emission order only across two threads with mocked cursors:
        asserts pg_advisory_xact_lock is emitted before UPDATE donations and before any
        UPDATE stock or UPDATE stock_batches. Does not claim DB concurrency serialization.
        """
        barrier = threading.Barrier(2)
        results = []
        lock = threading.Lock()

        def _worker():
            conn, cur = self._build_run_allocation_mock()
            barrier.wait(timeout=5)
            summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
            sqls = [call.args[0] for call in cur.execute.call_args_list]
            with lock:
                results.append((summary, sqls, conn))

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())
        self.assertEqual(len(results), 2)

        for summary, sqls, conn in results:
            conn.commit.assert_called_once()
            self.assertEqual(summary["allocations_count"], 1)
            advisory_idx = next(i for i, s in enumerate(sqls) if "pg_advisory_xact_lock" in s)
            donations_idx = next(i for i, s in enumerate(sqls) if "UPDATE donations" in s)
            stock_update_idx = next(i for i, s in enumerate(sqls) if "UPDATE stock" in s)
            batch_update_idx = next(i for i, s in enumerate(sqls) if "UPDATE stock_batches" in s)
            self.assertLess(advisory_idx, donations_idx)
            self.assertLess(advisory_idx, stock_update_idx)
            self.assertLess(advisory_idx, batch_update_idx)

    def test_own_camp_protected_before_other_hub(self):
        shortages = []
        allocs = plan_allocation(
            ranked_camp_ids=[2, 1],
            open_needs={1: {5: 30}, 2: {5: 30}},
            hub_stock={1: {5: 30}, 2: {5: 0}},
            distances={(2, 1): 100.0, (1, 1): 5000.0, (2, 2): 50.0, (1, 2): 6000.0},
            camp_scores={2: 95.0, 1: 40.0},
            emergency_camp_ids=set(),
            camp_assigned_hub={1: 1, 2: 2},
            override_camp_ids=set(),
            blocked_pairs=set(),
            shortages_out=shortages,
        )
        self.assertEqual(allocs, [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": 30}])
        self.assertEqual(
            shortages,
            [{"camp_id": 2, "item_id": 5, "unmet_qty": 30, "reason": "exhausted_by_priority"}],
        )

    def test_unreachable_blocked_hub_skipped_falls_back_to_next_hub(self):
        shortages = []
        allocs = plan_allocation(
            ranked_camp_ids=[1],
            open_needs={1: {5: 25}},
            hub_stock={1: {5: 50}, 2: {5: 50}},
            distances={(1, 1): 100.0, (1, 2): 500.0},
            camp_scores={1: 80.0},
            emergency_camp_ids=set(),
            camp_assigned_hub={1: 1},
            override_camp_ids=set(),
            blocked_pairs={(1, 1)},
            shortages_out=shortages,
        )
        self.assertEqual(allocs, [{"camp_id": 1, "hub_id": 2, "item_id": 5, "qty": 25}])
        self.assertEqual(shortages, [])

    def test_qr_double_scan_first_200_second_409_single_update(self):
        """
        Mocked FastAPI route check verifying the HTTP 200 -> 409 state transition.
        The database-side concurrency guarantee is the `AND status = 'dispatched'`
        guard plus cur.rowcount in _mark_allocation_delivered, verified in the
        seeded run and by live phone scan rather than by this mock.
        """
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 2,
            "username": "officer1",
            "role": "camp_officer",
            "camp_id": 3,
            "hub_id": None,
            "disaster_id": 1,
        }
        token = create_allocation_qr_token(allocation_id=12, camp_id=3, disaster_id=1)

        conn1 = MagicMock()
        cur1 = MagicMock()
        conn1.cursor.return_value.__enter__.return_value = cur1
        cur1.rowcount = 1
        cur1.fetchone.side_effect = [
            {
                "allocation_id": 12,
                "camp_id": 3,
                "hub_id": 1,
                "qty": 20,
                "status": "dispatched",
                "delivered_at": None,
                "delivered_by": None,
                "disaster_id": 1,
            },
            {
                "allocation_id": 12,
                "camp_id": 3,
                "hub_id": 1,
                "qty": 20,
                "status": "delivered",
                "delivered_at": datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc),
                "delivered_by": 2,
            },
        ]

        conn2 = MagicMock()
        cur2 = MagicMock()
        conn2.cursor.return_value.__enter__.return_value = cur2
        cur2.fetchone.side_effect = [
            {
                "allocation_id": 12,
                "camp_id": 3,
                "hub_id": 1,
                "qty": 20,
                "status": "delivered",
                "delivered_at": datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc),
                "delivered_by": 2,
                "disaster_id": 1,
            }
        ]

        with patch("routers.allocation_router.get_conn", return_value=conn1):
            resp1 = self.client.post("/allocation/verify-qr", json={"token": token})
        with patch("routers.allocation_router.get_conn", return_value=conn2):
            resp2 = self.client.post("/allocation/verify-qr", json={"token": token})

        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp1.json()["status"], "delivered")
        conn1.commit.assert_called_once()
        conn1.close.assert_called_once()

        self.assertEqual(resp2.status_code, 409)
        conn2.commit.assert_not_called()
        conn2.rollback.assert_called_once()
        conn2.close.assert_called_once()

        updates_1 = [c.args[0] for c in cur1.execute.call_args_list if "UPDATE allocations" in c.args[0]]
        updates_2 = [c.args[0] for c in cur2.execute.call_args_list if "UPDATE allocations" in c.args[0]]
        self.assertEqual(len(updates_1), 1)
        self.assertEqual(len(updates_2), 0)

    def test_expired_perishable_batch_excluded_no_allocation_batches(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"qty_available": 20},
            {"run_id": 91},
        ]
        cur.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],
            [{"camp_id": 1, "item_id": 5, "still_needed": 20, "has_emergency": False, "has_override": False}],
            [{"hub_id": 1, "item_id": 5, "qty_usable": 20}],
            [{"camp_id": 1, "hub_id": 1}],
            [],
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
            [],  # candidate_batches excludes expiry_date < CURRENT_DATE
            [{"request_id": 50, "request_item_id": 500, "qty_requested": 20, "qty_allocated": 0}],
        ]

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(summary["allocations_count"], 0)
        self.assertEqual(summary["allocations"], [])

        sqls = [c.args[0] for c in cur.execute.call_args_list]
        cand_sql = next(s for s in sqls if "FROM stock_batches" in s and "FOR UPDATE" in s)
        self.assertIn("expiry_date IS NULL OR expiry_date >= CURRENT_DATE", cand_sql)
        self.assertFalse(any("INSERT INTO allocations" in s for s in sqls))
        self.assertFalse(any("INSERT INTO allocation_batches" in s for s in sqls))


if __name__ == "__main__":
    unittest.main()
