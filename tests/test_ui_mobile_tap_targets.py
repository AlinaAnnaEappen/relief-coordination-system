"""Static UI checks for 44px phone tap targets (Day 17 Batch 3)."""

import re
import unittest
from pathlib import Path

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


class TestUIMobileTapTargets(unittest.TestCase):
    def test_request_list_has_no_36px_targets(self):
        html = (_TEMPLATES_DIR / "request_list.html").read_text(encoding="utf-8")
        self.assertNotIn("min-h-[36px]", html)
        self.assertIn("quick-chip min-h-[44px]", html)

    def test_admin_dashboard_view_stock_links_are_44px(self):
        html = (_TEMPLATES_DIR / "admin_dashboard.html").read_text(encoding="utf-8")
        matches = re.findall(
            r'<a href="/stock\?hub_id=[^"]+"\s+class="([^"]+)">\s*View Stock\s*</a>',
            html,
        )
        self.assertEqual(len(matches), 2)
        for cls in matches:
            self.assertNotIn("min-h-[36px]", cls)
            self.assertIn("min-h-[44px]", cls)

    def test_request_detail_back_link_44px_and_comment_wraps(self):
        html = (_TEMPLATES_DIR / "request_detail.html").read_text(encoding="utf-8")
        back_match = re.search(
            r'<a href="/requests" class="([^"]+)">\s*&larr; Back to Requests\s*</a>',
            html,
        )
        self.assertIsNotNone(back_match, "Back to Requests link not found")
        self.assertIn("min-h-[44px]", back_match.group(1))
        self.assertIn("break-words", html)

    def test_camp_update_override_summary_and_label_are_44px(self):
        html = (_TEMPLATES_DIR / "camp_update.html").read_text(encoding="utf-8")
        summary_match = re.search(
            r'<summary class="([^"]+)">\s*Override Tier &amp; Admin Details',
            html,
        )
        self.assertIsNotNone(summary_match, "Override Tier summary not found")
        self.assertIn("min-h-[44px]", summary_match.group(1))
        self.assertIn(
            'class="flex items-start gap-3 min-h-[44px] p-3 rounded-xl border border-amber-200 bg-white cursor-pointer"',
            html,
        )


if __name__ == "__main__":
    unittest.main()
