"""UI tests for hub_dashboard.html Movements tab Reference column."""

import re
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def _make_jinja_env() -> Environment:
    return Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)), autoescape=True)


class TestMovementsReferenceColumn(unittest.TestCase):
    def setUp(self):
        self.env = _make_jinja_env()
        self.tpl = self.env.get_template("hub_dashboard.html")

    def _render_movement_row(self, movement: dict) -> str:
        html = self.tpl.render(
            hub={"hub_id": 1, "name": "Central Hub", "district": "Ernakulam"},
            all_hubs=[],
            stock_items=[],
            all_items=[],
            hub_requirements=[],
            incoming_donations=[],
            planned_allocations=[],
            dispatched_allocations=[],
            recent_movements=[movement],
            expiring_batches=[],
            batches=[],
            user={"user_id": 1, "username": "admin1", "role": "admin"},
            current_user={"user_id": 1, "username": "admin1", "role": "admin"},
            is_admin=True,
        )
        start = html.index('id="tab-panel-movements"')
        end = html.index("</section>", start)
        section = html[start:end]
        row_match = re.search(r"<tbody[^>]*>(.*?)</tbody>", section, re.DOTALL)
        self.assertIsNotNone(row_match)
        return row_match.group(1)

    def _extract_reference_cell(self, tbody_html: str) -> str:
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tbody_html, re.DOTALL)
        self.assertEqual(len(tds), 6)
        return tds[4].strip()

    def test_reference_column_labels_all_movement_types(self):
        base = {
            "item_name": "Rice",
            "item_code": "FW02",
            "unit": "kg",
            "change_qty": 10,
            "created_at": "2027-01-02 10:00:00",
            "user_name": "admin1",
            "donation_id": None,
            "allocation_id": None,
            "transfer_id": None,
        }

        don_cell = self._extract_reference_cell(
            self._render_movement_row({**base, "reason": "donation_received", "donation_id": 12})
        )
        self.assertEqual(don_cell, "Donation #12")

        alloc_cell = self._extract_reference_cell(
            self._render_movement_row({**base, "reason": "allocation", "allocation_id": 34})
        )
        self.assertEqual(alloc_cell, "Alloc #34")

        tr_cell = self._extract_reference_cell(
            self._render_movement_row({**base, "reason": "transfer_in", "transfer_id": 56})
        )
        self.assertEqual(tr_cell, "Transfer #56")

        manual_cell = self._extract_reference_cell(
            self._render_movement_row({**base, "reason": "manual_adjustment"})
        )
        self.assertEqual(manual_cell, "Manual")

        other_cell = self._extract_reference_cell(
            self._render_movement_row({**base, "reason": "initial_seed"})
        )
        self.assertEqual(other_cell, "—")


if __name__ == "__main__":
    unittest.main()
