"""
test_ui_dashboard_page.py (Owner: Member A)
===========================================
HTML rendering and contract tests for ``templates/admin_dashboard.html`` via
``GET /dashboard``. Follows the mock-connection style of ``tests/test_dashboard.py``
without touching the live database or modifying any existing router/tests.
"""

from datetime import date, datetime
import html
import os
import re
import sys
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from deps import make_session_payload, serializer
from routers import dashboard_router
from tests.test_dashboard import _FakeDashConn


_ADMIN_USER = {
    "user_id": 1,
    "username": "admin1",
    "full_name": "Admin User",
    "role": "admin",
    "disaster_id": 1,
    "camp_id": None,
    "hub_id": None,
    "district": "Alappuzha",
}

_EMPTY_FVA = {
    "disaster_id": 1,
    "target_date": "2026-12-14",
    "items": [],
    "totals": {
        "forecast_low": 0.0,
        "forecast_median": 0.0,
        "forecast_high": 0.0,
        "actual_requested": 0,
        "n_open_camps": 0,
    },
    "model": {
        "is_synthetic_trained": False,
        "training_rows": {"synthetic": 0, "real": 0},
        "has_real_data": False,
    },
}


class TestAdminDashboardTemplate(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def _auth_client(self) -> TestClient:
        client = TestClient(self.app)
        tok = serializer.dumps(make_session_payload(_ADMIN_USER))
        client.cookies.set("session_user", tok)
        return client

    def _make_empty_conn(self) -> _FakeDashConn:
        handlers = [
            ("SELECT name FROM districts", lambda _s, _p: [{"name": "Alappuzha"}, {"name": "Ernakulam"}]),
            (
                "FROM disasters",
                lambda _s, _p: [
                    {
                        "disaster_id": 1,
                        "name": "Kerala Flood Relief 2026",
                        "status": "active",
                        "started_at": datetime(2026, 12, 1, 6, 0, 0),
                    }
                ],
            ),
        ]
        return _FakeDashConn(handlers)

    def _make_populated_conn(self) -> _FakeDashConn:
        handlers = [
            ("SELECT name FROM districts", lambda _s, _p: [{"name": "Alappuzha"}, {"name": "Ernakulam"}]),
            (
                "FROM disasters",
                lambda _s, _p: [
                    {
                        "disaster_id": 1,
                        "name": "Kerala Flood Relief 2026",
                        "status": "active",
                        "started_at": datetime(2026, 12, 1, 6, 0, 0),
                    }
                ],
            ),
            (
                "AS open_camps",
                lambda _s, _p: [
                    {
                        "open_camps": 1,
                        "total_occupancy": 120,
                        "inactive_camps": 1,
                        "camps_needing_supply": 1,
                    }
                ],
            ),
            ("AS active_hubs", lambda _s, _p: [{"active_hubs": 1}]),
            (
                "FROM requests",
                lambda _s, _p: [
                    {"status": "pending", "is_draft": False, "cnt": 2, "anomaly_cnt": 1},
                    {"status": "pending", "is_draft": True, "cnt": 1, "anomaly_cnt": 0},
                ],
            ),
            (
                "FROM allocations a",
                lambda _s, _p: [
                    {"status": "planned", "cnt": 1},
                    {"status": "dispatched", "cnt": 2},
                    {"status": "delivered", "cnt": 3},
                ],
            ),
            ("FROM unlisted_item_requests", lambda _s, _p: [{"cnt": 1}]),
            (
                "JOIN requests r ON r.camp_id = c.camp_id",
                lambda _s, _p: [
                    {
                        "request_id": 55,
                        "camp_id": 10,
                        "camp_name": "Null Fields Camp",
                        "district": "Alappuzha",
                        "status": "pending",
                        "anomaly_reason": "Extra water tanker needed",
                        "created_at": datetime(2026, 12, 14, 7, 0, 0),
                    }
                ],
            ),
            (
                "AND dc.inactive_flagged = TRUE",
                lambda _s, _p: [
                    {
                        "camp_id": 10,
                        "camp_name": "Null Fields Camp",
                        "district": "Alappuzha",
                        "occupancy": 120,
                        "updated_at": datetime(2026, 12, 11, 8, 0, 0),
                    }
                ],
            ),
            (
                "JOIN unlisted_item_requests uir",
                lambda _s, _p: [
                    {
                        "unlisted_id": 7,
                        "camp_id": 10,
                        "camp_name": "Null Fields Camp",
                        "district": "Alappuzha",
                        "item_name": "Solar Lantern",
                        "unit": "piece",
                        "qty": 15,
                        "reason": "Power outage",
                        "created_at": datetime(2026, 12, 14, 8, 0, 0),
                    }
                ],
            ),
            (
                "FROM disaster_camps dc",
                lambda _s, _p: [
                    {
                        "camp_id": 10,
                        "name": "Null Fields Camp",
                        "district": "Alappuzha",
                        "latitude": 9.4981,
                        "longitude": 76.3388,
                        "occupancy": 120,
                        "damage_level": 3,
                        "status": "open",
                        "is_standby": False,
                        "capacity": 0,
                        "assigned_hub_id": None,
                        "assigned_hub_name": None,
                        "saw_score": None,
                    }
                ],
            ),
            (
                "FROM disaster_hubs dh",
                lambda _s, _p: [
                    {
                        "hub_id": 1,
                        "name": "Alappuzha Central Hub",
                        "district": "Alappuzha",
                        "latitude": 9.4900,
                        "longitude": 76.3300,
                        "status": "active",
                        "is_standby": False,
                    }
                ],
            ),
            (
                "FROM camp_hub_assignments cha",
                lambda _s, _p: [
                    {
                        "camp_id": 10,
                        "hub_id": 1,
                        "camp_name": "Null Fields Camp",
                        "hub_name": "Alappuzha Central Hub",
                        "district": "Alappuzha",
                        "camp_lat": 9.4981,
                        "camp_lon": 76.3388,
                        "hub_lat": 9.4900,
                        "hub_lon": 76.3300,
                        "camp_status": "open",
                        "hub_status": "active",
                    }
                ],
            ),
        ]
        return _FakeDashConn(handlers)

    def _assert_standby_checkbox_checked(self, body: str, expected_checked: bool):
        match = re.search(r'<input[^>]*id="include-standby-toggle"[^>]*>', body, re.DOTALL)
        self.assertIsNotNone(match, "Standby toggle checkbox not found")
        tag = match.group(0)
        if expected_checked:
            self.assertRegex(tag, r'\bchecked\b')
        else:
            self.assertNotRegex(tag, r'\bchecked\b')

    def test_empty_map_renders_cleanly_with_defaults_tabs_and_run_now_button(self):
        with (
            patch.object(dashboard_router, "get_conn", side_effect=self._make_empty_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=_EMPTY_FVA),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: _ADMIN_USER if uid == 1 else None),
        ):
            resp = self._auth_client().get("/dashboard", headers={"Accept": "text/html"})

        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers.get("content-type", ""))
        body = resp.text
        decoded = html.unescape(body)

        # 0 markers embedded cleanly
        self.assertIn('"features": []', body)
        self.assertIn("leaflet@1.9.4", body)
        self.assertIn("preferCanvas: true", body)
        self.assertIn("circleMarker", body)

        # Standby checkbox unchecked by default
        self._assert_standby_checkbox_checked(body, expected_checked=False)

        # Exact four tab names
        for tab_name in (
            "Priorities & Shortages",
            "Hub Stock & Expiry",
            "Forecast vs Actual",
            "Triage Alerts",
        ):
            self.assertIn(tab_name, decoded)

        # Admin-only Run 6 AM Drafts Now button present; no retrain button
        self.assertIn("Run 6 AM Drafts Now", decoded)
        self.assertIn("/automation/run-now", body)
        self.assertNotIn("/admin/forecast/retrain", body)
        self.assertNotIn("Retrain", decoded)

    def test_populated_dashboard_preserves_query_params_and_renders_alerts(self):
        fva = {
            "disaster_id": 1,
            "target_date": "2026-12-14",
            "items": [
                {
                    "item_id": 1,
                    "item_code": "FW01",
                    "name": "Drinking water",
                    "unit": "litre",
                    "forecast_low": 300.0,
                    "forecast_median": 360.0,
                    "forecast_high": 420.0,
                    "actual_requested": 350,
                    "n_camps": 1,
                    "camps_by_source": {"qrf": 0, "baseline_fallback": 1},
                }
            ],
            "totals": {
                "forecast_low": 300.0,
                "forecast_median": 360.0,
                "forecast_high": 420.0,
                "actual_requested": 350,
                "n_open_camps": 1,
            },
            "model": {
                "is_synthetic_trained": True,
                "training_rows": {"synthetic": 1000, "real": 0},
                "has_real_data": False,
            },
        }
        with (
            patch.object(dashboard_router, "get_conn", side_effect=self._make_populated_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=fva),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: _ADMIN_USER if uid == 1 else None),
        ):
            resp = self._auth_client().get(
                "/dashboard?disaster_id=1&target_date=2026-12-14&include_standby=true&district=Alappuzha",
                headers={"Accept": "text/html"},
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.text
        decoded = html.unescape(body)

        self._assert_standby_checkbox_checked(body, expected_checked=True)
        # Other query params preserved as hidden inputs in the filter form
        self.assertIn('name="disaster_id" value="1"', body)
        self.assertIn('name="target_date" value="2026-12-14"', body)
        # Null/zero-safe camp fields & triage previews & forecast item render
        self.assertIn("Null Fields Camp", decoded)
        self.assertIn("Alappuzha Central Hub", decoded)
        self.assertIn("Unassigned", decoded)
        self.assertIn("Extra water tanker needed", decoded)
        self.assertIn("Solar Lantern", decoded)
        self.assertIn("Drinking water", decoded)
        self.assertIn("Synthetic rows: 1000", decoded)
        self.assertIn("drafts_created", body)


if __name__ == "__main__":
    unittest.main()
