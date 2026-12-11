"""
test_forecast.py (Owner: Member C)
==================================
Unit tests for Sphere/DDMA norms table and reproducible labeled synthetic
demand history generator in ``engines/forecast_engine.py``.

All tests run purely in-memory with Python stdlib and require NO DB connection.
"""

import csv
import math
import os
import random
import sys
import time
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from engines import forecast_engine
from engines.forecast_engine import (
    ACCESS_DIFFICULTY_SCALE,
    DAMAGE_LEVEL_SCALE,
    HAS_QRF,
    SPHERE_FOOD_ENERGY_KCAL_PER_PERSON_PER_DAY,
    SPHERE_NORMS,
    SPHERE_WATER_RANGES_LITRES,
    VALID_NORM_STATUSES,
    evaluate_models,
    forecast_demand,
    generate_synthetic_history,
    get_core_forecast_items,
    train_qrf,
)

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
        self.assertLess(elapsed, 1.0, f"Generation took {elapsed:.3f}s (>= 1.0s)")


class TestSphereNormsCatalog(unittest.TestCase):

    def test_valid_status_strings_and_consumable_flags(self):
        valid_statuses = set(VALID_NORM_STATUSES)
        self.assertEqual(
            valid_statuses,
            {
                "PUBLISHED_SPHERE_2018",
                "PUBLISHED_NDMA",
                "PLACEHOLDER_PENDING_DDMA",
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
        self.assertEqual(fw01["norm_status"], "PUBLISHED_SPHERE_2018")
        self.assertEqual(fw01["consumable"], "Y")
        self.assertEqual(fw01["planning_value_per_person_per_day"], 2.5)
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
        self.assertEqual(res["median"], 120 * 2.5)

    @unittest.skipUnless(HAS_QRF, "quantile-forest / numpy not installed")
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

    @unittest.skipUnless(HAS_QRF, "quantile-forest / numpy not installed")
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

    @unittest.skipUnless(HAS_QRF, "quantile-forest / numpy not installed")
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
        self.assertEqual(unknown_camp["median"], 250.0)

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

    @unittest.skipUnless(HAS_QRF, "quantile-forest / numpy not installed")
    def test_qrf_determinism_and_repeatability(self):
        b1 = train_qrf(seed=42, use_cache=False)
        b2 = train_qrf(seed=42, use_cache=False)
        p1 = forecast_demand(240, 0.35, 3, 2, "FW", 6, "FW01", n_updates=6, model_bundle=b1)
        p2 = forecast_demand(240, 0.35, 3, 2, "FW", 6, "FW01", n_updates=6, model_bundle=b2)
        p3 = forecast_demand(240, 0.35, 3, 2, "FW", 6, "FW01", n_updates=6, model_bundle=b2)
        self.assertEqual(p1, p2)
        self.assertEqual(p2, p3)

    @unittest.skipUnless(HAS_QRF, "quantile-forest / numpy not installed")
    def test_monotonic_occupancy_sanity(self):
        low_occ = forecast_demand(50, 0.25, 2, 2, "FW", 5, "FW01", n_updates=5)
        high_occ = forecast_demand(400, 0.25, 2, 2, "FW", 5, "FW01", n_updates=5)
        self.assertGreaterEqual(high_occ["median"], low_occ["median"])
        self.assertGreater(high_occ["median"], low_occ["median"])


@unittest.skipUnless(HAS_QRF, "quantile-forest / numpy not installed")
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


if __name__ == "__main__":
    unittest.main()
