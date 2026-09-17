import unittest
import time
from unittest.mock import MagicMock, patch
from brain.brain import Brain
from brain.agent.models import AgentRunStatus, ActionRecord
from brain.planner.models import Plan, PlanStep

class TestOrchestrator(unittest.TestCase):
    def setUp(self):
        # We need a brain with orchestrator enabled
        with patch('config.settings.AGENT_ORCHESTRATOR_ENABLED', True):
            self.brain = Brain()

        # Mock the AI generation to be fast
        self.brain.ai.generate = MagicMock(return_value="Mock response")
        self.brain.ai.generate_with_tools = MagicMock(return_value=("Mock generated", []))
        self.brain.ai.is_failing = MagicMock(return_value=False)

        # Mock planner to return a predictable new plan every time
        def mock_create_plan(*args, **kwargs):
            plan = Plan(goal="Mock Goal")
            plan.steps = [
                PlanStep(description="Step 1", tool_name="execute_command", arguments={"command": "echo 1"}),
                PlanStep(description="Step 2", tool_name="execute_command", arguments={"command": "echo 2"})
            ]
            return plan

        self.brain.planner.create_plan = MagicMock(side_effect=mock_create_plan)

        # Mock event notify
        self.brain.ai._notify_event = MagicMock()

        # Mock tools executor so it succeeds
        self.brain.executor.tool_executor.execute = MagicMock(return_value="Success")
        self.brain.executor.verify_action = MagicMock(return_value=(True, "Verified"))

        # Mock observers
        self.brain.observer.observe = MagicMock(return_value={"mock": "context"})
        self.brain.orchestrator.observer.observe = MagicMock(return_value={"mock": "context"})

    def test_normal_question_bypasses_orchestrator(self):
        # A simple non-action message
        message = "What is the capital of France?"
        result = self.brain.think(message)

        # Should call generate_with_tools, not orchestrator.execute
        self.brain.ai.generate_with_tools.assert_called_once()
        self.assertEqual(result, "Mock generated")
        self.assertFalse(self.brain.orchestrator.has_active_run())

    def test_multi_step_task_enters_orchestrator(self):
        # An action phrase
        message = "Open Chrome and search for EchoAI"

        # We need to wait for the scheduler's background worker to finish
        from execution.scheduler import scheduler

        result = self.brain.think(message)

        # Wait for the background worker to finish the task
        while scheduler.queue.qsize() > 0 or not scheduler.workers[0].is_alive():
            import time
            time.sleep(0.1)
            # Break if it finished
            if not self.brain.orchestrator.active_runs:
                break

        # Give it a tiny bit more time to complete
        import time
        time.sleep(0.5)

        # Planner should have been invoked
        self.brain.planner.create_plan.assert_called_once()

        # Executor should have been called twice (two steps in mock plan)
        self.assertEqual(self.brain.executor.tool_executor.execute.call_count, 2)

        # Should return a STATUS UI dict immediately
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("mode"), "action_progress")

        # Verify UI progress events were emitted
        events_emitted = [call.args[0]['event'] for call in self.brain.ai._notify_event.mock_calls]
        self.assertIn('task_started', events_emitted)
        self.assertIn('action_started', events_emitted)
        self.assertIn('action_completed', events_emitted)
        self.assertIn('task_completed', events_emitted)

    def test_cancellation(self):
        # We need to simulate a long running task and a cancel from another thread.
        # Instead of real threads, we can mock `has_active_run` to be true.
        self.brain.orchestrator.has_active_run = MagicMock(return_value=True)
        self.brain.orchestrator.cancel = MagicMock(return_value="Task cancelled by user.")

        # Call think with a stop command
        result = self.brain.think("stop")

        self.brain.orchestrator.cancel.assert_called_once()
        self.assertEqual(result, "Task cancelled by user.")

    def test_cancellation_emits_event(self):
        from brain.agent.models import TaskState, TaskStatus
        run = TaskState(
            task_id="test-id",
            original_task="test",
            status=TaskStatus.EXECUTING
        )
        self.brain.orchestrator.active_runs = {run.task_id: run}
        self.brain.orchestrator.cancel()

        events_emitted = [call.args[0]['event'] for call in self.brain.ai._notify_event.mock_calls]
        self.assertIn('task_cancelled', events_emitted)

    def test_step_failure_and_fallback(self):
        # Mock executor to return an error on the first step
        self.brain.executor.tool_executor.execute = MagicMock(return_value="Error: file not found")
        self.brain.executor.verify_action = MagicMock(return_value=(False, "Failed"))

        message = "Create a file named test.txt and open it"
        result = self.brain.think(message)

        from execution.scheduler import scheduler
        import time
        # Wait for background failure
        time.sleep(1)

        # Immediate result is UI Status
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("mode"), "action_progress")

        events_emitted = [call.args[0]['event'] for call in self.brain.ai._notify_event.mock_calls]
        self.assertIn('task_failed', events_emitted)

if __name__ == '__main__':
    unittest.main()
