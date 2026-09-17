import unittest
from unittest.mock import MagicMock, patch
from brain.ai.router import AIRouter

class TestUXFixes(unittest.TestCase):
    def setUp(self):
        self.tool_executor = MagicMock()
        self.tool_executor.execute.return_value = "Mocked Response"
        self.router = AIRouter(self.tool_executor)

    def test_casual_greetings(self):
        greetings = ["hey echo", "yo", "hi", "thanks", "good morning"]
        for g in greetings:
            res = self.router._deterministic_route(g)
            self.assertIsNotNone(res)
            self.assertIn("casual_chat", res[1])

    def test_battery_queries(self):
        queries = ["how much battery", "what is my battery", "is it charging", "whats my battery"]
        for q in queries:
            res = self.router._deterministic_route(q)
            self.assertIsNotNone(res)
            self.assertEqual(res[1], ["get_live_system_state"])

    def test_ram_queries(self):
        queries = ["what is my ram", "whats my ram", "how much ram", "memory usage"]
        for q in queries:
            res = self.router._deterministic_route(q)
            self.assertIsNotNone(res)
            self.assertEqual(res[1], ["get_live_system_state"])

    @patch('threading.Thread')
    def test_restart_echo(self, mock_thread):
        queries = ["restart echo", "restart echo now", "reboot echo"]
        for q in queries:
            res = self.router._deterministic_route(q)
            self.assertIsNotNone(res)
            self.assertEqual(res[1], ["restart_echo"])
            self.assertEqual(res[0], "🔄 Restarting Echo...")

if __name__ == "__main__":
    unittest.main()
