"""
test_seed_officer2.py (Owner: Member A)
=======================================
Mocked unit test verifying that seed_users() idempotently seeds officer2
and assigns officer2 to a different open camp than officer1 under disaster_id=1.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from seed.seed_users import DEMO_USERS, seed_users, verify_password


class TestSeedOfficer2(unittest.TestCase):
    """Tests for seeding officer2 with a distinct camp assignment."""

    def test_demo_users_defines_officer2_on_different_camp(self):
        by_username = {row[0]: row for row in DEMO_USERS}
        self.assertIn("officer1", by_username)
        self.assertIn("officer2", by_username)

        _, name2, role2, camp2, hub2, district2 = by_username["officer2"]
        _, _, _, camp1, _, _ = by_username["officer1"]

        self.assertEqual(name2, "Second Camp Officer")
        self.assertEqual(role2, "camp_officer")
        self.assertIsNotNone(camp2)
        self.assertNotEqual(camp2, camp1)
        self.assertIsNone(hub2)
        self.assertIsNone(district2)

    def test_seed_users_creates_officer2_once_per_run_and_is_idempotent(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        # Per run: admin1(uid), officer1(uid), officer2(uid), hub1(uid), donor1(district_id, uid)
        mock_cur.fetchone.side_effect = [
            (1,), (2,), (3,), (4,), (10,), (5,),
            (1,), (2,), (3,), (4,), (10,), (5,),
        ]

        first_count = seed_users(mock_conn)
        second_count = seed_users(mock_conn)

        self.assertEqual(first_count, 5)
        self.assertEqual(second_count, 5)
        mock_conn.commit.assert_not_called()

        user_inserts = [
            c for c in mock_cur.execute.call_args_list
            if "INSERT INTO users" in c[0][0]
        ]
        officer2_inserts = [
            c for c in user_inserts
            if c[0][1][0] == "officer2"
        ]
        self.assertEqual(len(officer2_inserts), 2)  # once per seed_users() call
        for call in officer2_inserts:
            sql, params = call[0]
            self.assertIn("ON CONFLICT (username) DO UPDATE", sql)
            self.assertEqual(params[0], "officer2")
            self.assertEqual(params[1], "Second Camp Officer")
            self.assertTrue(verify_password("test1234", params[2]))
            self.assertEqual(params[3], "camp_officer")

        officer_assignments = [
            c for c in mock_cur.execute.call_args_list
            if "INSERT INTO camp_officer_assignments" in c[0][0]
        ]
        self.assertEqual(len(officer_assignments), 4)  # officer1 + officer2 per run

        # Check camp assignments for officer1 (user_id=2) and officer2 (user_id=3)
        officer1_camps = {
            c[0][1][2] for c in officer_assignments if c[0][1][1] == 2
        }
        officer2_camps = {
            c[0][1][2] for c in officer_assignments if c[0][1][1] == 3
        }
        for call in officer_assignments:
            sql, params = call[0]
            self.assertIn(
                "ON CONFLICT (disaster_id, user_id) WHERE assigned_to IS NULL DO NOTHING",
                sql,
            )
            self.assertEqual(params[0], 1)  # disaster_id = 1

        self.assertEqual(len(officer1_camps), 1)
        self.assertEqual(len(officer2_camps), 1)
        self.assertNotEqual(officer1_camps, officer2_camps)


if __name__ == "__main__":
    unittest.main()
