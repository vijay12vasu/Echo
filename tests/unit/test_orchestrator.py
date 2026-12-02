import unittest
import time
import threading
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from brain.brain import Brain
from brain.agent.models import AgentRunStatus, ActionRecord, ActionResult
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
        self.brain.executor.tool_executor.execute_action = MagicMock(return_value=ActionResult(success=True, action="execute_command", result="Success"))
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
        message = "Open Chrome and search for Echo"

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
        self.assertEqual(self.brain.executor.tool_executor.execute_action.call_count, 2)

        # Should return a STATUS UI dict immediately
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("mode"), "action_progress")

        # Verify UI progress events were emitted
        events_emitted = [call.args[0]['event'] for call in self.brain.ai._notify_event.mock_calls]
        self.assertIn('task_started', events_emitted)
        self.assertIn('action_started', events_emitted)
        self.assertIn('action_completed', events_emitted)
        self.assertIn('task_completed', events_emitted)

    def test_single_action_file_request_starts_background_task_and_completes(self):
        """An executable one-step request gets task lifecycle UI without blocking chat."""
        from brain.ai.tool_executor import ToolExecutor
        from brain.agent.models import TaskStatus
        from execution import files

        message = (
            'Create a new text file named EchoSafeTest_0910.txt on my Desktop '
            'with the content "Echo file creation test successful".'
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            desktop = Path(temp_dir) / "Desktop"
            desktop.mkdir()
            with patch.object(files, "_known_user_folder", lambda folder: str(Path(temp_dir) / folder)):
                plan = Plan(goal=message)
                plan.steps = [PlanStep(
                    description="Save EchoSafeTest_0910.txt",
                    tool_name="write_file",
                    arguments={
                        "path": "Desktop/EchoSafeTest_0910.txt",
                        "content": "Echo file creation test successful",
                        # Match the planner output observed in the failed manual run.
                        "overwrite": True,
                    },
                )]
                self.brain.planner.create_plan = MagicMock(return_value=plan)
                self.brain.tool_executor.execute_action = ToolExecutor.execute_action.__get__(
                    self.brain.tool_executor, ToolExecutor
                )

                # Keep the test isolated from persistent task history.
                class TaskStore:
                    def save_task(self, _task):
                        pass

                class EventStore:
                    def add(self, _event):
                        pass

                class OrchestratorMemory:
                    tasks = TaskStore()
                    events = EventStore()

                self.brain.orchestrator.memory = OrchestratorMemory()

                self.brain._answer_proactive_history = MagicMock(return_value=None)
                self.brain.observer.observe = MagicMock(return_value={})
                self.brain.context_builder.build = MagicMock(return_value={})
                self.brain.event_detector.detect = MagicMock(return_value=[])
                self.brain.attention.analyze = MagicMock(return_value={})
                self.brain.goal_detector.detect = MagicMock(return_value={})
                self.brain.guardian.evaluate = MagicMock(return_value=None)
                self.brain.decision.decide = MagicMock(return_value=None)
                self.brain.extractor.extract = MagicMock(return_value=None)
                self.brain.memory.profile_data = MagicMock(return_value={})
                self.brain.memory.recent_events = MagicMock(return_value=[])
                self.brain.context_analyzer.analyze = MagicMock(return_value={
                    "intent": "INDEPENDENT_REQUEST",
                    "history_context": "",
                    "state_context": "",
                    "situational_context": "",
                })
                self.brain.personality.get_guidance = MagicMock(return_value="")

                events = []
                task_finished = threading.Event()

                def record_event(event):
                    events.append(event)
                    if event.get("event") in {"task_completed", "task_failed", "task_cancelled"}:
                        task_finished.set()

                self.brain.ai._notify_event = MagicMock(side_effect=record_event)

                worker_threads = []

                def dispatch_to_worker(_priority, function, *args, **kwargs):
                    worker = threading.Thread(target=function, args=args, kwargs=kwargs, daemon=True)
                    worker_threads.append(worker)
                    worker.start()
                    return None

                with patch("execution.scheduler.scheduler.submit", side_effect=dispatch_to_worker) as submit:
                    started_at = time.perf_counter()
                    result = self.brain.think(message)
                    elapsed = time.perf_counter() - started_at

                    self.assertIsInstance(result, dict)
                    self.assertEqual(result.get("mode"), "action_progress")
                    self.assertLess(elapsed, 1.0, "Brain.think should return while the action runs in the worker")
                    submit.assert_called_once()
                    self.assertTrue(task_finished.wait(timeout=5), f"The task did not complete; events={events!r}")
                    for worker in worker_threads:
                        worker.join(timeout=1)

                started = next(event for event in events if event.get("event") == "task_started")
                completed = next(event for event in events if event.get("event") == "task_completed")
                self.assertTrue(started.get("task_id"))
                self.assertEqual(started["task_id"], completed["task_id"])
                self.assertFalse(any(event.get("event") == "task_waiting_confirmation" for event in events))
                self.assertIsNone(self.brain.tool_executor.pending_action)
                self.assertEqual(started["status"], TaskStatus.ANALYZING.name)
                self.assertEqual(completed["status"], TaskStatus.COMPLETED.name)
                self.assertFalse(self.brain.orchestrator.has_active_run())
                self.assertTrue((desktop / "EchoSafeTest_0910.txt").is_file())
                self.assertEqual(
                    (desktop / "EchoSafeTest_0910.txt").read_text(encoding="utf-8"),
                    "Echo file creation test successful",
                )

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
        self.brain.executor.tool_executor.execute_action = MagicMock(
            return_value=ActionResult(success=False, action="execute_command", error="Error: file not found", result="Error: file not found")
        )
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
