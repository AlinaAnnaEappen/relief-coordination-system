"""Tests for DISABLE_SCHEDULER environment switch in main.lifespan."""

import os
import sys
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import main


class TestSchedulerSwitch(unittest.TestCase):
    """Verify DISABLE_SCHEDULER skips starting the scheduler in lifespan."""

    def setUp(self):
        self._orig_disable_scheduler = os.environ.get("DISABLE_SCHEDULER")

    def tearDown(self):
        if self._orig_disable_scheduler is None:
            os.environ.pop("DISABLE_SCHEDULER", None)
        else:
            os.environ["DISABLE_SCHEDULER"] = self._orig_disable_scheduler

    def test_lifespan_skips_scheduler_when_disabled(self):
        for raw_val in ("1", "true", " yes "):
            os.environ["DISABLE_SCHEDULER"] = raw_val
            with (
                patch.object(main, "start_scheduler") as mock_start,
                patch.object(main, "shutdown_scheduler") as mock_shutdown,
                self.assertLogs(main.logger, level="INFO") as cm,
            ):
                with TestClient(main.app):
                    pass

            mock_start.assert_not_called()
            mock_shutdown.assert_not_called()
            self.assertTrue(
                any("Scheduler disabled by DISABLE_SCHEDULER" in msg for msg in cm.output),
                f"Expected info log for DISABLE_SCHEDULER={raw_val!r}, got {cm.output}",
            )

    def test_lifespan_starts_scheduler_when_unset(self):
        os.environ.pop("DISABLE_SCHEDULER", None)
        with (
            patch.object(main, "start_scheduler") as mock_start,
            patch.object(main, "shutdown_scheduler") as mock_shutdown,
        ):
            with TestClient(main.app):
                pass

        mock_start.assert_called_once()
        mock_shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
