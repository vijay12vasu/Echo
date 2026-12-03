import unittest
import time
from unittest.mock import MagicMock
from brain.agent.orchestrator import AgentOrchestrator
from brain.agent.models import TaskState

class TestPhaseAOrchestrator(unittest.TestCase):
    def setUp(self):
        self.ai_router = MagicMock()
        self.ai_router._notify_event = MagicMock()

        self.orchestrator = AgentOrchestrator(
            planner=MagicMock(),
            executor=MagicMock(),
            ai_router=self.ai_router,
            observer=MagicMock(),
            memory=MagicMock()
        )

    def test_emit_progress_payload(self):
        run = TaskState(original_task="Write a test")
        self.orchestrator._emit_progress(run, None, "task_started")

        self.ai_router._notify_event.assert_called_once()
        payload = self.ai_router._notify_event.call_args[0][0]

        self.assertEqual(payload["event"], "task_started")
        self.assertEqual(payload["task"], "Write a test")
        self.assertIn("created_at", payload)
        self.assertIsInstance(payload["created_at"], float)
        self.assertEqual(payload["created_at"], run.created_at)

if __name__ == "__main__":
    unittest.main()
