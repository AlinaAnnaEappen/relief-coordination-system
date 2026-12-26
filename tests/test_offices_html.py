"""
test_offices_html.py (Owner: Member D)
======================================
Mocked FastAPI route tests for GET /offices and GET /hubs covering HTML/JSON
content negotiation, clamped pagination, window total_count, and RBAC guards.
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

from deps import get_current_user
from main import app
from routers import hubs_router


class TestOfficesAndHubsRoutesMocked(unittest.TestCase):
    """Mocked route tests using TestClient and dependency_overrides."""

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "full_name": "Control Admin",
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
    def _sample_office_row(**overrides):
        row = {
            "office_id": 10,
            "name": "Civil Station Ernakulam",
            "office_type": "Collectorate",
            "district": "Ernakulam",
            "address": "Kakkanad",
            "latitude": 10.0159,
            "longitude": 76.3419,
            "active": True,
            "created_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "active_hub_id": 2,
            "hub_status": "active",
            "total_count": 1,
        }
        row.update(overrides)
        return row

    @staticmethod
    def _sample_hub_row(**overrides):
        row = {
            "hub_id": 1,
            "disaster_id": 1,
            "office_id": 10,
            "status": "active",
            "active": True,
            "created_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "closed_at": None,
            "name": "Kochi Central Hub",
            "office_type": "Collectorate",
            "district": "Ernakulam",
            "address": "Kakkanad",
            "latitude": 10.0159,
            "longitude": 76.3419,
            "distinct_items_stocked": 12,
            "total_units_available": 450,
            "assigned_camps_count": 4,
            "coordinators": "Hub Coordinator",
            "total_count": 1,
        }
        row.update(overrides)
        return row

    def test_offices_browser_request_returns_200_html(self):
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_office_row(total_count=1)]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/offices", headers={"Accept": "text/html"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers.get("content-type", ""))
        self.assertIn("Civil Station Ernakulam", resp.text)
        self.assertIn("1 total office", resp.text)
        self.assertIn("50/page", resp.text)
        conn.close.assert_called_once()

    def test_offices_format_json_returns_dict_with_pagination_keys(self):
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_office_row(total_count=75)]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/offices?format=json")

        self.assertEqual(resp.status_code, 200)
        self.assertIn("application/json", resp.headers.get("content-type", ""))
        body = resp.json()
        self.assertEqual(body["disaster_id"], 1)
        self.assertEqual(body["total_count"], 75)
        self.assertEqual(body["total_pages"], 2)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["per_page"], 50)
        self.assertEqual(len(body["offices"]), 1)
        self.assertEqual(body["offices"][0]["office_id"], 10)
        self.assertNotIn("total_count", body["offices"][0])
        conn.close.assert_called_once()

    def test_offices_accept_json_header_returns_same_dict(self):
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_office_row(total_count=75)]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/offices", headers={"Accept": "application/json"})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["disaster_id"], 1)
        self.assertEqual(body["total_count"], 75)
        self.assertEqual(body["total_pages"], 2)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["per_page"], 50)
        self.assertEqual(len(body["offices"]), 1)
        self.assertNotIn("total_count", body["offices"][0])
        conn.close.assert_called_once()

    def test_offices_per_page_200_clamped_to_50(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_office_row(total_count=120)]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/offices?format=json&per_page=200")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["per_page"], 50)
        self.assertEqual(body["total_pages"], 3)
        sql_params = cur.execute.call_args_list[-1].args[1]
        self.assertEqual(sql_params, (1, 50, 0))
        conn.close.assert_called_once()

    def test_offices_zero_rows_returns_total_pages_1_and_total_count_0(self):
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/offices?format=json")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total_count"], 0)
        self.assertEqual(body["total_pages"], 1)
        self.assertEqual(body["offices"], [])
        conn.close.assert_called_once()

        # page > 1 empty page executes fallback COUNT(*)
        conn_p2, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 3}],
            fetchall_seq=[[]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn_p2):
            resp_p2 = self.client.get("/offices?format=json&page=2")
        self.assertEqual(resp_p2.status_code, 200)
        self.assertEqual(resp_p2.json()["total_count"], 3)
        self.assertEqual(resp_p2.json()["total_pages"], 1)
        self.assertEqual(resp_p2.json()["offices"], [])
        conn_p2.close.assert_called_once()

    def test_hubs_format_json_stays_bare_list_unchanged(self):
        conn, cur = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_hub_row(hub_id=1, total_count=2), self._sample_hub_row(hub_id=2, total_count=2)]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn):
            resp = self.client.get("/hubs?format=json")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIsInstance(body, list)
        self.assertEqual(len(body), 2)
        self.assertEqual([h["hub_id"] for h in body], [1, 2])
        self.assertNotIn("total_count", body[0])
        self.assertEqual(body[0]["assigned_camps_count"], 4)
        self.assertEqual(body[0]["coordinators"], "Hub Coordinator")

        hubs_sql = cur.execute.call_args_list[-1].args[0]
        self.assertIn("assigned_camps_count", hubs_sql)
        self.assertIn("coordinators", hubs_sql)
        self.assertIn("u.full_name", hubs_sql)
        conn.close.assert_called_once()

    def test_hubs_html_context_includes_pagination_keys(self):
        conn, _ = self._mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_hub_row(total_count=120)]],
        )
        with patch("routers.hubs_router.get_conn", return_value=conn), patch.object(
            hubs_router.templates,
            "TemplateResponse",
            wraps=hubs_router.templates.TemplateResponse,
        ) as spy_render:
            resp = self.client.get("/hubs?page=2&per_page=200", headers={"Accept": "text/html"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers.get("content-type", ""))
        ctx = spy_render.call_args.kwargs["context"]
        self.assertEqual(ctx["total_count"], 120)
        self.assertEqual(ctx["total_pages"], 3)
        self.assertEqual(ctx["page"], 2)
        self.assertEqual(ctx["per_page"], 50)
        self.assertIn("hubs", ctx)
        self.assertIn("user", ctx)
        self.assertIn("current_user", ctx)
        self.assertIn("Kochi Central Hub", resp.text)
        self.assertIn("Assigned Camps: 4", resp.text)
        self.assertIn("Coordinator(s): Hub Coordinator", resp.text)
        conn.close.assert_called_once()

    def test_offices_and_hubs_401_and_403_unchanged(self):
        app.dependency_overrides[get_current_user] = lambda: None
        self.assertEqual(self.client.get("/offices").status_code, 401)
        self.assertEqual(self.client.get("/hubs").status_code, 401)

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 2,
            "username": "coord1",
            "role": "hub_coordinator",
            "hub_id": 1,
            "camp_id": None,
            "disaster_id": 1,
        }
        self.assertEqual(self.client.get("/offices").status_code, 403)

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": 3,
            "username": "officer1",
            "role": "camp_officer",
            "hub_id": None,
            "camp_id": 5,
            "disaster_id": 1,
        }
        self.assertEqual(self.client.get("/offices").status_code, 403)
        self.assertEqual(self.client.get("/hubs").status_code, 403)

    def test_offices_empty_page_vs_zero_total_count_template(self):
        tpl = hubs_router.templates.env.get_template("office_list.html")
        admin_user = {"user_id": 1, "username": "admin1", "role": "admin"}

        out_of_range_html = tpl.render(
            offices=[],
            user=admin_user,
            current_user=admin_user,
            is_admin=True,
            total_count=75,
            total_pages=2,
            page=99,
            per_page=50,
        )
        self.assertNotIn("No government offices registered yet", out_of_range_html)
        self.assertIn('href="/offices?page=1&amp;per_page=50"', out_of_range_html)
        self.assertIn("Page <span class=\"font-semibold text-slate-900\">99</span> of", out_of_range_html)
        self.assertIn("(75 total offices, 50/page)", out_of_range_html)

        zero_total_html = tpl.render(
            offices=[],
            user=admin_user,
            current_user=admin_user,
            is_admin=True,
            total_count=0,
            total_pages=1,
            page=1,
            per_page=50,
        )
        self.assertIn("No government offices registered yet", zero_total_html)
        self.assertNotIn("No offices on this page", zero_total_html)


if __name__ == "__main__":
    unittest.main()
