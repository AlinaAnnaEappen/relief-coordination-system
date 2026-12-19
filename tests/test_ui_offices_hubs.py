"""UI and RBAC tests for office_list.html, hub_list.html, and hub_dashboard.html."""

import os
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from deps import make_session_payload, serializer
from main import app

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def _make_jinja_env() -> Environment:
    return Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)), autoescape=True)


def _mock_conn(fetchone_seq=None, fetchall_seq=None):
    cur = MagicMock()
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False
    cur.fetchone.side_effect = list(fetchone_seq or [])
    cur.fetchall.side_effect = list(fetchall_seq or [])
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


class _BaseHubListUITest(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.env = _make_jinja_env()
        self.client = TestClient(app)
        self.admin_user = {
            "user_id": 1,
            "username": "admin1",
            "full_name": "Control Admin",
            "role": "admin",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": None,
            "district": "Ernakulam",
        }
        self.coord_user = {
            "user_id": 2,
            "username": "hubcoord1",
            "full_name": "Hub Coordinator",
            "role": "hub_coordinator",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": 1,
            "district": "Ernakulam",
        }
        self.officer_user = {
            "user_id": 3,
            "username": "officer1",
            "full_name": "Camp Officer",
            "role": "camp_officer",
            "disaster_id": 1,
            "camp_id": 10,
            "hub_id": None,
            "district": "Ernakulam",
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _cookie_for(self, user):
        return {"session_user": serializer.dumps(make_session_payload(user))}


class TestOfficeListUI(_BaseHubListUITest):
    def test_office_list_renders_rows_and_role_actions(self):
        tpl = self.env.get_template("office_list.html")
        offices = [
            {
                "office_id": 10,
                "office_code": "EKM-01",
                "name": "Civil Station Ernakulam",
                "office_type": "Collectorate",
                "district": "Ernakulam",
                "address": "Kakkanad",
                "latitude": 10.0159,
                "longitude": 76.3419,
                "active": True,
                "active_hub_id": 2,
                "hub_status": "active",
            },
            {
                "office_id": 11,
                "name": "Taluk Office Aluva",
                "office_type": "Taluk Office",
                "district": "Ernakulam",
                "address": None,
                "latitude": None,
                "longitude": None,
                "active": True,
                "active_hub_id": None,
                "hub_status": None,
            },
        ]
        html = tpl.render(
            offices=offices,
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            total_count=60,
            total_pages=2,
            page=1,
            per_page=100,
        )
        self.assertIn("Civil Station Ernakulam", html)
        self.assertIn("EKM-01", html)
        self.assertIn("Taluk Office Aluva", html)
        self.assertIn('href="/stock?hub_id=2"', html)
        self.assertIn("Activate as Disaster Hub", html)
        self.assertIn('action="/hubs/activate"', html)
        self.assertIn("60 total offices", html)
        self.assertIn("50/page", html)
        self.assertIn('href="/offices?page=2&amp;per_page=50"', html)

    def test_office_list_empty_state(self):
        tpl = self.env.get_template("office_list.html")
        html = tpl.render(
            offices=[],
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            total_count=0,
            total_pages=1,
            page=1,
            per_page=50,
        )
        self.assertIn("No government offices registered yet", html)
        self.assertIn("0 total offices", html)
        self.assertIn("50/page", html)

    def test_offices_route_forbids_non_admin(self):
        for non_admin in (self.coord_user, self.officer_user):
            with patch("deps._resolve_user_from_db", return_value=non_admin):
                resp = self.client.get("/offices", cookies=self._cookie_for(non_admin))
            self.assertEqual(resp.status_code, 403)


class TestHubListUI(_BaseHubListUITest):
    def _sample_hub(self):
        return {
            "hub_id": 1,
            "disaster_id": 1,
            "office_id": 10,
            "status": "active",
            "active": True,
            "name": "Kochi Central Hub",
            "office_type": "Collectorate",
            "district": "Ernakulam",
            "address": "Kakkanad",
            "latitude": 10.0159,
            "longitude": 76.3419,
            "distinct_items_stocked": 12,
            "total_units_available": 450,
        }

    def test_hub_list_route_renders_admin_and_coordinator_views(self):
        conn_admin, _ = _mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_hub()]],
        )
        with patch("deps._resolve_user_from_db", return_value=self.admin_user), patch(
            "routers.hubs_router.get_conn", return_value=conn_admin
        ):
            resp_admin = self.client.get("/hubs", cookies=self._cookie_for(self.admin_user))

        self.assertEqual(resp_admin.status_code, 200)
        self.assertIn("Kochi Central Hub", resp_admin.text)
        self.assertIn("Deactivate Hub", resp_admin.text)
        self.assertIn('href="/offices"', resp_admin.text)
        self.assertIn("1 total hub", resp_admin.text)
        self.assertIn("50/page", resp_admin.text)

        conn_coord, _ = _mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[[self._sample_hub()]],
        )
        with patch("deps._resolve_user_from_db", return_value=self.coord_user), patch(
            "routers.hubs_router.get_conn", return_value=conn_coord
        ):
            resp_coord = self.client.get("/hubs", cookies=self._cookie_for(self.coord_user))

        self.assertEqual(resp_coord.status_code, 200)
        self.assertIn("Kochi Central Hub", resp_coord.text)
        self.assertIn("Assigned", resp_coord.text)
        self.assertNotIn("Deactivate Hub", resp_coord.text)
        self.assertNotIn("Register New Distribution Hub", resp_coord.text)

    def test_hub_list_empty_state_and_pagination(self):
        tpl = self.env.get_template("hub_list.html")
        html = tpl.render(
            hubs=[],
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            total_count=75,
            total_pages=2,
            page=2,
            per_page=80,
        )
        self.assertIn("No distribution hubs currently registered.", html)
        self.assertIn("75 total hubs", html)
        self.assertIn("50/page", html)
        self.assertIn('href="/hubs?page=1&amp;per_page=50"', html)

    def test_hubs_route_forbids_camp_officer(self):
        with patch("deps._resolve_user_from_db", return_value=self.officer_user):
            resp = self.client.get("/hubs", cookies=self._cookie_for(self.officer_user))
        self.assertEqual(resp.status_code, 403)


class TestHubDashboardCockpitUI(_BaseHubListUITest):
    def test_hub_dashboard_renders_empty_state_when_no_hub(self):
        tpl = self.env.get_template("hub_dashboard.html")
        html = tpl.render(
            hub=None,
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            all_hubs=[],
        )
        self.assertIn("No Active Hub Available", html)
        self.assertIn('href="/hubs"', html)

    def test_hub_dashboard_has_5_tabs_qr_modal_and_expiring_batches(self):
        tpl = self.env.get_template("hub_dashboard.html")
        html = tpl.render(
            hub={
                "hub_id": 1,
                "name": "Kochi Central Hub",
                "district": "Ernakulam",
                "address": "Kakkanad",
                "latitude": None,
                "longitude": None,
            },
            all_hubs=[],
            stock_items=[],
            all_items=[],
            hub_requirements=[
                {
                    "item_name": "Rice",
                    "item_code": "RICE-10",
                    "unit": "kg",
                    "assigned_need": 100,
                    "qty_in_stock": 40,
                    "hub_req": 60,
                }
            ],
            expiring_batches=[
                {
                    "batch_id": 12,
                    "item_name": "Milk Powder",
                    "item_code": "MILK-01",
                    "qty_remaining": 15,
                    "unit": "pack",
                    "expiry_date": date(2026, 12, 20),
                    "is_expired": False,
                }
            ],
            incoming_donations=[],
            planned_allocations=[
                {
                    "allocation_id": 55,
                    "camp_id": 4,
                    "camp_name": "Aluva Camp",
                    "camp_district": "Ernakulam",
                    "item_name": "Rice",
                    "item_code": "RICE-10",
                    "qty": 25,
                    "unit": "kg",
                    "status": "planned",
                }
            ],
            recent_movements=[
                {
                    "created_at": datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc),
                    "item_name": "Rice",
                    "item_code": "RICE-10",
                    "change_qty": 100,
                    "unit": "kg",
                    "reason": "donation_received",
                    "donation_id": 3,
                    "allocation_id": None,
                    "transfer_id": None,
                    "user_name": "admin1",
                }
            ],
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            effective_hub_id=1,
        )
        # All 5 tab panels present
        for tab_id in (
            "tab-panel-stock",
            "tab-panel-batches",
            "tab-panel-donations",
            "tab-panel-allocations",
            "tab-panel-movements",
        ):
            self.assertIn(f'id="{tab_id}"', html)
        # QR slip modal + Print button + /qr.png endpoint reference
        self.assertIn('id="qr-slip-modal"', html)
        self.assertIn("Print QR Slip", html)
        self.assertIn("window.print()", html)
        self.assertIn("/qr.png", html)
        self.assertIn("Show / Print QR Slip", html)
        # Expiring in 2 days and hub_req
        self.assertIn("Expiring in 2 days", html)
        self.assertIn("Milk Powder", html)
        self.assertIn("hub_req", html)
        # Coords missing -> no map meta
        self.assertNotIn("hub-location-meta", html)
        self.assertNotIn("GPS:", html)


if __name__ == "__main__":
    unittest.main()
