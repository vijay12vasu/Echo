import unittest
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from brain.agent.recovery import RecoveryAnalyzer, FailureCategory
import config.settings

class TestRecovery(unittest.TestCase):
    def setUp(self):
        self.analyzer = RecoveryAnalyzer()

    def test_destructive_tools_safety(self):
        self.assertIn("delete_file", self.analyzer.DESTRUCTIVE_TOOLS)
        self.assertIn("delete_folder", self.analyzer.DESTRUCTIVE_TOOLS)
        self.assertIn("execute_command", self.analyzer.DESTRUCTIVE_TOOLS)

        # Should return False for destructive tools, regardless of attempts
        can_recover = self.analyzer.can_recover(FailureCategory.HARD_FAILURE, "delete_file", 0, 3)
        self.assertFalse(can_recover)

    def test_max_attempts(self):
        # Should recover if attempt < max_attempts
        can_recover = self.analyzer.can_recover(FailureCategory.TRANSIENT, "read_file", 1, 3)
        self.assertTrue(can_recover)

        # Should fail if attempt >= max_attempts
        can_recover = self.analyzer.can_recover(FailureCategory.TRANSIENT, "read_file", 3, 3)
        self.assertFalse(can_recover)

    def test_auto_recovery_flag(self):
        original_flag = config.settings.AUTO_RECOVERY_ENABLED
        try:
            config.settings.AUTO_RECOVERY_ENABLED = False
            can_recover = self.analyzer.can_recover(FailureCategory.TRANSIENT, "read_file", 0, 3)
            self.assertFalse(can_recover)
        finally:
            config.settings.AUTO_RECOVERY_ENABLED = original_flag

if __name__ == '__main__':
    unittest.main()
