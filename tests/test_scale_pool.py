"""
test_scale_pool.py (Owner: Member D)
===================================
Mocked unit and FastAPI route tests for Day 5 scale & reliability updates:
- Pooled get_conn() / get_dict_conn() wrapper rollback + putconn, idempotent close,
  direct-connect fallback, DB_POOL_MAXCONN env config, and PoolError -> HTTP 503.
- POST /stock/batches/{batch_id}/writeoff (admin RBAC, lock order, 404/400/409 guards,
  active transfer reservation check in hub_transfer_batches, manual_adjustment movement).
- GET /allocation pagination (total_count, total_pages, page, per_page, HTML compatibility).
"""

import os
import sys
import unittest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import psycopg2
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg2.extras import RealDictCursor
from psycopg2.pool import PoolError

import database
from deps import get_current_user
from main import app


class TestDatabasePool(unittest.TestCase):
    """Unit tests for pooled connection lifecycle and PoolError -> HTTP 503 mapping."""

    def setUp(self):
        database._pool = None

    def tearDown(self):
        database._pool = None
        app.dependency_overrides.clear()

    def test_pooled_close_rolls_back_and_returns_conn_idempotently(self):
        raw_conn = MagicMock()
        raw_conn.closed = 0
        mock_pool = MagicMock()
        mock_pool.closed = False
        mock_pool.getconn.return_value = raw_conn

        with patch.dict(os.environ, {"DB_POOL_MAXCONN": "15"}), patch(
            "database.ThreadedConnectionPool", return_value=mock_pool
        ) as pool_cls:
            conn = database.get_conn()
            self.assertEqual(conn.closed, 0)
            with conn:
                conn.cursor()

            # Calling close() twice must roll back and return to pool exactly once
            conn.close()
            conn.close()

        pool_cls.assert_called_once_with(
            minconn=1,
            maxconn=15,
            dsn=database.DATABASE_URL,
        )
        raw_conn.rollback.assert_called_once()
        mock_pool.putconn.assert_called_once_with(raw_conn, close=False)
        raw_conn.close.assert_not_called()
        self.assertEqual(conn.closed, 1)
        with self.assertRaises(psycopg2.InterfaceError):
            conn.cursor()

    def test_get_dict_conn_uses_real_dict_cursor_and_returns_to_pool(self):
        raw_conn = MagicMock()
        raw_conn.closed = 0
        mock_pool = MagicMock()
        mock_pool.closed = False
        mock_pool.getconn.return_value = raw_conn

        with patch("database.ThreadedConnectionPool", return_value=mock_pool):
            conn = database.get_dict_conn()
            conn.cursor()
            conn.close()

        raw_conn.cursor.assert_called_once_with(cursor_factory=RealDictCursor)
        raw_conn.rollback.assert_called_once()
        mock_pool.putconn.assert_called_once_with(raw_conn, close=False)

    def test_fallback_direct_connect_closes_underlying_conn(self):
        raw_conn = MagicMock()
        raw_conn.closed = 0
        with patch(
            "database.ThreadedConnectionPool",
            side_effect=psycopg2.OperationalError("pool init skipped"),
        ), patch("database.psycopg2.connect", return_value=raw_conn) as mock_connect:
            conn = database.get_conn()
            conn.close()

        mock_connect.assert_called_once_with(database.DATABASE_URL)
        raw_conn.rollback.assert_called_once()
        raw_conn.close.assert_called_once()

    def test_pool_exhausted_maps_pool_error_to_http_503_across_routes(self):
        mock_pool = MagicMock()
        mock_pool.closed = False
        mock_pool.getconn.side_effect = PoolError("connection pool exhausted")

        with patch("database.ThreadedConnectionPool", return_value=mock_pool):
            with self.assertRaises(HTTPException) as ctx:
                database.get_conn()
            self.assertEqual(ctx.exception.status_code, 503)

            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": 1,
                "username": "admin1",
                "role": "admin",
                "hub_id": None,
                "camp_id": None,
                "disaster_id": 1,
            }
            client = TestClient(app)
            with patch("routers.stock_router.get_conn", side_effect=database.get_conn):
                resp = client.get("/stock?format=json")
            self.assertEqual(resp.status_code, 503)
            self.assertIn("pool", resp.json()["detail"].lower())


class TestExpiredBatchWriteoff(unittest.TestCase):
    """Mocked FastAPI route tests for POST /stock/batches/{batch_id}/writeoff."""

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

    def _admin_override(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "camp_id": None,
            "disaster_id": 1,
        }

    def _sample_batch(self, **overrides):
        base = {
            "batch_id": 42,
            "hub_id": 2,
            "item_id": 5,
            "qty_remaining": 15,
            "expiry_date": date(2026, 12, 1),
            "is_expired": True,
        }
        base.update(overrides)
        return base

    def test_writeoff_requires_admin_role(self):
        self.assertEqual(self.client.post("/stock/batches/42/writeoff").status_code, 401)

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "coord2",
            "role": "hub_coordinator",
            "hub_id": 2,
            "camp_id": None,
            "disaster_id": 1,
        }
        self.assertEqual(self.client.post("/stock/batches/42/writeoff").status_code, 403)

    def test_writeoff_missing_batch_returns_404(self):
        self._admin_override()
        conn, _ = self._mock_conn(fetchone_seq=[None])
        with patch("routers.stock_router.get_conn", return_value=conn):
            resp = self.client.post("/stock/batches/999/writeoff")
        self.assertEqual(resp.status_code, 404)
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        conn.close.assert_called_once()

    def test_writeoff_non_expired_or_empty_batch_returns_400(self):
        self._admin_override()
        conn_fresh, _ = self._mock_conn(
            fetchone_seq=[self._sample_batch(is_expired=False, expiry_date=date(2027, 1, 1))]
        )
        with patch("routers.stock_router.get_conn", return_value=conn_fresh):
            self.assertEqual(self.client.post("/stock/batches/42/writeoff").status_code, 400)
        conn_fresh.rollback.assert_called_once()
        conn_fresh.commit.assert_not_called()

        conn_empty, _ = self._mock_conn(fetchone_seq=[self._sample_batch(qty_remaining=0)])
        with patch("routers.stock_router.get_conn", return_value=conn_empty):
            self.assertEqual(self.client.post("/stock/batches/42/writeoff").status_code, 400)
        conn_empty.rollback.assert_called_once()
        conn_empty.commit.assert_not_called()

    def test_writeoff_negative_stock_guard_returns_409(self):
        self._admin_override()
        conn, _ = self._mock_conn(
            fetchone_seq=[
                self._sample_batch(qty_remaining=15),
                {"qty_available": 10},
            ]
        )
        with patch("routers.stock_router.get_conn", return_value=conn):
            resp = self.client.post("/stock/batches/42/writeoff")
        self.assertEqual(resp.status_code, 409)
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        conn.close.assert_called_once()

    def test_writeoff_batch_reserved_by_active_transfer_returns_409(self):
        self._admin_override()
        for active_status in ("approved", "dispatched"):
            conn, cur = self._mock_conn(
                fetchone_seq=[
                    self._sample_batch(qty_remaining=15),
                    {"qty_available": 40},
                    {"transfer_id": 77, "status": active_status},
                ]
            )
            with patch("routers.stock_router.get_conn", return_value=conn):
                resp = self.client.post("/stock/batches/42/writeoff")
            self.assertEqual(resp.status_code, 409)
            self.assertIn("77", resp.json()["detail"])
            conn.rollback.assert_called_once()
            conn.commit.assert_not_called()
            conn.close.assert_called_once()
            executed_sql = " ".join(str(c.args[0]) for c in cur.execute.call_args_list)
            self.assertNotIn("UPDATE stock_batches", executed_sql)
            self.assertNotIn("UPDATE stock ", executed_sql)
            self.assertNotIn("INSERT INTO stock_movements", executed_sql)

    def test_writeoff_success_locks_batch_then_stock_and_logs_manual_adjustment(self):
        self._admin_override()
        conn, cur = self._mock_conn(
            fetchone_seq=[
                self._sample_batch(batch_id=42, hub_id=2, item_id=5, qty_remaining=15),
                {"qty_available": 40},
                None,  # no approved/dispatched hub_transfer_batches reference
            ]
        )
        with patch("routers.stock_router.get_conn", return_value=conn):
            resp = self.client.post("/stock/batches/42/writeoff")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "written_off")
        self.assertEqual(body["batch_id"], 42)
        self.assertEqual(body["written_off_qty"], 15)
        self.assertEqual(body["new_qty_available"], 25)
        conn.commit.assert_called_once()
        conn.close.assert_called_once()

        sql_steps = [str(c.args[0]) for c in cur.execute.call_args_list]
        batch_lock_idx = next(i for i, s in enumerate(sql_steps) if "FROM stock_batches" in s and "FOR UPDATE" in s)
        stock_lock_idx = next(i for i, s in enumerate(sql_steps) if "FROM stock\n" in s and "FOR UPDATE" in s)
        self.assertLess(batch_lock_idx, stock_lock_idx)

        mv_calls = [c for c in cur.execute.call_args_list if "INSERT INTO stock_movements" in str(c.args[0])]
        self.assertEqual(len(mv_calls), 1)
        self.assertIn("'manual_adjustment'", str(mv_calls[0].args[0]))
        self.assertEqual(mv_calls[0].args[1], (2, 5, -15, 1))


class TestAllocationPagination(unittest.TestCase):
    """Mocked FastAPI route tests for GET /allocation pagination and HTML compatibility."""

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

    def _sample_row(self):
        return {
            "allocation_id": 10,
            "run_id": 2,
            "camp_id": 4,
            "hub_id": 1,
            "item_id": 5,
            "qty": 30,
            "status": "planned",
            "created_at": datetime(2026, 12, 16, tzinfo=timezone.utc),
            "camp_name": "Camp Four",
            "camp_district": "Alappuzha",
            "hub_name": "Hub One",
            "hub_district": "Alappuzha",
            "item_name": "Rice",
            "item_code": "FW02",
            "unit": "kg",
        }

    def test_get_allocation_paginated_json_shape_and_limits(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "camp_id": None,
            "hub_id": None,
            "disaster_id": 1,
        }
        conn, cur = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 75}],
            fetchall_seq=[[self._sample_row()]],
        )
        with patch("routers.allocation_router.get_conn", return_value=conn):
            resp = self.client.get("/allocation?format=json&page=2&per_page=25")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total_count"], 75)
        self.assertEqual(body["total_pages"], 3)
        self.assertEqual(body["page"], 2)
        self.assertEqual(body["per_page"], 25)
        self.assertEqual(len(body["allocations"]), 1)
        conn.close.assert_called_once()

        select_sql, select_params = cur.execute.call_args_list[2].args
        self.assertIn("LIMIT %s OFFSET %s", select_sql)
        self.assertEqual(select_params, (1, 25, 25))

        # Validation clamping: per_page > 50 or page < 1 returns 422
        self.assertEqual(self.client.get("/allocation?format=json&per_page=51").status_code, 422)
        self.assertEqual(self.client.get("/allocation?format=json&page=0").status_code, 422)

    def test_get_allocation_page_beyond_range_and_html_view_return_200(self):
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 2,
            "username": "officer4",
            "role": "camp_officer",
            "camp_id": 4,
            "hub_id": None,
            "disaster_id": 1,
        }
        conn_empty, cur_empty = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 5}],
            fetchall_seq=[[]],
        )
        with patch("routers.allocation_router.get_conn", return_value=conn_empty):
            resp_json = self.client.get("/allocation?format=json&page=9999")
        self.assertEqual(resp_json.status_code, 200)
        body = resp_json.json()
        self.assertEqual(body["allocations"], [])
        self.assertEqual(body["total_count"], 5)
        self.assertEqual(body["total_pages"], 1)
        self.assertEqual(body["page"], 9999)
        self.assertEqual(body["per_page"], 50)
        # Same camp filter applied to COUNT(*) and SELECT
        self.assertEqual(cur_empty.execute.call_args_list[1].args[1], (1, 4))
        self.assertEqual(cur_empty.execute.call_args_list[2].args[1], (1, 4, 50, 499900))

        # HTML view keeps working
        conn_html, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 1}],
            fetchall_seq=[[self._sample_row()]],
        )
        with patch("routers.allocation_router.get_conn", return_value=conn_html):
            resp_html = self.client.get("/allocation")
        self.assertEqual(resp_html.status_code, 200)
        self.assertIn("text/html", resp_html.headers["content-type"])
        conn_html.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
