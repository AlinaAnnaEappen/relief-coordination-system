"""UI tests for templates/base.html top navigation rendered directly via Jinja2."""

import os
import re
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.allocation_router import templates as app_templates


def _fake_request(path: str = "/camps", query_params: dict | None = None):
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        query_params=dict(query_params or {}),
    )


def _extract_section(html: str, start_marker: str, end_marker: str) -> str:
    start = html.index(start_marker)
    end = html.index(end_marker, start)
    return html[start:end]


class TestTopNavigationUI(unittest.TestCase):
    def setUp(self):
        self.template = app_templates.get_template("base.html")
        self.admin_user = {
            "user_id": 1,
            "username": "admin1",
            "full_name": "State Admin",
            "role": "admin",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": None,
            "district": None,
        }
        self.officer_user = {
            "user_id": 2,
            "username": "officer1",
            "full_name": "Camp Officer",
            "role": "camp_officer",
            "disaster_id": 1,
            "camp_id": 7,
            "hub_id": None,
            "district": "Ernakulam",
        }
        self.hub_user = {
            "user_id": 3,
            "username": "hub1",
            "full_name": "Hub Coordinator",
            "role": "hub_coordinator",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": 2,
            "district": "Ernakulam",
        }
        self.donor_user = {
            "user_id": 4,
            "username": "donor1",
            "full_name": "Kind Donor",
            "role": "donor",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": None,
            "district": "Thrissur",
        }
        self.active_disaster = SimpleNamespace(id=1, name="Kerala Floods 2026")

    def _render(self, user, path: str = "/camps"):
        return self.template.render(
            request=_fake_request(path=path),
            user=user,
            active_disaster=self.active_disaster,
        )

    def test_brand_not_truncated_at_sm_and_above(self):
        html = self._render(self.admin_user, path="/camps")
        brand_match = re.search(
            r'<a href="/camps"[^>]*>.*?Kerala Relief.*?</a>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(brand_match)
        brand_html = brand_match.group(0)
        self.assertNotIn("truncate", brand_html)
        self.assertIn("hidden sm:inline whitespace-nowrap", brand_html)
        self.assertIn("Kerala Relief", brand_html)

    def test_admin_nav_links_more_dropdown_and_mobile_menu(self):
        html = self._render(self.admin_user, path="/camps")
        desktop_nav = _extract_section(html, '<nav class="hidden md:flex', "</nav>")
        mobile_nav = _extract_section(html, '<div id="mobile-nav"', "</header>")

        self.assertNotIn("flex-wrap", desktop_nav)
        self.assertIn("flex-nowrap whitespace-nowrap", desktop_nav)

        expected_admin_links = [
            ("/camps", "Camps"),
            ("/priority/latest", "Priority"),
            ("/allocation/latest", "Allocation"),
            ("/requests", "Requests"),
            ("/admin/approvals", "Approvals"),
            ("/hubs", "Hubs"),
            ("/stock", "Hub Cockpit"),
            ("/admin/disasters", "Disasters"),
            ("/admin/donations", "Donations"),
            ("/admin/users", "Users"),
            ("/items", "Catalog"),
        ]
        for href, label in expected_admin_links:
            self.assertIn(f'href="{href}"', desktop_nav)
            self.assertIn(label, desktop_nav)
            self.assertIn(f'href="{href}"', mobile_nav)
            self.assertIn(label, mobile_nav)

        self.assertIn('id="admin-more-btn"', desktop_nav)
        self.assertIn('aria-expanded="false"', desktop_nav)
        self.assertIn('aria-controls="admin-more-menu"', desktop_nav)
        self.assertIn('id="admin-more-menu"', desktop_nav)

        more_menu = _extract_section(desktop_nav, '<div id="admin-more-menu"', "</div>")
        self.assertEqual(more_menu.count('min-h-[44px]'), 6)

    def test_admin_more_dropdown_marks_active_page(self):
        html = self._render(self.admin_user, path="/admin/users")
        more_wrapper = _extract_section(html, 'id="admin-more-wrapper"', "</nav>")
        self.assertIn("bg-slate-800 text-white", more_wrapper)
        self.assertIn('href="/admin/users" aria-current="page"', more_wrapper)

    def test_camp_officer_links_with_and_without_camp_id(self):
        html_with_camp = self._render(self.officer_user, path="/camps/7/update")
        for href, label in [
            ("/camps/7/update", "My Camp"),
            ("/camps/7/allocations", "Supplies Coming"),
            ("/requests", "My Requests"),
            ("/requests/new", "New Request"),
            ("/items", "Catalog"),
            ("/requests/new?emergency=1", "Emergency"),
        ]:
            self.assertIn(f'href="{href}"', html_with_camp)
            self.assertIn(label, html_with_camp)

        unassigned = {**self.officer_user, "camp_id": None}
        html_without_camp = self._render(unassigned, path="/camps")
        for href, label in [
            ("/camps", "My Camp"),
            ("/allocation", "Allocations"),
            ("/requests", "My Requests"),
            ("/requests/new", "New Request"),
            ("/items", "Catalog"),
            ("/requests/new?emergency=1", "Emergency"),
        ]:
            self.assertIn(f'href="{href}"', html_without_camp)
            self.assertIn(label, html_without_camp)

    def test_hub_coordinator_donor_and_logged_out_links(self):
        cases = [
            (
                self.hub_user,
                "/stock",
                [
                    ("/stock", "Hub Cockpit"),
                    ("/hubs", "Active Hubs"),
                    ("/allocation", "Allocations"),
                    ("/items", "Catalog"),
                ],
            ),
            (
                self.donor_user,
                "/donor/requirements",
                [
                    ("/donor/requirements", "Open Needs &amp; Hubs"),
                    ("/donations", "New Pledge"),
                    ("/donor/history", "My Pledges"),
                    ("/items", "Catalog"),
                ],
            ),
            (
                None,
                "/login",
                [
                    ("/login", "Sign In"),
                    ("/auth/accept-invite", "Activate Invite"),
                    ("/auth/register-donor", "Donor Sign Up"),
                    ("/items", "Catalog"),
                ],
            ),
        ]
        for user, path, links in cases:
            html = self._render(user, path=path)
            desktop_nav = _extract_section(html, '<nav class="hidden md:flex', "</nav>")
            mobile_nav = _extract_section(html, '<div id="mobile-nav"', "</header>")
            for href, label in links:
                self.assertIn(f'href="{href}"', desktop_nav)
                self.assertIn(label, desktop_nav)
                self.assertIn(f'href="{href}"', mobile_nav)
                self.assertIn(label, mobile_nav)

    def test_no_otp_or_session_data_in_rendered_html(self):
        sensitive_user = {
            **self.admin_user,
            "otp_code": "999999",
            "session_token": "secret-session-xyz",
        }
        html = self._render(sensitive_user, path="/camps")
        lowered = html.lower()
        self.assertNotIn("999999", html)
        self.assertNotIn("secret-session-xyz", html)
        self.assertNotIn("otp_code", lowered)
        self.assertNotIn("session_token", lowered)


if __name__ == "__main__":
    unittest.main()
