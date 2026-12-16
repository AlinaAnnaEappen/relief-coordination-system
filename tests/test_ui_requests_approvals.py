"""
test_ui_requests_approvals.py (Owner: Member A - Day 7)
======================================================
UI page-render, role visibility, anomaly prompt flow, savepoint safety,
and pagination tests for:
  - request_form.html (/requests/new, /requests, /requests/unlisted)
  - request_list.html (/requests)
  - request_detail.html (/requests/{id})
  - camp_allocations.html (/camps/{id}/allocations)
  - admin_approvals.html (/admin/approvals)
"""

from datetime import date, datetime
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from deps import make_session_payload, serializer
from main import app


class TestRequestsAndApprovalsUI(unittest.TestCase):
    """Mocked UI and RBAC tests for Day 7 request, camp supplies, and approval pages."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            1: {
                "user_id": 1,
                "username": "admin1",
                "full_name": "State Admin",
                "role": "admin",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": None,
            },
            2: {
                "user_id": 2,
                "username": "officer1",
                "full_name": "Officer Camp 1",
                "role": "camp_officer",
                "disaster_id": 1,
                "camp_id": 1,
                "hub_id": None,
                "district": "Alappuzha",
            },
            3: {
                "user_id": 3,
                "username": "officer2",
                "full_name": "Officer Camp 2",
                "role": "camp_officer",
                "disaster_id": 1,
                "camp_id": 2,
                "hub_id": None,
                "district": "Alappuzha",
            },
            4: {
                "user_id": 4,
                "username": "hub1",
                "full_name": "Hub Coordinator",
                "role": "hub_coordinator",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": 1,
                "district": "Alappuzha",
            },
            5: {
                "user_id": 5,
                "username": "donor1",
                "full_name": "Donor One",
                "role": "donor",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": "Alappuzha",
            },
        }
        self.cookies = {
            uid: serializer.dumps(make_session_payload(u))
            for uid, u in self.users.items()
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    def _sample_catalog(self):
        return [
            {
                "item_id": 1,
                "item_code": "FW01",
                "name": "Drinking water",
                "group_code": "FW",
                "group_kind": "core",
                "unit": "litre",
                "item_type": "Consumable",
                "perishable": "No",
                "requires_approval": "No",
                "emergency_eligible": True,
                "notes": "",
            },
            {
                "item_id": 2,
                "item_code": "MF01",
                "name": "First-aid kit",
                "group_code": "MF",
                "group_kind": "core",
                "unit": "kit",
                "item_type": "Durable",
                "perishable": "No",
                "requires_approval": "Yes",
                "emergency_eligible": False,
                "notes": "Requires approval",
            },
        ]

    def test_request_form_renders_tabs_emergency_prefill_and_restores_quantities_on_422(self):
        mock_conn, mock_cur = self._mock_conn()
        client = TestClient(app)
        with (
            patch("routers.requests_router.get_conn", return_value=mock_conn),
            patch("routers.requests_router.get_catalog_items", return_value=self._sample_catalog()),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Officer with ?emergency=1 sees pre-checked escalated checkbox and both tabs
            mock_cur.fetchone.return_value = {
                "camp_id": 1,
                "name": "St. Mary HSS",
                "district": "Alappuzha",
                "status": "open",
            }
            client.cookies.set("session_user", self.cookies[2])
            resp = client.get("/requests/new?emergency=1")
            self.assertEqual(resp.status_code, 200)
            html = resp.text
            self.assertIn("Catalog Request (14 Groups)", html)
            self.assertIn("Request Unlisted Item", html)
            self.assertIn("/static/request_anomaly.js", html)
            self.assertIn("anomaly-prompt-modal", html)
            self.assertIn("Submit anyway with reason", html)
            self.assertRegex(html, r'id="escalated"[^>]*checked')
            # Officer does not get admin camp selector
            self.assertNotIn('id="unlisted-camp-id"', html)

            # Admin gets open camp selector in both tabs
            mock_cur.fetchall.return_value = [
                {"camp_id": 1, "name": "St. Mary HSS", "district": "Alappuzha", "status": "open"}
            ]
            client.cookies.set("session_user", self.cookies[1])
            adm_resp = client.get("/requests/new")
            self.assertEqual(adm_resp.status_code, 200)
            self.assertIn('<select id="camp_id" name="camp_id"', adm_resp.text)
            self.assertIn('id="unlisted-camp-id"', adm_resp.text)

    @patch("routers.requests_router.forecast_camp_item")
    @patch("routers.requests_router.get_catalog_items")
    @patch("routers.requests_router.get_conn")
    def test_anomaly_prompt_flow_and_quantity_restoration(self, mock_get_conn, mock_catalog, mock_forecast):
        mock_conn, mock_cur = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_catalog.return_value = self._sample_catalog()
        mock_forecast.return_value = {
            "low": 100.0,
            "median": 150.0,
            "high": 220.0,
            "source": "qrf",
            "interval_available": True,
        }

        # Verify isolated JS detector file exists and contains the exact detector symbol
        js_path = Path(PROJECT_ROOT) / "static" / "request_anomaly.js"
        js_src = js_path.read_text(encoding="utf-8")
        self.assertIn("function detectAnomalyPrompt(errors)", js_src)
        self.assertIn("outside the expected daily range", js_src)

        client = TestClient(app)
        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)):
            client.cookies.set("session_user", self.cookies[2])

            # 1. JSON submission out of range without reason -> 422 prompt matching JS detector
            mock_cur.fetchone.side_effect = [
                {"camp_id": 1, "name": "St. Mary HSS", "district": "Alappuzha", "status": "open", "n_updates": 5},
            ]
            mock_cur.fetchall.side_effect = [
                [],
                [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
            ]
            r_json_prompt = client.post(
                "/requests",
                json={"camp_id": 1, "items": [{"item_id": 1, "qty": 900}]},
            )
            self.assertEqual(r_json_prompt.status_code, 422)
            errs = r_json_prompt.json()["errors"]
            self.assertEqual(len(errs), 1)
            self.assertIn("outside the expected daily range", errs[0].lower())

            # 2. Resubmit JSON with anomaly_reason -> 201 Created, never blocked
            mock_cur.fetchone.side_effect = [
                {"camp_id": 1, "name": "St. Mary HSS", "district": "Alappuzha", "status": "open", "n_updates": 5},
                {
                    "request_id": 55,
                    "disaster_id": 1,
                    "camp_id": 1,
                    "submitted_by": 2,
                    "status": "pending",
                    "escalated": False,
                    "emergency_override_approved": False,
                    "is_anomaly": True,
                    "anomaly_reason": "Extra evacuees arrived",
                    "comment": None,
                    "created_at": "2026-12-16T09:00:00",
                },
            ]
            mock_cur.fetchall.side_effect = [
                [],
                [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
            ]
            r_json_ok = client.post(
                "/requests",
                json={"camp_id": 1, "anomaly_reason": "Extra evacuees arrived", "anomaly_ack": True, "items": [{"item_id": 1, "qty": 900}]},
            )
            self.assertEqual(r_json_ok.status_code, 201)
            self.assertTrue(r_json_ok.json()["is_anomaly"])
            self.assertEqual(r_json_ok.json()["anomaly_reason"], "Extra evacuees arrived")

            # 3. HTML 422 re-render restores entered qty_1="900"
            mock_cur.fetchone.side_effect = [
                {"camp_id": 1, "name": "St. Mary HSS", "district": "Alappuzha", "status": "open", "n_updates": 5},
                {"camp_id": 1, "name": "St. Mary HSS", "district": "Alappuzha", "status": "open"},
            ]
            mock_cur.fetchall.side_effect = [
                [],
                [{"item_id": 1, "item_code": "FW01", "name": "Drinking water", "unit": "litre", "requires_approval": "No"}],
            ]
            r_html_prompt = client.post(
                "/requests",
                data={"camp_id": "1", "qty_1": "900"},
                headers={"Accept": "text/html"},
                follow_redirects=False,
            )
            self.assertEqual(r_html_prompt.status_code, 422)
            self.assertIn('id="qty_1"', r_html_prompt.text)
            self.assertIn('value="900"', r_html_prompt.text)

    def test_request_list_renders_role_visibility_tabs_confirm_draft_and_pagination(self):
        mock_conn, mock_cur = self._mock_conn()
        draft_own = {
            "request_id": 10,
            "disaster_id": 1,
            "camp_id": 1,
            "camp_name": "St. Mary HSS",
            "district": "Alappuzha",
            "status": "pending",
            "escalated": False,
            "is_draft": True,
            "auto_generated": True,
            "is_anomaly": False,
            "total_items": 2,
            "total_qty_requested": 100,
            "total_qty_allocated": 0,
            "created_at": datetime(2026, 12, 16, 6, 0),
        }
        cancelled_draft = {**draft_own, "request_id": 11, "status": "cancelled"}

        client = TestClient(app)
        with (
            patch("routers.requests_router.get_conn", return_value=mock_conn),
            patch("routers.requests_router._load_districts_for_html", return_value=["Alappuzha", "Ernakulam"]),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Admin sees camp_id filter, server status tabs, quick-view "this page only" labels, Confirm Draft on open draft
            mock_cur.fetchone.side_effect = [{"total_count": 52}, {"total_count": 52}]
            mock_cur.fetchall.side_effect = [[draft_own, cancelled_draft], [draft_own]]
            client.cookies.set("session_user", self.cookies[1])
            adm_html = client.get("/requests?page=1&per_page=50")
            self.assertEqual(adm_html.status_code, 200)
            self.assertIn('name="camp_id"', adm_html.text)
            self.assertIn("Auto-Draft (this page only)", adm_html.text)
            self.assertIn("Emergency (this page only)", adm_html.text)
            self.assertIn("Confirm Draft", adm_html.text)
            self.assertIn("Page <strong>1</strong> of <strong>2</strong>", adm_html.text)
            self.assertIn("52 total", adm_html.text)

            adm_json = client.get("/requests?format=json&page=1&per_page=100")
            self.assertEqual(adm_json.status_code, 200)
            body = adm_json.json()
            self.assertEqual(body["total_count"], 52)
            self.assertEqual(body["total_pages"], 2)
            self.assertEqual(body["page"], 1)
            self.assertEqual(body["per_page"], 50)

            # Officer does NOT see admin camp_id filter, and Confirm Draft only shows for non-cancelled draft
            mock_cur.fetchone.side_effect = [{"total_count": 1}]
            mock_cur.fetchall.side_effect = [[cancelled_draft]]
            client.cookies.set("session_user", self.cookies[2])
            off_html = client.get("/requests")
            self.assertEqual(off_html.status_code, 200)
            self.assertNotIn('name="camp_id"', off_html.text)
            self.assertNotIn('data-action="confirm-draft"', off_html.text)

    def test_request_detail_renders_items_progress_and_anomaly_info(self):
        mock_conn, mock_cur = self._mock_conn()
        req_row = {
            "request_id": 77,
            "disaster_id": 1,
            "camp_id": 1,
            "camp_name": "St. Mary HSS",
            "district": "Alappuzha",
            "camp_status": "open",
            "submitted_by": 2,
            "submitted_by_name": "Officer Camp 1",
            "status": "partially_allocated",
            "escalated": True,
            "emergency_override_approved": False,
            "comment": "Flooded ward intake",
            "created_at": datetime(2026, 12, 16, 7, 30),
        }
        items_rows = [
            {
                "request_item_id": 10,
                "request_id": 77,
                "item_id": 1,
                "item_code": "FW01",
                "item_name": "Drinking water",
                "unit": "litre",
                "group_code": "FW",
                "emergency_eligible": True,
                "approval_status": "approved",
                "qty_requested": 200,
                "qty_allocated": 100,
                "qty_pending": 100,
            }
        ]
        extras_row = {
            "is_anomaly": True,
            "anomaly_reason": "Boat evacuees arrived overnight",
            "is_draft": True,
            "auto_generated": True,
        }
        mock_cur.fetchone.side_effect = [req_row, extras_row]
        mock_cur.fetchall.side_effect = [items_rows]

        client = TestClient(app)
        client.cookies.set("session_user", self.cookies[2])
        with (
            patch("routers.requests_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            resp = client.get("/requests/77")
            self.assertEqual(resp.status_code, 200)
            html = resp.text
            self.assertIn("Request #77", html)
            self.assertIn("Forecast Anomaly Flagged", html)
            self.assertIn("Boat evacuees arrived overnight", html)
            self.assertIn("100 / 200 units (50%)", html)
            self.assertIn("Confirm Draft", html)

    def test_camp_allocations_open_status_and_role_scoped_direct_donation_confirm(self):
        mock_conn, mock_cur = self._mock_conn()
        camp_row = {
            "camp_id": 1,
            "name": "St. Mary HSS",
            "district": "Alappuzha",
            "status": "open",
            "last_supply_at": None,
        }
        allocs = [
            {
                "allocation_id": 31,
                "run_id": 5,
                "camp_id": 1,
                "hub_id": 1,
                "item_id": 1,
                "request_item_id": 10,
                "qty": 50,
                "allocation_status": "dispatched",
                "allocated_at": datetime(2026, 12, 16, 8, 0),
                "item_code": "FW01",
                "item_name": "Drinking water",
                "group_code": "FW",
                "unit": "litre",
                "emergency_eligible": True,
                "hub_name": "Civil Station Hub",
                "hub_district": "Alappuzha",
                "request_id": 77,
                "request_status": "partially_allocated",
            }
        ]
        direct_donations = [
            {
                "donation_id": 91,
                "status": "pledged",
                "created_at": datetime(2026, 12, 16, 8, 15),
                "expires_at": datetime(2026, 12, 17, 8, 15),
                "donor_name": "Donor One",
                "qty": 20,
                "expiry_date": date(2026, 12, 25),
                "item_code": "FW02",
                "item_name": "Rice",
                "unit": "kg",
            }
        ]

        client = TestClient(app)
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Owning camp_officer sees Open badge, allocations, and Confirm Direct Donation Received
            mock_cur.fetchone.side_effect = [camp_row]
            mock_cur.fetchall.side_effect = [allocs, direct_donations]
            client.cookies.set("session_user", self.cookies[2])
            off_resp = client.get("/camps/1/allocations")
            self.assertEqual(off_resp.status_code, 200)
            self.assertIn(">Open<", off_resp.text.replace("\n", "").replace(" ", ""))
            self.assertIn("Confirm Direct Donation Received", off_resp.text)
            self.assertNotIn("/camps/qr-scan", off_resp.text)

            # Hub coordinator can read, but must NOT see Confirm Direct Donation Received (would 403)
            mock_cur.fetchone.side_effect = [camp_row]
            mock_cur.fetchall.side_effect = [allocs, direct_donations]
            client.cookies.set("session_user", self.cookies[4])
            hub_resp = client.get("/camps/1/allocations")
            self.assertEqual(hub_resp.status_code, 200)
            self.assertNotIn('class="confirm-donation-btn', hub_resp.text)

    def test_admin_approvals_rbac_3_tabs_pagination_and_savepoint_logging(self):
        mock_conn, mock_cur = self._mock_conn()
        client = TestClient(app)
        with (
            patch("routers.approvals_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Non-admin roles get 403 on /admin/approvals
            for uid in (2, 4, 5):  # camp_officer, hub_coordinator, donor
                client.cookies.set("session_user", self.cookies[uid])
                r_forbidden = client.get("/admin/approvals?format=json")
                self.assertEqual(r_forbidden.status_code, 403)

            # Admin renders all 3 tabs (items, overrides, unlisted) and Approvals link in base.html
            client.cookies.set("session_user", self.cookies[1])
            disaster_row = {"disaster_id": 1, "name": "Kerala Floods", "disaster_type": "flood", "status": "active"}

            # Tab 1: items
            mock_cur.fetchone.side_effect = [disaster_row, {"total_count": 2}, {"total_count": 1}, {"total_count": 1}]
            mock_cur.fetchall.side_effect = [[
                {
                    "request_item_id": 15,
                    "request_id": 77,
                    "item_id": 2,
                    "qty_requested": 10,
                    "approval_status": "pending_approval",
                    "item_code": "MF01",
                    "item_name": "First-aid kit",
                    "unit": "kit",
                    "group_code": "MF",
                    "camp_id": 1,
                    "escalated": False,
                    "is_anomaly": True,
                    "anomaly_reason": "High need",
                    "comment": None,
                    "created_at": datetime(2026, 12, 16, 8, 0),
                    "camp_name": "St. Mary HSS",
                    "district": "Alappuzha",
                }
            ]]
            r_items = client.get("/admin/approvals?tab=items")
            self.assertEqual(r_items.status_code, 200)
            self.assertIn('/admin/approvals', r_items.text)
            self.assertIn("Approve Item", r_items.text)
            self.assertIn("Anomaly", r_items.text)
            self.assertNotIn("built-in method", r_items.text)
            self.assertIn(">2<", r_items.text.replace("\n", "").replace(" ", ""))

            # Tab 2: overrides
            mock_cur.fetchone.side_effect = [disaster_row, {"total_count": 2}, {"total_count": 1}, {"total_count": 1}]
            mock_cur.fetchall.side_effect = [[
                {
                    "request_id": 88,
                    "camp_id": 1,
                    "status": "pending",
                    "escalated": True,
                    "emergency_override_approved": False,
                    "is_anomaly": True,
                    "anomaly_reason": "Road washed out",
                    "comment": None,
                    "created_at": datetime(2026, 12, 16, 8, 10),
                    "camp_name": "St. Mary HSS",
                    "district": "Alappuzha",
                    "total_items": 3,
                    "total_qty_requested": 120,
                }
            ]]
            r_ovr = client.get("/admin/approvals?tab=overrides")
            self.assertEqual(r_ovr.status_code, 200)
            self.assertIn("Approve Override", r_ovr.text)

            # Tab 3: unlisted + JSON pagination keys (per_page capped at 50)
            mock_cur.fetchone.side_effect = [disaster_row, {"total_count": 2}, {"total_count": 1}, {"total_count": 55}]
            mock_cur.fetchall.side_effect = [[
                {
                    "unlisted_id": 44,
                    "disaster_id": 1,
                    "camp_id": 1,
                    "item_name": "Pediatric Nebulizer",
                    "unit": "piece",
                    "qty": 5,
                    "reason": "Clinic intake",
                    "status": "pending",
                    "created_at": datetime(2026, 12, 16, 8, 20),
                    "camp_name": "St. Mary HSS",
                    "district": "Alappuzha",
                    "requested_by_name": "Officer Camp 1",
                }
            ]]
            r_unlisted_json = client.get("/admin/approvals?tab=unlisted&format=json&page=1&per_page=200")
            self.assertEqual(r_unlisted_json.status_code, 200)
            jbody = r_unlisted_json.json()
            for k in ("total_count", "total_pages", "page", "per_page"):
                self.assertIn(k, jbody)
            self.assertEqual(jbody["total_count"], 55)
            self.assertEqual(jbody["total_pages"], 2)
            self.assertEqual(jbody["page"], 1)
            self.assertEqual(jbody["per_page"], 50)

            # Savepoint rollback + warning log check when one approvals query fails
            from routers.approvals_router import _run_savepoint_query

            sp_cur = MagicMock()
            sql_log = []

            def _sp_exec(sql, params=None):
                sql_log.append(sql)
                if "SELECT COUNT" in sql:
                    raise RuntimeError("simulated count error")

            sp_cur.execute.side_effect = _sp_exec
            with self.assertLogs("routers.approvals_router", level="WARNING") as cm:
                res = _run_savepoint_query(
                    sp_cur,
                    "sp_test",
                    "count_items",
                    1,
                    lambda: sp_cur.execute("SELECT COUNT(*) FROM request_items;"),
                    0,
                )
            self.assertEqual(res, 0)
            self.assertTrue(any("SAVEPOINT sp_test" in s for s in sql_log))
            self.assertTrue(any("ROLLBACK TO SAVEPOINT sp_test" in s for s in sql_log))
            self.assertIn("count_items", "\n".join(cm.output))


if __name__ == "__main__":
    unittest.main()
