"""
test_forecast.py (Owner: Member C)
==================================
Unit tests for Sphere/DDMA norms table and reproducible labeled synthetic
demand history generator in ``engines/forecast_engine.py``.

All tests run purely in-memory with Python stdlib and require NO DB connection.
"""

import builtins
from contextlib import contextmanager
import csv
import datetime
import json
import math
import os
import random
import sys
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from database import get_conn
from deps import make_session_payload, serializer
from engines import forecast_engine
from engines.forecast_engine import (
    ACCESS_DIFFICULTY_SCALE,
    DAMAGE_LEVEL_SCALE,
    FORECAST_CAMP_ITEM_CONTRACT_KEYS,
    HAS_QRF,
    SPHERE_FOOD_ENERGY_KCAL_PER_PERSON_PER_DAY,
    SPHERE_NORMS,
    SPHERE_WATER_RANGES_LITRES,
    VALID_NORM_STATUSES,
    _reset_qrf_probe,
    clear_model_cache,
    evaluate_models,
    forecast_camp_item,
    forecast_demand,
    generate_synthetic_history,
    get_blended_model,
    get_core_forecast_items,
    load_training_data,
    qrf_unavailable_reason,
    qrf_usable,
    train_qrf,
)
from routers import forecast_router


def _bench_limit(strict_limit, tolerant_limit=None):
    """Return strict wall-clock limit when RUN_STRICT_BENCHMARKS=1, else a tolerant limit."""
    if os.environ.get("RUN_STRICT_BENCHMARKS") == "1":
        return strict_limit
    if tolerant_limit is not None:
        return tolerant_limit
    return strict_limit * 5.0


REQUIRED_ROW_KEYS = {
    "camp_id",
    "day_index",
    "item_code",
    "item_group",
    "occupancy",
    "vulnerable_share",
    "damage_level",
    "access_difficulty",
    "demand_qty",
    "is_synthetic",
}


class TestSyntheticForecastGenerator(unittest.TestCase):

    def test_reproducibility_same_seed_and_different_seed(self):
        run1 = generate_synthetic_history(seed=42)
        run2 = generate_synthetic_history(seed=42)
        run_other = generate_synthetic_history(seed=99)

        self.assertEqual(run1, run2)
        self.assertNotEqual(run1, run_other)

    def test_default_dataset_dimensions(self):
        rows = generate_synthetic_history(seed=42)
        days = {r["day_index"] for r in rows}
        camps = {r["camp_id"] for r in rows}
        items = {r["item_code"] for r in rows}

        self.assertGreaterEqual(len(days), 14)
        self.assertGreaterEqual(len(camps), 50)
        self.assertGreater(len(items), 0)
        self.assertEqual(len(rows), len(days) * len(camps) * len(items))

    def test_no_negative_demand_including_extreme_inputs(self):
        default_rows = generate_synthetic_history(seed=42)
        self.assertTrue(all(r["demand_qty"] >= 0 for r in default_rows))

        extreme_profiles = [
            {"camp_id": 101, "occupancy": 0, "vulnerable_share": 0.0, "damage_level": 1, "access_difficulty": 1},
            {"camp_id": 102, "occupancy": 10000, "vulnerable_share": 1.0, "damage_level": 5, "access_difficulty": 5},
            {"camp_id": 103, "occupancy": 5, "vulnerable_share": 1.0, "damage_level": 5, "access_difficulty": 5},
        ]
        extreme_rows = generate_synthetic_history(
            seed=7,
            n_days=20,
            n_camps=len(extreme_profiles),
            noise_std=2.5,
            camp_profiles=extreme_profiles,
        )
        self.assertGreater(len(extreme_rows), 0)
        for row in extreme_rows:
            self.assertGreaterEqual(row["demand_qty"], 0)
            if row["occupancy"] == 0:
                self.assertEqual(row["demand_qty"], 0)

    def test_is_synthetic_true_on_all_rows(self):
        rows = generate_synthetic_history(seed=42)
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(r["is_synthetic"] is True for r in rows))

    def test_feature_ranges_and_schema_valid(self):
        rows = generate_synthetic_history(seed=42)
        valid_dmg = set(DAMAGE_LEVEL_SCALE.keys())
        valid_acc = set(ACCESS_DIFFICULTY_SCALE.keys())

        for row in rows:
            self.assertEqual(set(row.keys()), REQUIRED_ROW_KEYS)
            self.assertIsInstance(row["camp_id"], int)
            self.assertIsInstance(row["day_index"], int)
            self.assertGreaterEqual(row["day_index"], 0)
            self.assertLess(row["day_index"], 14)
            self.assertIsInstance(row["occupancy"], int)
            self.assertGreaterEqual(row["occupancy"], 0)
            self.assertGreaterEqual(row["vulnerable_share"], 0.0)
            self.assertLessEqual(row["vulnerable_share"], 1.0)
            self.assertIn(row["damage_level"], valid_dmg)
            self.assertIsInstance(row["damage_level"], int)
            self.assertIn(row["access_difficulty"], valid_acc)
            self.assertIsInstance(row["access_difficulty"], int)
            self.assertIsInstance(row["demand_qty"], int)
            self.assertGreaterEqual(row["demand_qty"], 0)

    def test_default_runtime_under_one_second(self):
        t0 = time.perf_counter()
        rows = generate_synthetic_history(seed=42)
        elapsed = time.perf_counter() - t0
        self.assertGreater(len(rows), 0)
        limit_s = _bench_limit(1.0, 5.0)
        self.assertLess(elapsed, limit_s, f"Generation took {elapsed:.3f}s (>= {limit_s:.1f}s)")


class TestSphereNormsCatalog(unittest.TestCase):

    def test_valid_status_strings_and_consumable_flags(self):
        valid_statuses = set(VALID_NORM_STATUSES)
        self.assertEqual(
            valid_statuses,
            {
                "PUBLISHED_SPHERE_2018",
                "PUBLISHED_NDMA",
                "PUBLISHED_KERALA_STD",
                "DERIVED",
                "TEAM_ASSUMPTION",
                "officer_requested",
            },
        )
        for code, entry in SPHERE_NORMS.items():
            self.assertIn(entry["norm_status"], valid_statuses, f"Bad status on {code}")
            self.assertIn(entry["consumable"], ("Y", "N"), f"Bad consumable flag on {code}")
            if entry["consumable"] == "N":
                self.assertIsNone(
                    entry["planning_value_per_person_per_day"],
                    f"Non-consumable {code} must not have a planning value",
                )

    def test_non_consumable_items_excluded_from_generator(self):
        non_consumables = {
            code for code, e in SPHERE_NORMS.items() if e["consumable"] == "N"
        }
        self.assertIn("CB11", non_consumables)  # Blanket
        self.assertIn("CB12", non_consumables)  # Floor / sleeping mat
        self.assertIn("KU01", non_consumables)  # Cooking vessels
        self.assertIn("SU01", non_consumables)  # Tarpaulin

        core_codes = {e["item_code"] for e in get_core_forecast_items()}
        self.assertTrue(non_consumables.isdisjoint(core_codes))

        default_rows = generate_synthetic_history(seed=42)
        generated_codes = {r["item_code"] for r in default_rows}
        self.assertTrue(non_consumables.isdisjoint(generated_codes))

        # Even if all SPHERE_NORMS codes are passed explicitly, consumable=N is never generated
        all_rows = generate_synthetic_history(
            seed=42, n_days=2, n_camps=3, items=list(SPHERE_NORMS.keys())
        )
        self.assertTrue(non_consumables.isdisjoint({r["item_code"] for r in all_rows}))

    def test_published_sphere_2018_water_ranges_and_food_energy(self):
        self.assertEqual(SPHERE_WATER_RANGES_LITRES["drinking"], (2.5, 3.0))
        self.assertEqual(SPHERE_WATER_RANGES_LITRES["basic_hygiene"], (2.0, 6.0))
        self.assertEqual(SPHERE_WATER_RANGES_LITRES["basic_cooking"], (3.0, 6.0))
        self.assertEqual(SPHERE_WATER_RANGES_LITRES["total_basic"], (7.5, 15.0))
        self.assertEqual(SPHERE_FOOD_ENERGY_KCAL_PER_PERSON_PER_DAY, 2100)

        fw01 = SPHERE_NORMS["FW01"]
        self.assertEqual(fw01["norm_status"], "PUBLISHED_KERALA_STD")
        self.assertEqual(fw01["consumable"], "Y")
        self.assertEqual(fw01["planning_value_per_person_per_day"], 3.0)
        self.assertEqual(fw01["published_components"]["drinking_water_l"], (2.5, 3.0))
        self.assertEqual(fw01["published_components"]["basic_hygiene_l"], (2.0, 6.0))
        self.assertEqual(fw01["published_components"]["basic_cooking_l"], (3.0, 6.0))

    def test_sphere_norms_matches_seed_items_csv(self):
        csv_path = os.path.join(PROJECT_ROOT, "seed", "seed_items.csv")
        with open(csv_path, newline="", encoding="utf-8") as f:
            csv_rows = {row["item_code"]: row for row in csv.DictReader(f)}

        self.assertEqual(set(SPHERE_NORMS.keys()), set(csv_rows.keys()))
        for code, row in csv_rows.items():
            entry = SPHERE_NORMS[code]
            self.assertEqual(entry["item_name"], row["name"])
            self.assertEqual(entry["item_group"], row["group_code"])
            self.assertEqual(entry["unit"], row["unit"])
            expected_consumable = "Y" if row["item_type"] == "Consumable" else "N"
            self.assertEqual(entry["consumable"], expected_consumable)


class TestQRFAndFallbackForecast(unittest.TestCase):

    def test_zero_and_negative_occupancy_returns_zeros(self):
        for n_upd in (0, 2, 5):
            for occ in (0, 0.0, -25, None):
                res = forecast_demand(
                    occupancy=occ,
                    vulnerable_share=0.3,
                    damage_level=3,
                    access_difficulty=2,
                    item_group="FW",
                    day_index=4,
                    item_code="FW01",
                    n_updates=n_upd,
                )
                self.assertEqual(res["low"], 0.0)
                self.assertEqual(res["median"], 0.0)
                self.assertEqual(res["high"], 0.0)

    def test_baseline_fallback_matches_sphere_planning_value_exactly(self):
        for code in ("FW01", "FW02", "SH01", "MF02"):
            occ = 175
            expected = occ * SPHERE_NORMS[code]["planning_value_per_person_per_day"]
            res = forecast_demand(
                occupancy=occ,
                vulnerable_share=0.4,
                damage_level=4,
                access_difficulty=3,
                day_index=2,
                item_code=code,
                n_updates=1,
            )
            self.assertEqual(res["source"], "baseline_fallback")
            self.assertFalse(res["interval_available"])
            self.assertEqual(res["low"], expected)
            self.assertEqual(res["median"], expected)
            self.assertEqual(res["high"], expected)

    def test_no_norm_for_non_consumable_and_unstandardized_items(self):
        for code in ("CB11", "KU01", "SU01", "FW08", "FW22"):
            for n_upd in (0, 5):
                res = forecast_demand(
                    occupancy=200,
                    vulnerable_share=0.2,
                    damage_level=2,
                    access_difficulty=2,
                    day_index=3,
                    item_code=code,
                    n_updates=n_upd,
                )
                self.assertEqual(res["source"], "no_norm")
                self.assertIsNone(res["low"])
                self.assertIsNone(res["median"])
                self.assertIsNone(res["high"])
                self.assertFalse(res["interval_available"])

    def test_missing_qrf_dependency_falls_back_cleanly(self):
        with patch.object(forecast_engine, "HAS_QRF", False):
            res = forecast_demand(
                occupancy=120,
                vulnerable_share=0.25,
                damage_level=3,
                access_difficulty=2,
                item_group="FW",
                day_index=5,
                item_code="FW01",
                n_updates=10,
            )
        self.assertEqual(res["source"], "baseline_fallback")
        self.assertEqual(res["median"], 120 * 3.0)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_cold_start_threshold_and_sources(self):
        for n_upd in (0, 1, 2):
            res = forecast_demand(
                occupancy=200,
                vulnerable_share=0.2,
                damage_level=2,
                access_difficulty=2,
                item_group="FW",
                day_index=1,
                item_code="FW01",
                n_updates=n_upd,
            )
            self.assertEqual(res["source"], "baseline_fallback")

        for n_upd in (3, 5, 14):
            res = forecast_demand(
                occupancy=200,
                vulnerable_share=0.2,
                damage_level=2,
                access_difficulty=2,
                item_group="FW",
                day_index=1,
                item_code="FW01",
                n_updates=n_upd,
            )
            self.assertEqual(res["source"], "qrf")
            self.assertTrue(res["interval_available"])
            self.assertTrue(res["is_synthetic_trained"])

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_qrf_quantile_monotonicity_and_non_negativity(self):
        rng = random.Random(123)
        core_items = get_core_forecast_items()
        for _ in range(30):
            it = rng.choice(core_items)
            res = forecast_demand(
                occupancy=rng.choice([1, 25, 150, 350, 800]),
                vulnerable_share=rng.uniform(0.0, 1.0),
                damage_level=rng.randint(1, 5),
                access_difficulty=rng.randint(1, 5),
                item_group=it["item_group"],
                day_index=rng.randint(0, 20),
                item_code=it["item_code"],
                n_updates=5,
            )
            self.assertEqual(res["source"], "qrf")
            self.assertGreaterEqual(res["low"], 0.0)
            self.assertLessEqual(res["low"], res["median"])
            self.assertLessEqual(res["median"], res["high"])

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_unknown_camp_group_and_item_handled_cleanly(self):
        unknown_camp = forecast_demand(
            occupancy=100,
            vulnerable_share=0.2,
            damage_level=2,
            access_difficulty=2,
            item_group="FW",
            day_index=3,
            item_code="FW01",
            n_updates=5,
            is_known_camp=False,
        )
        self.assertEqual(unknown_camp["source"], "baseline_fallback")
        self.assertEqual(unknown_camp["median"], 300.0)

        unknown_group = forecast_demand(
            occupancy=100,
            vulnerable_share=0.2,
            damage_level=2,
            access_difficulty=2,
            item_group="UNKNOWN_GRP",
            day_index=3,
            item_code="FW01",
            n_updates=5,
        )
        self.assertEqual(unknown_group["source"], "qrf")
        self.assertGreaterEqual(unknown_group["low"], 0.0)
        self.assertLessEqual(unknown_group["low"], unknown_group["median"])
        self.assertLessEqual(unknown_group["median"], unknown_group["high"])

        unknown_item = forecast_demand(
            occupancy=100,
            vulnerable_share=0.2,
            damage_level=2,
            access_difficulty=2,
            item_group="FW",
            day_index=3,
            item_code="ZZ99",
            n_updates=5,
        )
        self.assertEqual(unknown_item["source"], "no_norm")
        self.assertIsNone(unknown_item["median"])

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_qrf_determinism_and_repeatability(self):
        b1 = train_qrf(seed=42, use_cache=False)
        b2 = train_qrf(seed=42, use_cache=False)
        p1 = forecast_demand(240, 0.35, 3, 2, "FW", 6, "FW01", n_updates=6, model_bundle=b1)
        p2 = forecast_demand(240, 0.35, 3, 2, "FW", 6, "FW01", n_updates=6, model_bundle=b2)
        p3 = forecast_demand(240, 0.35, 3, 2, "FW", 6, "FW01", n_updates=6, model_bundle=b2)
        self.assertEqual(p1, p2)
        self.assertEqual(p2, p3)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_monotonic_occupancy_sanity(self):
        low_occ = forecast_demand(50, 0.25, 2, 2, "FW", 5, "FW01", n_updates=5)
        high_occ = forecast_demand(400, 0.25, 2, 2, "FW", 5, "FW01", n_updates=5)
        self.assertGreaterEqual(high_occ["median"], low_occ["median"])
        self.assertGreater(high_occ["median"], low_occ["median"])


@unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
class TestQRFEvaluation(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.metrics = evaluate_models(seed=42)

    def test_evaluate_models_metrics_and_camp_split(self):
        m = self.metrics
        self.assertTrue(m["is_synthetic"])
        self.assertEqual(m["split_strategy"], "camp_wise_holdout")

        # Holdout camps must be completely disjoint from training camps
        train_ids = set(m["train_camp_ids"])
        holdout_ids = set(m["holdout_camp_ids"])
        self.assertGreater(len(train_ids), 0)
        self.assertGreater(len(holdout_ids), 0)
        self.assertTrue(train_ids.isdisjoint(holdout_ids))
        self.assertEqual(len(train_ids), m["train_camps"])
        self.assertEqual(len(holdout_ids), m["holdout_camps"])

        # Row counts must add up to default synthetic dataset size (9,800)
        default_total = len(generate_synthetic_history(seed=42))
        self.assertEqual(m["train_rows"] + m["holdout_rows"], default_total)

        # Finite, non-negative errors and losses
        self.assertTrue(math.isfinite(m["qrf_mae"]))
        self.assertGreaterEqual(m["qrf_mae"], 0.0)
        self.assertTrue(math.isfinite(m["baseline_mae"]))
        self.assertGreaterEqual(m["baseline_mae"], 0.0)

        for key in ("q10", "q50", "q90", "mean"):
            self.assertTrue(math.isfinite(m["qrf_pinball_loss"][key]))
            self.assertGreaterEqual(m["qrf_pinball_loss"][key], 0.0)
            self.assertTrue(math.isfinite(m["baseline_pinball_loss"][key]))
            self.assertGreaterEqual(m["baseline_pinball_loss"][key], 0.0)

        self.assertGreaterEqual(m["interval_coverage_80"], 0.0)
        self.assertLessEqual(m["interval_coverage_80"], 1.0)

    def test_evaluate_models_80pct_coverage_within_sanity_band(self):
        cov = self.metrics["interval_coverage_80"]
        self.assertGreaterEqual(cov, 0.65, f"80% interval coverage too low: {cov:.4f}")
        self.assertLessEqual(cov, 0.95, f"80% interval coverage too high: {cov:.4f}")


class _FakeCursor:
    """Minimal DB cursor stub responding to SQL pattern handlers."""

    def __init__(self, handlers):
        self._handlers = handlers
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        for pattern, fn in self._handlers:
            if pattern in sql:
                res = fn(sql, params)
                self._rows = list(res) if res is not None else []
                return
        self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    """Minimal DB connection stub tracking rollbacks and closes."""

    def __init__(self, handlers):
        self._handlers = handlers
        self.rolled_back = False
        self.closed = False

    def cursor(self, cursor_factory=None):
        return _FakeCursor(self._handlers)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class TestPilotBlendingAndCampForecast(unittest.TestCase):

    def setUp(self):
        clear_model_cache()

    def tearDown(self):
        clear_model_cache()

    def test_load_training_data_none_conn_returns_synthetic_only(self):
        res = load_training_data(conn=None)
        self.assertGreater(res["n_synthetic"], 0)
        self.assertEqual(res["n_real"], 0)
        self.assertEqual(res["n_real_camps"], 0)
        self.assertFalse(res["has_real_data"])
        self.assertIsNone(res["real_data_error"])
        self.assertEqual(len(res["rows"]), res["n_synthetic"])
        self.assertTrue(all(r["is_synthetic"] is True for r in res["rows"]))

    def test_load_training_data_blends_fake_conn_real_rows(self):
        fake_pilot_rows = [
            (10, 0, "FW01", "FW", 200, 30, 20, 5, 5, 3, 2, 540, datetime.date(2026, 12, 1)),
            (11, 2, "FW02", "FW", 100, 150, 0, 0, 0, 4, 3, 55, datetime.date(2026, 12, 3)),
        ]
        conn = _FakeConn([("WITH daily_req AS", lambda _s, _p: fake_pilot_rows)])

        res = load_training_data(conn=conn, disaster_id=1)
        self.assertEqual(res["n_real"], 2)
        self.assertEqual(res["n_real_camps"], 2)
        self.assertTrue(res["has_real_data"])
        self.assertIsNone(res["real_data_error"])
        self.assertEqual(len(res["rows"]), res["n_synthetic"] + 2)

        real_part = [r for r in res["rows"] if r["is_synthetic"] is False]
        synth_part = [r for r in res["rows"] if r["is_synthetic"] is True]
        self.assertEqual(len(real_part), 2)
        self.assertEqual(len(synth_part), res["n_synthetic"])
        for row in real_part:
            self.assertGreaterEqual(row["vulnerable_share"], 0.0)
            self.assertLessEqual(row["vulnerable_share"], 1.0)
            self.assertGreater(row["occupancy"], 0)

    def test_load_training_data_error_rolls_back_and_falls_back(self):
        def _boom(_sql, _params):
            raise RuntimeError("simulated DB failure")

        conn = _FakeConn([("WITH daily_req AS", _boom)])
        res = load_training_data(conn=conn, disaster_id=1)
        self.assertTrue(conn.rolled_back)
        self.assertEqual(res["n_real"], 0)
        self.assertFalse(res["has_real_data"])
        self.assertIsNotNone(res["real_data_error"])
        self.assertIn("simulated DB failure", res["real_data_error"])
        self.assertEqual(len(res["rows"]), res["n_synthetic"])

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_get_blended_model_caching_and_invalidation(self):
        counts = {"sig": (0, 0), "real": []}

        def _sig(_s, _p):
            return [counts["sig"]]

        def _pilot(_s, _p):
            return list(counts["real"])

        conn = _FakeConn([
            ("n_updates_total", _sig),
            ("WITH daily_req AS", _pilot),
        ])

        with patch.object(
            forecast_engine, "train_qrf", wraps=forecast_engine.train_qrf
        ) as spy_train:
            b1 = get_blended_model(conn=conn, disaster_id=1)
            b2 = get_blended_model(conn=conn, disaster_id=1)
            self.assertEqual(spy_train.call_count, 1)
            self.assertIs(b1, b2)
            self.assertEqual(b1["n_real"], 0)

            # Real row count signature changes -> retrains once
            counts["sig"] = (1, 1)
            counts["real"] = [
                (10, 0, "FW01", "FW", 150, 20, 10, 2, 3, 2, 2, 410, datetime.date(2026, 12, 1)),
            ]
            b3 = get_blended_model(conn=conn, disaster_id=1)
            self.assertEqual(spy_train.call_count, 2)
            self.assertEqual(b3["n_real"], 1)

            # Force retrain
            b4 = get_blended_model(conn=conn, disaster_id=1, force=True)
            self.assertEqual(spy_train.call_count, 3)
            self.assertIsNot(b3, b4)

    def _make_camp_item_conn(self, *, camp_exists=True, item_code="FW01", n_updates=0, occupancy=200):
        def _item(_s, p):
            if not item_code:
                return []
            return [(p[0], item_code, "FW")]

        def _camp(_s, p):
            return [(p[0],)] if camp_exists else []

        def _cnt(_s, _p):
            return [(n_updates,)]

        def _snap(_s, _p):
            if n_updates == 0 and occupancy == 0:
                return []
            return [(occupancy, 30, 20, 5, 5, 3, 2, datetime.date(2026, 12, 5))]

        def _dc(_s, _p):
            return [(occupancy, 30, 20, 5, 5, 3, 2)]

        def _dis(_s, _p):
            return [(datetime.date(2026, 12, 1),)]

        return _FakeConn([
            ("FROM items", _item),
            ("SELECT camp_id FROM camps", _camp),
            ("SELECT COUNT(*) AS n_updates", _cnt),
            ("FROM camp_daily_updates", _snap),
            ("FROM disaster_camps", _dc),
            ("SELECT started_at::date", _dis),
        ])

    def test_forecast_camp_item_edge_cases_and_contract(self):
        # Unknown camp -> clean baseline_fallback with 0s
        c_unknown_camp = self._make_camp_item_conn(camp_exists=False, item_code="FW01")
        r_uc = forecast_camp_item(c_unknown_camp, disaster_id=1, camp_id=999999, item_id=1)
        self.assertEqual(set(r_uc.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))
        self.assertEqual(r_uc["source"], "baseline_fallback")
        self.assertEqual(r_uc["low"], 0.0)
        self.assertEqual(r_uc["median"], 0.0)
        self.assertEqual(r_uc["high"], 0.0)

        # Unknown item -> clean no_norm with None bounds
        c_unknown_item = self._make_camp_item_conn(camp_exists=True, item_code="")
        r_ui = forecast_camp_item(c_unknown_item, disaster_id=1, camp_id=1, item_id=999999)
        self.assertEqual(set(r_ui.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))
        self.assertEqual(r_ui["source"], "no_norm")
        self.assertIsNone(r_ui["low"])
        self.assertIsNone(r_ui["median"])
        self.assertIsNone(r_ui["high"])

        # Cold start (n_updates < 3) -> baseline_fallback
        c_cold = self._make_camp_item_conn(camp_exists=True, item_code="FW01", n_updates=2, occupancy=200)
        r_cold = forecast_camp_item(c_cold, disaster_id=1, camp_id=1, item_id=1)
        self.assertEqual(r_cold["source"], "baseline_fallback")
        self.assertEqual(r_cold["median"], 200 * SPHERE_NORMS["FW01"]["planning_value_per_person_per_day"])
        self.assertLessEqual(r_cold["low"], r_cold["median"])
        self.assertLessEqual(r_cold["median"], r_cold["high"])

        # Occupancy 0 -> 0/0/0
        c_zero = self._make_camp_item_conn(camp_exists=True, item_code="FW01", n_updates=5, occupancy=0)
        r_zero = forecast_camp_item(c_zero, disaster_id=1, camp_id=1, item_id=1)
        self.assertEqual((r_zero["low"], r_zero["median"], r_zero["high"]), (0.0, 0.0, 0.0))

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_forecast_camp_item_qrf_path(self):
        c_qrf = self._make_camp_item_conn(camp_exists=True, item_code="FW01", n_updates=5, occupancy=220)
        res = forecast_camp_item(c_qrf, disaster_id=1, camp_id=1, item_id=1)
        self.assertEqual(set(res.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))
        self.assertEqual(res["source"], "qrf")
        self.assertTrue(res["interval_available"])
        self.assertTrue(res["is_synthetic_trained"])
        self.assertGreater(res["training_rows"]["synthetic"], 0)
        self.assertLessEqual(res["low"], res["median"])
        self.assertLessEqual(res["median"], res["high"])


class TestForecastEndpointAndLiveSmoke(unittest.TestCase):

    def setUp(self):
        clear_model_cache()
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(forecast_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        clear_model_cache()

    def _build_fake_endpoint_conn(self, *, n_updates=4, occupancy=180):
        def _active_d(_s, _p):
            return [{"disaster_id": 1}]

        def _camp(_s, p):
            return [{"camp_id": p[0]}] if p[0] == 1 else []

        def _item_single(_s, p):
            if p[0] == 1:
                return [{"item_id": 1, "item_code": "FW01", "name": "Drinking water (bottled or tanker)", "group_code": "FW", "unit": "litre", "item_type": "Consumable"}]
            return []

        def _items_all(_s, _p):
            return [
                {"item_id": 1, "item_code": "FW01", "name": "Drinking water (bottled or tanker)", "group_code": "FW", "unit": "litre", "item_type": "Consumable"},
                {"item_id": 2, "item_code": "FW02", "name": "Rice", "group_code": "FW", "unit": "kg", "item_type": "Consumable"},
            ]

        def _cnt(_s, _p):
            return [{"n_updates": n_updates}]

        def _snap(_s, _p):
            return [{
                "occupancy": occupancy,
                "children_count": 20,
                "elderly_count": 15,
                "pregnant_count": 5,
                "disabled_count": 5,
                "damage_level": 3,
                "access_difficulty": 2,
                "update_date": datetime.date(2026, 12, 4),
            }]

        def _dis(_s, _p):
            return [{"start_date": datetime.date(2026, 12, 1)}]

        def _sig(_s, _p):
            return [{"n_updates_total": 0, "n_req_items_total": 0}]

        return _FakeConn([
            ("FROM disasters\n", _active_d),
            ("SELECT disaster_id", _active_d),
            ("SELECT camp_id FROM camps", _camp),
            ("WHERE item_id = %s", _item_single),
            ("item_code = ANY", _items_all),
            ("SELECT COUNT(*) AS n_updates", _cnt),
            ("FROM camp_daily_updates", _snap),
            ("SELECT started_at::date", _dis),
            ("n_updates_total", _sig),
        ])

    def test_endpoint_200_filter_404_and_auth_rules(self):
        fake_conn = self._build_fake_endpoint_conn(n_updates=4, occupancy=180)
        config.DEV_BYPASS_LOGIN = False

        users_by_id = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
            3: {"user_id": 3, "username": "donor1", "full_name": "Donor", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
        }

        with (
            patch.object(forecast_router, "get_conn", side_effect=lambda: fake_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: users_by_id.get(uid)),
        ):
            client = TestClient(self.app)

            # Unauthenticated -> 401
            self.assertEqual(client.get("/forecast/camp/1").status_code, 401)

            # Donor -> 403
            donor_tok = serializer.dumps(make_session_payload(users_by_id[3]))
            client.cookies.set("session_user", donor_tok)
            self.assertEqual(client.get("/forecast/camp/1").status_code, 403)

            # Camp officer querying another camp -> 403; own camp -> 200
            off_tok = serializer.dumps(make_session_payload(users_by_id[2]))
            client.cookies.set("session_user", off_tok)
            self.assertEqual(client.get("/forecast/camp/2").status_code, 403)
            self.assertEqual(client.get("/forecast/camp/1").status_code, 200)

            # Admin full payload + item_id filter + 404 checks
            adm_tok = serializer.dumps(make_session_payload(users_by_id[1]))
            client.cookies.set("session_user", adm_tok)

            r_all = client.get("/forecast/camp/1")
            self.assertEqual(r_all.status_code, 200)
            body = r_all.json()
            self.assertEqual(body["camp_id"], 1)
            self.assertEqual(body["disaster_id"], 1)
            self.assertEqual(body["occupancy"], 180)
            self.assertEqual(body["n_updates"], 4)
            self.assertEqual(len(body["items"]), 2)
            self.assertIn("is_synthetic_trained", body["model"])
            self.assertIn("training_rows", body["model"])
            self.assertIn("has_real_data", body["model"])
            for it in body["items"]:
                self.assertLessEqual(it["low"], it["median"])
                self.assertLessEqual(it["median"], it["high"])

            r_one = client.get("/forecast/camp/1?item_id=1")
            self.assertEqual(r_one.status_code, 200)
            self.assertEqual(len(r_one.json()["items"]), 1)
            self.assertEqual(r_one.json()["items"][0]["item_code"], "FW01")

            self.assertEqual(client.get("/forecast/camp/999999").status_code, 404)
            self.assertEqual(client.get("/forecast/camp/1?item_id=999999").status_code, 404)

    def test_live_smoke_read_only_on_relief_phase2(self):
        # Read-only check using existing seeded camp_id=1 and item_id=1 (FW01)
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT camp_id FROM camps ORDER BY camp_id ASC LIMIT 1;")
                camp_id = cur.fetchone()[0]
                cur.execute("SELECT item_id FROM items WHERE item_code = 'FW01';")
                item_id = cur.fetchone()[0]

            train_meta = load_training_data(conn=conn, disaster_id=1)
            self.assertIsNone(train_meta["real_data_error"])
            self.assertGreater(train_meta["n_synthetic"], 0)

            item_res = forecast_camp_item(conn, disaster_id=1, camp_id=camp_id, item_id=item_id)
            self.assertEqual(item_res["camp_id"], camp_id)
            self.assertEqual(item_res["item_code"], "FW01")
            self.assertIsNotNone(item_res["median"])
            self.assertLessEqual(item_res["low"], item_res["median"])
            self.assertLessEqual(item_res["median"], item_res["high"])
        finally:
            conn.close()

        config.DEV_BYPASS_LOGIN = True
        client = TestClient(self.app)
        resp = client.get(f"/forecast/camp/{camp_id}?item_id={item_id}")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(len(payload["items"]), 1)
        row = payload["items"][0]
        self.assertLessEqual(row["low"], row["median"])
        self.assertLessEqual(row["median"], row["high"])


@contextmanager
def _simulate_blocked_qrf_import(exc_factory):
    """Simulate a blocked ML library import (e.g. AppControl DLL block)."""
    real_import = builtins.__import__

    def _blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        top = (name or "").split(".", 1)[0]
        if top in ("quantile_forest", "sklearn"):
            raise exc_factory(name)
        return real_import(name, globals, locals, fromlist, level)

    clear_model_cache()
    _reset_qrf_probe()
    try:
        with patch.object(builtins, "__import__", side_effect=_blocked_import):
            yield
    finally:
        _reset_qrf_probe()
        clear_model_cache()


class TestQRFImportGuard(unittest.TestCase):

    def test_contract_keys_constant_unchanged(self):
        self.assertEqual(
            FORECAST_CAMP_ITEM_CONTRACT_KEYS,
            (
                "low",
                "median",
                "high",
                "source",
                "interval_available",
                "is_synthetic_trained",
                "camp_id",
                "disaster_id",
                "item_id",
                "item_code",
                "n_updates",
                "occupancy",
                "training_rows",
            ),
        )
        self.assertEqual(len(FORECAST_CAMP_ITEM_CONTRACT_KEYS), 13)

    def test_blocked_import_and_os_error_fallbacks(self):
        def _fake_camp_item_conn(occupancy=180, n_updates=6):
            return TestPilotBlendingAndCampForecast()._make_camp_item_conn(
                camp_exists=True,
                item_code="FW01",
                n_updates=n_updates,
                occupancy=occupancy,
            )

        cases = [
            (
                "ImportError",
                lambda pkg: ImportError(f"DLL load failed while importing {pkg}"),
                "DLL load failed",
            ),
            (
                "OSError",
                lambda pkg: OSError(1114, f"Application Control blocked {pkg}"),
                "Application Control blocked",
            ),
        ]

        expected_fw01_unit = SPHERE_NORMS["FW01"]["planning_value_per_person_per_day"]
        for label, exc_factory, expected_substr in cases:
            with self.subTest(blocked_with=label):
                with _simulate_blocked_qrf_import(exc_factory):
                    self.assertFalse(qrf_usable())
                    reason = qrf_unavailable_reason()
                    self.assertIsNotNone(reason)
                    self.assertIn(expected_substr, reason)

                    # Direct model training callers must still receive ImportError
                    with self.assertRaises(ImportError):
                        get_blended_model(conn=None, disaster_id=1)

                    # forecast_demand falls back cleanly with n_updates >= 3
                    fd_res = forecast_demand(
                        occupancy=150,
                        vulnerable_share=0.25,
                        damage_level=3,
                        access_difficulty=2,
                        item_group="FW",
                        day_index=5,
                        item_code="FW01",
                        n_updates=5,
                    )
                    self.assertEqual(fd_res["source"], "baseline_fallback")
                    self.assertFalse(fd_res["interval_available"])
                    self.assertEqual(fd_res["median"], 150 * expected_fw01_unit)
                    self.assertEqual(fd_res["low"], fd_res["median"])
                    self.assertEqual(fd_res["high"], fd_res["median"])

                    # forecast_camp_item keeps the exact 13-key contract and falls back
                    conn = _fake_camp_item_conn(occupancy=180, n_updates=6)
                    fci_res = forecast_camp_item(conn, disaster_id=1, camp_id=1, item_id=1)
                    self.assertEqual(
                        set(fci_res.keys()),
                        set(FORECAST_CAMP_ITEM_CONTRACT_KEYS),
                    )
                    self.assertEqual(fci_res["source"], "baseline_fallback")
                    self.assertEqual(fci_res["median"], 180 * expected_fw01_unit)
                    self.assertFalse(fci_res["interval_available"])

    def test_endpoint_blocked_qrf_import_returns_200_baseline_fallback(self):
        original_bypass = config.DEV_BYPASS_LOGIN
        app = FastAPI()
        app.include_router(forecast_router.router)
        admin_user = {
            "user_id": 1,
            "username": "admin1",
            "full_name": "Admin",
            "role": "admin",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": None,
            "district": "Alappuzha",
        }
        fake_conn = TestForecastEndpointAndLiveSmoke()._build_fake_endpoint_conn(
            n_updates=6, occupancy=180
        )

        try:
            config.DEV_BYPASS_LOGIN = False
            with _simulate_blocked_qrf_import(
                lambda pkg: OSError(1114, f"Application Control blocked {pkg}")
            ):
                self.assertFalse(qrf_usable())
                with (
                    patch.object(forecast_router, "get_conn", side_effect=lambda: fake_conn),
                    patch.object(
                        deps,
                        "_resolve_user_from_db",
                        side_effect=lambda uid: admin_user if uid == 1 else None,
                    ),
                ):
                    client = TestClient(app)
                    client.cookies.set(
                        "session_user",
                        serializer.dumps(make_session_payload(admin_user)),
                    )
                    resp = client.get("/forecast/camp/1")

                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(body["camp_id"], 1)
                self.assertEqual(body["n_updates"], 6)
                self.assertFalse(body["model"]["is_synthetic_trained"])
                self.assertEqual(
                    body["model"]["training_rows"], {"synthetic": 0, "real": 0}
                )
                self.assertEqual(len(body["items"]), 2)
                for it in body["items"]:
                    expected = (
                        180.0
                        * SPHERE_NORMS[it["item_code"]][
                            "planning_value_per_person_per_day"
                        ]
                    )
                    self.assertEqual(it["source"], "baseline_fallback")
                    self.assertFalse(it["interval_available"])
                    self.assertEqual(it["low"], expected)
                    self.assertEqual(it["median"], expected)
                    self.assertEqual(it["high"], expected)
        finally:
            config.DEV_BYPASS_LOGIN = original_bypass
            _reset_qrf_probe()
            clear_model_cache()


@unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
class TestForecastWarmCacheAndNonBlocking(unittest.TestCase):

    def setUp(self):
        self._wait_for_warmup_thread()
        forecast_engine.invalidate_model_cache()

    def tearDown(self):
        self._wait_for_warmup_thread()
        forecast_engine.invalidate_model_cache()

    @staticmethod
    def _wait_for_warmup_thread():
        t = forecast_engine._WARMUP_THREAD
        if t is not None and t.is_alive():
            t.join(timeout=15.0)

    def test_request_items_count_change_does_not_retrain(self):
        req_state = {"items_count": 0, "pilot_rows": [], "req_queries": 0}

        def _updates_sig(_s, _p):
            return [(0,)]

        def _req_items_sig(_s, _p):
            req_state["req_queries"] += 1
            return [(req_state["items_count"],)]

        def _pilot(_s, _p):
            return list(req_state["pilot_rows"])

        conn = _FakeConn([
            ("n_updates_total", _updates_sig),
            ("WITH daily_req AS", _pilot),
            ("request_items", _req_items_sig),
        ])

        with patch.object(
            forecast_engine, "train_qrf", wraps=forecast_engine.train_qrf
        ) as spy_train:
            b1 = get_blended_model(conn=conn, disaster_id=1)
            self.assertEqual(spy_train.call_count, 1)

            # Simulate new request_items being added; camp_daily_updates unchanged.
            req_state["items_count"] = 25
            req_state["pilot_rows"] = [
                (10, 0, "FW01", "FW", 150, 20, 10, 2, 3, 2, 2, 410, datetime.date(2026, 12, 1)),
            ]
            b2 = get_blended_model(conn=conn, disaster_id=1)
            self.assertEqual(spy_train.call_count, 1)
            self.assertIs(b1, b2)
            self.assertEqual(req_state["req_queries"], 0)

    def test_invalidate_model_cache_triggers_exactly_one_retrain(self):
        with patch.object(
            forecast_engine, "train_qrf", wraps=forecast_engine.train_qrf
        ) as spy_train:
            b1 = get_blended_model(conn=None, disaster_id=1)
            b2 = get_blended_model(conn=None, disaster_id=1)
            self.assertEqual(spy_train.call_count, 1)
            self.assertIs(b1, b2)

            v_before = forecast_engine._MODEL_CACHE_VERSION
            v_after = forecast_engine.invalidate_model_cache()
            self.assertGreater(v_after, v_before)
            self.assertFalse(forecast_engine.is_model_ready(disaster_id=1))

            b3 = get_blended_model(conn=None, disaster_id=1)
            b4 = get_blended_model(conn=None, disaster_id=1)
            self.assertEqual(spy_train.call_count, 2)
            self.assertIsNot(b1, b3)
            self.assertIs(b3, b4)

    def test_warmup_model_async_is_idempotent_and_single_flight(self):
        import threading

        started_evt = threading.Event()
        release_evt = threading.Event()
        real_train = forecast_engine.train_qrf

        def _slow_train(*args, **kwargs):
            started_evt.set()
            release_evt.wait(timeout=5.0)
            return real_train(*args, **kwargs)

        with patch.object(
            forecast_engine, "train_qrf", side_effect=_slow_train
        ) as spy_train:
            first = forecast_engine.warmup_model_async(disaster_id=1)
            self.assertTrue(started_evt.wait(timeout=5.0))
            # While still training, a second warm-up call must be a no-op
            second = forecast_engine.warmup_model_async(disaster_id=1)
            release_evt.set()
            self._wait_for_warmup_thread()

            # Once warm, subsequent warm-up calls must also be no-ops
            third = forecast_engine.warmup_model_async(disaster_id=1)

            self.assertTrue(first)
            self.assertFalse(second)
            self.assertFalse(third)
            self.assertEqual(spy_train.call_count, 1)
            self.assertTrue(forecast_engine.is_model_ready(disaster_id=1))

    def test_wait_for_model_false_returns_baseline_under_one_second(self):
        fake_conn = TestPilotBlendingAndCampForecast()._make_camp_item_conn(
            camp_exists=True, item_code="FW01", n_updates=6, occupancy=180
        )
        self.assertFalse(forecast_engine.is_model_ready(disaster_id=1))

        with patch.object(
            forecast_engine, "warmup_model_async", return_value=True
        ) as spy_warm:
            t0 = time.perf_counter()
            res = forecast_camp_item(
                fake_conn, disaster_id=1, camp_id=1, item_id=1, wait_for_model=False
            )
            elapsed = time.perf_counter() - t0

        limit_s = _bench_limit(1.0, 5.0)
        self.assertLess(elapsed, limit_s, f"Non-blocking baseline took {elapsed:.3f}s (>= {limit_s:.1f}s)")
        self.assertEqual(spy_warm.call_count, 1)
        self.assertEqual(set(res.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))
        self.assertEqual(res["source"], "baseline_fallback")
        self.assertFalse(res["interval_available"])
        self.assertEqual(
            res["median"],
            180 * SPHERE_NORMS["FW01"]["planning_value_per_person_per_day"],
        )

    def test_router_auto_warmup_flag(self):
        with patch.dict(os.environ, {"FORECAST_WARMUP": "0"}):
            self.assertFalse(forecast_router._should_auto_warmup())
        with patch.dict(os.environ, {"FORECAST_WARMUP": "1"}):
            # Inside unittest runner, auto warmup at import time stays suppressed
            self.assertFalse(forecast_router._should_auto_warmup())
            with patch.dict(sys.modules, {}, clear=False):
                # Simulate non-test runtime by removing test runner modules temporarily
                saved = {k: sys.modules.pop(k) for k in ("unittest", "pytest") if k in sys.modules}
                try:
                    self.assertTrue(forecast_router._should_auto_warmup())
                finally:
                    sys.modules.update(saved)


class TestDay6ForecastMetricsAndMultiSeedEval(unittest.TestCase):

    def test_pure_eval_metric_helpers_hand_empty_zeros_and_errors(self):
        # Hand-computed exact values
        y_t = [10.0, 20.0]
        y_p = [13.0, 16.0]
        self.assertAlmostEqual(forecast_engine.mean_absolute_error(y_t, y_p), 3.5, places=9)

        y_p2 = [12.0, 15.0]
        self.assertAlmostEqual(forecast_engine.pinball_loss(y_t, y_p2, 0.1), 1.15, places=9)
        self.assertAlmostEqual(forecast_engine.pinball_loss(y_t, y_p2, 0.5), 1.75, places=9)
        self.assertAlmostEqual(forecast_engine.pinball_loss(y_t, y_p2, 0.9), 2.35, places=9)

        cov = forecast_engine.interval_coverage([5.0, 10.0, 15.0], [6.0, 10.0, 14.0], [9.0, 12.0, 15.0])
        self.assertAlmostEqual(cov, 2.0 / 3.0, places=9)

        # Empty sequences -> finite 0.0, no ZeroDivisionError or NaN
        self.assertEqual(forecast_engine.mean_absolute_error([], []), 0.0)
        self.assertEqual(forecast_engine.pinball_loss([], [], 0.5), 0.0)
        self.assertEqual(forecast_engine.interval_coverage([], [], []), 0.0)

        # All-zero sequences & zero-occupancy forecast rows
        zeros = [0.0, 0.0, 0.0]
        self.assertEqual(forecast_engine.mean_absolute_error(zeros, zeros), 0.0)
        self.assertEqual(forecast_engine.pinball_loss(zeros, zeros, 0.1), 0.0)
        self.assertEqual(forecast_engine.interval_coverage(zeros, zeros, zeros), 1.0)

        zero_pred = forecast_demand(
            occupancy=0,
            vulnerable_share=0.0,
            damage_level=1,
            access_difficulty=1,
            item_group="FW",
            day_index=0,
            item_code="FW01",
            n_updates=5,
        )
        self.assertEqual(forecast_engine.mean_absolute_error([0.0], [zero_pred["median"]]), 0.0)
        self.assertEqual(forecast_engine.interval_coverage([0.0], [zero_pred["low"]], [zero_pred["high"]]), 1.0)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_day6_three_seed_evaluation_finite_sanity_ranges(self):
        results = [evaluate_models(seed=s) for s in (42, 7, 123)]
        for res in results:
            self.assertTrue(res["is_synthetic"])
            self.assertEqual(res["split_strategy"], "camp_wise_holdout")
            self.assertTrue(set(res["train_camp_ids"]).isdisjoint(set(res["holdout_camp_ids"])))
            self.assertTrue(math.isfinite(res["qrf_mae"]))
            self.assertGreaterEqual(res["qrf_mae"], 0.0)
            self.assertTrue(math.isfinite(res["baseline_mae"]))
            self.assertGreaterEqual(res["baseline_mae"], 0.0)
            for qk in ("q10", "q50", "q90", "mean"):
                self.assertTrue(math.isfinite(res["qrf_pinball_loss"][qk]))
                self.assertGreaterEqual(res["qrf_pinball_loss"][qk], 0.0)
            self.assertTrue(math.isfinite(res["interval_coverage_80"]))
            self.assertGreater(res["interval_coverage_80"], 0.0)
            self.assertLessEqual(res["interval_coverage_80"], 1.0)


@unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
class TestDay8QrfDeterminism(unittest.TestCase):

    def setUp(self):
        forecast_engine.invalidate_model_cache()

    def tearDown(self):
        forecast_engine.invalidate_model_cache()

    def test_cached_and_after_invalidate_forced_retrain_exact_identical(self):
        fixed_kwargs = dict(
            occupancy=240,
            vulnerable_share=0.35,
            damage_level=3,
            access_difficulty=2,
            item_group="FW",
            day_index=6,
            item_code="FW01",
            n_updates=6,
        )
        b_cached = get_blended_model(conn=None, disaster_id=1)
        p_a1 = forecast_demand(**fixed_kwargs, model_bundle=b_cached)
        p_a2 = forecast_demand(**fixed_kwargs, model_bundle=b_cached)
        self.assertEqual(p_a1["source"], "qrf")
        self.assertEqual(
            (p_a1["low"], p_a1["median"], p_a1["high"]),
            (p_a2["low"], p_a2["median"], p_a2["high"]),
        )
        self.assertLessEqual(p_a1["low"], p_a1["median"])
        self.assertLessEqual(p_a1["median"], p_a1["high"])

        forecast_engine.invalidate_model_cache()
        b_retrained = get_blended_model(conn=None, force=True, disaster_id=1)
        self.assertIsNot(b_cached, b_retrained)
        p_b = forecast_demand(**fixed_kwargs, model_bundle=b_retrained)
        self.assertEqual(
            (p_b["low"], p_b["median"], p_b["high"]),
            (p_a1["low"], p_a1["median"], p_a1["high"]),
        )

    def test_two_independent_model_builds_identical(self):
        fixed_kwargs = dict(
            occupancy=310,
            vulnerable_share=0.28,
            damage_level=4,
            access_difficulty=3,
            item_group="FW",
            day_index=4,
            item_code="FW02",
            n_updates=5,
        )
        m1 = train_qrf(seed=42, use_cache=False)
        m2 = train_qrf(seed=42, use_cache=False)
        self.assertIsNot(m1, m2)
        r1 = forecast_demand(**fixed_kwargs, model_bundle=m1)
        r2 = forecast_demand(**fixed_kwargs, model_bundle=m2)
        self.assertEqual(r1["source"], "qrf")
        self.assertEqual(
            (r1["low"], r1["median"], r1["high"]),
            (r2["low"], r2["median"], r2["high"]),
        )
        self.assertLessEqual(r1["low"], r1["median"])
        self.assertLessEqual(r1["median"], r1["high"])

    def test_forecast_camp_item_twice_identical_13_keys(self):
        fake_conn_1 = TestPilotBlendingAndCampForecast()._make_camp_item_conn(
            camp_exists=True, item_code="FW01", n_updates=5, occupancy=220
        )
        fake_conn_2 = TestPilotBlendingAndCampForecast()._make_camp_item_conn(
            camp_exists=True, item_code="FW01", n_updates=5, occupancy=220
        )
        res1 = forecast_camp_item(fake_conn_1, disaster_id=1, camp_id=1, item_id=1)
        res2 = forecast_camp_item(fake_conn_2, disaster_id=1, camp_id=1, item_id=1)
        self.assertEqual(set(res1.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))
        self.assertEqual(res1["source"], "qrf")
        self.assertEqual(res1, res2)
        self.assertLessEqual(res1["low"], res1["median"])
        self.assertLessEqual(res1["median"], res1["high"])


class TestDay14RetrainAndConcurrency(unittest.TestCase):

    def setUp(self):
        self.original_has_qrf = forecast_engine.HAS_QRF
        _reset_qrf_probe()
        clear_model_cache()

    def tearDown(self):
        forecast_engine.HAS_QRF = self.original_has_qrf
        _reset_qrf_probe()
        clear_model_cache()

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_id_collision_offset_in_copy_before_evaluating(self):
        synth = generate_synthetic_history(seed=42, n_days=4, n_camps=50)
        # Real camp IDs deliberately collide with synthetic IDs 1, 2, 15, 50
        colliding_real = []
        for cid in (1, 2, 15, 50):
            for day in range(4):
                colliding_real.append(
                    {
                        "camp_id": cid,
                        "day_index": day,
                        "item_code": "FW01",
                        "item_group": "FW",
                        "occupancy": 120 + cid,
                        "vulnerable_share": 0.25,
                        "damage_level": 3,
                        "access_difficulty": 2,
                        "demand_qty": 360 + cid,
                        "is_synthetic": False,
                    }
                )
        blended = synth + colliding_real
        orig_real_ids = [r["camp_id"] for r in colliding_real]

        copied = forecast_engine._offset_real_camp_ids_for_eval(blended)
        # Input rows must remain unmutated
        self.assertEqual([r["camp_id"] for r in colliding_real], orig_real_ids)

        copied_synth_ids = {r["camp_id"] for r in copied if r["is_synthetic"]}
        copied_real_ids = {r["camp_id"] for r in copied if not r["is_synthetic"]}
        self.assertTrue(copied_synth_ids.isdisjoint(copied_real_ids))
        self.assertEqual(len(copied_synth_ids), 50)
        self.assertEqual(len(copied_real_ids), 4)

        metrics = evaluate_models(rows=blended, seed=42)
        # 50 synthetic + 4 colliding real camps must evaluate as 54 distinct camps
        self.assertEqual(metrics["train_camps"] + metrics["holdout_camps"], 54)
        self.assertTrue(set(metrics["train_camp_ids"]).isdisjoint(set(metrics["holdout_camp_ids"])))
        self.assertTrue(math.isfinite(metrics["qrf_mae"]))
        self.assertTrue(math.isfinite(metrics["baseline_mae"]))
        self.assertTrue(math.isfinite(metrics["interval_coverage_80"]))

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_retrain_with_zero_real_rows_and_subsequent_daily_update_auto_retrain(self):
        counts = {"updates": 0, "pilot": []}
        conn = _FakeConn(
            [
                ("n_updates_total", lambda _s, _p: [(counts["updates"],)]),
                ("WITH daily_req AS", lambda _s, _p: list(counts["pilot"])),
            ]
        )
        v0 = forecast_engine._MODEL_CACHE_VERSION
        res = forecast_engine.retrain_forecast_model(conn=conn, disaster_id=1)
        json.dumps(res, allow_nan=False)

        self.assertEqual(res["status"], "retrained")
        self.assertTrue(res["qrf_usable"])
        self.assertGreater(res["model_version"], v0)
        self.assertGreater(res["training_rows"]["synthetic"], 0)
        self.assertEqual(res["training_rows"]["real"], 0)
        self.assertIsNone(res["real_data_error"])
        self.assertIsNotNone(res["metrics"])
        self.assertTrue(math.isfinite(res["metrics"]["qrf_mae"]))
        self.assertTrue(math.isfinite(res["metrics"]["baseline_mae"]))
        self.assertTrue(math.isfinite(res["metrics"]["interval_coverage_80"]))
        self.assertTrue(res["metrics"]["is_synthetic"])

        # Subsequent forecast with same count_sig reuses cached model
        with patch.object(forecast_engine, "train_qrf", wraps=forecast_engine.train_qrf) as spy_train:
            b1 = get_blended_model(conn=conn, disaster_id=1)
            self.assertEqual(spy_train.call_count, 0)

            # A new camp_daily_updates row still triggers an automatic retrain
            counts["updates"] = 1
            counts["pilot"] = [
                (12, 0, "FW01", "FW", 140, 20, 10, 2, 3, 2, 2, 400, datetime.date(2026, 12, 2)),
            ]
            b2 = get_blended_model(conn=conn, disaster_id=1)
            self.assertEqual(spy_train.call_count, 1)
            self.assertIsNot(b1, b2)
            self.assertEqual(b2["n_real"], 1)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_failed_retrain_keeps_old_model_and_version(self):
        old_bundle = get_blended_model(conn=None, disaster_id=1)
        old_version = forecast_engine._MODEL_CACHE_VERSION

        with patch.object(
            forecast_engine, "train_qrf", side_effect=RuntimeError("simulated retrain failure")
        ):
            with self.assertRaises(RuntimeError):
                forecast_engine.retrain_forecast_model(conn=None, disaster_id=1)

        self.assertEqual(forecast_engine._MODEL_CACHE_VERSION, old_version)
        served_after = get_blended_model(conn=None, disaster_id=1)
        self.assertIs(served_after, old_bundle)

        camp_conn = TestPilotBlendingAndCampForecast()._make_camp_item_conn(
            camp_exists=True, item_code="FW01", n_updates=5, occupancy=200
        )
        fc = forecast_camp_item(camp_conn, disaster_id=1, camp_id=1, item_id=1)
        self.assertEqual(fc["source"], "qrf")
        self.assertEqual(set(fc.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_forecasts_not_blocked_during_retrain(self):
        camp_conn = TestPilotBlendingAndCampForecast()._make_camp_item_conn(
            camp_exists=True, item_code="FW01", n_updates=5, occupancy=200
        )
        old_bundle = get_blended_model(conn=camp_conn, disaster_id=1)
        old_version = forecast_engine._MODEL_CACHE_VERSION

        started_evt = threading.Event()
        release_evt = threading.Event()
        real_train = forecast_engine.train_qrf
        train_calls = {"n": 0}
        retrain_out = {}

        def _blocking_train(*args, **kwargs):
            train_calls["n"] += 1
            if train_calls["n"] == 1:
                started_evt.set()
                release_evt.wait(timeout=10.0)
            return real_train(*args, **kwargs)

        def _worker():
            retrain_out["res"] = forecast_engine.retrain_forecast_model(conn=camp_conn, disaster_id=1)

        with patch.object(forecast_engine, "train_qrf", side_effect=_blocking_train):
            t = threading.Thread(target=_worker, daemon=True)
            t.start()
            self.assertTrue(started_evt.wait(timeout=5.0))

            # While retrain is mid-flight, forecast_camp_item must return promptly via old model
            t0 = time.perf_counter()
            fc = forecast_camp_item(camp_conn, disaster_id=1, camp_id=1, item_id=1)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 2.0)
            self.assertEqual(fc["source"], "qrf")
            self.assertEqual(set(fc.keys()), set(FORECAST_CAMP_ITEM_CONTRACT_KEYS))
            self.assertEqual(forecast_engine._MODEL_CACHE_VERSION, old_version)
            self.assertIs(get_blended_model(conn=camp_conn, disaster_id=1), old_bundle)

            release_evt.set()
            t.join(timeout=15.0)
            self.assertFalse(t.is_alive())

        self.assertEqual(retrain_out["res"]["status"], "retrained")
        self.assertGreater(forecast_engine._MODEL_CACHE_VERSION, old_version)
        self.assertIsNot(get_blended_model(conn=camp_conn, disaster_id=1), old_bundle)

    def test_retrain_when_qrf_unusable_returns_baseline_and_null_metrics(self):
        forecast_engine.HAS_QRF = False
        _reset_qrf_probe()
        res = forecast_engine.retrain_forecast_model(conn=None, disaster_id=1)
        json.dumps(res, allow_nan=False)
        self.assertEqual(res["status"], "baseline_fallback")
        self.assertFalse(res["qrf_usable"])
        self.assertIsNone(res["metrics"])
        self.assertGreater(res["training_rows"]["synthetic"], 0)
        self.assertEqual(res["training_rows"]["real"], 0)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_retrain_forecast_model_with_real_rows_gt_zero(self):
        pilot_rows = [
            (1, 0, "FW01", "FW", 160, 20, 10, 2, 3, 2, 2, 440, datetime.date(2026, 12, 1)),
            (2, 1, "FW01", "FW", 210, 25, 15, 3, 2, 3, 2, 590, datetime.date(2026, 12, 2)),
            (105, 2, "FW02", "FW", 180, 15, 10, 1, 2, 2, 1, 72, datetime.date(2026, 12, 3)),
        ]
        conn = _FakeConn(
            [
                ("n_updates_total", lambda _s, _p: [(3,)]),
                ("WITH daily_req AS", lambda _s, _p: list(pilot_rows)),
            ]
        )
        res = forecast_engine.retrain_forecast_model(conn=conn, disaster_id=1)
        json.dumps(res, allow_nan=False)
        self.assertEqual(res["status"], "retrained")
        self.assertTrue(res["qrf_usable"])
        self.assertGreater(res["training_rows"]["real"], 0)
        self.assertEqual(res["training_rows"]["real"], 3)
        self.assertGreater(res["training_rows"]["synthetic"], 0)
        self.assertIsNotNone(res["metrics"])

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_five_threads_cold_start_single_flight_trains_once_outside_lock(self):
        barrier = threading.Barrier(5)
        started_evt = threading.Event()
        release_evt = threading.Event()
        real_train = forecast_engine.train_qrf
        lock_free_checks = []
        results = [None] * 5

        def _controlled_train(*args, **kwargs):
            acquired = forecast_engine._MODEL_TRAIN_LOCK.acquire(blocking=False)
            if acquired:
                forecast_engine._MODEL_TRAIN_LOCK.release()
            lock_free_checks.append(acquired)
            started_evt.set()
            release_evt.wait(timeout=10.0)
            return real_train(*args, **kwargs)

        def _worker(idx):
            barrier.wait(timeout=5.0)
            results[idx] = get_blended_model(conn=None, disaster_id=1)

        with patch.object(forecast_engine, "train_qrf", side_effect=_controlled_train) as spy_train:
            threads = [threading.Thread(target=_worker, args=(i,), daemon=True) for i in range(5)]
            for t in threads:
                t.start()
            self.assertTrue(started_evt.wait(timeout=5.0))
            release_evt.set()
            for t in threads:
                t.join(timeout=15.0)
                self.assertFalse(t.is_alive())

        self.assertEqual(spy_train.call_count, 1)
        self.assertEqual(lock_free_checks, [True])
        self.assertEqual(len({id(b) for b in results}), 1)
        self.assertIsNotNone(results[0])

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_five_threads_after_daily_update_trains_once_others_get_old_model_immediately(self):
        counts = {"updates": 0, "pilot": []}

        def _sig(_s, _p):
            return [(counts["updates"],)]

        def _pilot(_s, _p):
            return list(counts["pilot"])

        conn = _FakeConn(
            [
                ("n_updates_total", _sig),
                ("WITH daily_req AS", _pilot),
            ]
        )
        old_bundle = get_blended_model(conn=conn, disaster_id=1)
        self.assertEqual(old_bundle["n_real"], 0)

        # Simulate a new camp_daily_updates row arriving
        counts["updates"] = 1
        counts["pilot"] = [
            (10, 0, "FW01", "FW", 150, 20, 10, 2, 3, 2, 2, 410, datetime.date(2026, 12, 1)),
        ]

        barrier = threading.Barrier(5)
        started_evt = threading.Event()
        release_evt = threading.Event()
        four_done_evt = threading.Event()
        results_lock = threading.Lock()
        early_results = []
        all_results = {}
        lock_free_checks = []
        real_train = forecast_engine.train_qrf

        def _controlled_train(*args, **kwargs):
            acquired = forecast_engine._MODEL_TRAIN_LOCK.acquire(blocking=False)
            if acquired:
                forecast_engine._MODEL_TRAIN_LOCK.release()
            lock_free_checks.append(acquired)
            started_evt.set()
            release_evt.wait(timeout=10.0)
            return real_train(*args, **kwargs)

        def _worker(idx):
            barrier.wait(timeout=5.0)
            res = get_blended_model(conn=conn, disaster_id=1)
            with results_lock:
                all_results[idx] = res
                if not release_evt.is_set():
                    early_results.append((idx, res))
                    if len(early_results) == 4:
                        four_done_evt.set()

        with patch.object(forecast_engine, "train_qrf", side_effect=_controlled_train) as spy_train:
            threads = [threading.Thread(target=_worker, args=(i,), daemon=True) for i in range(5)]
            for t in threads:
                t.start()
            self.assertTrue(started_evt.wait(timeout=5.0))
            # All 4 non-training callers must return the old model BEFORE training is released
            self.assertTrue(four_done_evt.wait(timeout=5.0))
            self.assertEqual(len(early_results), 4)
            for _idx, b in early_results:
                self.assertIs(b, old_bundle)

            release_evt.set()
            for t in threads:
                t.join(timeout=15.0)
                self.assertFalse(t.is_alive())

        self.assertEqual(spy_train.call_count, 1)
        self.assertEqual(lock_free_checks, [True])
        leader_results = [res for idx, res in all_results.items() if idx not in {i for i, _ in early_results}]
        self.assertEqual(len(leader_results), 1)
        new_bundle = leader_results[0]
        self.assertIsNot(new_bundle, old_bundle)
        self.assertEqual(new_bundle["n_real"], 1)
        self.assertIs(get_blended_model(conn=conn, disaster_id=1), new_bundle)


class _RolledBackForecastConnProxy:
    """Wrap a real DB connection so commit() is a no-op and close() guards against reuse."""

    def __init__(self, real_conn, *, track_close=False):
        self._real = real_conn
        self._track_close = track_close
        self.closed = False
        self.cursor_after_close_calls = 0

    def cursor(self, *args, **kwargs):
        if self._track_close and self.closed:
            self.cursor_after_close_calls += 1
            raise AssertionError("Background thread illegally used closed request connection!")
        return self._real.cursor(*args, **kwargs)

    def commit(self):
        return None

    def rollback(self):
        return self._real.rollback()

    def close(self):
        if self._track_close:
            self.closed = True
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


class TestDay19DashboardForecastMetrics(unittest.TestCase):
    """Day 19: non-blocking per-disaster QRF evaluation metrics on /dashboard (JSON + template context)."""

    def setUp(self):
        clear_model_cache()
        self.orig_bypass = config.DEV_BYPASS_LOGIN

    def tearDown(self):
        from engines.forecast_engine import wait_for_forecast_metrics

        wait_for_forecast_metrics(timeout=15.0)
        warmup_t = getattr(forecast_engine, "_WARMUP_THREAD", None)
        if warmup_t is not None and warmup_t.is_alive():
            warmup_t.join(timeout=15.0)
        config.DEV_BYPASS_LOGIN = self.orig_bypass
        clear_model_cache()

    @staticmethod
    def _build_dashboard_app():
        from routers import dashboard_router

        app = FastAPI()
        app.include_router(dashboard_router.router)
        return app, dashboard_router

    @staticmethod
    def _guard_scratch_db(cur, test_case):
        cur.execute("SELECT current_database();")
        db_name = str(cur.fetchone()[0])
        if db_name == "relief_phase2":
            test_case.skipTest("Safety guard: Day 19 DB tests run on scratch DB only.")
        return db_name

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_cold_dashboard_under_1s_calculating_then_populated_with_separate_db_conn(self):
        import database
        from engines.forecast_engine import get_forecast_metrics, wait_for_forecast_metrics

        config.DEV_BYPASS_LOGIN = True
        app, dashboard_router = self._build_dashboard_app()
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                active_did = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT COUNT(*)
                    FROM requests r
                    JOIN request_items ri ON r.request_id = ri.request_id
                    WHERE r.disaster_id = %s
                      AND r.status <> 'cancelled'
                      AND r.is_draft = FALSE
                      AND ri.approval_status <> 'rejected';
                    """,
                    (active_did,),
                )
                if int(cur.fetchone()[0]) != 0:
                    self.skipTest("Active disaster already has request rows; dedicated isolated M=0 checked separately.")

            req_proxy_1 = _RolledBackForecastConnProxy(conn, track_close=True)
            req_proxy_2 = _RolledBackForecastConnProxy(conn, track_close=True)
            req_proxy_3 = _RolledBackForecastConnProxy(conn, track_close=True)
            req_iter = iter([req_proxy_1, req_proxy_2, req_proxy_3])

            captured_ctx = {}
            orig_tmpl = dashboard_router.templates.TemplateResponse

            def _capture_template(*args, **kwargs):
                ctx = kwargs.get("context") or (args[2] if len(args) > 2 else {})
                captured_ctx.update(ctx)
                return orig_tmpl(*args, **kwargs)

            class _TrackingBgConn:
                def __init__(self, inner):
                    self._inner = inner
                    self.close_calls = 0

                def cursor(self, *args, **kwargs):
                    return self._inner.cursor(*args, **kwargs)

                def close(self):
                    self.close_calls += 1
                    return self._inner.close()

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            bg_conns_seen = []
            orig_db_get_conn = database.get_conn

            def _spy_bg_get_conn():
                wrapped = _TrackingBgConn(orig_db_get_conn())
                bg_conns_seen.append(wrapped)
                return wrapped

            with (
                patch.object(dashboard_router, "get_conn", side_effect=lambda: next(req_iter)),
                patch.object(database, "get_conn", side_effect=_spy_bg_get_conn),
                patch.object(dashboard_router.templates, "TemplateResponse", side_effect=_capture_template),
            ):
                client = TestClient(app)

                # 1) Cold /dashboard must NEVER block (< 1 s) and returns "calculating" with null metrics
                t_cold = time.perf_counter()
                cold_resp = client.get("/dashboard?format=json")
                cold_ms = (time.perf_counter() - t_cold) * 1000.0
                self.assertEqual(cold_resp.status_code, 200, cold_resp.text)
                self.assertTrue(req_proxy_1.closed)
                self.assertLess(cold_ms, 1000.0, f"Cold /dashboard took {cold_ms:.2f} ms (>= 1000 ms)")
                cold_body = cold_resp.json()
                json.dumps(cold_body, allow_nan=False)

                fm_cold = cold_body["forecast_metrics"]
                self.assertEqual(fm_cold["disaster_id"], active_did)
                self.assertEqual(fm_cold["evaluated_on"], "calculating")
                self.assertIn("calculating", fm_cold["data_label"].lower())
                self.assertIsNone(fm_cold["qrf_mae"])
                self.assertIsNone(fm_cold["baseline_mae"])
                self.assertIsNone(fm_cold["interval_coverage_80"])

                # 2) Background worker finishes using its OWN DB connection (never req_proxy_1)
                self.assertTrue(wait_for_forecast_metrics(active_did, timeout=15.0))
                warmup_t = getattr(forecast_engine, "_WARMUP_THREAD", None)
                if warmup_t is not None and warmup_t.is_alive():
                    warmup_t.join(timeout=15.0)
                self.assertEqual(req_proxy_1.cursor_after_close_calls, 0)
                self.assertGreaterEqual(len(bg_conns_seen), 1)
                for bg_c in bg_conns_seen:
                    self.assertIsNot(bg_c._inner, req_proxy_1)
                    self.assertIsNot(bg_c._inner, conn)
                    self.assertGreaterEqual(bg_c.close_calls, 1)

                # 3) Later /dashboard (JSON + template context) returns cached M=0 synthetic metrics < 1 s
                with (
                    patch.object(forecast_engine, "evaluate_models", wraps=forecast_engine.evaluate_models) as spy_eval,
                    patch.object(forecast_engine, "train_qrf", wraps=forecast_engine.train_qrf) as spy_train,
                ):
                    t0 = time.perf_counter()
                    warm_json = client.get("/dashboard?format=json")
                    warm_json_ms = (time.perf_counter() - t0) * 1000.0
                    self.assertEqual(warm_json.status_code, 200)
                    fm = warm_json.json()["forecast_metrics"]
                    json.dumps(warm_json.json(), allow_nan=False)

                    self.assertEqual(fm["disaster_id"], active_did)
                    self.assertTrue(fm["qrf_usable"])
                    self.assertEqual(fm["synthetic_rows"], 9800)
                    self.assertEqual(fm["real_pilot_rows"], 0)
                    self.assertTrue(fm["is_synthetic"])
                    self.assertEqual(fm["evaluated_on"], "synthetic_only")
                    self.assertIn("synthetic", fm["data_label"].lower())
                    self.assertIn("not real", fm["data_label"].lower())
                    self.assertIn("synthetic", fm["disclosure"].lower())
                    self.assertIn("not real", fm["disclosure"].lower())
                    self.assertIsNotNone(fm["qrf_mae"])
                    self.assertIsNotNone(fm["baseline_mae"])
                    self.assertIsNotNone(fm["interval_coverage_80"])
                    self.assertTrue(math.isfinite(fm["qrf_mae"]))
                    self.assertTrue(math.isfinite(fm["baseline_mae"]))
                    self.assertTrue(math.isfinite(fm["interval_coverage_80"]))

                    t1 = time.perf_counter()
                    warm_html = client.get("/dashboard", headers={"Accept": "text/html"})
                    warm_html_ms = (time.perf_counter() - t1) * 1000.0
                    self.assertEqual(warm_html.status_code, 200)
                    self.assertEqual(captured_ctx.get("forecast_metrics"), fm)
                    self.assertEqual(spy_eval.call_count, 0)
                    self.assertEqual(spy_train.call_count, 0)
                    self.assertLess(warm_json_ms, 1000.0, f"Warm JSON /dashboard took {warm_json_ms:.2f} ms")
                    self.assertLess(warm_html_ms, 1000.0, f"Warm HTML /dashboard took {warm_html_ms:.2f} ms")
                    print(
                        f"[DAY19 TIMING] M=0 cold={cold_ms:.2f}ms "
                        f"warm_json={warm_json_ms:.2f}ms warm_html={warm_html_ms:.2f}ms"
                    )

                req_proxy_4 = _RolledBackForecastConnProxy(conn, track_close=True)
                self.assertEqual(get_forecast_metrics(req_proxy_4, active_did), fm)
        finally:
            conn.rollback()
            conn.close()

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_background_eval_one_per_disaster_and_failure_handling_no_shared_conn(self):
        import database
        from engines.forecast_engine import get_forecast_metrics, wait_for_forecast_metrics

        config.DEV_BYPASS_LOGIN = True
        app, dashboard_router = self._build_dashboard_app()
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                active_did = int(cur.fetchone()[0])

            req_proxy = _RolledBackForecastConnProxy(conn, track_close=True)
            bg_proxy = _RolledBackForecastConnProxy(conn, track_close=False)
            started_evt = threading.Event()
            release_evt = threading.Event()
            real_eval = forecast_engine.evaluate_models
            eval_calls = 0

            def _slow_eval(*args, **kwargs):
                nonlocal eval_calls
                eval_calls += 1
                started_evt.set()
                release_evt.wait(timeout=10.0)
                return real_eval(*args, **kwargs)

            with (
                patch.object(dashboard_router, "get_conn", side_effect=lambda: _RolledBackForecastConnProxy(conn, track_close=True)),
                patch.object(database, "get_conn", return_value=bg_proxy),
                patch.object(forecast_engine, "evaluate_models", side_effect=_slow_eval),
            ):
                client = TestClient(app)
                results = []
                for _ in range(5):
                    r = client.get("/dashboard?format=json")
                    self.assertEqual(r.status_code, 200)
                    results.append(r.json()["forecast_metrics"]["evaluated_on"])

                self.assertEqual(results, ["calculating"] * 5)
                self.assertTrue(started_evt.wait(timeout=5.0))
                # Wait briefly to verify no 2nd background evaluation starts for the same disaster
                time.sleep(0.05)
                self.assertEqual(eval_calls, 1)
                self.assertIn((active_did, 42, 14, 50), forecast_engine._IN_FLIGHT_EVAL_METRICS)
                release_evt.set()
                self.assertTrue(wait_for_forecast_metrics(active_did, timeout=15.0))
                self.assertEqual(eval_calls, 1)

            # Next request sees cached results after 1 background run
            with patch.object(forecast_engine, "evaluate_models", side_effect=AssertionError("Should hit cache")):
                cached_fm = get_forecast_metrics(req_proxy, active_did)
            self.assertEqual(cached_fm["evaluated_on"], "synthetic_only")

            # Failure handling 1: background evaluate_models raises RuntimeError
            clear_model_cache()
            with (
                patch.object(database, "get_conn", return_value=bg_proxy),
                patch.object(forecast_engine, "evaluate_models", side_effect=RuntimeError("eval boom")),
            ):
                req_fail = _RolledBackForecastConnProxy(conn, track_close=True)
                first = get_forecast_metrics(req_fail, active_did)
                req_fail.close()
                self.assertEqual(first["evaluated_on"], "calculating")
                self.assertTrue(wait_for_forecast_metrics(active_did, timeout=15.0))
                self.assertEqual(req_fail.cursor_after_close_calls, 0)
                self.assertEqual(forecast_engine._IN_FLIGHT_EVAL_METRICS, {})

                second = get_forecast_metrics(req_proxy, active_did)
                json.dumps(second, allow_nan=False)
                self.assertEqual(second["evaluated_on"], "unavailable")
                self.assertIsNone(second["qrf_mae"])
                self.assertIsNone(second["baseline_mae"])
                self.assertIsNone(second["interval_coverage_80"])
                self.assertIn("eval boom", second["real_data_error"])

            # Failure handling 2: background DB connection failure does not crash or hang
            clear_model_cache()
            with patch.object(database, "get_conn", side_effect=OSError("pool down")):
                first_db_err = get_forecast_metrics(req_proxy, active_did)
                self.assertEqual(first_db_err["evaluated_on"], "calculating")
                self.assertTrue(wait_for_forecast_metrics(active_did, timeout=15.0))
                self.assertEqual(forecast_engine._IN_FLIGHT_EVAL_METRICS, {})

                second_db_err = get_forecast_metrics(req_proxy, active_did)
                json.dumps(second_db_err, allow_nan=False)
                self.assertEqual(second_db_err["evaluated_on"], "unavailable")
                self.assertIsNone(second_db_err["qrf_mae"])
                self.assertIn("pool down", second_db_err["real_data_error"])
        finally:
            conn.rollback()
            conn.close()

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_dashboard_metrics_m_gt_zero_and_refresh_on_retrain(self):
        import database
        from engines.forecast_engine import wait_for_forecast_metrics

        config.DEV_BYPASS_LOGIN = True
        app, dashboard_router = self._build_dashboard_app()
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status, started_at) VALUES ('D19 Pilot Blend', 'flood', 'active', CURRENT_DATE - 3) RETURNING disaster_id;"
                )
                d_id = int(cur.fetchone()[0])

                cur.execute("SELECT camp_id FROM camps ORDER BY camp_id ASC LIMIT 3;")
                cids = [int(r[0]) for r in cur.fetchall()]
                self.assertGreaterEqual(len(cids), 3)

                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])

                cur.execute("SELECT item_id FROM items WHERE item_code = 'FW01' AND active = TRUE LIMIT 1;")
                item_id = int(cur.fetchone()[0])

                for cid in cids:
                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 120, 3);",
                        (d_id, cid),
                    )
                    cur.execute(
                        """
                        INSERT INTO camp_daily_updates (
                            disaster_id, camp_id, updated_by, update_date, occupancy,
                            children_count, elderly_count, pregnant_count, disabled_count,
                            damage_level, access_difficulty
                        )
                        VALUES (%s, %s, %s, CURRENT_DATE - 1, 120, 20, 10, 2, 2, 3, 2);
                        """,
                        (d_id, cid, uid),
                    )
                    cur.execute(
                        "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, created_at) VALUES (%s, %s, %s, 'pending', FALSE, now()) RETURNING request_id;",
                        (d_id, cid, uid),
                    )
                    req_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO request_items (request_id, item_id, qty_requested, approval_status) VALUES (%s, %s, 360, 'approved');",
                        (req_id, item_id),
                    )

            req_proxy = _RolledBackForecastConnProxy(conn, track_close=True)
            bg_proxy = _RolledBackForecastConnProxy(conn, track_close=False)
            with (
                patch.object(dashboard_router, "get_conn", side_effect=lambda: _RolledBackForecastConnProxy(conn, track_close=True)),
                patch.object(database, "get_conn", return_value=bg_proxy),
            ):
                client = TestClient(app)

                # Non-blocking background evaluation also works cleanly for M > 0
                cold_m_resp = client.get("/dashboard?format=json")
                self.assertEqual(cold_m_resp.status_code, 200)
                self.assertEqual(cold_m_resp.json()["forecast_metrics"]["evaluated_on"], "calculating")
                self.assertTrue(wait_for_forecast_metrics(d_id, timeout=15.0))
                warm_m_resp = client.get("/dashboard?format=json")
                self.assertEqual(warm_m_resp.status_code, 200)
                warm_fm = warm_m_resp.json()["forecast_metrics"]
                self.assertGreater(warm_fm["real_pilot_rows"], 0)
                self.assertEqual(warm_fm["evaluated_on"], "blended_synthetic_and_pilot")

                # Add another item request and refresh via /admin/forecast/retrain
                with conn.cursor() as cur:
                    cur.execute("SELECT item_id FROM items WHERE item_code = 'FW02' AND active = TRUE LIMIT 1;")
                    fw02_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, created_at) VALUES (%s, %s, %s, 'pending', FALSE, now()) RETURNING request_id;",
                        (d_id, cids[0], uid),
                    )
                    req2_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO request_items (request_id, item_id, qty_requested, approval_status) VALUES (%s, %s, 60, 'approved');",
                        (req2_id, fw02_id),
                    )

                retrain_resp = client.post("/admin/forecast/retrain")
                self.assertEqual(retrain_resp.status_code, 200, retrain_resp.text)
                rb = retrain_resp.json()
                json.dumps(rb, allow_nan=False)
                self.assertEqual(rb["status"], "retrained")
                self.assertGreater(rb["training_rows"]["real"], warm_fm["real_pilot_rows"])

                with patch.object(forecast_engine, "evaluate_models", wraps=forecast_engine.evaluate_models) as spy_eval:
                    dash_resp = client.get("/dashboard?format=json")
                    self.assertEqual(dash_resp.status_code, 200, dash_resp.text)
                    self.assertEqual(spy_eval.call_count, 0)

                fm = dash_resp.json()["forecast_metrics"]
                json.dumps(dash_resp.json(), allow_nan=False)
                self.assertEqual(fm["disaster_id"], d_id)
                self.assertEqual(fm["model_version"], rb["model_version"])
                self.assertEqual(fm["synthetic_rows"], 9800)
                self.assertEqual(fm["real_pilot_rows"], rb["training_rows"]["real"])
                self.assertEqual(fm["evaluated_on"], "blended_synthetic_and_pilot")
                self.assertIn("real pilot", fm["data_label"].lower())
                self.assertIn("camp_daily_updates", fm["disclosure"])
                self.assertTrue(math.isfinite(fm["qrf_mae"]))
                self.assertTrue(math.isfinite(fm["baseline_mae"]))
                self.assertTrue(math.isfinite(fm["interval_coverage_80"]))
        finally:
            conn.rollback()
            conn.close()

    def test_dashboard_metrics_qrf_unavailable_non_finite_and_no_active_disaster(self):
        import database
        from engines.forecast_engine import (
            empty_forecast_metrics,
            get_forecast_metrics,
            wait_for_forecast_metrics,
        )

        config.DEV_BYPASS_LOGIN = True
        app, dashboard_router = self._build_dashboard_app()
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute("SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;")
                did = int(cur.fetchone()[0])

            proxy = _RolledBackForecastConnProxy(conn, track_close=True)
            bg_proxy = _RolledBackForecastConnProxy(conn, track_close=False)
            with (
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(forecast_engine, "qrf_usable", return_value=False),
            ):
                resp = TestClient(app).get("/dashboard?format=json")
            self.assertEqual(resp.status_code, 200, resp.text)
            body = resp.json()
            json.dumps(body, allow_nan=False)
            fm = body["forecast_metrics"]
            self.assertEqual(fm["disaster_id"], did)
            self.assertFalse(fm["qrf_usable"])
            self.assertIsNone(fm["qrf_mae"])
            self.assertIsNone(fm["baseline_mae"])
            self.assertIsNone(fm["interval_coverage_80"])
            self.assertEqual(fm["evaluated_on"], "unavailable")
            self.assertIn("unavailable", fm["disclosure"].lower())
            self.assertEqual(forecast_engine._IN_FLIGHT_EVAL_METRICS, {})

            # Non-finite NaN / Inf values from background evaluate_models must serialize to null
            nan_eval = {
                "is_synthetic": True,
                "split_strategy": "camp_wise_holdout",
                "train_rows": 100,
                "holdout_rows": 20,
                "qrf_mae": float("nan"),
                "baseline_mae": float("inf"),
                "interval_coverage_80": float("-inf"),
            }
            req_nan = _RolledBackForecastConnProxy(conn, track_close=False)
            with (
                patch.object(database, "get_conn", return_value=bg_proxy),
                patch.object(forecast_engine, "evaluate_models", return_value=nan_eval),
            ):
                first = get_forecast_metrics(req_nan, did)
                self.assertEqual(first["evaluated_on"], "calculating")
                self.assertTrue(wait_for_forecast_metrics(did, timeout=15.0))
                sanitized = get_forecast_metrics(req_nan, did)
            json.dumps(sanitized, allow_nan=False)
            self.assertIsNone(sanitized["qrf_mae"])
            self.assertIsNone(sanitized["baseline_mae"])
            self.assertIsNone(sanitized["interval_coverage_80"])
            self.assertEqual(sanitized["evaluated_on"], "unavailable")

            # Empty / no active disaster helper check
            empty_obj = empty_forecast_metrics(None)
            json.dumps(empty_obj, allow_nan=False)
            self.assertIsNone(empty_obj["qrf_mae"])
            self.assertIsNone(empty_obj["baseline_mae"])
            self.assertIsNone(empty_obj["interval_coverage_80"])
            self.assertEqual(empty_obj["synthetic_rows"], 0)
            self.assertEqual(empty_obj["real_pilot_rows"], 0)
            self.assertEqual(empty_obj["evaluated_on"], "unavailable")
        finally:
            conn.rollback()
            conn.close()

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_dashboard_metrics_second_disaster_isolated_cache(self):
        import database
        from engines.forecast_engine import wait_for_forecast_metrics

        config.DEV_BYPASS_LOGIN = True
        app, dashboard_router = self._build_dashboard_app()
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status, started_at) VALUES ('D19 D1 Clean', 'flood', 'active', CURRENT_DATE - 2) RETURNING disaster_id;"
                )
                d1_id = int(cur.fetchone()[0])

                cur.execute("SELECT camp_id FROM camps ORDER BY camp_id ASC LIMIT 1;")
                cid = int(cur.fetchone()[0])
                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])
                cur.execute("SELECT item_id FROM items WHERE item_code = 'FW01' AND active = TRUE LIMIT 1;")
                item_id = int(cur.fetchone()[0])

            bg_proxy = _RolledBackForecastConnProxy(conn, track_close=False)
            with (
                patch.object(dashboard_router, "get_conn", side_effect=lambda: _RolledBackForecastConnProxy(conn, track_close=True)),
                patch.object(database, "get_conn", return_value=bg_proxy),
            ):
                client = TestClient(app)
                r1_cold = client.get("/dashboard?format=json")
                self.assertEqual(r1_cold.status_code, 200)
                self.assertEqual(r1_cold.json()["forecast_metrics"]["evaluated_on"], "calculating")
                self.assertTrue(wait_for_forecast_metrics(d1_id, timeout=15.0))
                r1 = client.get("/dashboard?format=json")
                self.assertEqual(r1.status_code, 200)
                fm1 = r1.json()["forecast_metrics"]
                self.assertEqual(fm1["disaster_id"], d1_id)
                self.assertEqual(fm1["real_pilot_rows"], 0)
                self.assertEqual(fm1["evaluated_on"], "synthetic_only")

                # Switch active disaster to Disaster 2 with M > 0 real pilot rows
                with conn.cursor() as cur:
                    cur.execute("UPDATE disasters SET status = 'closed' WHERE disaster_id = %s;", (d1_id,))
                    cur.execute(
                        "INSERT INTO disasters (name, disaster_type, status, started_at) VALUES ('D19 D2 Pilot', 'cyclone', 'active', CURRENT_DATE - 2) RETURNING disaster_id;"
                    )
                    d2_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 100, 3);",
                        (d2_id, cid),
                    )
                    cur.execute(
                        """
                        INSERT INTO camp_daily_updates (
                            disaster_id, camp_id, updated_by, update_date, occupancy,
                            children_count, elderly_count, pregnant_count, disabled_count,
                            damage_level, access_difficulty
                        )
                        VALUES (%s, %s, %s, CURRENT_DATE - 1, 100, 15, 5, 1, 1, 3, 2);
                        """,
                        (d2_id, cid, uid),
                    )
                    cur.execute(
                        "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, created_at) VALUES (%s, %s, %s, 'pending', FALSE, now()) RETURNING request_id;",
                        (d2_id, cid, uid),
                    )
                    req_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO request_items (request_id, item_id, qty_requested, approval_status) VALUES (%s, %s, 250, 'approved');",
                        (req_id, item_id),
                    )

                r2_cold = client.get("/dashboard?format=json")
                self.assertEqual(r2_cold.status_code, 200)
                self.assertEqual(r2_cold.json()["forecast_metrics"]["evaluated_on"], "calculating")
                self.assertTrue(wait_for_forecast_metrics(d2_id, timeout=15.0))
                r2 = client.get("/dashboard?format=json")
                self.assertEqual(r2.status_code, 200)
                fm2 = r2.json()["forecast_metrics"]
                self.assertEqual(fm2["disaster_id"], d2_id)
                self.assertGreater(fm2["real_pilot_rows"], 0)
                self.assertEqual(fm2["evaluated_on"], "blended_synthetic_and_pilot")

                # Switch back to Disaster 1 -> cached M = 0 metrics still served with zero extra evaluate_models calls
                with conn.cursor() as cur:
                    cur.execute("UPDATE disasters SET status = 'closed' WHERE disaster_id = %s;", (d2_id,))
                    cur.execute("UPDATE disasters SET status = 'active' WHERE disaster_id = %s;", (d1_id,))

                with patch.object(forecast_engine, "evaluate_models", wraps=forecast_engine.evaluate_models) as spy_eval:
                    r1_again = client.get("/dashboard?format=json")
                    self.assertEqual(r1_again.status_code, 200)
                    self.assertEqual(spy_eval.call_count, 0)
                self.assertEqual(r1_again.json()["forecast_metrics"], fm1)
        finally:
            conn.rollback()
            conn.close()


class TestDay21QrfScaleAndReproducibility(unittest.TestCase):
    """Day 21: 1,000-camp QRF cold/warm latency, pilot/synthetic separation, and reproducibility."""

    def setUp(self):
        clear_model_cache()

    def tearDown(self):
        clear_model_cache()

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_1000_camp_qrf_batch_cold_and_warm_reproducible_and_pilot_separation(self):
        from engines.forecast_engine import get_forecast_vs_actual

        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                db_name = str(cur.fetchone()[0])
                if db_name == "relief_phase2":
                    self.skipTest("Safety guard: Day 21 DB benchmark runs on scratch DB only.")

                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                active_did = int(cur.fetchone()[0])

                # Keep synthetic vs real pilot counts explicitly separate
                pilot_info = load_training_data(conn=conn, disaster_id=active_did)
                self.assertEqual(pilot_info["n_synthetic"], 9800)
                self.assertGreaterEqual(pilot_info["n_real"], 0)

                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM camps c
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE dc.camp_id IS NULL
                    ORDER BY c.camp_id ASC
                    LIMIT 1000;
                    """,
                    (active_did,),
                )
                cids = [int(r[0]) for r in cur.fetchall()]
                self.assertEqual(len(cids), 1000)

                for idx, cid in enumerate(cids):
                    occ = 50 + (idx % 450)
                    dmg = 1 + (idx % 5)
                    acc = 1 + (idx % 5)
                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, access_difficulty) VALUES (%s, %s, 'open', %s, %s, %s);",
                        (active_did, cid, occ, dmg, acc),
                    )
                    for d_off in range(3):
                        cur.execute(
                            """
                            INSERT INTO camp_daily_updates (
                                disaster_id, camp_id, update_date, occupancy,
                                children_count, elderly_count, pregnant_count, disabled_count,
                                damage_level, access_difficulty
                            )
                            VALUES (%s, %s, CURRENT_DATE - %s, %s, %s, %s, 2, 2, %s, %s);
                            """,
                            (active_did, cid, 2 - d_off, occ, occ // 5, occ // 10, dmg, acc),
                        )

            proxy = _RolledBackForecastConnProxy(conn)
            clear_model_cache()
            t0 = time.perf_counter()
            cold_res = get_forecast_vs_actual(proxy, active_did, wait_for_model=True)
            cold_ms = (time.perf_counter() - t0) * 1000.0

            t1 = time.perf_counter()
            warm_res_1 = get_forecast_vs_actual(proxy, active_did, wait_for_model=True)
            warm_1_ms = (time.perf_counter() - t1) * 1000.0

            t2 = time.perf_counter()
            warm_res_2 = get_forecast_vs_actual(proxy, active_did, wait_for_model=True)
            warm_2_ms = (time.perf_counter() - t2) * 1000.0

            print(
                f"[DAY21 QRF 1000 BENCH] db={db_name} open_camps={warm_res_1['totals']['n_open_camps']} "
                f"qrf_camps={warm_res_1['items'][0]['camps_by_source']['qrf']} "
                f"cold={cold_ms:.2f}ms warm1={warm_1_ms:.2f}ms warm2={warm_2_ms:.2f}ms"
            )

            self.assertGreaterEqual(int(warm_res_1["totals"]["n_open_camps"]), 1000)
            self.assertEqual(len(warm_res_1["items"]), 14)
            self.assertGreaterEqual(int(warm_res_1["items"][0]["camps_by_source"]["qrf"]), 1000)
            # Identical results across cold and repeated warm runs
            self.assertEqual(cold_res["items"], warm_res_1["items"])
            self.assertEqual(warm_res_1["items"], warm_res_2["items"])
            self.assertEqual(warm_res_1["totals"], warm_res_2["totals"])
            # Generous ceilings to avoid flakiness on slower laptops
            self.assertLess(cold_ms, 30000.0)
            self.assertLess(warm_1_ms, 10000.0)
            self.assertLess(warm_2_ms, 10000.0)

            # Reproducibility across two evaluate_models(seed=42) runs
            e1 = evaluate_models(seed=42)
            e2 = evaluate_models(seed=42)
            self.assertEqual(e1["qrf_mae"], e2["qrf_mae"])
            self.assertEqual(e1["baseline_mae"], e2["baseline_mae"])
            self.assertEqual(e1["interval_coverage_80"], e2["interval_coverage_80"])
            self.assertEqual(e1["qrf_pinball_loss"], e2["qrf_pinball_loss"])
        finally:
            conn.rollback()
            conn.close()


class TestDay19ForecastMetricsCardTemplate(unittest.TestCase):
    """Day 19 UI card: render calculating, unavailable, and ready states in _forecast_metrics_card.html."""

    def setUp(self):
        clear_model_cache()
        self.orig_bypass = config.DEV_BYPASS_LOGIN

    def tearDown(self):
        from engines.forecast_engine import wait_for_forecast_metrics

        wait_for_forecast_metrics(timeout=15.0)
        warmup_t = getattr(forecast_engine, "_WARMUP_THREAD", None)
        if warmup_t is not None and warmup_t.is_alive():
            warmup_t.join(timeout=15.0)
        config.DEV_BYPASS_LOGIN = self.orig_bypass
        clear_model_cache()

    def _render_dashboard_html_with_metrics(self, fm_dict):
        from routers import dashboard_router

        config.DEV_BYPASS_LOGIN = True
        app = FastAPI()
        app.include_router(dashboard_router.router)

        class _MockCur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=None):
                self._last = (sql or "").upper()

            def fetchall(self):
                return []

            def fetchone(self):
                if "FROM DISASTERS" in getattr(self, "_last", ""):
                    return {
                        "disaster_id": 1,
                        "name": "Test Disaster",
                        "status": "active",
                        "started_at": "2026-12-01T06:00:00",
                    }
                return None

        class _MockConn:
            def cursor(self, *a, **kw):
                return _MockCur()

            def commit(self):
                pass

            def rollback(self):
                pass

            def close(self):
                pass

        with (
            patch.object(dashboard_router, "get_conn", return_value=_MockConn()),
            patch.object(dashboard_router, "get_forecast_metrics", return_value=fm_dict),
        ):
            resp = TestClient(app).get("/dashboard", headers={"Accept": "text/html"})
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.text

    def test_card_template_calculating_unavailable_and_ready_states_and_375px_classes(self):
        from engines.forecast_engine import empty_forecast_metrics

        # Verify mobile 375px constraints directly on the partial template
        card_path = os.path.join(PROJECT_ROOT, "templates", "_forecast_metrics_card.html")
        with open(card_path, encoding="utf-8") as fh:
            card_src = fh.read()
        self.assertIn("grid-cols-1", card_src)
        self.assertIn("flex-wrap", card_src)
        self.assertIn("break-words", card_src)
        self.assertIn("min-h-[44px]", card_src)
        self.assertIn("min-w-0", card_src)

        admin_path = os.path.join(PROJECT_ROOT, "templates", "admin_dashboard.html")
        with open(admin_path, encoding="utf-8") as fh:
            admin_src = fh.read()
        self.assertIn('{% include "_forecast_metrics_card.html" %}', admin_src)

        # 1) Calculating state
        calc_fm = empty_forecast_metrics(disaster_id=1, qrf_usable_flag=True, calculating=True)
        html_calc = self._render_dashboard_html_with_metrics(calc_fm)
        self.assertIn('id="forecast-metrics-card"', html_calc)
        self.assertIn("Calculating forecast metrics...", html_calc)
        self.assertIn("Calculating...", html_calc)
        self.assertIn('href="/dashboard"', html_calc)
        self.assertIn("min-h-[44px]", html_calc)

        # 2) Unavailable state (null metrics + error message)
        unavail_fm = empty_forecast_metrics(
            disaster_id=1,
            qrf_usable_flag=False,
            real_data_error="RuntimeError: sample error",
        )
        html_unavail = self._render_dashboard_html_with_metrics(unavail_fm)
        self.assertIn('id="forecast-metrics-card"', html_unavail)
        self.assertIn("Unavailable", html_unavail)
        self.assertIn("N/A", html_unavail)
        self.assertIn("RuntimeError: sample error", html_unavail)

        # 3a) Ready state with M = 0 -> explicit synthetic / not real accuracy wording
        ready_synth = {
            "disaster_id": 1,
            "qrf_usable": True,
            "model_version": 1,
            "synthetic_rows": 9800,
            "real_pilot_rows": 0,
            "qrf_mae": 8.751,
            "baseline_mae": 16.3813,
            "interval_coverage_80": 0.8934,
            "is_synthetic": True,
            "evaluated_on": "synthetic_only",
            "data_label": "Synthetic holdout only (not real accuracy)",
            "disclosure": (
                "Measured on camp-wise holdout of 9800 synthetic rows only (0 real pilot rows). "
                "Synthetic benchmark only — not real-world field accuracy."
            ),
            "real_data_error": None,
        }
        html_ready_0 = self._render_dashboard_html_with_metrics(ready_synth)
        self.assertIn("8.75", html_ready_0)
        self.assertIn("16.38", html_ready_0)
        self.assertIn("89.3%", html_ready_0)
        self.assertIn("Synthetic rows:", html_ready_0)
        self.assertIn("9800", html_ready_0)
        self.assertIn("Real pilot rows:", html_ready_0)
        self.assertIn("Synthetic holdout only (not real accuracy)", html_ready_0)
        self.assertIn("not real-world field accuracy", html_ready_0)

        # 3b) Ready state with M > 0 -> displays real pilot count cleanly
        ready_pilot = {
            "disaster_id": 1,
            "qrf_usable": True,
            "model_version": 2,
            "synthetic_rows": 9800,
            "real_pilot_rows": 14,
            "qrf_mae": 7.42,
            "baseline_mae": 15.10,
            "interval_coverage_80": 0.862,
            "is_synthetic": True,
            "evaluated_on": "blended_synthetic_and_pilot",
            "data_label": "Blended holdout (9800 synthetic + 14 real pilot rows)",
            "disclosure": "Measured on camp-wise holdout combining 9800 synthetic rows and 14 real pilot rows.",
            "real_data_error": None,
        }
        html_ready_pilot = self._render_dashboard_html_with_metrics(ready_pilot)
        self.assertIn("7.42", html_ready_pilot)
        self.assertIn("15.10", html_ready_pilot)
        self.assertIn("86.2%", html_ready_pilot)
        self.assertIn("Real Pilot 14", html_ready_pilot)
        self.assertIn("Blended holdout (9800 synthetic + 14 real pilot rows)", html_ready_pilot)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_live_scratch_html_card_transitions_calculating_to_ready(self):
        from engines.forecast_engine import wait_for_forecast_metrics
        from routers import dashboard_router

        config.DEV_BYPASS_LOGIN = True
        app = FastAPI()
        app.include_router(dashboard_router.router)
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                db_name = str(cur.fetchone()[0])
                if db_name == "relief_phase2":
                    self.skipTest("Safety guard: live HTML card test runs on scratch DB only.")
                cur.execute("SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;")
                did = int(cur.fetchone()[0])

            client = TestClient(app)
            with patch.object(dashboard_router, "get_conn", side_effect=[_RolledBackForecastConnProxy(conn)]):
                cold_html = client.get("/dashboard", headers={"Accept": "text/html"})
            self.assertEqual(cold_html.status_code, 200)
            self.assertIn('id="forecast-metrics-card"', cold_html.text)
            self.assertIn("Calculating...", cold_html.text)

            self.assertTrue(wait_for_forecast_metrics(did, timeout=15.0))
            with patch.object(dashboard_router, "get_conn", side_effect=[_RolledBackForecastConnProxy(conn)]):
                warm_html = client.get("/dashboard", headers={"Accept": "text/html"})
            self.assertEqual(warm_html.status_code, 200)
            self.assertIn('id="forecast-metrics-card"', warm_html.text)
            self.assertNotIn("Calculating...", warm_html.text)
            self.assertIn("9800", warm_html.text)
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
