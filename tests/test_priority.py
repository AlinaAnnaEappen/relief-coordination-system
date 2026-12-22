"""
test_priority.py (Owner: Member C)
==================================
Unit tests for the SAW Priority Engine (engines/priority_engine.py).

Checks all mathematical contracts and edge cases defined in Section 8 of the Guide:
1. Section 8.4 Worked Example (Benchmark: score ≈ 73.92)
2. Zero occupancy (no division by zero)
3. Single camp normalization (people = 1.0)
4. Missing last_supply_at (falls back to created_at)
5. Time capping (elapsed hours capped at 72 hours)
6. Tie-breaking rules (oldest open request date, then lower camp_id)
7. Weight validation (raises ValueError if weights don't sum to 1.0)
"""

import json
import math
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import sys
import os

from fastapi.testclient import TestClient

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import config
import deps
from database import get_conn
from deps import make_session_payload, serializer
from engines.priority_engine import compute_priority, validate_weights, DEFAULT_SAW_WEIGHTS
from main import app
from routers import priority_router
from routers.priority_router import (
    build_priority_score_rows,
    insert_priority_scores_batch,
    resolve_effective_damage_and_tier,
)


def _bench_limit(strict_limit, tolerant_limit=None):
    """Return strict wall-clock limit when RUN_STRICT_BENCHMARKS=1, else a tolerant limit."""
    if os.environ.get("RUN_STRICT_BENCHMARKS") == "1":
        return strict_limit
    if tolerant_limit is not None:
        return tolerant_limit
    return strict_limit * 5.0


class TestPriorityEngine(unittest.TestCase):

    def setUp(self):
        self.now = datetime(2026, 8, 15, 12, 0, 0)

    def test_worked_example_section_8_4(self):
        """
        Verify the exact worked example from Guide Section 8.4:
        Camp X with occupancy 400 (max in district 500), 180 vulnerable,
        damage 4, access 5, last supplied 48h ago, escalated request.
        Expected composite score is ~73.92.
        """
        camps = [
            # Camp X
            {
                "camp_id": 1,
                "occupancy": 400,
                "children_count": 90,
                "elderly_count": 60,
                "pregnant_count": 10,
                "disabled_count": 20,
                "damage_level": 4,
                "access_difficulty": 5,
                "last_supply_at": self.now - timedelta(hours=48),
                "created_at": self.now - timedelta(hours=96),
                "has_escalation": True,
                "oldest_open_request_at": self.now - timedelta(hours=10),
            },
            # Dummy Camp Y with max occupancy 500 to establish the denominator
            {
                "camp_id": 2,
                "occupancy": 500,
                "children_count": 50,
                "elderly_count": 20,
                "pregnant_count": 5,
                "disabled_count": 5,
                "damage_level": 1,
                "access_difficulty": 1,
                "last_supply_at": self.now - timedelta(hours=2),
                "created_at": self.now - timedelta(hours=24),
                "has_escalation": False,
                "oldest_open_request_at": None,
            },
        ]

        results = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now, time_cap_hours=72)
        camp_x_res = next(r for r in results if r["camp_id"] == 1)

        # Expected score is 73.92 (within 0.05 tolerance for rounding differences)
        self.assertAlmostEqual(camp_x_res["score"], 73.92, delta=0.05)

        # Verify criterion breakdown values
        breakdown = camp_x_res["breakdown"]
        self.assertAlmostEqual(breakdown["people"], 0.80, delta=0.01)       # 400 / 500
        self.assertAlmostEqual(breakdown["vulnerable"], 0.45, delta=0.01)   # 180 / 400
        self.assertAlmostEqual(breakdown["damage"], 0.75, delta=0.01)       # (4 - 1) / 4
        self.assertAlmostEqual(breakdown["access"], 1.00, delta=0.01)       # (5 - 1) / 4
        self.assertAlmostEqual(breakdown["time"], 48.0 / 72.0, delta=0.01)  # 48 / 72
        self.assertEqual(breakdown["escalation"], 1.0)                      # True -> 1.0

    def test_zero_occupancy_no_division_by_zero(self):
        """Verify camp with 0 occupancy gracefully returns 0 for people and vulnerable."""
        camps = [
            {
                "camp_id": 1,
                "occupancy": 0,
                "children_count": 0,
                "elderly_count": 0,
                "pregnant_count": 0,
                "disabled_count": 0,
                "damage_level": 3,
                "access_difficulty": 3,
                "last_supply_at": self.now,
                "created_at": self.now,
                "has_escalation": False,
                "oldest_open_request_at": None,
            }
        ]
        results = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["breakdown"]["people"], 0.0)
        self.assertEqual(results[0]["breakdown"]["vulnerable"], 0.0)

    def test_single_camp_normalization(self):
        """Guide Section 8.5: If only one camp exists, people = 1.0 if occupancy > 0."""
        camps = [
            {
                "camp_id": 5,
                "occupancy": 75,
                "children_count": 10,
                "elderly_count": 5,
                "pregnant_count": 2,
                "disabled_count": 1,
                "damage_level": 2,
                "access_difficulty": 2,
                "last_supply_at": self.now,
                "created_at": self.now,
                "has_escalation": False,
                "oldest_open_request_at": None,
            }
        ]
        results = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        self.assertEqual(results[0]["breakdown"]["people"], 1.0)

    def test_missing_last_supply_at_uses_created_at(self):
        """Guide Section 8.1: If last_supply_at is empty/None, use created_at."""
        camps = [
            {
                "camp_id": 1,
                "occupancy": 100,
                "children_count": 0,
                "elderly_count": 0,
                "pregnant_count": 0,
                "disabled_count": 0,
                "damage_level": 1,
                "access_difficulty": 1,
                "last_supply_at": None,
                "created_at": self.now - timedelta(hours=36),
                "has_escalation": False,
                "oldest_open_request_at": None,
            }
        ]
        results = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now, time_cap_hours=72)
        # 36 hours elapsed / 72 hours cap = 0.5
        self.assertAlmostEqual(results[0]["breakdown"]["time"], 0.5, delta=0.01)

    def test_time_capping(self):
        """Guide Section 8.1: Elapsed time beyond 72 hours must cap at 1.0."""
        camps = [
            {
                "camp_id": 1,
                "occupancy": 100,
                "children_count": 0,
                "elderly_count": 0,
                "pregnant_count": 0,
                "disabled_count": 0,
                "damage_level": 1,
                "access_difficulty": 1,
                "last_supply_at": self.now - timedelta(hours=120),  # 120h > 72h
                "created_at": self.now - timedelta(hours=200),
                "has_escalation": False,
                "oldest_open_request_at": None,
            }
        ]
        results = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now, time_cap_hours=72)
        self.assertEqual(results[0]["breakdown"]["time"], 1.0)

    def test_tie_breaking(self):
        """
        Guide Section 8.5: When scores are tied:
        1. Camp with older oldest_open_request_at ranks higher.
        2. If still tied, lower camp_id ranks higher.
        """
        camp_a = {
            "camp_id": 10,
            "occupancy": 100,
            "children_count": 0,
            "elderly_count": 0,
            "pregnant_count": 0,
            "disabled_count": 0,
            "damage_level": 1,
            "access_difficulty": 1,
            "last_supply_at": self.now,
            "created_at": self.now,
            "has_escalation": False,
            "oldest_open_request_at": self.now - timedelta(hours=5),  # newer request
        }
        camp_b = {
            "camp_id": 20,
            "occupancy": 100,
            "children_count": 0,
            "elderly_count": 0,
            "pregnant_count": 0,
            "disabled_count": 0,
            "damage_level": 1,
            "access_difficulty": 1,
            "last_supply_at": self.now,
            "created_at": self.now,
            "has_escalation": False,
            "oldest_open_request_at": self.now - timedelta(hours=20),  # older request -> wins
        }

        results = compute_priority([camp_a, camp_b], weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        # Scores are identical, so Camp B (older request) should be Rank 1
        self.assertEqual(results[0]["camp_id"], 20)
        self.assertEqual(results[0]["rank"], 1)
        self.assertEqual(results[1]["camp_id"], 10)
        self.assertEqual(results[1]["rank"], 2)

    def test_tie_breaking_equal_timestamp_prefers_lower_camp_id_deterministically(self):
        """When score and oldest_open_request_at are both tied, lower camp_id always wins."""
        same_ts = self.now - timedelta(hours=8)
        base = {
            "occupancy": 100,
            "children_count": 0,
            "elderly_count": 0,
            "pregnant_count": 0,
            "disabled_count": 0,
            "damage_level": 2,
            "access_difficulty": 1,
            "last_supply_at": self.now,
            "created_at": self.now,
            "has_escalation": False,
            "oldest_open_request_at": same_ts,
        }
        r1 = compute_priority([{**base, "camp_id": 30}, {**base, "camp_id": 5}, {**base, "camp_id": 15}], weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        r2 = compute_priority([{**base, "camp_id": 15}, {**base, "camp_id": 30}, {**base, "camp_id": 5}], weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        self.assertEqual([r["camp_id"] for r in r1], [5, 15, 30])
        self.assertEqual(r1, r2)

    def test_weights_validation_error(self):
        """Weights must sum to 1.00; invalid weights must raise ValueError."""
        invalid_weights = {
            "people": 0.30,
            "vulnerable": 0.30,
            "damage": 0.20,
            "access": 0.15,
            "time": 0.10,
            "escalation": 0.10,  # Total = 1.15
        }
        with self.assertRaises(ValueError):
            validate_weights(invalid_weights)


class _FakePriorityCursor:
    """In-memory fake cursor capturing SQL calls and serving canned SELECT results."""

    def __init__(self, dataset_rows, run_meta=None):
        self._dataset = list(dataset_rows)
        self._run_meta = run_meta
        self._rows = []
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if "SELECT disaster_id" in sql and "FROM disasters" in sql:
            self._rows = [(1,)]
        elif "FROM disaster_camps dc" in sql and "WHERE dc.disaster_id = %s" in sql:
            self._rows = list(self._dataset)
        elif "INSERT INTO priority_runs" in sql:
            self._rows = [(99,)]
        elif "FROM priority_runs pr" in sql:
            self._rows = [self._run_meta] if self._run_meta is not None else []
        elif "SELECT COUNT(*)" in sql and "FROM priority_scores ps" in sql:
            filtered = self._filter_by_district(sql, params)
            self._rows = [(len(filtered),)]
        elif "FROM priority_scores ps" in sql and "LIMIT %s OFFSET %s" in sql:
            filtered = self._filter_by_district(sql, params)
            limit = int(params[-2])
            offset = int(params[-1])
            self._rows = filtered[offset : offset + limit]
        else:
            self._rows = []

    def _filter_by_district(self, sql, params):
        if "d.district_id = %s" in sql:
            target_id = int(params[-3] if "LIMIT %s OFFSET %s" in sql else params[-1])
            return [r for r in self._dataset if r["district_id"] == target_id]
        if "LOWER(d.name) = LOWER(%s)" in sql:
            target_name = str(params[-3] if "LIMIT %s OFFSET %s" in sql else params[-1]).lower()
            return [r for r in self._dataset if r["district"].lower() == target_name]
        return list(self._dataset)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        if self._rows and isinstance(self._rows[0], dict):
            return [
                (
                    r["rank"],
                    r["score"],
                    json.dumps(r["breakdown"]),
                    r["camp_id"],
                    r["name"],
                    r["district"],
                    r["occupancy"],
                    r["has_escalation"],
                    r.get("damage_override", False),
                    r.get("damage_assessment_json"),
                )
                for r in self._rows
            ]
        return list(self._rows)


class _FakePriorityConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self, cursor_factory=None):
        return self._cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def _make_1000_camp_contexts(now: datetime):
    camps = []
    for cid in range(1, 1001):
        occ = 50 + (cid % 450)
        camps.append(
            {
                "camp_id": cid,
                "occupancy": occ,
                "children_count": occ // 5,
                "elderly_count": occ // 10,
                "pregnant_count": cid % 5,
                "disabled_count": cid % 4,
                "damage_level": 1 + (cid % 5),
                "access_difficulty": 1 + ((cid * 3) % 5),
                "last_supply_at": now - timedelta(hours=cid % 72),
                "created_at": now - timedelta(hours=96),
                "has_escalation": (cid % 7 == 0),
                "oldest_open_request_at": now - timedelta(hours=1 + (cid % 48)),
            }
        )
    return camps


class TestPriorityScaleAndBatchInsert(unittest.TestCase):

    def setUp(self):
        self.now = datetime(2026, 12, 13, 10, 0, 0)
        self.original_bypass = config.DEV_BYPASS_LOGIN

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_simulate_1000_camps_ranking_deterministic(self):
        camps = _make_1000_camp_contexts(self.now)
        ranked = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        self.assertEqual(len(ranked), 1000)
        self.assertEqual(len({r["camp_id"] for r in ranked}), 1000)
        self.assertEqual([r["rank"] for r in ranked], list(range(1, 1001)))
        for item in ranked:
            self.assertTrue(math.isfinite(item["score"]))
            self.assertGreaterEqual(item["score"], 0.0)
            self.assertLessEqual(item["score"], 100.0)

    def test_batch_rows_match_legacy_per_row_tuples(self):
        camps = _make_1000_camp_contexts(self.now)[:25]
        ranked = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        run_id = 42
        legacy_rows = [
            (
                run_id,
                item["camp_id"],
                item["score"],
                item["rank"],
                json.dumps(item["breakdown"]),
            )
            for item in ranked
        ]
        batch_rows = build_priority_score_rows(run_id, ranked)
        self.assertEqual(batch_rows, legacy_rows)

    def test_batch_insert_single_execute_values_call_and_zero_guard(self):
        class _DummyCur:
            pass

        with patch("routers.priority_router.psycopg2.extras.execute_values") as mock_ev:
            self.assertEqual(insert_priority_scores_batch(_DummyCur(), 1, []), 0)
            self.assertEqual(mock_ev.call_count, 0)

        # Full POST /priority/run with 1,000 camps -> exactly one execute_values call, zero per-row INSERTs
        db_rows = []
        for cid in range(1, 1001):
            occ = 50 + (cid % 450)
            db_rows.append(
                (
                    cid,
                    f"Camp {cid}",
                    "Alappuzha" if cid % 2 == 0 else "Ernakulam",
                    occ,
                    occ // 5,
                    occ // 10,
                    cid % 5,
                    cid % 4,
                    1 + (cid % 5),
                    1 + ((cid * 3) % 5),
                    self.now - timedelta(hours=cid % 72),
                    self.now - timedelta(hours=96),
                    (cid % 7 == 0),
                    self.now - timedelta(hours=1 + (cid % 48)),
                    False,
                    None,
                )
            )
        cur = _FakePriorityCursor(db_rows)
        conn = _FakePriorityConn(cur)
        config.DEV_BYPASS_LOGIN = True

        with (
            patch.object(priority_router, "get_conn", return_value=conn),
            patch("routers.priority_router.psycopg2.extras.execute_values") as mock_ev,
        ):
            resp = TestClient(app).post("/priority/run", headers={"Accept": "application/json"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["camps_ranked"], 1000)
        self.assertTrue(conn.committed)
        self.assertEqual(mock_ev.call_count, 1)
        self.assertEqual(len(mock_ev.call_args[0][2]), 1000)
        per_row_inserts = [
            sql for sql, _ in cur.executed if "INSERT INTO priority_scores" in sql
        ]
        self.assertEqual(per_row_inserts, [])

    def test_bulk_insert_1000_camps_under_100ms_and_rollback(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM priority_scores;")
                before_scores = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM priority_runs;")
                before_runs = int(cur.fetchone()[0])

                cur.execute("SELECT camp_id FROM camps ORDER BY camp_id ASC LIMIT 1000;")
                real_camp_ids = [int(r[0]) for r in cur.fetchall()]
                self.assertEqual(len(real_camp_ids), 1000)

                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])

                camps = _make_1000_camp_contexts(self.now)
                for idx, cid in enumerate(real_camp_ids):
                    camps[idx]["camp_id"] = cid
                ranked = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)

                # Warm up cursor / statement path once on a rolled-back savepoint
                cur.execute("SAVEPOINT warmup_sp;")
                cur.execute(
                    """
                    INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                    VALUES (%s, %s, NULL, %s)
                    RETURNING run_id;
                    """,
                    (disaster_id, self.now, json.dumps(DEFAULT_SAW_WEIGHTS)),
                )
                warm_run_id = int(cur.fetchone()[0])
                insert_priority_scores_batch(cur, warm_run_id, ranked, page_size=1000)
                cur.execute("ROLLBACK TO SAVEPOINT warmup_sp;")

                # Timed 1,000-row bulk insert inside the uncommitted transaction
                cur.execute(
                    """
                    INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                    VALUES (%s, %s, NULL, %s)
                    RETURNING run_id;
                    """,
                    (disaster_id, self.now, json.dumps(DEFAULT_SAW_WEIGHTS)),
                )
                bench_run_id = int(cur.fetchone()[0])

                t0 = time.perf_counter()
                inserted = insert_priority_scores_batch(cur, bench_run_id, ranked, page_size=1000)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                print(f"[BENCHMARK] 1000-row priority_scores execute_values insert: {elapsed_ms:.2f} ms")

                self.assertEqual(inserted, 1000)
                limit_ms = _bench_limit(100.0, 500.0)
                self.assertLess(elapsed_ms, limit_ms, f"Bulk insert took {elapsed_ms:.2f} ms (>= {limit_ms:.1f} ms)")
        finally:
            conn.rollback()
            conn.close()

        # Verify no rows were left in relief_phase2 after rollback
        verify_conn = get_conn()
        try:
            with verify_conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM priority_scores;")
                after_scores = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM priority_runs;")
                after_runs = int(cur.fetchone()[0])
            self.assertEqual(after_scores, before_scores)
            self.assertEqual(after_runs, before_runs)
        finally:
            verify_conn.close()


class TestPriorityLatestPaginationDistrictAndOverride(unittest.TestCase):

    def setUp(self):
        self.now = datetime(2026, 12, 13, 10, 0, 0)
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.run_meta = (10, self.now, json.dumps(DEFAULT_SAW_WEIGHTS), "Admin User", "admin1")

        # 125 deterministic ranked camps across Alappuzha (district_id=1) and Ernakulam (district_id=2)
        self.dataset = []
        for rank in range(1, 126):
            is_alappuzha = rank % 2 == 1
            self.dataset.append(
                {
                    "rank": rank,
                    "score": round(100.0 - rank * 0.5, 2),
                    "breakdown": {"people": 0.5, "vulnerable": 0.2, "damage": 0.5, "access": 0.25, "time": 0.1, "escalation": 0.0},
                    "camp_id": 1000 + rank,
                    "name": f"Relief Camp {rank}",
                    "district_id": 1 if is_alappuzha else 2,
                    "district": "Alappuzha" if is_alappuzha else "Ernakulam",
                    "occupancy": 100 + rank,
                    "has_escalation": False,
                    "damage_override": (rank == 1),
                    "damage_assessment_json": {"scores": {"tier": "Severe"}} if rank == 1 else None,
                }
            )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def _client_with_dataset(self):
        cur = _FakePriorityCursor(self.dataset, run_meta=self.run_meta)
        conn = _FakePriorityConn(cur)
        return conn

    def test_latest_pagination_defaults_pages_boundaries_and_422(self):
        config.DEV_BYPASS_LOGIN = True
        headers = {"Accept": "application/json"}

        with patch.object(priority_router, "get_conn", side_effect=self._client_with_dataset):
            client = TestClient(app)

            # Default per_page=50, page=1
            r1 = client.get("/priority/latest", headers=headers)
            self.assertEqual(r1.status_code, 200)
            d1 = r1.json()
            self.assertEqual(len(d1["ranking"]), 50)
            self.assertEqual(d1["total_count"], 125)
            self.assertEqual(d1["total_pages"], 3)
            self.assertEqual(d1["page"], 1)
            self.assertEqual(d1["per_page"], 50)
            self.assertIsNone(d1["district"])
            self.assertEqual(d1["pagination"], {
                "page": 1,
                "per_page": 50,
                "total": 125,
                "total_count": 125,
                "total_pages": 3,
                "district": None,
            })

            # Page 2 and partial last Page 3 -> collect all pages and compare to full ordered list
            r2 = client.get("/priority/latest?page=2&per_page=50", headers=headers)
            r3 = client.get("/priority/latest?page=3&per_page=50", headers=headers)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(len(r2.json()["ranking"]), 50)
            self.assertEqual(len(r3.json()["ranking"]), 25)

            collected_ids = [
                row["camp_id"]
                for resp in (r1, r2, r3)
                for row in resp.json()["ranking"]
            ]
            expected_ids = [r["camp_id"] for r in self.dataset]
            self.assertEqual(collected_ids, expected_ids)

            # Page beyond last -> 200 with empty list, valid top-level and alias pagination
            r4 = client.get("/priority/latest?page=4&per_page=50", headers=headers)
            self.assertEqual(r4.status_code, 200)
            d4 = r4.json()
            self.assertEqual(d4["ranking"], [])
            self.assertEqual(d4["total_count"], 125)
            self.assertEqual(d4["total_pages"], 3)
            self.assertEqual(d4["page"], 4)
            self.assertEqual(d4["per_page"], 50)
            self.assertEqual(d4["pagination"]["total"], 125)
            self.assertEqual(d4["pagination"]["total_count"], 125)
            self.assertEqual(d4["pagination"]["total_pages"], 3)

            # Validation errors -> 422 (per_page capped at 50)
            self.assertEqual(client.get("/priority/latest?page=0", headers=headers).status_code, 422)
            self.assertEqual(client.get("/priority/latest?per_page=0", headers=headers).status_code, 422)
            self.assertEqual(client.get("/priority/latest?per_page=51", headers=headers).status_code, 422)

    def test_latest_district_filter_by_name_case_insensitive_id_and_unknown(self):
        config.DEV_BYPASS_LOGIN = True
        headers = {"Accept": "application/json"}

        with patch.object(priority_router, "get_conn", side_effect=self._client_with_dataset):
            client = TestClient(app)

            # Mixed-case district name (per_page capped at 50; 63 matching rows -> 2 pages)
            r_name_p1 = client.get("/priority/latest?district=aLaPpUzHa&per_page=50&page=1", headers=headers)
            r_name_p2 = client.get("/priority/latest?district=aLaPpUzHa&per_page=50&page=2", headers=headers)
            self.assertEqual(r_name_p1.status_code, 200)
            self.assertEqual(r_name_p2.status_code, 200)
            body_name = r_name_p1.json()
            self.assertEqual(body_name["total_count"], 63)
            self.assertEqual(body_name["total_pages"], 2)
            self.assertEqual(body_name["district"], "aLaPpUzHa")
            self.assertEqual(body_name["pagination"]["total"], 63)
            self.assertEqual(body_name["pagination"]["total_count"], 63)
            self.assertEqual(body_name["pagination"]["district"], "aLaPpUzHa")
            name_rows = body_name["ranking"] + r_name_p2.json()["ranking"]
            self.assertEqual(len(name_rows), 63)
            self.assertTrue(all(x["district"] == "Alappuzha" for x in name_rows))

            # Integer district_id=1 (Alappuzha)
            r_id_p1 = client.get("/priority/latest?district=1&per_page=50&page=1", headers=headers)
            r_id_p2 = client.get("/priority/latest?district=1&per_page=50&page=2", headers=headers)
            self.assertEqual(r_id_p1.status_code, 200)
            self.assertEqual(r_id_p2.status_code, 200)
            self.assertEqual(r_id_p1.json()["total_count"], 63)
            self.assertEqual(r_id_p1.json()["district"], "1")
            id_rows = r_id_p1.json()["ranking"] + r_id_p2.json()["ranking"]
            self.assertEqual(
                [x["camp_id"] for x in id_rows],
                [x["camp_id"] for x in name_rows],
            )

            # Unknown district -> 200 empty list, total_count=0, total_pages=1
            r_unk = client.get("/priority/latest?district=Atlantis", headers=headers)
            self.assertEqual(r_unk.status_code, 200)
            b_unk = r_unk.json()
            self.assertEqual(b_unk["ranking"], [])
            self.assertEqual(b_unk["total_count"], 0)
            self.assertEqual(b_unk["total_pages"], 1)
            self.assertEqual(b_unk["district"], "Atlantis")
            self.assertEqual(b_unk["pagination"]["total"], 0)
            self.assertEqual(b_unk["pagination"]["total_count"], 0)
            self.assertEqual(b_unk["pagination"]["total_pages"], 1)

    def test_latest_total_pages_formula_and_zero_count(self):
        config.DEV_BYPASS_LOGIN = True
        headers = {"Accept": "application/json"}

        # Empty run / 0 rows -> total_count=0, total_pages=1
        empty_conn = _FakePriorityConn(_FakePriorityCursor([], run_meta=None))
        with patch.object(priority_router, "get_conn", return_value=empty_conn):
            r_empty = TestClient(app).get("/priority/latest", headers=headers)
        self.assertEqual(r_empty.status_code, 200)
        b_empty = r_empty.json()
        self.assertEqual(b_empty["ranking"], [])
        self.assertEqual(b_empty["total_count"], 0)
        self.assertEqual(b_empty["total_pages"], 1)
        self.assertEqual(b_empty["page"], 1)
        self.assertEqual(b_empty["per_page"], 50)
        self.assertIsNone(b_empty["district"])
        self.assertEqual(b_empty["pagination"]["total_count"], 0)
        self.assertEqual(b_empty["pagination"]["total"], 0)
        self.assertEqual(b_empty["pagination"]["total_pages"], 1)

        # Formula examples: (12, 5)->3, (100, 50)->2, (101, 50)->3
        for total_rows, per_page, expected_pages in ((12, 5, 3), (100, 50, 2), (101, 50, 3)):
            subset = self.dataset[:total_rows]
            subset_conn = _FakePriorityConn(_FakePriorityCursor(subset, run_meta=self.run_meta))
            with patch.object(priority_router, "get_conn", return_value=subset_conn):
                resp = TestClient(app).get(f"/priority/latest?per_page={per_page}", headers=headers)
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body["total_count"], total_rows)
            self.assertEqual(body["total_pages"], expected_pages)
            self.assertEqual(body["per_page"], per_page)
            self.assertEqual(body["pagination"]["total_count"], total_rows)
            self.assertEqual(body["pagination"]["total"], total_rows)
            self.assertEqual(body["pagination"]["total_pages"], expected_pages)

    def test_damage_override_and_assessment_tier_context_and_output(self):
        # Pure helper check
        eff_ovr, flag_ovr, tier_ovr = resolve_effective_damage_and_tier(
            5, True, {"scores": {"tier": "Minor"}, "computed_levels": {"damage_level": 2}}
        )
        self.assertEqual((eff_ovr, flag_ovr, tier_ovr), (5, True, "Minor"))

        eff_no_ovr, flag_no_ovr, tier_no_ovr = resolve_effective_damage_and_tier(
            2, False, {"scores": {"tier": "Minor"}, "computed_levels": {"damage_level": 2}}
        )
        self.assertEqual((eff_no_ovr, flag_no_ovr, tier_no_ovr), (2, False, "Minor"))

        eff_plain, flag_plain, tier_plain = resolve_effective_damage_and_tier(3, False, None)
        self.assertEqual((eff_plain, flag_plain, tier_plain), (3, False, None))

        # End-to-end POST /priority/run scoring check:
        # Camp 1 has damage_override=True (manual damage_level=5, computed=2, tier="Minor")
        # Camp 2 has damage_override=False (damage_level=2, computed=2, tier="Minor")
        # Camp 3 has no assessment (damage_override=False, damage_level=2, json=None)
        db_rows = [
            (1, "Camp Override", "Alappuzha", 100, 10, 10, 0, 0, 5, 2, self.now, self.now, False, None, True, json.dumps({"scores": {"tier": "Minor"}, "computed_levels": {"damage_level": 2}})),
            (2, "Camp Assessed", "Alappuzha", 100, 10, 10, 0, 0, 2, 2, self.now, self.now, False, None, False, json.dumps({"scores": {"tier": "Minor"}, "computed_levels": {"damage_level": 2}})),
            (3, "Camp Legacy", "Alappuzha", 100, 10, 10, 0, 0, 2, 2, self.now, self.now, False, None, False, None),
        ]
        cur = _FakePriorityCursor(db_rows)
        conn = _FakePriorityConn(cur)
        config.DEV_BYPASS_LOGIN = True

        with (
            patch.object(priority_router, "get_conn", return_value=conn),
            patch("routers.priority_router.psycopg2.extras.execute_values"),
        ):
            resp = TestClient(app).post("/priority/run", headers={"Accept": "application/json"})

        self.assertEqual(resp.status_code, 200)
        rankings = resp.json()["rankings"]
        by_id = {r["camp_id"]: r for r in rankings}
        self.assertEqual(by_id[1]["breakdown"]["damage"], 1.0)  # effective level 5 -> (5-1)/4 = 1.0
        self.assertTrue(by_id[1]["damage_override"])
        self.assertEqual(by_id[1]["assessment_tier"], "Minor")
        self.assertEqual(by_id[2]["breakdown"]["damage"], 0.25)  # level 2 -> (2-1)/4 = 0.25
        self.assertFalse(by_id[2]["damage_override"])
        self.assertEqual(by_id[2]["assessment_tier"], "Minor")
        self.assertEqual(by_id[3]["breakdown"]["damage"], 0.25)
        self.assertFalse(by_id[3]["damage_override"])
        self.assertIsNone(by_id[3]["assessment_tier"])

    def test_latest_preserves_existing_keys_and_rbac(self):
        headers = {"Accept": "application/json"}
        config.DEV_BYPASS_LOGIN = False

        users_by_id = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
        }

        with (
            patch.object(priority_router, "get_conn", side_effect=self._client_with_dataset),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: users_by_id.get(uid)),
        ):
            client = TestClient(app)

            # Unauthenticated -> 401
            self.assertEqual(client.get("/priority/latest", headers=headers).status_code, 401)

            # Non-admin (camp_officer) -> 403
            off_tok = serializer.dumps(make_session_payload(users_by_id[2]))
            client.cookies.set("session_user", off_tok)
            self.assertEqual(client.get("/priority/latest", headers=headers).status_code, 403)

            # Admin -> 200 with existing keys ("run", "ranking") + "pagination" + item override/tier keys
            adm_tok = serializer.dumps(make_session_payload(users_by_id[1]))
            client.cookies.set("session_user", adm_tok)
            resp = client.get("/priority/latest", headers=headers)
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertIn("run", body)
            self.assertIn("ranking", body)
            self.assertIn("total_count", body)
            self.assertIn("total_pages", body)
            self.assertIn("page", body)
            self.assertIn("per_page", body)
            self.assertIn("district", body)
            self.assertIn("pagination", body)
            self.assertEqual(body["pagination"]["total"], body["total_count"])
            self.assertEqual(body["pagination"]["total_count"], body["total_count"])
            self.assertEqual(body["pagination"]["total_pages"], body["total_pages"])
            first = body["ranking"][0]
            for expected_key in (
                "rank", "score", "breakdown", "camp_id", "name", "district",
                "occupancy", "has_escalation", "damage_override", "assessment_tier"
            ):
                self.assertIn(expected_key, first)
            self.assertTrue(first["damage_override"])
            self.assertEqual(first["assessment_tier"], "Severe")

            # HTML Accept still renders template cleanly with top-level pagination context
            with patch.object(
                priority_router.templates,
                "TemplateResponse",
                wraps=priority_router.templates.TemplateResponse,
            ) as spy_tpl:
                html_resp = client.get("/priority/latest", headers={"Accept": "text/html"})
                self.assertEqual(html_resp.status_code, 200)
                tpl_ctx = spy_tpl.call_args.kwargs["context"]
                self.assertEqual(tpl_ctx["total_count"], 125)
                self.assertEqual(tpl_ctx["total_pages"], 3)
                self.assertEqual(tpl_ctx["page"], 1)
                self.assertEqual(tpl_ctx["per_page"], 50)
                self.assertIsNone(tpl_ctx["district"])


class _CountingCursorProxy:
    """Transparent psycopg2 cursor wrapper counting executed SQL statements."""

    def __init__(self, inner):
        self._inner = inner
        self.executed_sqls = []

    def execute(self, sql, vars=None):
        self.executed_sqls.append(str(sql))
        return self._inner.execute(sql, vars)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class TestDay6PriorityBatchBenchmarkAndEdgeCases(unittest.TestCase):

    def setUp(self):
        self.now = datetime(2026, 12, 14, 10, 0, 0)

    def _build_1000_camps_with_edge_cases(self, real_camp_ids):
        camps = _make_1000_camp_contexts(self.now)
        for idx, cid in enumerate(real_camp_ids):
            camps[idx]["camp_id"] = cid
        # Edge case 0: zero occupancy, zero capacity, no requests
        camps[0]["occupancy"] = 0
        camps[0]["capacity"] = 0
        camps[0]["children_count"] = 0
        camps[0]["elderly_count"] = 0
        camps[0]["pregnant_count"] = 0
        camps[0]["disabled_count"] = 0
        camps[0]["has_escalation"] = False
        camps[0]["oldest_open_request_at"] = None
        # Edge case 1: positive occupancy with zero capacity, no requests
        camps[1]["capacity"] = 0
        camps[1]["has_escalation"] = False
        camps[1]["oldest_open_request_at"] = None
        return camps

    def test_edge_case_camps_zero_occ_zero_cap_no_requests(self):
        camps = [
            {
                "camp_id": 101,
                "occupancy": 0,
                "capacity": 0,
                "children_count": 0,
                "elderly_count": 0,
                "pregnant_count": 0,
                "disabled_count": 0,
                "damage_level": 1,
                "access_difficulty": 1,
                "last_supply_at": self.now,
                "created_at": self.now,
                "has_escalation": False,
                "oldest_open_request_at": None,
            },
            {
                "camp_id": 102,
                "occupancy": 120,
                "capacity": 0,
                "children_count": 20,
                "elderly_count": 10,
                "pregnant_count": 0,
                "disabled_count": 0,
                "damage_level": 3,
                "access_difficulty": 2,
                "last_supply_at": None,
                "created_at": self.now - timedelta(hours=12),
                "has_escalation": False,
                "oldest_open_request_at": None,
            },
        ]
        ranked = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
        self.assertEqual(len(ranked), 2)
        for row in ranked:
            self.assertTrue(math.isfinite(row["score"]))
            self.assertGreaterEqual(row["score"], 0.0)
            self.assertLessEqual(row["score"], 100.0)
            for val in row["breakdown"].values():
                self.assertTrue(math.isfinite(val))

    def test_day6_1000_camp_end_to_end_scoring_and_batch_insert_benchmark(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM priority_scores;")
                before_scores = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM priority_runs;")
                before_runs = int(cur.fetchone()[0])

                cur.execute("SELECT camp_id FROM camps ORDER BY camp_id ASC LIMIT 1000;")
                real_camp_ids = [int(r[0]) for r in cur.fetchall()]
                self.assertEqual(len(real_camp_ids), 1000)

                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])

                camps = self._build_1000_camps_with_edge_cases(real_camp_ids)

                # Warm up statement path inside a rolled-back savepoint
                warm_ranked = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
                cur.execute("SAVEPOINT day6_bench_warm;")
                cur.execute(
                    """
                    INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                    VALUES (%s, %s, NULL, %s)
                    RETURNING run_id;
                    """,
                    (disaster_id, self.now, json.dumps(DEFAULT_SAW_WEIGHTS)),
                )
                warm_run_id = int(cur.fetchone()[0])
                insert_priority_scores_batch(cur, warm_run_id, warm_ranked, page_size=1000)
                cur.execute("ROLLBACK TO SAVEPOINT day6_bench_warm;")

                # Timed scoring + single-statement batched insert inside uncommitted tx
                t_score0 = time.perf_counter()
                ranked = compute_priority(camps, weights=DEFAULT_SAW_WEIGHTS, now=self.now)
                score_ms = (time.perf_counter() - t_score0) * 1000.0

                for item in ranked:
                    self.assertTrue(math.isfinite(item["score"]))
                    self.assertGreaterEqual(item["score"], 0.0)
                    self.assertLessEqual(item["score"], 100.0)

                cur.execute(
                    """
                    INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                    VALUES (%s, %s, NULL, %s)
                    RETURNING run_id;
                    """,
                    (disaster_id, self.now, json.dumps(DEFAULT_SAW_WEIGHTS)),
                )
                bench_run_id = int(cur.fetchone()[0])

                proxy_cur = _CountingCursorProxy(cur)
                t_ins0 = time.perf_counter()
                inserted = insert_priority_scores_batch(proxy_cur, bench_run_id, ranked, page_size=1000)
                insert_ms = (time.perf_counter() - t_ins0) * 1000.0
                total_ms = score_ms + insert_ms

                print(
                    f"[BENCHMARK] 1000-camp batch priority (Day 6): "
                    f"score={score_ms:.2f} ms, insert={insert_ms:.2f} ms, total={total_ms:.2f} ms"
                )

                self.assertEqual(inserted, 1000)
                insert_stmts = [s for s in proxy_cur.executed_sqls if "INSERT INTO priority_scores" in s]
                self.assertEqual(len(insert_stmts), 1)
                insert_limit_ms = _bench_limit(100.0, 500.0)
                total_limit_ms = _bench_limit(2000.0, 10000.0)
                self.assertLess(insert_ms, insert_limit_ms, f"Batch insert took {insert_ms:.2f} ms (>= {insert_limit_ms:.1f} ms)")
                self.assertLess(total_ms, total_limit_ms, f"Total score+insert took {total_ms:.2f} ms (>= {total_limit_ms:.1f} ms)")
        finally:
            conn.rollback()
            conn.close()

        verify_conn = get_conn()
        try:
            with verify_conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM priority_scores;")
                self.assertEqual(int(cur.fetchone()[0]), before_scores)
                cur.execute("SELECT COUNT(*) FROM priority_runs;")
                self.assertEqual(int(cur.fetchone()[0]), before_runs)
        finally:
            verify_conn.close()


class _RolledBackPriorityConnProxy:
    def __init__(self, real_conn):
        self._real = real_conn

    def cursor(self, *args, **kwargs):
        return self._real.cursor(*args, **kwargs)

    def commit(self):
        return None

    def rollback(self):
        return self._real.rollback()

    def close(self):
        return None


class TestDay7PriorityTemplateContracts(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.now = datetime(2026, 12, 14, 18, 0, 0)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_day7_priority_empty_state_weights_disclosure_and_context_parity(self):
        config.DEV_BYPASS_LOGIN = True
        empty_conn = _FakePriorityConn(_FakePriorityCursor([], run_meta=None))
        with patch.object(priority_router, "get_conn", return_value=empty_conn):
            client = TestClient(app)
            r_json = client.get("/priority/latest", headers={"Accept": "application/json"})
            with patch.object(
                priority_router.templates,
                "TemplateResponse",
                wraps=priority_router.templates.TemplateResponse,
            ) as spy_tpl:
                r_html = client.get("/priority/latest", headers={"Accept": "text/html"})

        self.assertEqual(r_json.status_code, 200)
        self.assertEqual(r_html.status_code, 200)
        body = r_json.json()
        ctx = spy_tpl.call_args.kwargs["context"]

        expected_keys = (
            "run", "ranking", "scores", "items", "weights", "configured_weights",
            "time_cap", "total", "total_count", "total_pages", "page",
            "per_page", "district", "districts", "has_run", "empty_message", "pagination",
        )
        for k in expected_keys:
            self.assertIn(k, body)
            self.assertIn(k, ctx)

        self.assertFalse(body["has_run"])
        self.assertIsNotNone(body["empty_message"])
        self.assertEqual(body["ranking"], [])
        self.assertEqual(body["scores"], [])
        self.assertEqual(body["items"], [])
        self.assertEqual(body["total"], 0)
        self.assertEqual(body["total_pages"], 1)
        self.assertIn("no DDMA", body["weights"]["disclosure"])
        self.assertNotIn("DDMA approved", body["weights"]["disclosure"])
        self.assertEqual(ctx["weights"], body["weights"])

    def test_day7_priority_live_rolled_back_run_filters_and_422_preserved(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT c.camp_id, d.name
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE dc.disaster_id = %s AND dc.status = 'open'
                    ORDER BY c.camp_id ASC
                    LIMIT 1;
                    """,
                    (disaster_id,),
                )
                camp_id, camp_district = cur.fetchone()
                cur.execute(
                    """
                    INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                    VALUES (%s, %s, NULL, %s)
                    RETURNING run_id;
                    """,
                    (disaster_id, self.now, json.dumps(DEFAULT_SAW_WEIGHTS)),
                )
                run_id = int(cur.fetchone()[0])
                ranked = compute_priority(
                    [
                        {
                            "camp_id": int(camp_id),
                            "occupancy": 120,
                            "children_count": 20,
                            "elderly_count": 10,
                            "pregnant_count": 2,
                            "disabled_count": 3,
                            "damage_level": 3,
                            "access_difficulty": 2,
                            "last_supply_at": None,
                            "created_at": self.now - timedelta(hours=12),
                            "has_escalation": False,
                            "oldest_open_request_at": None,
                        }
                    ],
                    weights=DEFAULT_SAW_WEIGHTS,
                    now=self.now,
                )
                insert_priority_scores_batch(cur, run_id, ranked)

            proxy = _RolledBackPriorityConnProxy(conn)
            with patch.object(priority_router, "get_conn", return_value=proxy):
                client = TestClient(app)
                h = {"Accept": "application/json"}

                r_ok = client.get(f"/priority/latest?district={camp_district}", headers=h)
                self.assertEqual(r_ok.status_code, 200)
                b_ok = r_ok.json()
                self.assertTrue(b_ok["has_run"])
                self.assertIsNone(b_ok["empty_message"])
                self.assertEqual(b_ok["district"], camp_district)
                self.assertGreaterEqual(len(b_ok["districts"]), 14)
                self.assertEqual(b_ok["total"], b_ok["total_count"])
                self.assertGreaterEqual(b_ok["total"], 1)

                r_empty = client.get("/priority/latest?district=", headers=h)
                self.assertEqual(r_empty.status_code, 200)
                self.assertIsNone(r_empty.json()["district"])

                r_beyond = client.get("/priority/latest?page=999", headers=h)
                self.assertEqual(r_beyond.status_code, 200)
                self.assertEqual(r_beyond.json()["ranking"], [])

                # 422 validation preserved per Option A
                self.assertEqual(client.get("/priority/latest?page=0", headers=h).status_code, 422)
                self.assertEqual(client.get("/priority/latest?per_page=0", headers=h).status_code, 422)
                self.assertEqual(client.get("/priority/latest?per_page=51", headers=h).status_code, 422)
        finally:
            conn.rollback()
            conn.close()


class TestDay8PriorityRunTimezone(unittest.TestCase):
    """Regression test: POST /priority/run must use timezone-aware UTC now with TIMESTAMPTZ DB rows."""

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        app.dependency_overrides.clear()

    def test_post_priority_run_uses_tz_aware_now_and_scores_open_camps(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                row_d = cur.fetchone()
                self.assertIsNotNone(row_d)
                disaster_id = int(row_d[0])

                cur.execute(
                    "SELECT COUNT(*) FROM disaster_camps WHERE disaster_id = %s AND status = 'open';",
                    (disaster_id,),
                )
                open_camps_count = int(cur.fetchone()[0])
                self.assertGreater(open_camps_count, 0)

                cur.execute("SELECT user_id FROM users WHERE role = 'admin' ORDER BY user_id ASC LIMIT 1;")
                row_u = cur.fetchone()
                admin_user_id = int(row_u[0]) if row_u else None

            app.dependency_overrides[deps.get_current_user] = lambda: {
                "user_id": admin_user_id,
                "username": "admin1",
                "role": "admin",
                "camp_id": None,
                "hub_id": None,
                "disaster_id": disaster_id,
            }

            proxy = _RolledBackPriorityConnProxy(conn)
            with patch.object(priority_router, "get_conn", return_value=proxy):
                client = TestClient(app)
                resp = client.post("/priority/run", headers={"Accept": "application/json"})

            self.assertEqual(resp.status_code, 200, msg=resp.text)
            body = resp.json()
            self.assertEqual(body.get("status"), "ok")
            self.assertIsNotNone(body.get("run_id"))
            self.assertEqual(body.get("camps_ranked"), open_camps_count)
            self.assertEqual(len(body.get("rankings", [])), open_camps_count)
        finally:
            conn.rollback()
            conn.close()

        verify_conn = get_conn()
        try:
            with verify_conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM priority_runs;")
                self.assertEqual(int(cur.fetchone()[0]), 0)
                cur.execute("SELECT COUNT(*) FROM priority_scores;")
                self.assertEqual(int(cur.fetchone()[0]), 0)
        finally:
            verify_conn.close()


class TestDay8PriorityFormatParam(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.original_overrides = dict(app.dependency_overrides)
        self.now = datetime(2026, 12, 19, 13, 0, 0)
        self.run_meta = (10, self.now, json.dumps(DEFAULT_SAW_WEIGHTS), "Admin User", "admin1")
        self.dataset = [
            {
                "rank": 1,
                "score": 88.5,
                "breakdown": {"people": 0.9, "vulnerable": 0.8, "damage": 1.0, "access": 0.5, "time": 0.2, "escalation": 1.0},
                "camp_id": 101,
                "name": "Format Test Camp",
                "district_id": 1,
                "district": "Alappuzha",
                "occupancy": 250,
                "has_escalation": True,
                "damage_override": False,
                "damage_assessment_json": None,
            }
        ]
        app.dependency_overrides[deps.get_current_user] = lambda: {
            "user_id": 1,
            "username": "admin1",
            "role": "admin",
            "camp_id": None,
            "hub_id": None,
            "disaster_id": 1,
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.original_overrides)

    def _populated_conn(self):
        return _FakePriorityConn(_FakePriorityCursor(self.dataset, run_meta=self.run_meta))

    def _empty_conn(self):
        return _FakePriorityConn(_FakePriorityCursor([], run_meta=None))

    def _assert_contract_json(self, resp):
        self.assertEqual(resp.status_code, 200)
        self.assertIn("application/json", resp.headers.get("content-type", "").lower())
        body = resp.json()
        expected_keys = (
            "run", "ranking", "scores", "items", "weights", "configured_weights",
            "time_cap", "total", "total_count", "total_pages", "page",
            "per_page", "district", "districts", "has_run", "empty_message", "pagination",
        )
        for key in expected_keys:
            self.assertIn(key, body)
        return body

    def test_format_json_overrides_html_accept_and_preserves_accept_behaviour(self):
        with patch.object(priority_router, "get_conn", side_effect=self._populated_conn):
            client = TestClient(app)

            r_param = client.get("/priority/latest?format=json", headers={"Accept": "text/html"})
            body_param = self._assert_contract_json(r_param)
            self.assertEqual(body_param["total_count"], 1)
            self.assertTrue(body_param["has_run"])

            r_accept = client.get("/priority/latest", headers={"Accept": "application/json"})
            body_accept = self._assert_contract_json(r_accept)
            self.assertEqual(body_accept["total_count"], 1)

            r_html = client.get("/priority/latest", headers={"Accept": "text/html"})
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("text/html", r_html.headers.get("content-type", "").lower())

    def test_format_case_insensitive_and_unknown_format_returns_default_html(self):
        with patch.object(priority_router, "get_conn", side_effect=self._populated_conn):
            client = TestClient(app)

            r_upper = client.get("/priority/latest?format=JSON", headers={"Accept": "text/html"})
            body_upper = self._assert_contract_json(r_upper)
            self.assertEqual(body_upper["total_count"], 1)

            r_xml_default = client.get("/priority/latest?format=xml")
            self.assertEqual(r_xml_default.status_code, 200)
            self.assertIn("text/html", r_xml_default.headers.get("content-type", "").lower())

            r_xml_html = client.get("/priority/latest?format=xml", headers={"Accept": "text/html"})
            self.assertEqual(r_xml_html.status_code, 200)
            self.assertIn("text/html", r_xml_html.headers.get("content-type", "").lower())

    def test_empty_state_returns_200_in_both_formats(self):
        with patch.object(priority_router, "get_conn", side_effect=self._empty_conn):
            client = TestClient(app)

            r_json_param = client.get("/priority/latest?format=json", headers={"Accept": "text/html"})
            b_empty = self._assert_contract_json(r_json_param)
            self.assertEqual(b_empty["total_count"], 0)
            self.assertFalse(b_empty["has_run"])
            self.assertIsNotNone(b_empty["empty_message"])

            r_html = client.get("/priority/latest", headers={"Accept": "text/html"})
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("text/html", r_html.headers.get("content-type", "").lower())


if __name__ == "__main__":
    unittest.main()
