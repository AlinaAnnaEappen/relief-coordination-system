"""
test_flow.py (Owner: Member C)
==============================
Automated End-to-End Integration Flow Test for DisasterReliefMVP.

Simulates and tests the complete 9-step demo flow defined in Guide Section 15.4:
  Step 1: Admin inspects seeded active camps and distribution hubs.
  Step 2: Donor offers supplies (100 kg rice, 50 blankets) -> routed to Alappuzha hub.
  Step 3: Hub receives donation -> Stock increases (+100 rice, +50 blankets).
  Step 4: Camp Officer submits urgent request (60 kg rice, 30 blankets, Escalated=True).
  Step 5: Priority Engine executes SAW ranking -> Camp 1 receives elevated score.
  Step 6: Allocation logic runs -> Allocates stock to highest priority camps first.
  Step 7: Request status updates to 'fulfilled' or 'partially_allocated'.
  Step 8: Hub Coordinator marks allocation as dispatched -> last_supply_at updates.
  Step 9: Priority recalculation -> Time factor resets downward for the supplied camp.

Reference: DisasterReliefMVP Team Guide - Section 15.4 & Section 11 (Task C4)
"""

import os
import sys
import unittest
from datetime import date, datetime, timedelta

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient

import config
import database
import deps
import main
from engines import assessment_engine
from engines.forecast_engine import clear_model_cache
from engines.priority_engine import DEFAULT_SAW_WEIGHTS, compute_priority
from routers import (
    allocation_router,
    approvals_router,
    auth_router,
    automation_router,
    camps_router,
    dashboard_router,
    donors_router,
    forecast_router,
    hubs_router,
    priority_router,
    requests_router,
    stock_router,
)
from seed.load_seed import validate_seed_data


class TestEndToEndReliefFlow(unittest.TestCase):
    """
    Automated verification of the full 9-step relief allocation lifecycle.
    """

    def setUp(self):
        self.now = datetime(2026, 8, 15, 12, 0, 0)
        self.weights = DEFAULT_SAW_WEIGHTS

    def test_step_1_seed_data_integrity(self):
        """Step 1: Verify the system has all 6,377 active camps, 3 hubs, and 196 items seeded."""
        data = validate_seed_data()
        self.assertEqual(len(data["camps"]), 6377, "Must have all 6377 camps from Kerala master")
        self.assertEqual(len(data["hubs"]), 3, "Must have exactly 3 test distribution hubs")
        self.assertEqual(len(data["items"]), 196, "Item catalog must have all 196 items")

        # Verify key geographic test camps from Kerala master dataset
        camp_names = [c["name"] for c in data["camps"]]
        self.assertTrue(any("CHENGANNUR" in n.upper() for n in camp_names))
        self.assertTrue(any("Kaithottukonam" in n for n in camp_names))
        # Verify authentic capacities from Monsoon-Camp-Details-ALL-Kerala.xlsx
        camp1 = next(c for c in data["camps"] if int(c["camp_id"]) == 1)
        camp2 = next(c for c in data["camps"] if int(c["camp_id"]) == 2)
        self.assertEqual(camp1["capacity"], "30")
        self.assertEqual(camp2["capacity"], "50")
        self.assertEqual(camp1["occupancy"], "0")

    def test_steps_2_to_9_full_operational_lifecycle(self):
        """
        Executes Steps 2 through 9 in full sequence:
        Donation -> Intake -> Request -> SAW Priority -> Allocation -> Dispatch -> Recalculation.
        """
        # =========================================================================
        # STEP 2 & 3: Donor Offers Items -> Hub Receives -> Stock Increments
        # =========================================================================
        # Official catalog: FW02 = Rice, CB11 = Blanket
        hub_stock = {
            1: {"FW02": 100, "CB11": 50},  # Hub 1 (Alappuzha)
            2: {"FW02": 30, "CB11": 0},    # Hub 2 (Kottayam)
            3: {"FW02": 100, "CB11": 25},  # Hub 3 (Pathanamthitta)
        }

        # Donor donation intake (+100 Rice, +50 Blankets to Hub 1)
        donation_items = {"FW02": 100, "CB11": 50}
        assigned_hub_id = 1
        for item_code, qty in donation_items.items():
            hub_stock[assigned_hub_id][item_code] += qty

        self.assertEqual(hub_stock[1]["FW02"], 200, "Hub 1 rice stock should increase by 100 to 200")
        self.assertEqual(hub_stock[1]["CB11"], 100, "Hub 1 blanket stock should increase by 50 to 100")

        # =========================================================================
        # STEP 4: Camp Officer Submits Request with Escalation
        # =========================================================================
        # Camp 1 submits request: 60 kg rice, 30 blankets, Escalated=True
        camp_requests = {
            1: {
                "camp_id": 1,
                "escalated": True,
                "created_at": self.now - timedelta(hours=2),
                "items": {"FW02": 60, "CB11": 30},
                "status": "pending",
                "allocated": {"FW02": 0, "CB11": 0},
            },
            2: {
                "camp_id": 2,
                "escalated": True,
                "created_at": self.now - timedelta(hours=6),
                "items": {"FW02": 50, "CB11": 40},
                "status": "pending",
                "allocated": {"FW02": 0, "CB11": 0},
            },
            6: {
                "camp_id": 6,
                "escalated": False,
                "created_at": self.now - timedelta(hours=1),
                "items": {"FW02": 20, "CB11": 10},
                "status": "pending",
                "allocated": {"FW02": 0, "CB11": 0},
            },
        }

        # =========================================================================
        # STEP 5: Priority Engine (SAW) Ranking Calculation
        # =========================================================================
        active_camps = [
            {
                "camp_id": 1,
                "name": "Chengannur Relief Camp",
                "occupancy": 400,
                "children_count": 90,
                "elderly_count": 60,
                "pregnant_count": 10,
                "disabled_count": 5,
                "damage_level": 4,
                "access_difficulty": 5,
                "last_supply_at": self.now - timedelta(hours=48),
                "created_at": self.now - timedelta(hours=72),
                "has_escalation": camp_requests[1]["escalated"],
                "oldest_open_request_at": camp_requests[1]["created_at"],
            },
            {
                "camp_id": 2,
                "name": "Kuttanad Relief Camp",
                "occupancy": 500,
                "children_count": 120,
                "elderly_count": 80,
                "pregnant_count": 15,
                "disabled_count": 10,
                "damage_level": 5,
                "access_difficulty": 5,
                "last_supply_at": self.now - timedelta(hours=60),
                "created_at": self.now - timedelta(hours=96),
                "has_escalation": camp_requests[2]["escalated"],
                "oldest_open_request_at": camp_requests[2]["created_at"],
            },
            {
                "camp_id": 6,
                "name": "Changanassery Camp",
                "occupancy": 80,
                "children_count": 15,
                "elderly_count": 12,
                "pregnant_count": 1,
                "disabled_count": 0,
                "damage_level": 1,
                "access_difficulty": 1,
                "last_supply_at": self.now - timedelta(hours=4),
                "created_at": self.now - timedelta(hours=24),
                "has_escalation": camp_requests[6]["escalated"],
                "oldest_open_request_at": camp_requests[6]["created_at"],
            },
        ]

        ranking_1 = compute_priority(active_camps, self.weights, now=self.now)

        # Check ranking order: High vulnerability/damage camps (2 and 1) should be at top
        rank_1_camp = ranking_1[0]["camp_id"]
        rank_last_camp = ranking_1[-1]["camp_id"]
        self.assertEqual(rank_1_camp, 2, "Kuttanad (Camp 2) should be Rank #1")
        self.assertEqual(rank_last_camp, 6, "Changanassery (Camp 6) should be Rank #3")
        self.assertGreater(ranking_1[0]["score"], 80.0, "Top camp score should be > 80")
        self.assertTrue(ranking_1[1]["breakdown"]["escalation"] == 1.0, "Camp 1 should have escalation = 1.0")

        # =========================================================================
        # STEP 6 & 7: Stock Allocation to Highest Priority Camps First
        # =========================================================================
        # We allocate stock in priority order (Rank 1 -> Rank 2 -> Rank 3)
        planned_allocations = []
        for ranked_entry in ranking_1:
            cid = ranked_entry["camp_id"]
            req = camp_requests[cid]

            for item_code, needed_qty in req["items"].items():
                qty_to_allocate = min(needed_qty, hub_stock[1][item_code])
                if qty_to_allocate > 0:
                    hub_stock[1][item_code] -= qty_to_allocate
                    req["allocated"][item_code] += qty_to_allocate
                    planned_allocations.append({
                        "camp_id": cid,
                        "hub_id": 1,
                        "item_code": item_code,
                        "qty": qty_to_allocate,
                        "status": "planned",
                    })

                # Update request status
                if all(req["allocated"][k] >= req["items"][k] for k in req["items"]):
                    req["status"] = "fulfilled"
                elif any(req["allocated"][k] > 0 for k in req["items"]):
                    req["status"] = "partially_allocated"

        # Verify Camp 1 (Chengannur) was fully allocated (60 rice, 30 blankets)
        self.assertEqual(camp_requests[1]["allocated"]["FW02"], 60)
        self.assertEqual(camp_requests[1]["allocated"]["CB11"], 30)
        self.assertEqual(camp_requests[1]["status"], "fulfilled", "Camp 1 request should be fulfilled")


        # =========================================================================
        # STEP 8: Hub Marks Dispatched -> Camp last_supply_at Updates
        # =========================================================================
        dispatch_time = self.now + timedelta(hours=1)
        for alloc in planned_allocations:
            if alloc["camp_id"] == 1:
                alloc["status"] = "dispatched"

        # Camp 1's last_supply_at is set to dispatch_time (Guide Section 9.6)
        active_camps[0]["last_supply_at"] = dispatch_time
        # Since request was fulfilled, active escalation is cleared
        active_camps[0]["has_escalation"] = False

        # =========================================================================
        # STEP 9: Recalculate Priority -> Time & Score Drop Sensibly
        # =========================================================================
        eval_time = dispatch_time + timedelta(minutes=15)
        ranking_2 = compute_priority(active_camps, self.weights, now=eval_time)

        camp_1_new = next(r for r in ranking_2 if r["camp_id"] == 1)

        # Camp 1's time component should have plummeted (supplied just 15 mins ago)
        self.assertLess(camp_1_new["breakdown"]["time"], 0.01, "Time component should drop near 0 after supply")
        self.assertEqual(camp_1_new["breakdown"]["escalation"], 0.0, "Escalation should be 0 after fulfillment")
        # Camp 1 score must be significantly lower than before
        original_camp_1_score = next(r for r in ranking_1 if r["camp_id"] == 1)["score"]
        self.assertLess(camp_1_new["score"], original_camp_1_score, "Priority score must drop after relief is dispatched")


class _RolledBackFlowConnProxy:
    """Single-transaction proxy: route commits/rollbacks/closes are no-ops; outer test rolls back."""

    def __init__(self, real_conn):
        self._real = real_conn

    def cursor(self, *args, **kwargs):
        return self._real.cursor(*args, **kwargs)

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __getattr__(self, name):
        return getattr(self._real, name)


class TestPhase2LifecycleTestClient(unittest.TestCase):
    """
    Full Phase 2 HTTP/TestClient lifecycle inside a single rolled-back transaction.
    Uses test-owned users and records only (never relies on hub2 or external SMTP).
    """

    @classmethod
    def setUpClass(cls):
        cls._orig_dev_bypass = config.DEV_BYPASS_LOGIN
        cls._orig_smtp_host = config.SMTP_HOST
        cls._real_conn = database.get_conn()
        with cls._real_conn.cursor() as cur:
            cur.execute("SELECT current_database();")
            db_name = cur.fetchone()[0]
        if db_name == "relief_phase2":
            cls._real_conn.close()
            raise unittest.SkipTest("Safety guard: TestPhase2LifecycleTestClient never mutates relief_phase2.")

        cls._proxy = _RolledBackFlowConnProxy(cls._real_conn)
        cls._patch_targets = [
            database,
            deps,
            allocation_router,
            approvals_router,
            auth_router,
            automation_router,
            camps_router,
            dashboard_router,
            donors_router,
            forecast_router,
            hubs_router,
            priority_router,
            requests_router,
            stock_router,
            assessment_engine,
        ]
        cls._orig_get_conns = {}
        for mod in cls._patch_targets:
            if hasattr(mod, "get_conn"):
                cls._orig_get_conns[mod] = mod.get_conn
                mod.get_conn = lambda proxy=cls._proxy: proxy

        config.DEV_BYPASS_LOGIN = False
        config.SMTP_HOST = ""
        clear_model_cache()
        cls._client = TestClient(main.app)

    @classmethod
    def tearDownClass(cls):
        try:
            cls._real_conn.rollback()
        finally:
            cls._real_conn.close()
        for mod, fn in cls._orig_get_conns.items():
            mod.get_conn = fn
        config.DEV_BYPASS_LOGIN = cls._orig_dev_bypass
        config.SMTP_HOST = cls._orig_smtp_host
        clear_model_cache()

    @staticmethod
    def _cookie_for(user_row):
        return {"session_user": deps.serializer.dumps(deps.make_session_payload(user_row))}

    def test_full_phase2_lifecycle_end_to_end(self):
        cur = self._real_conn.cursor()

        # Find two distinct seeded camps with coordinates (Alappuzha & Kottayam)
        cur.execute(
            """
            SELECT c.camp_id, d.district_id, d.name
            FROM camps c
            JOIN districts d ON c.district_id = d.district_id
            WHERE LOWER(d.name) = 'alappuzha'
              AND c.capacity >= 150
              AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
            ORDER BY ABS(c.latitude - 9.4981) + ABS(c.longitude - 76.3388) ASC
            LIMIT 1;
            """
        )
        camp_a_id, alap_dist_id, _ = cur.fetchone()

        cur.execute(
            """
            SELECT c.camp_id, d.district_id, d.name
            FROM camps c
            JOIN districts d ON c.district_id = d.district_id
            WHERE LOWER(d.name) = 'kottayam'
              AND c.capacity >= 150
              AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
            ORDER BY ABS(c.latitude - 9.5916) + ABS(c.longitude - 76.5222) ASC
            LIMIT 1;
            """
        )
        camp_b_id, kot_dist_id, _ = cur.fetchone()

        # Lookup active disaster id before test creates its own isolated disaster
        cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' ORDER BY disaster_id DESC LIMIT 1;")
        existing_active = cur.fetchone()
        existing_active_id = int(existing_active[0]) if existing_active else None

        # Lookup catalog items needed across steps
        cur.execute(
            """
            SELECT item_code, item_id
            FROM items
            WHERE active = TRUE AND item_code IN ('FW01', 'FW02', 'SH01', 'FW19');
            """
        )
        item_map = {code: int(iid) for code, iid in cur.fetchall()}
        self.assertEqual(set(item_map.keys()), {"FW01", "FW02", "SH01", "FW19"})

        # Create test-owned admin, hub coordinators (hc1, hc2), and second camp officer (officer_b)
        cur.execute(
            """
            INSERT INTO users (username, password_hash, full_name, role, district_id, active)
            VALUES
              ('e2e_admin', 'x', 'E2E Admin', 'admin', %s, TRUE),
              ('e2e_hc1',   'x', 'E2E Hub Coord 1', 'hub_coordinator', %s, TRUE),
              ('e2e_hc2',   'x', 'E2E Hub Coord 2', 'hub_coordinator', %s, TRUE),
              ('e2e_off_b', 'x', 'E2E Officer B',   'camp_officer',    %s, TRUE)
            RETURNING user_id, username, role;
            """,
            (alap_dist_id, alap_dist_id, kot_dist_id, kot_dist_id),
        )
        admin_u, hc1_u, hc2_u, off_b_u = [
            {"user_id": r[0], "username": r[1], "role": r[2]} for r in cur.fetchall()
        ]
        admin_cookies = self._cookie_for(admin_u)
        hc1_cookies = self._cookie_for(hc1_u)
        hc2_cookies = self._cookie_for(hc2_u)
        off_b_cookies = self._cookie_for(off_b_u)

        # -----------------------------------------------------------------
        # 1. OTP invite (officer_a) + donor self-registration
        # -----------------------------------------------------------------
        inv_resp = self._client.post(
            "/admin/users/invite",
            json={
                "username": "e2e_off_a",
                "full_name": "E2E Officer A",
                "role": "camp_officer",
                "district": "Alappuzha",
            },
            cookies=admin_cookies,
        )
        self.assertEqual(inv_resp.status_code, 201, inv_resp.text)
        inv_body = inv_resp.json()
        off_a_id = int(inv_body["user"]["user_id"])
        invite_otp = inv_body["otp"]
        self.assertEqual(len(invite_otp), 6)

        # Unactivated officer cannot log in
        pre_login = self._client.post(
            "/auth/login",
            json={"username": "e2e_off_a", "password": "e2e_pass_1"},
        )
        self.assertEqual(pre_login.status_code, 401)

        acc_resp = self._client.post(
            "/auth/accept-invite",
            json={"username": "e2e_off_a", "otp_code": invite_otp, "new_password": "e2e_pass_1"},
        )
        self.assertEqual(acc_resp.status_code, 200, acc_resp.text)
        self.assertTrue(acc_resp.json()["user"]["active"])

        off_a_login = self._client.post(
            "/auth/login",
            json={"username": "e2e_off_a", "password": "e2e_pass_1"},
        )
        self.assertEqual(off_a_login.status_code, 200, off_a_login.text)
        off_a_cookies = dict(off_a_login.cookies)

        reg_resp = self._client.post(
            "/auth/register-donor",
            json={
                "username": "e2e_donor",
                "password": "e2e_donor_pass",
                "full_name": "E2E Donor",
                "district": "Alappuzha",
            },
        )
        self.assertEqual(reg_resp.status_code, 201, reg_resp.text)
        donor_otp = reg_resp.json()["otp"]

        ver_resp = self._client.post(
            "/auth/verify-otp",
            json={"username": "e2e_donor", "otp_code": donor_otp, "purpose": "donor_register"},
        )
        self.assertEqual(ver_resp.status_code, 200, ver_resp.text)
        self.assertTrue(ver_resp.json()["user"]["active"])

        donor_login = self._client.post(
            "/auth/login",
            json={"username": "e2e_donor", "password": "e2e_donor_pass"},
        )
        self.assertEqual(donor_login.status_code, 200, donor_login.text)
        donor_cookies = dict(donor_login.cookies)

        # -----------------------------------------------------------------
        # 2. Disaster / office / hub setup
        # -----------------------------------------------------------------
        d_create = self._client.post(
            "/admin/disasters",
            json={"name": "E2E Phase2 Test Flood", "disaster_type": "flood", "status": "closed"},
            cookies=admin_cookies,
        )
        self.assertEqual(d_create.status_code, 201, d_create.text)
        new_disaster_id = int(d_create.json()["disaster_id"])

        if existing_active_id is not None:
            d_close = self._client.post(f"/admin/disasters/{existing_active_id}/close", cookies=admin_cookies)
            self.assertEqual(d_close.status_code, 200, d_close.text)

        d_act = self._client.post(f"/admin/disasters/{new_disaster_id}/activate", cookies=admin_cookies)
        self.assertEqual(d_act.status_code, 200, d_act.text)
        self.assertEqual(d_act.json()["status"], "active")

        o1 = self._client.post(
            "/offices",
            data={"name": "E2E Hub Office Alappuzha", "district": "Alappuzha", "office_type": "Depot", "latitude": "9.4981", "longitude": "76.3388"},
            headers={"Accept": "application/json"},
            cookies=admin_cookies,
        )
        self.assertEqual(o1.status_code, 201, o1.text)
        office1_id = int(o1.json()["office_id"])

        o2 = self._client.post(
            "/offices",
            data={"name": "E2E Hub Office Kottayam", "district": "Kottayam", "office_type": "Depot", "latitude": "9.5916", "longitude": "76.5222"},
            headers={"Accept": "application/json"},
            cookies=admin_cookies,
        )
        self.assertEqual(o2.status_code, 201, o2.text)
        office2_id = int(o2.json()["office_id"])

        h1 = self._client.post(
            "/hubs/activate",
            data={"office_id": str(office1_id)},
            headers={"Accept": "application/json"},
            cookies=admin_cookies,
        )
        self.assertEqual(h1.status_code, 200, h1.text)
        hub1_id = int(h1.json()["hub_id"])

        h2 = self._client.post(
            "/hubs/activate",
            data={"office_id": str(office2_id)},
            headers={"Accept": "application/json"},
            cookies=admin_cookies,
        )
        self.assertEqual(h2.status_code, 200, h2.text)
        hub2_id = int(h2.json()["hub_id"])

        for uid, hid in ((hc1_u["user_id"], hub1_id), (hc2_u["user_id"], hub2_id)):
            r_hc = self._client.post(
                "/admin/assign-hub-coordinator",
                json={"user_id": uid, "hub_id": hid, "disaster_id": new_disaster_id},
                cookies=admin_cookies,
            )
            self.assertEqual(r_hc.status_code, 201, r_hc.text)

        # Open camp A & camp B (camp B stays at 0 occupancy during Step 4 draft)
        for cid in (camp_a_id, camp_b_id):
            r_open = self._client.post(
                f"/camps/{cid}/open",
                headers={"Accept": "application/json"},
                cookies=admin_cookies,
            )
            self.assertEqual(r_open.status_code, 200, r_open.text)

        for cid, hid in ((camp_a_id, hub1_id), (camp_b_id, hub2_id)):
            r_link = self._client.post(
                "/admin/camp-hub-assign",
                json={"camp_id": cid, "hub_id": hid, "disaster_id": new_disaster_id},
                cookies=admin_cookies,
            )
            self.assertEqual(r_link.status_code, 201, r_link.text)

        for uid, cid in ((off_a_id, camp_a_id), (off_b_u["user_id"], camp_b_id)):
            r_off = self._client.post(
                "/admin/assign-officer",
                json={"user_id": uid, "camp_id": cid, "disaster_id": new_disaster_id},
                cookies=admin_cookies,
            )
            self.assertEqual(r_off.status_code, 201, r_off.text)

        # -----------------------------------------------------------------
        # 3. 8-question camp opening for Camp A + seed 2 prior daily updates
        # -----------------------------------------------------------------
        setup_a = self._client.post(
            f"/camps/{camp_a_id}/setup",
            json={
                "occupancy": 120,
                "children_count": 25,
                "elderly_count": 12,
                "pregnant_count": 3,
                "disabled_count": 4,
                "opening_checklist": {
                    "building_safe": True,
                    "water_source": True,
                    "power_or_backup": True,
                    "toilets_available": True,
                },
                "q1": 1,
                "q2": 1,
                "q3": 2,
                "q4": 1,
                "q5": 1,
                "q6": 2,
                "q7": 1,
                "q8": 0,
            },
            cookies=off_a_cookies,
        )
        self.assertEqual(setup_a.status_code, 200, setup_a.text)
        setup_a_body = setup_a.json()
        self.assertGreaterEqual(int(setup_a_body["damage_level"]), 2)
        self.assertEqual(int(setup_a_body["occupancy"]), 120)

        # Add 2 historical daily updates so camp A reaches >= 3 updates (QRF eligible)
        cur.execute(
            """
            INSERT INTO camp_daily_updates (disaster_id, camp_id, update_date, occupancy, children_count, updated_by)
            VALUES
              (%s, %s, CURRENT_DATE - 2, 100, 20, %s),
              (%s, %s, CURRENT_DATE - 1, 110, 22, %s)
            ON CONFLICT (disaster_id, camp_id, update_date) DO NOTHING;
            """,
            (new_disaster_id, camp_a_id, off_a_id, new_disaster_id, camp_a_id, off_a_id),
        )

        # -----------------------------------------------------------------
        # 4. 6 AM automated daily draft + officer confirmation
        # -----------------------------------------------------------------
        run_6am = self._client.post("/automation/run-now", cookies=admin_cookies)
        self.assertEqual(run_6am.status_code, 200, run_6am.text)
        self.assertGreaterEqual(int(run_6am.json()["drafts_created"]), 1)

        cur.execute(
            """
            SELECT r.request_id, ri.request_item_id
            FROM requests r
            JOIN request_items ri ON ri.request_id = r.request_id
            WHERE r.disaster_id = %s AND r.camp_id = %s
              AND r.is_draft = TRUE AND r.auto_generated = TRUE
              AND ri.item_id = %s
            ORDER BY r.request_id DESC
            LIMIT 1;
            """,
            (new_disaster_id, camp_a_id, item_map["FW01"]),
        )
        draft_row = cur.fetchone()
        self.assertIsNotNone(draft_row)
        draft_req_id, draft_fw01_ri_id = int(draft_row[0]), int(draft_row[1])

        confirm_draft = self._client.post(
            f"/requests/{draft_req_id}/confirm-draft",
            headers={"Accept": "application/json"},
            cookies=off_a_cookies,
        )
        self.assertEqual(confirm_draft.status_code, 200, confirm_draft.text)
        self.assertFalse(confirm_draft.json()["is_draft"])

        # -----------------------------------------------------------------
        # 5. QRF forecast + anomaly check
        # -----------------------------------------------------------------
        fc_resp = self._client.get(f"/forecast/camp/{camp_a_id}", cookies=off_a_cookies)
        self.assertEqual(fc_resp.status_code, 200, fc_resp.text)
        fc_body = fc_resp.json()
        self.assertEqual(fc_body["camp_id"], camp_a_id)
        self.assertGreaterEqual(len(fc_body["items"]), 1)
        first_fc = fc_body["items"][0]
        self.assertLessEqual(first_fc["low"], first_fc["median"])
        self.assertLessEqual(first_fc["median"], first_fc["high"])

        # Huge anomalous FW02 request without anomaly_reason -> 422 ANOMALY_PROMPT
        anom_blocked = self._client.post(
            "/requests",
            json={"camp_id": camp_a_id, "items": [{"item_id": item_map["FW02"], "qty": 50000}]},
            cookies=off_a_cookies,
        )
        self.assertEqual(anom_blocked.status_code, 422, anom_blocked.text)
        self.assertEqual(anom_blocked.json().get("code"), "ANOMALY_PROMPT")

        # Resubmit with anomaly_reason -> 201 and is_anomaly=True
        anom_ok = self._client.post(
            "/requests",
            json={
                "camp_id": camp_a_id,
                "anomaly_reason": "Flash flood surge",
                "items": [{"item_id": item_map["FW02"], "qty": 50000}],
            },
            cookies=off_a_cookies,
        )
        self.assertEqual(anom_ok.status_code, 201, anom_ok.text)
        self.assertTrue(anom_ok.json()["is_anomaly"])
        self.assertEqual(anom_ok.json()["anomaly_reason"], "Flash flood surge")

        # Open Camp B operationally (occupancy=100) and request 80 SH01 Blankets
        setup_b = self._client.post(
            f"/camps/{camp_b_id}/setup",
            json={
                "occupancy": 100,
                "children_count": 15,
                "opening_checklist": {
                    "building_safe": True,
                    "water_source": True,
                    "power_or_backup": True,
                    "toilets_available": True,
                },
                "q1": 0,
                "q2": 0,
                "q3": 0,
                "q4": 0,
                "q5": 0,
                "q6": 0,
                "q7": 0,
                "q8": 0,
            },
            cookies=off_b_cookies,
        )
        self.assertEqual(setup_b.status_code, 200, setup_b.text)
        req_b = self._client.post(
            "/requests",
            json={"camp_id": camp_b_id, "items": [{"item_id": item_map["SH01"], "qty": 80}]},
            cookies=off_b_cookies,
        )
        self.assertEqual(req_b.status_code, 201, req_b.text)

        # -----------------------------------------------------------------
        # 6. Camp and hub pledges + expiry
        # -----------------------------------------------------------------
        stale_pledge = self._client.post(
            "/donations",
            json={
                "destination_type": "camp",
                "camp_id": camp_a_id,
                "items": [{"item_id": item_map["FW01"], "qty": 5}],
            },
            cookies=donor_cookies,
        )
        self.assertEqual(stale_pledge.status_code, 201, stale_pledge.text)
        stale_don_id = int(stale_pledge.json()["donation_id"])
        cur.execute(
            "UPDATE donations SET expires_at = now() - interval '2 hours' WHERE donation_id = %s;",
            (stale_don_id,),
        )
        exp_resp = self._client.post("/admin/donations/expire-stale", cookies=admin_cookies)
        self.assertEqual(exp_resp.status_code, 200, exp_resp.text)
        self.assertGreaterEqual(int(exp_resp.json()["expired_count"]), 1)

        camp_pledge = self._client.post(
            "/donations",
            json={
                "destination_type": "camp",
                "camp_id": camp_a_id,
                "items": [{"item_id": item_map["FW01"], "qty": 15, "request_item_id": draft_fw01_ri_id}],
            },
            cookies=donor_cookies,
        )
        self.assertEqual(camp_pledge.status_code, 201, camp_pledge.text)
        camp_don_id = int(camp_pledge.json()["donation_id"])

        camp_recv = self._client.post(
            f"/camps/{camp_a_id}/donations/{camp_don_id}/receive",
            headers={"Accept": "application/json"},
            cookies=off_a_cookies,
        )
        self.assertEqual(camp_recv.status_code, 200, camp_recv.text)
        self.assertEqual(camp_recv.json()["status"], "received")
        cur.execute("SELECT qty_allocated FROM request_items WHERE request_item_id = %s;", (draft_fw01_ri_id,))
        self.assertGreaterEqual(int(cur.fetchone()[0]), 15)

        safe_expiry = (date.today() + timedelta(days=90)).isoformat()
        hub_pledge = self._client.post(
            "/donations",
            json={
                "destination_type": "hub",
                "hub_id": hub1_id,
                "items": [
                    {"item_id": item_map["SH01"], "qty": 200},
                    {"item_id": item_map["FW19"], "qty": 20, "expiry_date": safe_expiry},
                ],
            },
            cookies=donor_cookies,
        )
        self.assertEqual(hub_pledge.status_code, 201, hub_pledge.text)
        hub_don_id = int(hub_pledge.json()["donation_id"])

        hub_recv = self._client.post(
            f"/hub/donations/{hub_don_id}/receive",
            headers={"Accept": "application/json"},
            cookies=hc1_cookies,
        )
        self.assertEqual(hub_recv.status_code, 200, hub_recv.text)
        self.assertEqual(hub_recv.json()["status"], "received")

        # -----------------------------------------------------------------
        # 7. Rule-based inter-hub transfer (Hub 1 -> Hub 2 for Camp B's SH01)
        # -----------------------------------------------------------------
        sug_resp = self._client.post("/transfers/suggest", cookies=admin_cookies)
        self.assertEqual(sug_resp.status_code, 200, sug_resp.text)
        sug_rows = sug_resp.json()
        sh01_xfer = next(
            (r for r in sug_rows if r["from_hub_id"] == hub1_id and r["to_hub_id"] == hub2_id and r["item_id"] == item_map["SH01"]),
            None,
        )
        self.assertIsNotNone(sh01_xfer, f"Expected SH01 transfer Hub {hub1_id} -> Hub {hub2_id}, got {sug_rows}")
        transfer_id = int(sh01_xfer["transfer_id"])
        self.assertEqual(int(sh01_xfer["qty"]), 80)

        t_app = self._client.post(f"/transfers/{transfer_id}/approve", cookies=admin_cookies)
        self.assertEqual(t_app.status_code, 200, t_app.text)
        self.assertEqual(t_app.json()["status"], "approved")

        t_disp = self._client.post(f"/transfers/{transfer_id}/dispatch", cookies=hc1_cookies)
        self.assertEqual(t_disp.status_code, 200, t_disp.text)
        self.assertEqual(t_disp.json()["status"], "dispatched")

        t_conf = self._client.post(f"/transfers/{transfer_id}/confirm", cookies=hc2_cookies)
        self.assertEqual(t_conf.status_code, 200, t_conf.text)
        self.assertEqual(t_conf.json()["status"], "completed")

        # -----------------------------------------------------------------
        # 8. Priority + Fair allocation
        # -----------------------------------------------------------------
        prio_resp = self._client.post(
            "/priority/run",
            headers={"Accept": "application/json"},
            cookies=admin_cookies,
        )
        self.assertEqual(prio_resp.status_code, 200, prio_resp.text)

        alloc_resp = self._client.post(
            "/allocation/run",
            headers={"Accept": "application/json"},
            cookies=admin_cookies,
        )
        self.assertEqual(alloc_resp.status_code, 200, alloc_resp.text)
        self.assertGreaterEqual(int(alloc_resp.json()["allocations_count"]), 1)

        cur.execute(
            """
            SELECT a.allocation_id, a.camp_id, a.hub_id
            FROM allocations a
            JOIN allocation_runs ar ON a.run_id = ar.run_id
            WHERE ar.disaster_id = %s AND a.camp_id = %s AND a.item_id = %s AND a.status = 'planned'
            ORDER BY a.allocation_id DESC
            LIMIT 1;
            """,
            (new_disaster_id, camp_b_id, item_map["SH01"]),
        )
        alloc_row = cur.fetchone()
        self.assertIsNotNone(alloc_row)
        alloc_id, alloc_camp_id, alloc_hub_id = int(alloc_row[0]), int(alloc_row[1]), int(alloc_row[2])
        self.assertEqual(alloc_camp_id, camp_b_id)
        self.assertEqual(alloc_hub_id, hub2_id)

        # -----------------------------------------------------------------
        # 9. Dispatch + QR PNG + verify-qr (wrong camp 403, valid 200, duplicate 409)
        # -----------------------------------------------------------------
        disp_resp = self._client.post(
            f"/allocation/{alloc_id}/dispatch",
            headers={"Accept": "application/json"},
            cookies=hc2_cookies,
        )
        self.assertEqual(disp_resp.status_code, 200, disp_resp.text)
        self.assertEqual(disp_resp.json()["status"], "dispatched")

        qr_png = self._client.get(f"/allocation/{alloc_id}/qr.png", cookies=hc2_cookies)
        self.assertEqual(qr_png.status_code, 200)
        self.assertEqual(qr_png.headers.get("content-type"), "image/png")
        self.assertTrue(qr_png.content.startswith(b"\x89PNG"))

        qr_token = allocation_router.create_allocation_qr_token(
            allocation_id=alloc_id,
            camp_id=camp_b_id,
            disaster_id=new_disaster_id,
        )

        # Wrong camp officer (officer A) rejected with 403
        wrong_camp = self._client.post(
            "/allocation/verify-qr",
            json={"token": qr_token},
            cookies=off_a_cookies,
        )
        self.assertEqual(wrong_camp.status_code, 403, wrong_camp.text)

        # Assigned camp officer (officer B) delivers with 200
        ok_scan = self._client.post(
            "/allocation/verify-qr",
            json={"token": qr_token},
            cookies=off_b_cookies,
        )
        self.assertEqual(ok_scan.status_code, 200, ok_scan.text)
        self.assertEqual(ok_scan.json()["status"], "delivered")

        # Duplicate scan returns 409
        dup_scan = self._client.post(
            "/allocation/verify-qr",
            json={"token": qr_token},
            cookies=off_b_cookies,
        )
        self.assertEqual(dup_scan.status_code, 409, dup_scan.text)

        # -----------------------------------------------------------------
        # 10. Dashboard counts match lifecycle ground truth
        # -----------------------------------------------------------------
        dash = self._client.get("/dashboard?format=json", cookies=admin_cookies)
        self.assertEqual(dash.status_code, 200, dash.text)
        d_json = dash.json()
        self.assertEqual(int(d_json["disaster"]["disaster_id"]), new_disaster_id)
        kpis = d_json["kpis"]
        self.assertEqual(int(kpis["open_camps"]), 2)
        self.assertEqual(int(kpis["active_hubs"]), 2)
        self.assertGreaterEqual(int(kpis["requests"]["total"]), 3)
        self.assertGreaterEqual(int(kpis["allocations"]["by_status"]["delivered"]), 1)
        self.assertGreaterEqual(int(kpis["donations"]["by_status"]["received"]), 2)
        self.assertGreaterEqual(int(kpis["donations"]["by_status"]["expired"]), 1)
        self.assertGreaterEqual(int(d_json["triage"]["anomalies"]), 1)
        self.assertGreater(len(d_json["forecast_vs_actual"]["items"]), 0)
        self.assertEqual(len(d_json["map_geojson"]["features"]), 4)


if __name__ == "__main__":
    unittest.main()
