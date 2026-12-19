"""
test_automation_mount.py (Owner: Member A)
=========================================
Verify that automation_router is mounted on main.app and exposes /automation/run-now.
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from main import app


class TestAutomationMount(unittest.TestCase):
    """Ensure /automation/run-now is mounted in the FastAPI OpenAPI schema."""

    def test_automation_run_now_in_openapi_paths(self):
        schema = app.openapi()
        self.assertIn("/automation/run-now", schema["paths"])


if __name__ == "__main__":
    unittest.main()
