import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import unittest
import json
import os
import sys

# Adjust python path if run directly
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from execution.terminal import execute_command, RequiresConfirmationException, classify_command, PolicyLevel, redact_secrets

class TestTerminalManager(unittest.TestCase):

    def test_cmd_execution(self):
        res_str = execute_command("echo hello cmd", shell="cmd")
        res = json.loads(res_str)
        self.assertTrue(res["success"])
        self.assertIn("hello cmd", res["stdout"])
        self.assertEqual(res["shell"], "cmd")

    def test_powershell_execution(self):
        res_str = execute_command("Write-Output 'hello ps'", shell="powershell")
        res = json.loads(res_str)
        self.assertTrue(res["success"])
        self.assertIn("hello ps", res["stdout"])
        self.assertEqual(res["shell"], "powershell")

    def test_python_execution(self):
        res_str = execute_command("print('hello py')", shell="python")
        res = json.loads(res_str)
        self.assertTrue(res["success"])
        self.assertIn("hello py", res["stdout"])
        self.assertEqual(res["shell"], "python")

    def test_timeout(self):
        # A simple sleep in python
        res_str = execute_command("import time; time.sleep(3)", shell="python", timeout_seconds=1)
        res = json.loads(res_str)
        self.assertFalse(res["success"])
        self.assertTrue(res["timed_out"])
        self.assertIn("Command timed out", res["stderr"])

    def test_redaction(self):
        raw_text = "Here is my api_key='sk-123456789' and password = \"secret123\""
        redacted = redact_secrets(raw_text)
        self.assertNotIn("sk-123456789", redacted)
        self.assertNotIn("secret123", redacted)
        self.assertIn("api_key=[REDACTED]", redacted)

    def test_redaction_in_execution(self):
        res_str = execute_command("echo api_key=sk-test1234", shell="cmd")
        res = json.loads(res_str)
        self.assertNotIn("sk-test1234", res["stdout"])
        self.assertIn("[REDACTED]", res["stdout"])

    def test_policy_classification(self):
        self.assertEqual(classify_command("dir"), PolicyLevel.SAFE)
        self.assertEqual(classify_command("reg add HKCU"), PolicyLevel.CAUTION)
        self.assertEqual(classify_command("rm -rf /"), PolicyLevel.DANGEROUS)

    def test_dangerous_execution_blocked(self):
        with self.assertRaises(RequiresConfirmationException):
            execute_command("rm -rf /test", shell="cmd")

    def test_dangerous_execution_bypassed(self):
        # Should not raise exception
        res_str = execute_command("echo fake format", shell="cmd", bypass_confirmation=True)
        res = json.loads(res_str)
        self.assertTrue(res["success"])

if __name__ == '__main__':
    unittest.main()
