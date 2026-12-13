"""
test_automation.py (Owner: Member B)
====================================

Unit tests for engines/norms_engine.py (pure 6 AM daily draft item calculation).
"""

import os
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from engines.norms_engine import compute_daily_draft_items


def _sample_catalog():
    """Minimal catalog sample covering published, placeholder, officer_requested, durable, service, infrastructure."""
    return [
        {
            "item_id": 150,
            "item_code": "SS09",
            "name": "Emergency exits",
            "item_type": "Infrastructure",
            "requires_approval": "No",
        },
        {
            "item_id": 180,
            "item_code": "TL01",
            "name": "Vehicles",
            "item_type": "Service",
            "requires_approval": "Yes",
        },
        {
            "item_id": 34,
            "item_code": "CB11",
            "name": "Blanket",
            "item_type": "Durable",
            "requires_approval": "No",
        },
        {
            "item_id": 2,
            "item_code": "FW02",
            "name": "Rice",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 8,
            "item_code": "FW08",
            "name": "Tea / coffee powder",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 45,
            "item_code": "SH01",
            "name": "Bathing soap",
            "unit": "piece",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 19,
            "item_code": "FW19",
            "name": "Infant formula",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 1,
            "item_code": "FW01",
            "name": "Drinking water (bottled or tanker)",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
    ]


class TestNormsEngine(unittest.TestCase):
    """Pure tests for compute_daily_draft_items in engines/norms_engine.py."""

    def test_zero_occupancy_returns_empty_list(self):
        """Occupancy 0 returns empty drafted items list cleanly."""
        res = compute_daily_draft_items({"occupancy": 0}, _sample_catalog())
        self.assertEqual(res["items"], [])
        self.assertEqual(res["skipped"], [])

    def test_durable_service_and_infrastructure_items_excluded(self):
        """Durable, Service, and Infrastructure items are never drafted and appear in skipped list."""
        res = compute_daily_draft_items({"occupancy": 100}, _sample_catalog())
        drafted_codes = {item["item_code"] for item in res["items"]}
        self.assertNotIn("CB11", drafted_codes)
        self.assertNotIn("TL01", drafted_codes)
        self.assertNotIn("SS09", drafted_codes)

        skipped_by_code = {row["item_code"]: row for row in res["skipped"]}
        self.assertEqual(skipped_by_code["CB11"]["item_type"], "Durable")
        self.assertEqual(skipped_by_code["TL01"]["item_type"], "Service")
        self.assertEqual(skipped_by_code["SS09"]["item_type"], "Infrastructure")

    def test_team_assumption_item_is_skipped(self):
        """TEAM_ASSUMPTION consumables (including unit='piece' soap SH01) are excluded from 6 AM drafts."""
        res = compute_daily_draft_items({"occupancy": 100}, _sample_catalog())
        drafted_codes = {item["item_code"] for item in res["items"]}
        self.assertNotIn("FW02", drafted_codes)
        self.assertNotIn("SH01", drafted_codes)

        skipped_by_code = {row["item_code"]: row for row in res["skipped"]}
        self.assertEqual(skipped_by_code["FW02"]["norm_status"], "TEAM_ASSUMPTION")
        self.assertIn("TEAM_ASSUMPTION", skipped_by_code["FW02"]["reason"])
        self.assertEqual(skipped_by_code["SH01"]["norm_status"], "TEAM_ASSUMPTION")

    def test_officer_requested_item_is_skipped(self):
        """officer_requested consumables are never auto-drafted and appear in skipped with reason."""
        res = compute_daily_draft_items({"occupancy": 100}, _sample_catalog())
        drafted_codes = {item["item_code"] for item in res["items"]}
        self.assertNotIn("FW08", drafted_codes)
        self.assertNotIn("FW19", drafted_codes)

        skipped_by_code = {row["item_code"]: row for row in res["skipped"]}
        self.assertEqual(skipped_by_code["FW08"]["norm_status"], "officer_requested")
        self.assertIn("officer_requested", skipped_by_code["FW08"]["reason"])
        self.assertEqual(skipped_by_code["FW19"]["norm_status"], "officer_requested")

    def test_derived_soap_rate_with_unit_match_is_drafted(self):
        """When a Consumable has status DERIVED with matching weight unit (g), ceil(occ * 8.33) drafts."""
        from engines import norms_engine

        derived_soap_entry = {
            "item_code": "SH_GRAM_TEST",
            "item_name": "Bathing soap (g)",
            "item_group": "SH",
            "unit": "g",
            "item_type": "Consumable",
            "norm_range": "250 g/person/month",
            "planning_value_per_person_per_day": 8.33,
            "norm_status": "DERIVED",
            "source": "Sphere 2018 250 g/person/month / 30 = 8.33 g/day (secondary source, verify)",
            "consumable": "Y",
            "notes": "Test derived soap entry when unit is g.",
        }
        catalog = [
            {
                "item_id": 999,
                "item_code": "SH_GRAM_TEST",
                "name": "Bathing soap (g)",
                "unit": "g",
                "item_type": "Consumable",
                "requires_approval": "No",
            }
        ]
        with patch.dict(norms_engine.SPHERE_NORMS, {"SH_GRAM_TEST": derived_soap_entry}):
            res = compute_daily_draft_items({"occupancy": 10}, catalog)
        self.assertEqual(len(res["items"]), 1)
        self.assertEqual(res["items"][0]["item_code"], "SH_GRAM_TEST")
        self.assertEqual(res["items"][0]["qty"], 84)  # ceil(10 * 8.33) = ceil(83.3) = 84
        self.assertIn("DERIVED", res["items"][0]["rate_source"])

    def test_published_kerala_std_item_gets_exact_ceil_qty(self):
        """FW01 (PUBLISHED_KERALA_STD at 3.0 L/person/day) uses integer-safe ceil(occupancy * 3.0)."""
        res = compute_daily_draft_items({"occupancy": 101}, _sample_catalog())
        self.assertEqual(len(res["items"]), 1)
        fw01 = res["items"][0]
        self.assertEqual(fw01["item_id"], 1)
        self.assertEqual(fw01["item_code"], "FW01")
        self.assertEqual(fw01["qty"], 303)  # ceil(101 * 3.0) = 303
        self.assertIn("PUBLISHED_KERALA_STD", fw01["rate_source"])

    def test_same_input_run_twice_gives_identical_deterministic_output(self):
        """Same camp_snapshot and differently ordered catalog yield identical output sorted by item_id."""
        catalog_forward = _sample_catalog()
        catalog_reversed = list(reversed(catalog_forward))

        res_a = compute_daily_draft_items({"occupancy": 75}, catalog_forward)
        res_b = compute_daily_draft_items({"occupancy": 75}, catalog_reversed)
        self.assertEqual(res_a, res_b)

        skipped_ids = [row["item_id"] for row in res_a["skipped"]]
        self.assertEqual(skipped_ids, sorted(skipped_ids))


if __name__ == "__main__":
    unittest.main()
