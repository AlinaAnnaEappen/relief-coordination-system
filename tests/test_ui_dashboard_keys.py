"""
test_ui_dashboard_keys.py (Owner: Member A)
===========================================
HTML rendering tests for the new /dashboard payload keys wired into
``templates/admin_dashboard.html``:
  - active_disaster
  - kpis.donations (total + by_status)
  - top_priorities
  - shortages_summary (open_lines, unmet_qty_total, by_item)
  - hub_stock_summary

Uses mocked connections and direct template rendering; does not touch the DB.
"""

from datetime import datetime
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
    "target_date": "2026-12-22",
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


class TestAdminDashboardNewKeys(unittest.TestCase):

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

    def _make_populated_conn(self) -> _FakeDashConn:
        handlers = [
            ("SELECT name FROM districts", lambda _s, _p: [{"name": "Alappuzha"}, {"name": "Ernakulam"}]),
            (
                "FROM disasters",
                lambda _s, _p: [
                    {
                        "disaster_id": 1,
                        "name": "Kerala Monsoon Relief 2026",
                        "status": "active",
                        "started_at": datetime(2026, 12, 1, 6, 0, 0),
                    }
                ],
            ),
            (
                "AS open_camps",
                lambda _s, _p: [
                    {
                        "open_camps": 2,
                        "total_occupancy": 240,
                        "inactive_camps": 0,
                        "camps_needing_supply": 1,
                    }
                ],
            ),
            ("AS active_hubs", lambda _s, _p: [{"active_hubs": 1}]),
            (
                "FROM requests",
                lambda _s, _p: [
                    {"status": "pending", "is_draft": False, "cnt": 3, "anomaly_cnt": 0},
                ],
            ),
            (
                "FROM allocations a",
                lambda _s, _p: [
                    {"status": "delivered", "cnt": 4},
                ],
            ),
            ("FROM unlisted_item_requests", lambda _s, _p: [{"cnt": 0}]),
            (
                "FROM donations",
                lambda _s, _p: [
                    {"status": "pledged", "cnt": 2},
                    {"status": "offered", "cnt": 1},
                    {"status": "hub_assigned", "cnt": 3},
                    {"status": "received", "cnt": 5},
                    {"status": "expired", "cnt": 1},
                    {"status": "rejected", "cnt": 0},
                    {"status": "cancelled", "cnt": 2},
                ],
            ),
            (
                "FROM priority_scores AS ps",
                lambda _s, _p: [
                    {
                        "rank": 1,
                        "camp_id": 11,
                        "camp_name": "Kuttanad High Priority Camp",
                        "district": "Alappuzha",
                        "score": 87.456,
                        "run_id": 9,
                    },
                    {
                        "rank": 2,
                        "camp_id": 12,
                        "camp_name": "Chengannur Relief School",
                        "district": "Alappuzha",
                        "score": 64.2,
                        "run_id": 9,
                    },
                ],
            ),
            (
                "AS unmet_qty_total",
                lambda _s, _p: [{"open_lines": 7, "unmet_qty_total": 325}],
            ),
            (
                "AS camps_affected",
                lambda _s, _p: [
                    {
                        "item_id": 4,
                        "item_name": "Drinking Water 1L",
                        "unmet_qty": 200,
                        "camps_affected": 3,
                    },
                    {
                        "item_id": 8,
                        "item_name": "Blanket Thermal",
                        "unmet_qty": 125,
                        "camps_affected": 2,
                    },
                ],
            ),
            (
                "AS batches_expiring_48h",
                lambda _s, _p: [
                    {
                        "hub_id": 5,
                        "hub_name": "Ernakulam Logistics Hub",
                        "stock_lines": 18,
                        "stock_units": 940,
                        "batches_expiring_48h": 4,
                        "batches_expired": 2,
                        "active_transfers_in": 3,
                        "active_transfers_out": 1,
                    }
                ],
            ),
            (
                "FROM disaster_hubs dh",
                lambda _s, _p: [
                    {
                        "hub_id": 5,
                        "name": "Ernakulam Logistics Hub",
                        "district": "Ernakulam",
                        "latitude": 9.9312,
                        "longitude": 76.2673,
                        "status": "active",
                        "is_standby": False,
                    }
                ],
            ),
        ]
        return _FakeDashConn(handlers)

    def _make_empty_conn(self) -> _FakeDashConn:
        handlers = [
            ("SELECT name FROM districts", lambda _s, _p: [{"name": "Alappuzha"}]),
            (
                "FROM disasters",
                lambda _s, _p: [
                    {
                        "disaster_id": 1,
                        "name": "Kerala Monsoon Relief 2026",
                        "status": "active",
                        "started_at": datetime(2026, 12, 1, 6, 0, 0),
                    }
                ],
            ),
        ]
        return _FakeDashConn(handlers)

    def test_renders_all_new_keys_when_present(self):
        with (
            patch.object(dashboard_router, "get_conn", side_effect=self._make_populated_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=_EMPTY_FVA),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: _ADMIN_USER if uid == 1 else None),
        ):
            resp = self._auth_client().get("/dashboard", headers={"Accept": "text/html"})

        self.assertEqual(resp.status_code, 200)
        body = resp.text
        decoded = html.unescape(body)

        # active_disaster badge
        self.assertIn("Kerala Monsoon Relief 2026 (active)", decoded)

        # Donations KPI card (total = 14 and all statuses)
        don_match = re.search(r'<div id="kpi-donations-card".*?</div>\s*</div>', body, re.DOTALL)
        self.assertIsNotNone(don_match)
        card_html = body[body.index('id="kpi-donations-card"'):body.index('</section>', body.index('id="kpi-donations-card"'))]
        card_text = html.unescape(re.sub(r"<[^>]+>", " ", card_html))
        card_text_norm = " ".join(card_text.split())
        self.assertIn("Donations", card_text_norm)
        self.assertIn("14", card_text_norm)
        for expected in (
            "Received: 5",
            "Hub assigned: 3",
            "Pledged 2",
            "Offered 1",
            "Expired 1",
            "Rejected 0",
            "Cancelled 2",
        ):
            self.assertIn(expected, card_text_norm)

        # Tab 1: top_priorities + shortages_summary
        self.assertIn("Top Priority Camps", decoded)
        self.assertIn("Run #9", decoded)
        self.assertIn("Kuttanad High Priority Camp", decoded)
        self.assertIn("87.46", decoded)
        self.assertIn("Chengannur Relief School", decoded)
        self.assertIn("64.20", decoded)
        self.assertIn("325", decoded)
        self.assertIn("Drinking Water 1L", decoded)
        self.assertIn("Blanket Thermal", decoded)
        self.assertNotIn("ranked from the latest priority scores in the map payload", decoded)

        # Tab 2: hub_stock_summary (and stale note removed)
        self.assertIn("Ernakulam Logistics Hub", decoded)
        self.assertIn("940", decoded)
        self.assertIn("Expiring ≤ 48h", decoded)
        self.assertIn("Transfers In", decoded)
        self.assertIn("Transfers Out", decoded)
        self.assertNotIn("are not included in the", decoded)
        self.assertNotIn("hub_req", decoded)

        # Existing controls preserved
        self.assertIn("id=\"dashboard-map\"", body)
        self.assertIn("id=\"district-filter\"", body)
        self.assertIn("id=\"run-drafts-now-btn\"", body)
        standby_match = re.search(r'<input[^>]*id="include-standby-toggle"[^>]*>', body, re.DOTALL)
        self.assertIsNotNone(standby_match)
        self.assertNotRegex(standby_match.group(0), r"\bchecked\b")

    def test_renders_empty_states_when_new_keys_are_empty(self):
        with (
            patch.object(dashboard_router, "get_conn", side_effect=self._make_empty_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=_EMPTY_FVA),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: _ADMIN_USER if uid == 1 else None),
        ):
            resp = self._auth_client().get("/dashboard", headers={"Accept": "text/html"})

        self.assertEqual(resp.status_code, 200)
        body = resp.text
        decoded = html.unescape(body)

        self.assertIn('id="kpi-donations-card"', body)
        self.assertIn("No priority ranking data available yet for the current filter.", decoded)
        self.assertIn("No unmet item shortages for the current filter.", decoded)
        self.assertIn("No active hubs or stock/expiry data available for the current filter.", decoded)
        self.assertNotIn("are not included in the", decoded)

    def test_renders_cleanly_when_new_keys_are_absent_from_context(self):
        tpl = dashboard_router.templates.get_template("admin_dashboard.html")
        rendered = tpl.render(
            user=_ADMIN_USER,
            current_user=_ADMIN_USER,
            disaster={"disaster_id": 1, "name": "Legacy Disaster", "status": "active"},
            kpis={"open_camps": 0, "total_occupancy": 0, "camps_needing_supply": 0, "active_hubs": 0},
        )
        decoded = html.unescape(rendered)

        self.assertIn("Legacy Disaster (active)", decoded)
        self.assertIn('id="kpi-donations-card"', rendered)
        self.assertIn("No priority ranking data available yet for the current filter.", decoded)
        self.assertIn("No unmet item shortages for the current filter.", decoded)
        self.assertIn("No active hubs or stock/expiry data available for the current filter.", decoded)


if __name__ == "__main__":
    unittest.main()
