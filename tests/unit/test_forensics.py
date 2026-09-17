import unittest
import os
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from brain.agent.forensics import FailureForensics
from brain.agent.models import FailureRecord
from brain.memory.failure_memory import FailureMemory
from config import settings

class DummyMemory:
    def __init__(self, db_path):
        self.failures = FailureMemory(db_path=db_path)

class TestFailureForensics(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test_failures.json")
        self.memory = DummyMemory(self.db_path)
        self.forensics = FailureForensics(self.memory)

        # Ensure enabled for tests
        self.original_flag = settings.FAILURE_FORENSICS_ENABLED
        settings.FAILURE_FORENSICS_ENABLED = True

    def tearDown(self):
        settings.FAILURE_FORENSICS_ENABLED = self.original_flag
        shutil.rmtree(self.test_dir)

    def test_secret_redaction(self):
        text = "Failed to connect using api_key='sk-123456789' and Password: mysecret123"
        redacted = self.forensics._redact_secrets(text)
        self.assertNotIn("sk-123456789", redacted)
        self.assertNotIn("mysecret123", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_analyze_rate_limit(self):
        record = FailureRecord(
            task="Test", step="Test", action="none", tool="test_tool",
            provider="test", model="test", error_type="rate_limit",
            error_message="Error 429: Too many requests",
            timestamp=0.0, attempt_number=1
        )
        analysis = self.forensics.analyze_failure(record)
        self.assertEqual(analysis["probable_cause"], "API Rate Limit Exceeded")
        self.assertEqual(analysis["confidence"], "HIGH")

    def test_analyze_command_failure(self):
        record = FailureRecord(
            task="Test", step="Test", action="none", tool="execute_command",
            provider="test", model="test", error_type="execution_failure",
            error_message="Command failed", timestamp=0.0, attempt_number=1,
            exit_code=1, stderr="ModuleNotFoundError: No module named 'requests'"
        )
        analysis = self.forensics.analyze_failure(record)
        self.assertEqual(analysis["probable_cause"], "Missing Python dependency")

        record.stderr = "sh: some_bad_cmd: command not found"
        analysis2 = self.forensics.analyze_failure(record)
        self.assertEqual(analysis2["probable_cause"], "Executable not found in PATH")

    def test_persistence_and_retrieval(self):
        record = FailureRecord(
            task="Test Task", step="Test Step", action="none", tool="test",
            provider="test", model="test", error_type="test_error",
            error_message="Test message with API_KEY: secret123",
            timestamp=0.0, attempt_number=1
        )

        self.forensics.record_failure(record)

        failures = self.forensics.get_recent_failures(limit=10)
        self.assertEqual(len(failures), 1)

        saved_record = failures[0]
        self.assertEqual(saved_record["task"], "Test Task")
        # Ensure secret was redacted before save
        self.assertNotIn("secret123", saved_record["error_message"])
        self.assertIn("[REDACTED]", saved_record["error_message"])
        self.assertIn("forensics_analysis", saved_record)

    def test_disabled_behavior(self):
        settings.FAILURE_FORENSICS_ENABLED = False

        record = FailureRecord(
            task="Test", step="Test", action="none", tool="test",
            provider="test", model="test", error_type="test",
            error_message="test", timestamp=0.0, attempt_number=1
        )

        # Should not throw error, and should not persist
        self.forensics.record_failure(record)

        failures = self.forensics.get_recent_failures()
        self.assertEqual(failures, [])

if __name__ == '__main__':
    unittest.main()
