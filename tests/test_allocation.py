"""
test_allocation.py (Owner: Member D)
====================================
Unit & endpoint tests for fair priority-weighted allocation, own-camp protection (Rule 3),
admin emergency override (Rule 4), reachability & emergencies-first split (Rule 5),
and hub/stock RBAC routes.
"""

import unittest
from unittest.mock import patch
import copy
import sys
import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from engines.allocation_engine import plan_allocation, calculate_haversine_metres
from fastapi.testclient import TestClient
from main import app
from deps import serializer, make_session_payload


class TestAllocationEngine(unittest.TestCase):

    def test_fair_proportional_split_under_shortage(self):
        """
        Hub H1 has 100 kg rice.
        Camps 1, 2, 3 have equal need scores (scores 30, 20, 10 -> weights 3:2:1)
        and ask for 60, 50, 40 (total 150 > 100).
        All 3 camps receive priority-weighted fair shares summing to 100, and none are starved.
        """
        ranked_camps = [1, 2, 3]
        open_needs = {
            1: {1: 60},
            2: {1: 50},
            3: {1: 40},
        }
        hub_stock = {1: {1: 100}}
        distances = {(1, 1): 1000.0, (2, 1): 1000.0, (3, 1): 1000.0}
        camp_scores = {1: 60.0, 2: 30.0, 3: 10.0}

        allocations = plan_allocation(
            ranked_camps, open_needs, hub_stock, distances, camp_scores=camp_scores
        )

        by_camp = {a["camp_id"]: a["qty"] for a in allocations}
        self.assertEqual(sum(by_camp.values()), 100)
        self.assertEqual(by_camp[1], 60)  # capped at its need (exact share was 60)
        self.assertEqual(by_camp[2], 30)
        self.assertEqual(by_camp[3], 10)  # lowest camp still gets fair nonzero share

    def test_two_hub_split_nearest_first(self):
        """Nearest hub has 30 kg, second hub has 100 kg -> 30 from hub 1 + 30 from hub 2."""
        ranked_camps = [1]
        open_needs = {1: {1: 60}}
        hub_stock = {1: {1: 30}, 2: {1: 100}}
        distances = {(1, 1): 500.0, (1, 2): 2000.0}

        allocations = plan_allocation(ranked_camps, open_needs, hub_stock, distances)

        self.assertEqual(len(allocations), 2)
        self.assertEqual(allocations[0], {"camp_id": 1, "hub_id": 1, "item_id": 1, "qty": 30})
        self.assertEqual(allocations[1], {"camp_id": 1, "hub_id": 2, "item_id": 1, "qty": 30})

    def test_multi_hub_cascade(self):
        """Three hubs at increasing distance cascade 10 + 20 + 25 = 55."""
        ranked_camps = [10]
        open_needs = {10: {1: 55}}
        hub_stock = {1: {1: 10}, 2: {1: 20}, 3: {1: 50}}
        distances = {(10, 1): 100.0, (10, 2): 200.0, (10, 3): 500.0}

        allocations = plan_allocation(ranked_camps, open_needs, hub_stock, distances)
        self.assertEqual(len(allocations), 3)
        self.assertEqual(allocations[0], {"camp_id": 10, "hub_id": 1, "item_id": 1, "qty": 10})
        self.assertEqual(allocations[1], {"camp_id": 10, "hub_id": 2, "item_id": 1, "qty": 20})
        self.assertEqual(allocations[2], {"camp_id": 10, "hub_id": 3, "item_id": 1, "qty": 25})

    def test_camp_with_no_needs(self):
        ranked_camps = [1, 2]
        open_needs = {1: {}, 2: {1: 0, 2: 0}}
        hub_stock = {1: {1: 100, 2: 50}}
        distances = {(1, 1): 100.0, (2, 1): 100.0}
        self.assertEqual(plan_allocation(ranked_camps, open_needs, hub_stock, distances), [])

    def test_camp_with_negative_need_ignored(self):
        ranked_camps = [1]
        open_needs = {1: {1: -10, 2: 30}}
        hub_stock = {1: {1: 50, 2: 50}}
        distances = {(1, 1): 100.0}
        allocations = plan_allocation(ranked_camps, open_needs, hub_stock, distances)
        self.assertEqual(allocations, [{"camp_id": 1, "hub_id": 1, "item_id": 2, "qty": 30}])

    def test_item_not_in_any_hub_stock(self):
        ranked_camps = [1]
        open_needs = {1: {999: 50}}
        hub_stock = {1: {1: 100}, 2: {2: 50}}
        distances = {(1, 1): 100.0, (1, 2): 200.0}
        self.assertEqual(plan_allocation(ranked_camps, open_needs, hub_stock, distances), [])

    def test_competition_for_scarce_stock_fair_split(self):
        """
        Two equal-need camps want 20 units each; Hub has 25 units.
        Higher priority Camp 10 (score 75) gets more than Camp 20 (score 25),
        while both receive a fair share summing to 25.
        """
        ranked_camps = [10, 20]
        open_needs = {10: {5: 20}, 20: {5: 20}}
        hub_stock = {1: {5: 25}}
        distances = {(10, 1): 300.0, (20, 1): 300.0}

        allocations = plan_allocation(
            ranked_camps, open_needs, hub_stock, distances, camp_scores={10: 75.0, 20: 25.0}
        )
        by_camp = {a["camp_id"]: a["qty"] for a in allocations}
        self.assertEqual(sum(by_camp.values()), 25)
        self.assertEqual(by_camp[10], 19)
        self.assertEqual(by_camp[20], 6)

    def test_emergencies_allocated_first(self):
        """Rule 5: Emergency camps receive full available supply before standard camps."""
        ranked_camps = [1, 2]
        open_needs = {1: {1: 50}, 2: {1: 40}}
        hub_stock = {1: {1: 40}}
        distances = {(1, 1): 100.0, (2, 1): 100.0}

        allocations = plan_allocation(
            ranked_camps,
            open_needs,
            hub_stock,
            distances,
            camp_scores={1: 80.0, 2: 60.0},
            emergency_camp_ids={2},
        )
        self.assertEqual(allocations, [{"camp_id": 2, "hub_id": 1, "item_id": 1, "qty": 40}])

    def test_rule3_own_camp_protected_and_rule4_admin_override(self):
        """
        Rule 3: Hub 1 has 50 units; Camp 1 (assigned to Hub 1) needs 30 -> 20 surplus only.
        Camp 2 (assigned to Hub 2, emergency WITHOUT override) can only draw 20 surplus.
        With admin override (Rule 4), Camp 2 CAN draw from Hub 1's reserved stock.
        """
        ranked_camps = [2, 1]
        open_needs = {1: {1: 30}, 2: {1: 40}}
        hub_stock = {1: {1: 50}, 2: {1: 0}}
        distances = {(1, 1): 100.0, (2, 1): 500.0, (1, 2): 500.0, (2, 2): 100.0}
        assigned = {1: 1, 2: 2}

        # Without admin override: Hub 1 serves Camp 1 (30) + surplus (20) to Camp 2
        no_override = plan_allocation(
            ranked_camps,
            open_needs,
            hub_stock,
            distances,
            emergency_camp_ids={2},
            camp_assigned_hub=assigned,
            override_camp_ids=set(),
        )
        by_camp_no_ov = {a["camp_id"]: a["qty"] for a in no_override}
        self.assertEqual(by_camp_no_ov[1], 30)
        self.assertEqual(by_camp_no_ov[2], 20)

        # With admin override: Emergency Camp 2 overrides Rule 3 and draws full 40 needed
        with_override = plan_allocation(
            ranked_camps,
            open_needs,
            hub_stock,
            distances,
            emergency_camp_ids={2},
            camp_assigned_hub=assigned,
            override_camp_ids={2},
        )
        by_camp_ov = {a["camp_id"]: a["qty"] for a in with_override}
        self.assertEqual(by_camp_ov[2], 40)
        self.assertEqual(by_camp_ov[1], 10)

    def test_rule5_unreachable_hub_skipped(self):
        """Flood-blocked (camp_id, hub_id) pair skips nearer Hub 1 and uses reachable Hub 2."""
        ranked_camps = [1]
        open_needs = {1: {1: 25}}
        hub_stock = {1: {1: 50}, 2: {1: 50}}
        distances = {(1, 1): 100.0, (1, 2): 900.0}

        allocations = plan_allocation(
            ranked_camps, open_needs, hub_stock, distances, blocked_pairs={(1, 1)}
        )
        self.assertEqual(allocations, [{"camp_id": 1, "hub_id": 2, "item_id": 1, "qty": 25}])

    def test_equal_distances_tie_break_lowest_hub_id(self):
        ranked_camps = [1]
        open_needs = {1: {1: 10}}
        hub_stock = {2: {1: 50}, 1: {1: 50}}
        distances = {(1, 1): 1500.0, (1, 2): 1500.0}

        allocations = plan_allocation(ranked_camps, open_needs, hub_stock, distances)
        self.assertEqual(len(allocations), 1)
        self.assertEqual(allocations[0]["hub_id"], 1)
        self.assertEqual(allocations[0]["qty"], 10)

    def test_pure_function_does_not_mutate_inputs(self):
        ranked_camps = [1, 2]
        open_needs = {1: {1: 50}, 2: {1: 50}}
        hub_stock = {1: {1: 70}}
        distances = {(1, 1): 100.0, (2, 1): 200.0}

        needs_copy = copy.deepcopy(open_needs)
        stock_copy = copy.deepcopy(hub_stock)

        _ = plan_allocation(ranked_camps, open_needs, hub_stock, distances)
        self.assertEqual(open_needs, needs_copy)
        self.assertEqual(hub_stock, stock_copy)

    def test_haversine_distance_calculation(self):
        dist = calculate_haversine_metres(9.49, 76.33, 9.59, 76.52)
        self.assertGreater(dist, 20000.0)
        self.assertLess(dist, 26000.0)


class TestMemberDRouterPermissions(unittest.TestCase):
    """Verifies RBAC and endpoint routing for Member D endpoints."""

    def setUp(self):
        import config
        self.original_bypass = getattr(config, "DEV_BYPASS_LOGIN", False)
        config.DEV_BYPASS_LOGIN = False
        self.client = TestClient(app)

    def tearDown(self):
        import config
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_health_check(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_unauthenticated_requests_rejected(self):
        self.assertEqual(self.client.get("/hubs").status_code, 401)
        self.assertEqual(self.client.get("/offices").status_code, 401)
        self.assertEqual(self.client.get("/stock").status_code, 401)
        self.assertEqual(self.client.get("/allocation/latest").status_code, 401)

    def test_camp_officer_forbidden_on_admin_routes(self):
        officer_token = serializer.dumps(make_session_payload({"user_id": 2, "username": "officer1", "role": "camp_officer"}))
        officer_user = {
            "user_id": 2,
            "username": "officer1",
            "full_name": "Officer",
            "role": "camp_officer",
            "disaster_id": 1,
            "camp_id": 1,
            "hub_id": None,
            "district": None,
        }
        client = TestClient(app)
        client.cookies.set("session_user", officer_token)

        with patch("deps._resolve_user_from_db", return_value=officer_user):
            self.assertEqual(client.get("/hubs").status_code, 403)
            self.assertEqual(client.get("/offices").status_code, 403)
            self.assertEqual(client.post("/allocation/run").status_code, 403)
            self.assertEqual(client.get("/allocation/latest").status_code, 403)


if __name__ == "__main__":
    unittest.main()
