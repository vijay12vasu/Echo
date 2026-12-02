import unittest
from unittest.mock import MagicMock, patch
from brain.ai.router import AIRouter

class TestUXFixes(unittest.TestCase):
    def setUp(self):
        self.tool_executor = MagicMock()
        self.tool_executor.execute.return_value = "Mocked Response"
        self.router = AIRouter(self.tool_executor)

    def test_casual_greetings_are_left_to_the_personality_prompt_path(self):
        greetings = ["hey echo", "yo", "hi", "thanks", "good morning"]
        for greeting in greetings:
            self.assertIsNone(self.router._deterministic_route(greeting))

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
        def start_inline(*_args, **kwargs):
            thread = MagicMock()
            thread.start.side_effect = kwargs["target"]
            return thread

        mock_thread.side_effect = start_inline
        queries = ["restart echo", "restart echo now", "reboot echo"]
        with patch('time.sleep'), patch('execution.lifecycle.LifecycleManager.restart_echo') as restart:
            for q in queries:
                res = self.router._deterministic_route(q)
                self.assertIsNotNone(res)
                self.assertEqual(res[1], ["restart_echo"])
                self.assertEqual(res[0], "Got it! I'll restart now. See you in a moment.")
            self.assertEqual(restart.call_count, len(queries))

if __name__ == "__main__":
    unittest.main()
