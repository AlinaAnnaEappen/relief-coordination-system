"""
test_day7_context.py (Owner: Member D)
======================================
Mocked route tests verifying GET /stock HTML context includes expiring_batches
while GET /stock?format=json continues returning a bare list of stock_items.
"""

import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from deps import get_current_user
from main import app
from routers import stock_router


class TestDay7StockExpiringBatchesContext(unittest.TestCase):
    """Mocked FastAPI route tests for GET /stock expiring_batches context."""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "hub_id": None,
            "camp_id": None,
            "disaster_id": 1,
        }

    def tearDown(self):
        app.dependency_overrides.clear()

    @staticmethod
    def _mock_conn(fetchone_seq=None, fetchall_seq=None):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = list(fetchone_seq or [])
        cur.fetchall.side_effect = list(fetchall_seq or [])
        return conn, cur

    @staticmethod
    def _sample_hub(hub_id: int = 1):
        return {
            "hub_id": hub_id,
            "disaster_id": 1,
            "office_id": 10,
            "status": "active",
            "active": True,
            "name": "Central Depot",
            "office_type": "Depot",
            "district": "Ernakulam",
            "address": "NH Bypass",
            "latitude": 9.98,
            "longitude": 76.28,
        }

    @staticmethod
    def _sample_stock_item(hub_id: int = 1):
        return {
            "hub_id": hub_id,
            "item_id": 5,
            "qty_available": 40,
            "updated_at": datetime(2026, 12, 19, tzinfo=timezone.utc),
            "item_code": "FW02",
            "item_name": "Rice",
            "unit": "kg",
            "category_code": "FOOD",
            "group_kind": "Food",
            "emergency_eligible": True,
            "perishable": True,
        }

    def test_expiring_batches_in_html_context_and_json_stays_bare_list(self):
        today = date.today()
        candidate_batches = [
            {"batch_id": 1, "item_code": "FW01", "item_name": "Milk", "qty_remaining": 10, "expiry_date": today - timedelta(days=1)},
            {"batch_id": 2, "item_code": "FW02", "item_name": "Rice", "qty_remaining": 15, "expiry_date": today},
            {"batch_id": 3, "item_code": "FW03", "item_name": "Bread", "qty_remaining": 0, "expiry_date": today + timedelta(days=1)},
            {"batch_id": 4, "item_code": "FW04", "item_name": "Dal", "qty_remaining": 20, "expiry_date": today + timedelta(days=2)},
            {"batch_id": 5, "item_code": "FW05", "item_name": "Oil", "qty_remaining": 25, "expiry_date": today + timedelta(days=3)},
            {"batch_id": 6, "item_code": "NF01", "item_name": "Tarp", "qty_remaining": 30, "expiry_date": None},
        ]
        expected_window = sorted(
            [
                {
                    "item_code": b["item_code"],
                    "item_name": b["item_name"],
                    "batch_id": b["batch_id"],
                    "qty_remaining": b["qty_remaining"],
                    "expiry_date": b["expiry_date"],
                }
                for b in candidate_batches
                if b["qty_remaining"] > 0
                and b["expiry_date"] is not None
                and today <= b["expiry_date"] <= today + timedelta(days=2)
            ],
            key=lambda b: (b["expiry_date"], b["batch_id"]),
        )
        all_hubs = [{"hub_id": 1, "name": "Central Depot", "district": "Ernakulam", "status": "active"}]
        stock_items = [self._sample_stock_item(hub_id=1)]

        conn_html, cur_html = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, self._sample_hub(1)],
            fetchall_seq=[all_hubs, stock_items, [], [], [], [], [], expected_window],
        )
        with patch("routers.stock_router.get_conn", return_value=conn_html), patch.object(
            stock_router.templates,
            "TemplateResponse",
            wraps=stock_router.templates.TemplateResponse,
        ) as spy_render:
            resp_html = self.client.get("/stock")

        self.assertEqual(resp_html.status_code, 200)
        conn_html.close.assert_called_once()
        ctx = spy_render.call_args.kwargs["context"]
        self.assertIn("expiring_batches", ctx)
        self.assertEqual(ctx["expiring_batches"], expected_window)
        self.assertEqual([b["batch_id"] for b in ctx["expiring_batches"]], [2, 4])
        self.assertEqual(ctx["stock_items"], stock_items)
        self.assertIn("hub_requirements", ctx)
        self.assertIn("planned_allocations", ctx)

        batch_sql = cur_html.execute.call_args_list[-1].args[0]
        self.assertIn("FROM stock_batches sb", batch_sql)
        self.assertIn("JOIN items i", batch_sql)
        self.assertIn("sb.qty_remaining > 0", batch_sql)
        self.assertIn("sb.expiry_date IS NOT NULL", batch_sql)
        self.assertIn("sb.expiry_date >= CURRENT_DATE", batch_sql)
        self.assertIn("sb.expiry_date <= CURRENT_DATE + 2", batch_sql)
        self.assertIn("ORDER BY sb.expiry_date ASC, sb.batch_id ASC", batch_sql)

        conn_json, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, self._sample_hub(1)],
            fetchall_seq=[all_hubs, stock_items, [], [], [], [], [], expected_window],
        )
        with patch("routers.stock_router.get_conn", return_value=conn_json):
            resp_json = self.client.get("/stock?format=json")

        self.assertEqual(resp_json.status_code, 200)
        conn_json.close.assert_called_once()
        body = resp_json.json()
        self.assertIsInstance(body, list)
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["item_code"], "FW02")
        self.assertNotIn("expiring_batches", resp_json.text)

    def test_expiring_batches_empty_when_no_batch_qualifies(self):
        all_hubs = [{"hub_id": 1, "name": "Central Depot", "district": "Ernakulam", "status": "active"}]
        stock_items = [self._sample_stock_item(hub_id=1)]

        conn_html, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, self._sample_hub(1)],
            fetchall_seq=[all_hubs, stock_items, [], [], [], [], [], []],
        )
        with patch("routers.stock_router.get_conn", return_value=conn_html), patch.object(
            stock_router.templates,
            "TemplateResponse",
            wraps=stock_router.templates.TemplateResponse,
        ) as spy_render:
            resp_html = self.client.get("/stock")

        self.assertEqual(resp_html.status_code, 200)
        ctx = spy_render.call_args.kwargs["context"]
        self.assertIn("expiring_batches", ctx)
        self.assertEqual(ctx["expiring_batches"], [])

        conn_json, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, self._sample_hub(1)],
            fetchall_seq=[all_hubs, stock_items, [], [], [], [], [], []],
        )
        with patch("routers.stock_router.get_conn", return_value=conn_json):
            resp_json = self.client.get("/stock?format=json")

        self.assertEqual(resp_json.status_code, 200)
        body = resp_json.json()
        self.assertIsInstance(body, list)
        self.assertNotIn("expiring_batches", resp_json.text)

    def test_expiring_batches_empty_when_hub_is_none(self):
        conn_html, cur_html = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[], [], [], [], [], [], []],
        )
        with patch("routers.stock_router.get_conn", return_value=conn_html), patch.object(
            stock_router.templates,
            "TemplateResponse",
            return_value=HTMLResponse("ok"),
        ) as mock_render:
            resp_html = self.client.get("/stock")

        self.assertEqual(resp_html.status_code, 200)
        conn_html.close.assert_called_once()
        ctx = mock_render.call_args.kwargs["context"]
        self.assertIsNone(ctx["hub"])
        self.assertIn("expiring_batches", ctx)
        self.assertEqual(ctx["expiring_batches"], [])
        executed_sql = "\n".join(call.args[0] for call in cur_html.execute.call_args_list)
        self.assertNotIn("FROM stock_batches", executed_sql)

        conn_json, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[], [], [], [], [], [], []],
        )
        with patch("routers.stock_router.get_conn", return_value=conn_json):
            resp_json = self.client.get("/stock?format=json")

        self.assertEqual(resp_json.status_code, 200)
        body = resp_json.json()
        self.assertIsInstance(body, list)
        self.assertEqual(body, [])
        self.assertNotIn("expiring_batches", resp_json.text)


if __name__ == "__main__":
    unittest.main()
