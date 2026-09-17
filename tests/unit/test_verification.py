import unittest
import os
import json
import tempfile
import shutil
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from brain.planner.executor import TaskExecutor
from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor

class DummyAI:
    def _notify(self, msg): pass

class TestVerification(unittest.TestCase):
    def setUp(self):
        self.executor = TaskExecutor(DummyAI(), ToolExecutor())
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_verify_file_creation(self):
        # File doesn't exist
        path = os.path.join(self.test_dir, "test.txt")
        is_verified, msg = self.executor.verify_action("write_file", {"path": path}, "", {}, {})
        self.assertFalse(is_verified)

        # File exists
        with open(path, 'w') as f: f.write("test")
        is_verified, msg = self.executor.verify_action("write_file", {"path": path}, "", {}, {})
        self.assertTrue(is_verified)

    def test_verify_file_deletion(self):
        path = os.path.join(self.test_dir, "delete_me.txt")
        with open(path, 'w') as f: f.write("test")

        # File still exists
        is_verified, msg = self.executor.verify_action("delete_file", {"path": path}, "", {}, {})
        self.assertFalse(is_verified)

        # File deleted
        os.remove(path)
        is_verified, msg = self.executor.verify_action("delete_file", {"path": path}, "", {}, {})
        self.assertTrue(is_verified)

    def test_verify_command_execution(self):
        # Success JSON
        success_result = json.dumps({"success": True, "stdout": "test", "stderr": ""})
        is_verified, msg = self.executor.verify_action("execute_command", {"command": "echo test"}, success_result, {}, {})
        self.assertTrue(is_verified)

        # Failed JSON
        failed_result = json.dumps({"success": False, "stdout": "", "stderr": "command not found"})
        is_verified, msg = self.executor.verify_action("execute_command", {"command": "bad_cmd"}, failed_result, {}, {})
        self.assertFalse(is_verified)

if __name__ == '__main__':
    unittest.main()
