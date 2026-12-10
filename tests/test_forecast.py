"""
test_forecast.py (Owner: Member C)
==================================
Unit tests for Sphere/DDMA norms table and reproducible labeled synthetic
demand history generator in ``engines/forecast_engine.py``.

All tests run purely in-memory with Python stdlib and require NO DB connection.
"""

import csv
import os
import sys
import time
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from engines.forecast_engine import (
    ACCESS_DIFFICULTY_SCALE,
    DAMAGE_LEVEL_SCALE,
    SPHERE_FOOD_ENERGY_KCAL_PER_PERSON_PER_DAY,
    SPHERE_NORMS,
    SPHERE_WATER_RANGES_LITRES,
    VALID_NORM_STATUSES,
    generate_synthetic_history,
    get_core_forecast_items,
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


if __name__ == "__main__":
    unittest.main()
