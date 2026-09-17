import unittest
import time
from unittest.mock import MagicMock, patch

from brain.agent.models import TaskState, TaskStatus, FailureCategory
from brain.agent.orchestrator import AgentOrchestrator
from brain.planner.models import Plan, PlanStep, StepStatus, ExecutionState
from execution.scheduler import scheduler, Priority

class TestBackgroundTasks(unittest.TestCase):

    def setUp(self):
        self.planner = MagicMock()
        self.executor = MagicMock()
        self.ai_router = MagicMock()
        self.observer = MagicMock()
        self.memory = MagicMock()
        self.memory.tasks = MagicMock()

        self.orchestrator = AgentOrchestrator(
            planner=self.planner,
            executor=self.executor,
            ai_router=self.ai_router,
            observer=self.observer,
            memory=self.memory
        )

        # Default mock plan
        plan = Plan(goal="test task")
        step = PlanStep(description="test step", tool_name="mock_tool", arguments={})
        plan.steps.append(step)
        self.planner.create_plan.return_value = plan

        # By default tool execution succeeds
        self.executor.tool_executor = MagicMock()
        self.executor.tool_executor.execute.return_value = "Success"
        self.executor.verify_action.return_value = (True, "Verified")

        # Reset scheduler tasks
        while not scheduler.queue.empty():
            scheduler.queue.get()

    def test_foreground_priority(self):
        from execution.scheduler import Priority

        evt1, res1 = scheduler.submit(Priority.NORMAL, lambda: "background")
        evt2, res2 = scheduler.submit(Priority.HIGH, lambda: "foreground")

        evt1.wait(timeout=1.0)
        evt2.wait(timeout=1.0)

        self.assertEqual(res1.get("result"), "background")
        self.assertEqual(res2.get("result"), "foreground")

    def test_pause_and_yield(self):
        # Create a task that has a step
        plan = Plan(goal="test task")
        step1 = PlanStep(description="step1", tool_name="mock_tool", arguments={})
        plan.steps.append(step1)
        self.planner.create_plan.return_value = plan

        run = TaskState(original_task="test", max_steps=5)
        # We need to simulate the pause happening *during* the execution loop,
        # because orchestrator.execute() initially resets status to ANALYZING.
        # We can patch _checkpoint to simulate a concurrent pause.
        def mock_checkpoint(*args, **kwargs):
            run.status = TaskStatus.PAUSED

        with patch.object(self.orchestrator, '_checkpoint', side_effect=mock_checkpoint):
            result = self.orchestrator.execute("test", resume_task=run)

        self.assertEqual(result, "Task paused.")
        self.assertEqual(run.status, TaskStatus.PAUSED)

    def test_waiting_for_confirmation(self):
        plan = Plan(goal="test confirm")
        step1 = PlanStep(description="step1", tool_name="execute_command", arguments={"command": "dir"})
        plan.steps.append(step1)
        self.planner.create_plan.return_value = plan

        self.executor.tool_executor.execute.return_value = "[This action requires the user to confirm]"
        self.executor.tool_executor.pending_action = {}

        result = self.orchestrator.execute("test confirm")

        # It should return the confirmation message directly
        self.assertIn("requires confirmation", result)

        active_runs = list(self.orchestrator.active_runs.values())
        self.assertEqual(len(active_runs), 1)
        run = active_runs[0]
        self.assertEqual(run.status, TaskStatus.WAITING_CONFIRMATION)
        self.assertEqual(self.executor.tool_executor.pending_action.get("task_id"), run.task_id)

    def test_resume_task_with_result(self):
        run = TaskState(original_task="test confirm")
        run.status = TaskStatus.WAITING_CONFIRMATION

        run.current_plan_dict = {
            "goal": "test",
            "state": "waiting_for_permission",
            "steps": [
                {"description": "step1", "tool_name": "mock", "arguments": {}, "status": "pending"}
            ]
        }
        self.orchestrator.active_runs[run.task_id] = run

        with patch('execution.scheduler.WorkerPool.submit') as mock_submit:
            res = self.orchestrator.resume_task_with_result(run.task_id, "User said yes")

            self.assertEqual(res, "Resumed task with user confirmation.")
            self.assertEqual(run.status, TaskStatus.EXECUTING)

            step_dict = run.current_plan_dict["steps"][0]
            self.assertEqual(step_dict["status"], "success")
            self.assertEqual(step_dict["result"], "User said yes")

            mock_submit.assert_called_once()

    def test_cancellation(self):
        run = TaskState(original_task="test cancel")
        self.orchestrator.active_runs[run.task_id] = run

        res = self.orchestrator.cancel(run.task_id)
        self.assertIn("cancelled", res)
        self.assertTrue(run.cancellation_requested)
