"""Static UI checks for long-text wrapping and flex-wrap polish (Day 17 Batch 4)."""

import re
import unittest
from pathlib import Path

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def _read(name: str) -> str:
    return (_TEMPLATES_DIR / name).read_text(encoding="utf-8")


class TestUIMobileWrap(unittest.TestCase):
    def test_admin_dashboard_triage_reasons_wrap(self):
        html = _read("admin_dashboard.html")
        self.assertRegex(html, r'<td class="[^"]*break-words[^"]*">\{\{ row\.get\(\'anomaly_reason\'\)')
        self.assertRegex(html, r'<td class="[^"]*break-words[^"]*">\{\{ row\.get\(\'reason\'\)')

    def test_admin_disasters_tabs_2_to_4_cells_wrap(self):
        html = _read("admin_disasters.html")
        self.assertRegex(html, r'<td class="[^"]*break-words[^"]*">#\{\{ a\.camp_id \}\} \{\{ a\.camp_name \}\}</td>')
        self.assertRegex(html, r'<td class="[^"]*break-words[^"]*">Hub #\{\{ a\.hub_id \}\} — \{\{ a\.hub_name \}\}</td>')
        self.assertEqual(
            len(re.findall(r'<td class="[^"]*break-words[^"]*">\{\{ a\.full_name \}\}', html)),
            2,
        )

    def test_camp_qr_scan_meta_cell_wraps(self):
        html = _read("camp_qr_scan.html")
        self.assertIn('cell.className = "break-words";', html)

    def test_camp_form_detail_rows_wrap(self):
        html = _read("camp_form.html")
        self.assertRegex(html, r'<div class="flex flex-wrap justify-between gap-4"><dt class="text-slate-500">Address</dt><dd class="[^"]*break-words[^"]*">\{\{ camp\.address')
        self.assertRegex(html, r'<div class="flex flex-wrap justify-between gap-4"><dt class="text-slate-500">Last Supply At</dt><dd class="[^"]*break-words[^"]*">\{\{ camp\.last_supply_at')

    def test_admin_approvals_mobile_cards_wrap(self):
        html = _read("admin_approvals.html")
        self.assertRegex(html, r'<h2 class="[^"]*break-words[^"]*">\{\{ row\.item_name \}\} \(\{\{ row\.qty_requested \}\}')
        self.assertEqual(
            len(re.findall(r'<p class="[^"]*break-words[^"]*">Anomaly note: \{\{ row\.anomaly_reason \}\}</p>', html)),
            2,
        )
        self.assertRegex(html, r'<p class="[^"]*break-words[^"]*">Reason: \{\{ row\.reason \}\}</p>')

    def test_admin_users_mobile_cards_wrap(self):
        html = _read("admin_users.html")
        self.assertRegex(html, r'<div class="[^"]*break-words[^"]*">@\{\{ u\.username \}\} &middot; \{\{ u\.role \}\}</div>')
        self.assertIn('<div class="break-words">Assignment: {{ u.active_assignment', html)

    def test_camp_allocations_mobile_item_names_wrap(self):
        html = _read("camp_allocations.html")
        self.assertRegex(html, r'<h2 class="[^"]*break-words[^"]*">\{\{ item\.item_name \}\}</h2>')
        self.assertRegex(html, r'<h2 class="[^"]*break-words[^"]*">\{\{ d\.item_name \}\} \(\{\{ d\.qty \}\}')

    def test_items_mobile_name_and_notes_wrap(self):
        html = _read("items.html")
        self.assertRegex(html, r'<h3 class="[^"]*break-words[^"]*">\{\{ item\.name \}\}</h3>')
        self.assertRegex(html, r'<p class="[^"]*break-words[^"]*">\{\{ item\.notes \}\}</p>')

    def test_office_list_mobile_address_wraps(self):
        html = _read("office_list.html")
        self.assertIn('<div class="break-words"><span class="font-semibold text-slate-700">Address:</span>', html)

    def test_admin_donations_filter_and_username_wrap(self):
        html = _read("admin_donations.html")
        self.assertRegex(html, r'<form method="get" action="/admin/donations" class="flex flex-wrap items-center gap-2">')
        self.assertRegex(html, r'<div class="[^"]*break-words[^"]*">Donor: \{\{ d\.donor_name \}\} \(@\{\{ d\.donor_username \}\}\)</div>')

    def test_donor_history_cards_wrap(self):
        html = _read("donor_history.html")
        self.assertRegex(html, r'<div class="[^"]*break-words[^"]*">\s*\{\{ d\.camp_name if d\.destination_type == \'camp\' else d\.hub_name \}\}')
        self.assertIn('<span class="break-words"><strong>{{ it.qty }}</strong> {{ it.unit }} &times; {{ it.item_name }}</span>', html)

    def test_donor_requirements_mobile_item_row_wraps(self):
        html = _read("donor_requirements.html")
        self.assertRegex(
            html,
            r'<div class="flex flex-wrap items-center justify-between gap-2">\s*<span class="[^"]*break-words[^"]*">\{\{ r\.item_name \}\} \(\{\{ r\.item_code \}\}\)</span>',
        )

    def test_request_form_notes_wrap(self):
        html = _read("request_form.html")
        self.assertRegex(html, r'<p class="[^"]*break-words[^"]*">\{\{ itm\.notes \}\}</p>')

    def test_register_donor_username_label_wraps(self):
        html = _read("register_donor.html")
        self.assertRegex(html, r'<strong id="verify-username-label" class="[^"]*break-words[^"]*"></strong>')

    def test_accept_invite_expiry_box_wraps(self):
        html = _read("accept_invite.html")
        self.assertRegex(html, r'id="invite-otp-expiry-box"\s+class="[^"]*flex flex-wrap[^"]*"')


if __name__ == "__main__":
    unittest.main()
