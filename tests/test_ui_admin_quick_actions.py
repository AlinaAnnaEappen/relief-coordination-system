"""
test_ui_admin_quick_actions.py (Owner: Member A)
================================================
UI template and static contract tests for ``templates/_admin_quick_actions.html``
included in ``templates/admin_dashboard.html``.

Uses direct Jinja2 template rendering (no DB required).
"""

import html
import os
import re
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from routers import dashboard_router

_TEMPLATES_DIR = Path(PROJECT_ROOT) / "templates"

_ADMIN_USER = {
    "user_id": 1,
    "username": "admin1",
    "full_name": "Admin User",
    "role": "admin",
    "disaster_id": 1,
    "camp_id": None,
    "hub_id": None,
    "district": "Alappuzha",
}

_NON_ADMIN_USER = {
    "user_id": 2,
    "username": "officer1",
    "full_name": "Camp Officer",
    "role": "camp_officer",
    "disaster_id": 1,
    "camp_id": 1,
    "hub_id": None,
    "district": "Alappuzha",
}

_BASE_KPIS = {
    "open_camps": 1,
    "total_occupancy": 50,
    "camps_needing_supply": 0,
    "active_hubs": 1,
}


class TestAdminQuickActionsUI(unittest.TestCase):

    def _render_dashboard(self, user, **extra):
        tpl = dashboard_router.templates.get_template("admin_dashboard.html")
        ctx = {
            "user": user,
            "current_user": user,
            "disaster": {"disaster_id": 1, "name": "Test Disaster", "status": "active"},
            "kpis": _BASE_KPIS,
        }
        ctx.update(extra)
        return tpl.render(**ctx)

    def test_approvals_badge_renders_when_total_positive(self):
        rendered = self._render_dashboard(
            _ADMIN_USER,
            approvals_pending={"items": 2, "overrides": 1, "unlisted": 2, "total": 5},
        )
        self.assertIn('id="run-priority-form"', rendered)
        self.assertIn('id="suggest-transfers-btn"', rendered)
        self.assertIn('href="/admin/approvals"', rendered)
        badge_match = re.search(
            r'id="approvals-pending-badge"[^>]*>\s*(\d+)\s*</span>',
            rendered,
        )
        self.assertIsNotNone(badge_match, "Expected approvals badge to render when total=5")
        self.assertEqual(badge_match.group(1), "5")

    def test_approvals_badge_omitted_when_missing_or_zero(self):
        rendered_missing = self._render_dashboard(_ADMIN_USER)
        decoded_missing = html.unescape(rendered_missing)
        self.assertIn("Test Disaster (active)", decoded_missing)
        self.assertIn('href="/admin/approvals"', rendered_missing)
        self.assertNotIn('id="approvals-pending-badge"', rendered_missing)

        rendered_zero = self._render_dashboard(
            _ADMIN_USER,
            approvals_pending={"items": 0, "overrides": 0, "unlisted": 0, "total": 0},
        )
        self.assertIn('href="/admin/approvals"', rendered_zero)
        self.assertNotIn('id="approvals-pending-badge"', rendered_zero)

    def test_quick_actions_hidden_for_non_admin_role(self):
        rendered = self._render_dashboard(
            _NON_ADMIN_USER,
            approvals_pending={"items": 1, "overrides": 0, "unlisted": 0, "total": 1},
        )
        self.assertNotIn('id="run-priority-form"', rendered)
        self.assertNotIn('id="suggest-transfers-btn"', rendered)
        self.assertNotIn('id="admin-approvals-link"', rendered)
        self.assertNotIn('id="approvals-pending-badge"', rendered)

    def test_partial_static_contracts_and_mobile_rules(self):
        partial_src = (_TEMPLATES_DIR / "_admin_quick_actions.html").read_text(encoding="utf-8")
        self.assertIn('action="/priority/run"', partial_src)
        self.assertIn('method="post"', partial_src)
        self.assertIn('fetch("/transfers/suggest"', partial_src)
        self.assertIn("priorityBtn.disabled = true", partial_src)
        self.assertIn("Running Priority...", partial_src)
        self.assertIn("No rebalancing needed", partial_src)
        self.assertIn("/login?next=", partial_src)
        self.assertIn("confirm(", partial_src)
        self.assertIn("min-h-[44px]", partial_src)
        self.assertIn("break-words", partial_src)


if __name__ == "__main__":
    unittest.main()
