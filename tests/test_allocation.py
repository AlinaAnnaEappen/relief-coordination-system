"""
test_allocation.py (Owner: Member D)
====================================
Unit & endpoint tests for fair priority-weighted allocation, own-camp protection (Rule 3),
admin emergency override (Rule 4), reachability & emergencies-first split (Rule 5),
and hub/stock RBAC routes.
"""

import unittest
from unittest.mock import MagicMock, patch
import copy
import sys
import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from engines.allocation_engine import plan_allocation, run_allocation, calculate_haversine_metres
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

    def test_shortages_blocked_only_hub_reports_full_unmet_qty(self):
        shortages = []
        allocations = plan_allocation(
            ranked_camp_ids=[1],
            open_needs={1: {5: 45}},
            hub_stock={1: {5: 100}},
            distances={(1, 1): 200.0},
            blocked_pairs={(1, 1)},
            shortages_out=shortages,
        )
        self.assertEqual(allocations, [])
        self.assertEqual(
            shortages,
            [{"camp_id": 1, "item_id": 5, "unmet_qty": 45, "reason": "blocked"}],
        )

    def test_shortages_fully_served_and_zero_need_camp_omitted(self):
        shortages = []
        allocations = plan_allocation(
            ranked_camp_ids=[1, 2],
            open_needs={1: {1: 30}, 2: {1: 0}},
            hub_stock={1: {1: 50}},
            distances={(1, 1): 100.0, (2, 1): 150.0},
            shortages_out=shortages,
        )
        self.assertEqual(allocations, [{"camp_id": 1, "hub_id": 1, "item_id": 1, "qty": 30}])
        self.assertEqual(shortages, [])

    def test_shortages_remainder_when_stock_runs_out(self):
        shortages = []
        allocations = plan_allocation(
            ranked_camp_ids=[10, 20],
            open_needs={10: {2: 35}, 20: {2: 25}},
            hub_stock={1: {2: 40}},
            distances={(10, 1): 100.0, (20, 1): 200.0},
            camp_scores={10: 90.0, 20: 10.0},
            camp_assigned_hub={10: 1, 20: 1},
            shortages_out=shortages,
        )
        self.assertEqual(
            allocations,
            [
                {"camp_id": 10, "hub_id": 1, "item_id": 2, "qty": 35},
                {"camp_id": 20, "hub_id": 1, "item_id": 2, "qty": 5},
            ],
        )
        self.assertEqual(
            shortages,
            [{"camp_id": 20, "item_id": 2, "unmet_qty": 20, "reason": "exhausted_by_priority"}],
        )

    def test_shortage_reason_classification_all_cases_and_tie_order(self):
        # Camp 20 ranked before Camp 10; Camp 30 ranked last.
        # - Item 1: only hub with stock (Hub 1) is blocked for Camp 20 -> 'blocked'
        # - Item 2: reachable Hub 2 exists with 0 stock (no hub has stock) -> 'no_stock'
        # - Item 3: higher-priority Camp 20 consumes Hub 2's stock (20) -> Camp 10 left short -> 'exhausted_by_priority'
        shortages = []
        allocations = plan_allocation(
            ranked_camp_ids=[20, 10, 30],
            open_needs={
                20: {1: 15, 3: 20},
                10: {3: 25},
                30: {2: 12},
            },
            hub_stock={
                1: {1: 50, 2: 0, 3: 0},
                2: {1: 0, 2: 0, 3: 20},
            },
            distances={
                (20, 1): 100.0, (20, 2): 200.0,
                (10, 1): 100.0, (10, 2): 200.0,
                (30, 1): 100.0, (30, 2): 200.0,
            },
            camp_scores={20: 80.0, 10: 50.0, 30: 20.0},
            emergency_camp_ids={20},
            blocked_pairs={(20, 1)},
            shortages_out=shortages,
        )
        self.assertEqual(allocations, [{"camp_id": 20, "hub_id": 2, "item_id": 3, "qty": 20}])
        self.assertEqual(
            shortages,
            [
                {"camp_id": 20, "item_id": 1, "unmet_qty": 15, "reason": "blocked"},
                {"camp_id": 10, "item_id": 3, "unmet_qty": 25, "reason": "exhausted_by_priority"},
                {"camp_id": 30, "item_id": 2, "unmet_qty": 12, "reason": "no_stock"},
            ],
        )

    def test_run_allocation_returns_shortages_and_existing_keys_mocked(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = [
            {"disaster_id": 1},        # priority_runs lookup
            {"qty_available": 30},     # locked stock row
            {"run_id": 77},            # INSERT INTO allocation_runs RETURNING run_id
            {"allocation_id": 900},    # INSERT INTO allocations RETURNING allocation_id
        ]
        cur.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}, {"camp_id": 2, "rank": 2, "score": 40.0}],
            [
                {"camp_id": 1, "item_id": 5, "still_needed": 30, "has_emergency": True, "has_override": False},
                {"camp_id": 2, "item_id": 5, "still_needed": 20, "has_emergency": False, "has_override": False},
            ],
            [{"hub_id": 1, "item_id": 5, "qty_usable": 30}],
            [{"camp_id": 1, "hub_id": 1}, {"camp_id": 2, "hub_id": 1}],
            [],
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}, {"camp_id": 2, "hub_id": 1, "metres": 200.0}],
            [{"batch_id": 11, "qty_remaining": 30}],
            [{"request_id": 50, "request_item_id": 500, "qty_requested": 30, "qty_allocated": 0}],
            [{"qty_requested": 30, "qty_allocated": 30, "approval_status": "approved"}],
        ]

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        for expected_key in (
            "run_id",
            "disaster_id",
            "priority_run_id",
            "allocations_count",
            "allocations",
            "shortages",
        ):
            self.assertIn(expected_key, summary)
        self.assertEqual(summary["run_id"], 77)
        self.assertEqual(summary["disaster_id"], 1)
        self.assertEqual(summary["priority_run_id"], 10)
        self.assertEqual(summary["allocations_count"], 1)
        self.assertEqual(summary["allocations"], [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": 30}])
        self.assertEqual(
            summary["shortages"],
            [{"camp_id": 2, "item_id": 5, "unmet_qty": 20, "reason": "exhausted_by_priority"}],
        )

    def test_run_allocation_excludes_expired_batch_and_writes_no_allocation_batches(self):
        # 1) Normal run where expired batch (< CURRENT_DATE) is subtracted from hub_stock
        conn1 = MagicMock()
        cur1 = MagicMock()
        conn1.cursor.return_value.__enter__.return_value = cur1
        cur1.fetchone.side_effect = [
            {"disaster_id": 1},
            {"run_id": 78},
        ]
        cur1.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],
            [{"camp_id": 1, "item_id": 5, "still_needed": 25, "has_emergency": False, "has_override": False}],
            [],
            [{"camp_id": 1, "hub_id": 1}],
            [],
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
        ]

        summary1 = run_allocation(conn1, priority_run_id=10, user_id=1, disaster_id=1)
        conn1.commit.assert_called_once()
        self.assertEqual(summary1["allocations_count"], 0)
        self.assertEqual(summary1["allocations"], [])
        self.assertEqual(
            summary1["shortages"],
            [{"camp_id": 1, "item_id": 5, "unmet_qty": 25, "reason": "no_stock"}],
        )
        sqls1 = "\n".join(c.args[0] for c in cur1.execute.call_args_list)
        self.assertIn("expiry_date < CURRENT_DATE", sqls1)
        self.assertNotIn("INSERT INTO allocation_batches", sqls1)

        # 2) Even if hub_stock reports stock, candidate_batches excludes expiry_date < CURRENT_DATE
        # so effective_qty becomes 0 and no allocations or allocation_batches rows are written.
        conn2 = MagicMock()
        cur2 = MagicMock()
        conn2.cursor.return_value.__enter__.return_value = cur2
        cur2.fetchone.side_effect = [
            {"disaster_id": 1},
            {"qty_available": 25},
            {"run_id": 79},
        ]
        cur2.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],
            [{"camp_id": 1, "item_id": 5, "still_needed": 25, "has_emergency": False, "has_override": False}],
            [{"hub_id": 1, "item_id": 5, "qty_usable": 25}],
            [{"camp_id": 1, "hub_id": 1}],
            [],
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
            [],  # candidate_batches excludes expired batch (< CURRENT_DATE)
            [{"request_id": 50, "request_item_id": 500, "qty_requested": 25, "qty_allocated": 0}],
        ]

        summary2 = run_allocation(conn2, priority_run_id=10, user_id=1, disaster_id=1)
        conn2.commit.assert_called_once()
        self.assertEqual(summary2["allocations_count"], 0)
        self.assertEqual(summary2["allocations"], [])
        sqls2 = "\n".join(c.args[0] for c in cur2.execute.call_args_list)
        self.assertIn("expiry_date >= CURRENT_DATE", sqls2)
        self.assertNotIn("INSERT INTO allocations", sqls2)
        self.assertNotIn("INSERT INTO allocation_batches", sqls2)

    def test_run_allocation_blocked_assigned_and_inactive_hub_falls_back_to_active_hub(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"qty_available": 30},
            {"run_id": 80},
            {"allocation_id": 950},
        ]
        cur.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],
            [{"camp_id": 1, "item_id": 5, "still_needed": 30, "has_emergency": False, "has_override": False}],
            # Hub 2 is closer than Hub 3, but excluded by dh.status = 'active'
            [{"hub_id": 1, "item_id": 5, "qty_usable": 30}, {"hub_id": 3, "item_id": 5, "qty_usable": 30}],
            [{"camp_id": 1, "hub_id": 1}],
            [{"camp_id": 1, "hub_id": 1}],  # assigned Hub 1 blocked for Camp 1
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}, {"camp_id": 1, "hub_id": 3, "metres": 800.0}],
            [{"batch_id": 31, "donation_id": 1, "expiry_date": None, "qty_remaining": 30}],
            [{"request_id": 50, "request_item_id": 500, "qty_requested": 30, "qty_allocated": 0}],
            [{"qty_requested": 30, "qty_allocated": 30, "approval_status": "approved"}],
        ]

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(summary["allocations"], [{"camp_id": 1, "hub_id": 3, "item_id": 5, "qty": 30}])
        self.assertFalse(any(a["hub_id"] in (1, 2) for a in summary["allocations"]))

        sqls = [c.args[0] for c in cur.execute.call_args_list]
        hub_stock_sql = next(s for s in sqls if "FROM stock s" in s and "JOIN disaster_hubs dh" in s)
        self.assertIn("dh.status = 'active'", hub_stock_sql)

        alloc_insert_params = [
            c.args[1] for c in cur.execute.call_args_list if "INSERT INTO allocations" in c.args[0]
        ]
        self.assertEqual(len(alloc_insert_params), 1)
        # params = (alloc_run_id, cid, hid, iid, ri_id, assign_here)
        self.assertEqual(alloc_insert_params[0][2], 3)
        self.assertNotIn(alloc_insert_params[0][2], (1, 2))

    @staticmethod
    def _make_stateful_pledge_conn(req_items, donations, hub_stocks, distances_list):
        """Mock cursor tracking qty_allocated updates and SQL net_ri calculation across hub entries."""
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        state = {
            "next_one": None,
            "next_all": [],
            "alloc_seq": 1000,
            "observed_still_needed": {},
            "apportion_snapshots": [],
            "alloc_inserts": [],
        }

        def _active_pledges():
            linked = {}
            unlinked = {}
            for d in donations:
                if d["status"] == "pledged" and not d.get("expired", False):
                    ri_id = d.get("request_item_id")
                    if ri_id is not None:
                        linked[ri_id] = linked.get(ri_id, 0) + int(d["qty"])
                    else:
                        key = (d["camp_id"], d["item_id"])
                        unlinked[key] = unlinked.get(key, 0) + int(d["qty"])
            return linked, unlinked

        def _exec(sql, params=()):
            if "FROM priority_runs" in sql:
                state["next_one"] = {"disaster_id": 1}
            elif "UPDATE donations" in sql and "SET status = 'expired'" in sql:
                for d in donations:
                    if d["status"] == "pledged" and d.get("expired", False):
                        d["status"] = "expired"
            elif "FROM priority_scores" in sql:
                state["next_all"] = [{"camp_id": 1, "rank": 1, "score": 80.0}]
            elif "WITH linked_pledges" in sql and "unlinked_pledges" in sql:
                linked, unlinked = _active_pledges()
                grouped = {}
                for ri in req_items:
                    rem = ri["qty_requested"] - ri["qty_allocated"]
                    if rem > 0:
                        net_ri = max(0, rem - linked.get(ri["request_item_id"], 0))
                        key = (ri["camp_id"], ri["item_id"])
                        grouped[key] = grouped.get(key, 0) + net_ri
                rows = []
                for (cid, iid), net_unmet in grouped.items():
                    still = max(0, net_unmet - unlinked.get((cid, iid), 0))
                    state["observed_still_needed"][(cid, iid)] = still
                    if still > 0:
                        rows.append({
                            "camp_id": cid,
                            "item_id": iid,
                            "still_needed": still,
                            "has_emergency": False,
                            "has_override": False,
                        })
                state["next_all"] = rows
            elif "WITH expired_per_hub_item" in sql:
                state["next_all"] = [
                    {"hub_id": hid, "item_id": iid, "qty_usable": info["qty"]}
                    for (hid, iid), info in hub_stocks.items()
                    if info["qty"] > 0
                ]
            elif "FROM camp_hub_assignments" in sql:
                state["next_all"] = [{"camp_id": 1, "hub_id": 1}]
            elif "FROM camp_hub_blocks" in sql:
                state["next_all"] = []
            elif "ST_Distance(" in sql:
                state["next_all"] = list(distances_list)
            elif "SELECT qty_available" in sql and "FOR UPDATE" in sql:
                state["next_one"] = {"qty_available": hub_stocks[(params[0], params[1])]["qty"]}
            elif "INSERT INTO allocation_runs" in sql:
                state["next_one"] = {"run_id": 88}
            elif "FROM stock_batches" in sql:
                state["next_all"] = [
                    dict(b) for b in hub_stocks[(params[0], params[1])]["batches"] if b["qty_remaining"] > 0
                ]
            elif "AS net_ri" in sql and "FOR UPDATE OF ri" in sql:
                _, _, cid, iid = params
                linked, _ = _active_pledges()
                rows = []
                for ri in req_items:
                    if ri["camp_id"] == cid and ri["item_id"] == iid and ri["qty_requested"] > ri["qty_allocated"]:
                        net_ri = max(0, (ri["qty_requested"] - ri["qty_allocated"]) - linked.get(ri["request_item_id"], 0))
                        rows.append({
                            "request_id": ri["request_id"],
                            "request_item_id": ri["request_item_id"],
                            "qty_requested": ri["qty_requested"],
                            "qty_allocated": ri["qty_allocated"],
                            "net_ri": net_ri,
                        })
                state["apportion_snapshots"].append((cid, iid, [dict(r) for r in rows]))
                state["next_all"] = rows
            elif "UPDATE stock\n" in sql or ("UPDATE stock" in sql and "UPDATE stock_batches" not in sql):
                qty, hid, iid = params
                hub_stocks[(hid, iid)]["qty"] -= int(qty)
            elif "UPDATE request_items" in sql:
                assign_here, ri_id = params
                for ri in req_items:
                    if ri["request_item_id"] == ri_id:
                        ri["qty_allocated"] += int(assign_here)
            elif "INSERT INTO allocations" in sql:
                state["alloc_seq"] += 1
                state["alloc_inserts"].append({
                    "allocation_id": state["alloc_seq"],
                    "camp_id": params[1],
                    "hub_id": params[2],
                    "item_id": params[3],
                    "request_item_id": params[4],
                    "qty": params[5],
                })
                state["next_one"] = {"allocation_id": state["alloc_seq"]}
            elif "UPDATE stock_batches" in sql:
                take_b, batch_id = params
                for info in hub_stocks.values():
                    for b in info["batches"]:
                        if b["batch_id"] == batch_id:
                            b["qty_remaining"] -= int(take_b)
            elif "FROM request_items" in sql and "WHERE request_id = %s" in sql:
                req_id = params[0]
                state["next_all"] = [
                    {"qty_requested": ri["qty_requested"], "qty_allocated": ri["qty_allocated"], "approval_status": "approved"}
                    for ri in req_items
                    if ri["request_id"] == req_id
                ]

        cur.execute = MagicMock(side_effect=_exec)
        cur.fetchone = MagicMock(side_effect=lambda: state["next_one"])
        cur.fetchall = MagicMock(side_effect=lambda: state["next_all"])
        return conn, cur, state

    def test_run_allocation_linked_pledge_routes_to_unpledged_request_and_updates_net_ri_across_hubs(self):
        req_items = [
            {"request_id": 50, "request_item_id": 500, "camp_id": 1, "item_id": 5, "qty_requested": 30, "qty_allocated": 0},
            {"request_id": 51, "request_item_id": 501, "camp_id": 1, "item_id": 5, "qty_requested": 30, "qty_allocated": 0},
        ]
        donations = [
            {"donation_id": 1, "camp_id": 1, "item_id": 5, "request_item_id": 500, "qty": 30, "status": "pledged", "expired": False},
        ]
        hub_stocks = {
            (1, 5): {"qty": 10, "batches": [{"batch_id": 11, "donation_id": 10, "expiry_date": None, "qty_remaining": 10}]},
            (2, 5): {"qty": 20, "batches": [{"batch_id": 12, "donation_id": 11, "expiry_date": None, "qty_remaining": 20}]},
        }
        distances = [
            {"camp_id": 1, "hub_id": 1, "metres": 100.0},
            {"camp_id": 1, "hub_id": 2, "metres": 300.0},
        ]
        conn, _, state = self._make_stateful_pledge_conn(req_items, donations, hub_stocks, distances)

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(summary["allocations_count"], 2)
        self.assertEqual(sum(a["qty"] for a in summary["allocations"]), 30)
        self.assertEqual(req_items[0]["qty_allocated"], 0)
        self.assertEqual(req_items[1]["qty_allocated"], 30)
        self.assertTrue(all(ins["request_item_id"] == 501 for ins in state["alloc_inserts"]))
        # Second hub entry sees updated net_ri on request B (30 -> 20) after Hub 1 assigned 10
        self.assertEqual(len(state["apportion_snapshots"]), 2)
        self.assertEqual(state["apportion_snapshots"][0][2][0]["net_ri"], 0)
        self.assertEqual(state["apportion_snapshots"][0][2][1]["net_ri"], 30)
        self.assertEqual(state["apportion_snapshots"][1][2][1]["net_ri"], 20)

    def test_run_allocation_unlinked_pledge_reduces_still_needed_and_caps_total_allocated(self):
        req_items = [
            {"request_id": 50, "request_item_id": 500, "camp_id": 1, "item_id": 5, "qty_requested": 30, "qty_allocated": 0},
            {"request_id": 51, "request_item_id": 501, "camp_id": 1, "item_id": 5, "qty_requested": 30, "qty_allocated": 0},
        ]
        donations = [
            {"donation_id": 2, "camp_id": 1, "item_id": 5, "request_item_id": None, "qty": 30, "status": "pledged", "expired": False},
        ]
        hub_stocks = {
            (1, 5): {"qty": 60, "batches": [{"batch_id": 21, "donation_id": 20, "expiry_date": None, "qty_remaining": 60}]},
        }
        distances = [{"camp_id": 1, "hub_id": 1, "metres": 100.0}]
        conn, _, state = self._make_stateful_pledge_conn(req_items, donations, hub_stocks, distances)

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(state["observed_still_needed"][(1, 5)], 30)
        self.assertEqual(summary["allocations"], [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": 30}])
        self.assertEqual(sum(ri["qty_allocated"] for ri in req_items), 30)
        self.assertEqual(hub_stocks[(1, 5)]["qty"], 30)

    def test_run_allocation_expired_linked_pledge_does_not_reduce_net_ri(self):
        req_items = [
            {"request_id": 50, "request_item_id": 500, "camp_id": 1, "item_id": 5, "qty_requested": 30, "qty_allocated": 0},
        ]
        donations = [
            {"donation_id": 3, "camp_id": 1, "item_id": 5, "request_item_id": 500, "qty": 30, "status": "pledged", "expired": True},
        ]
        hub_stocks = {
            (1, 5): {"qty": 30, "batches": [{"batch_id": 31, "donation_id": 30, "expiry_date": None, "qty_remaining": 30}]},
        }
        distances = [{"camp_id": 1, "hub_id": 1, "metres": 100.0}]
        conn, _, state = self._make_stateful_pledge_conn(req_items, donations, hub_stocks, distances)

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(donations[0]["status"], "expired")
        self.assertEqual(state["apportion_snapshots"][0][2][0]["net_ri"], 30)
        self.assertEqual(summary["allocations"], [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": 30}])
        self.assertEqual(req_items[0]["qty_allocated"], 30)

    def test_run_allocation_expires_stale_pledges_and_zero_allocates_fully_pledged_need(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = [
            {"disaster_id": 1},  # priority_runs lookup
            {"run_id": 81},      # INSERT INTO allocation_runs RETURNING run_id
        ]
        cur.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],                   # priority_scores
            [],                                                            # open net needs: 30 unmet - 30 active pledge -> 0
            [{"hub_id": 1, "item_id": 5, "qty_usable": 30}],              # hub 1 stock 30 for item 5
            [{"camp_id": 1, "hub_id": 1}],                                 # camp_hub_assignments
            [],                                                            # camp_hub_blocks
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],               # ST_Distance
        ]

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()

        sqls = [c.args[0] for c in cur.execute.call_args_list]
        lock_idx = next(i for i, s in enumerate(sqls) if "pg_advisory_xact_lock" in s)
        self.assertIn("UPDATE donations", sqls[lock_idx + 1])
        self.assertIn("SET status = 'expired'", sqls[lock_idx + 1])

        needs_idx = next(i for i, s in enumerate(sqls) if "camp_item_needs" in s)
        self.assertLess(lock_idx + 1, needs_idx)
        self.assertIn("linked_pledges", sqls[needs_idx])
        self.assertIn("unlinked_pledges", sqls[needs_idx])

        self.assertEqual(summary["allocations"], [])
        self.assertEqual(summary["allocations_count"], 0)
        self.assertEqual(summary["shortages"], [])
        self.assertFalse(any("INSERT INTO allocations" in s for s in sqls))
        self.assertFalse(any("UPDATE stock" in s for s in sqls))

    def test_run_allocation_hub_stock_sql_filters_by_disaster_id(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = [
            {"disaster_id": 2},
            {"qty_available": 30},
            {"run_id": 90},
            {"allocation_id": 901},
        ]
        cur.fetchall.side_effect = [
            [{"camp_id": 1, "rank": 1, "score": 80.0}],
            [{"camp_id": 1, "item_id": 5, "still_needed": 30, "has_emergency": False, "has_override": False}],
            [{"hub_id": 1, "item_id": 5, "qty_usable": 30}],
            [{"camp_id": 1, "hub_id": 1}],
            [],
            [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
            [{"batch_id": 11, "donation_id": 1, "expiry_date": None, "qty_remaining": 30}],
            [{"request_id": 50, "request_item_id": 500, "qty_requested": 30, "qty_allocated": 0, "net_ri": 30}],
            [{"qty_requested": 30, "qty_allocated": 30, "approval_status": "approved"}],
        ]

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=2)
        conn.commit.assert_called_once()
        self.assertEqual(summary["disaster_id"], 2)

        hub_stock_call = next(
            c for c in cur.execute.call_args_list
            if "FROM stock s" in str(c.args[0]) and "JOIN disaster_hubs dh" in str(c.args[0])
        )
        self.assertIn("dh.disaster_id = %s", str(hub_stock_call.args[0]))
        self.assertEqual(hub_stock_call.args[1], (2,))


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

    def test_pool_100_sequential_cycles_do_not_exhaust_maxconn_10(self):
        import database
        from psycopg2.pool import PoolError

        class _MaxConnFakePool:
            def __init__(self, maxconn=10):
                self.closed = False
                self.maxconn = maxconn
                self.checked_out = 0
                self.get_calls = 0
                self.put_calls = 0
                self.raw_conn = MagicMock()
                self.raw_conn.closed = 0

            def getconn(self):
                if self.checked_out >= self.maxconn:
                    raise PoolError("connection pool exhausted")
                self.get_calls += 1
                self.checked_out += 1
                return self.raw_conn

            def putconn(self, conn, close=False):
                self.put_calls += 1
                self.checked_out -= 1

        fake_pool = _MaxConnFakePool(maxconn=10)
        with patch.object(database, "_pool", None), patch(
            "database.ThreadedConnectionPool", return_value=fake_pool
        ):
            try:
                for _ in range(100):
                    conn = database.get_conn()
                    self.assertLessEqual(fake_pool.checked_out, 10)
                    conn.close()
            finally:
                database._pool = None

        self.assertEqual(fake_pool.checked_out, 0)
        self.assertEqual(fake_pool.get_calls, 100)
        self.assertEqual(fake_pool.put_calls, 100)
        self.assertEqual(fake_pool.raw_conn.rollback.call_count, 100)
        fake_pool.raw_conn.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()