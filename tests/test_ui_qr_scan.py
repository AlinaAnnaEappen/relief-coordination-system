"""UI tests for templates/camp_qr_scan.html rendered directly via Jinja2."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.allocation_router import templates as app_templates

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _fake_request(path: str = "/camps/qr-scan", query_params: dict | None = None):
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        query_params=dict(query_params or {}),
    )


class TestCampQrScanUI(unittest.TestCase):
    def setUp(self):
        self.template = app_templates.get_template("camp_qr_scan.html")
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

    def test_renders_manual_input_verify_endpoint_and_local_jsqr(self):
        html = self.template.render(
            request=_fake_request(),
            user=self.officer_user,
        )
        # Manual token fallback input and submit button always present
        self.assertIn('id="qr-manual-form"', html)
        self.assertIn('id="qr-token-input"', html)
        self.assertIn('name="token"', html)
        self.assertIn('id="qr-manual-submit-btn"', html)

        # References verify-qr endpoint and local vendored jsQR script
        self.assertIn("/allocation/verify-qr", html)
        self.assertIn("/static/jsQR.js", html)
        self.assertTrue((_STATIC_DIR / "jsQR.js").is_file())
        self.assertGreater((_STATIC_DIR / "jsQR.js").stat().st_size, 50_000)

        # Camera + result handling hooks
        self.assertIn("getUserMedia", html)
        self.assertIn('facingMode: { ideal: "environment" }', html)
        self.assertIn("Scan another", html)
        self.assertIn("Camp #7", html)
        self.assertIn("409", html)
        self.assertIn("403", html)
        self.assertIn("Invalid or Expired Token", html)
        # Does not pull jsQR from a CDN
        self.assertNotIn("cdn.jsdelivr.net/npm/jsqr", html)
        self.assertNotIn("unpkg.com/jsqr", html)

    def test_null_safe_without_user_or_camp_id(self):
        html_no_user = self.template.render(
            request=_fake_request(),
            user=None,
        )
        self.assertIn('id="qr-token-input"', html_no_user)
        self.assertIn("/allocation/verify-qr", html_no_user)
        self.assertIn("/static/jsQR.js", html_no_user)

        html_no_camp = self.template.render(
            request=_fake_request(),
            user={**self.officer_user, "camp_id": None},
        )
        self.assertIn('id="qr-token-input"', html_no_camp)
        self.assertIn("at the receiving relief camp", html_no_camp)


if __name__ == "__main__":
    unittest.main()
