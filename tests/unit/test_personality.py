import unittest
from unittest.mock import MagicMock
import time
from datetime import datetime

from brain.cognition.personality_engine import PersonalityEngine

class TestPersonalityEngine(unittest.TestCase):
    def setUp(self):
        self.mock_memory = MagicMock()
        self.mock_conversation = MagicMock()
        self.mock_memory.conversation = self.mock_conversation
        self.engine = PersonalityEngine(self.mock_memory)

    def test_latency_of_personality_engine(self):
        """Test 11: Latency of PersonalityEngine (<10ms)"""
        # Provide some basic history
        self.mock_conversation.load.return_value = [{"time": datetime.now().isoformat()}]
        analysis = {
            "situational_context": "No active autonomous tasks.\nNo active project."
        }

        start = time.perf_counter()
        for _ in range(100):
            guidance = self.engine.get_guidance("hello", analysis)
        end = time.perf_counter()

        avg_latency = (end - start) / 100
        # 0.01 seconds = 10ms
        self.assertLess(avg_latency, 0.01, f"PersonalityEngine is too slow! Avg latency: {avg_latency:.5f}s")

    def test_natural_opening_and_returning(self):
        """Test 1 & 9: natural opening, no repetitive greeting"""
        import datetime as dt
        from unittest.mock import patch

        # Simulate returning after 1 hour, but force daytime so we don't get the late-night rule
        past = dt.datetime(2024, 1, 1, 12, 0, 0)
        self.mock_conversation.load.return_value = [{"time": past.isoformat()}]

        analysis = {
            "situational_context": "No active autonomous tasks.\nNo active project."
        }

        with patch('brain.cognition.personality_engine.datetime') as mock_datetime:
            mock_datetime.now.return_value = dt.datetime(2024, 1, 1, 13, 0, 0)
            mock_datetime.fromisoformat = dt.datetime.fromisoformat
            guidance = self.engine.get_guidance("hello", analysis)
        self.assertIn("The user returned", guidance)

        # Simulate continuous (1 minute ago)
        recent = dt.datetime.now() - dt.timedelta(minutes=1)
        self.mock_conversation.load.return_value = [{"time": recent.isoformat()}]
        guidance = self.engine.get_guidance("hello", analysis)
        self.assertIn("continuous conversation", guidance)
        self.assertIn("DO NOT greet them again", guidance)

    def test_returning_to_active_task(self):
        """Test 2 & 7: returning to active task & task continuity"""
        import datetime as dt
        past = dt.datetime.now() - dt.timedelta(hours=1)
        self.mock_conversation.load.return_value = [{"time": past.isoformat()}]

        analysis = {
            "situational_context": "Active Autonomous Task: 123 (INTERRUPTED)\nNo active project."
        }
        guidance = self.engine.get_guidance("hello", analysis)
        self.assertIn("unfinished autonomous task", guidance)

    def test_late_night_opening(self):
        """Test 3: late-night opening"""
        import datetime as dt
        past = dt.datetime.now() - dt.timedelta(hours=1)
        self.mock_conversation.load.return_value = [{"time": past.isoformat()}]

        # Mock time of day to return late night
        self.engine._get_time_of_day_context = MagicMock(return_value="late night")

        analysis = {
            "situational_context": "No active autonomous tasks.\nNo active project."
        }
        guidance = self.engine.get_guidance("hello", analysis)
        self.assertIn("it is late night", guidance)

    def test_project_continuity_and_reference(self):
        """Test 5 & 6: pronoun/reference context and project continuity"""
        import datetime as dt
        recent = dt.datetime.now() - dt.timedelta(minutes=1)
        self.mock_conversation.load.return_value = [{"time": recent.isoformat()}]

        analysis = {
            "situational_context": "No active autonomous tasks.\nActive Project: Music App\nRecent Problems: Code 10"
        }
        guidance = self.engine.get_guidance("fix it", analysis)

        # Ensure it instructs LLM to use project context for references
        self.assertIn("resolve references", guidance)

    def test_response_style_selection(self):
        """Test 12: response-style selection"""
        # Continuous conversation style
        import datetime as dt
        recent = dt.datetime.now() - dt.timedelta(minutes=1)
        self.mock_conversation.load.return_value = [{"time": recent.isoformat()}]

        analysis = {
            "raw_state": {
                "recently_solved": ["fix the bug"]
            }
        }
        guidance = self.engine.get_guidance("finally fixed it", analysis)

        self.assertIn("They recently solved something", guidance)

if __name__ == '__main__':
    unittest.main()
