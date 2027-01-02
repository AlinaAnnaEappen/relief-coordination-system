"""Static UI checks for mobile layout and tap-target fixes (Day 17 Batch 2)."""

import re
import unittest
from pathlib import Path

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


class TestUIMobileLayout(unittest.TestCase):
    def test_allocation_results_grid_fits_375px(self):
        html = (_TEMPLATES_DIR / "allocation_results.html").read_text(encoding="utf-8")
        self.assertNotIn("minmax(350px", html)
        self.assertIn("minmax(min(100%, 300px), 1fr)", html)

    def test_hub_dashboard_modals_scrollable_and_targets_44px(self):
        html = (_TEMPLATES_DIR / "hub_dashboard.html").read_text(encoding="utf-8")

        adjust_match = re.search(
            r'<div id="adjust-modal"[^>]*>\s*<div\s+class="([^"]+)"',
            html,
        )
        self.assertIsNotNone(adjust_match, "#adjust-modal inner card not found")
        adjust_classes = adjust_match.group(1)
        self.assertIn("max-h-[90vh]", adjust_classes)
        self.assertIn("overflow-y-auto", adjust_classes)

        qr_match = re.search(
            r'<div id="qr-slip-modal"[^>]*>\s*<div id="qr-slip-print-area"[^>]*class="([^"]+)"',
            html,
        )
        self.assertIsNotNone(qr_match, "#qr-slip-modal inner card not found")
        qr_classes = qr_match.group(1)
        self.assertIn("max-h-[90vh]", qr_classes)
        self.assertIn("overflow-y-auto", qr_classes)

        self.assertNotIn("min-h-[40px]", html)
        self.assertNotIn("min-w-[40px]", html)


if __name__ == "__main__":
    unittest.main()
