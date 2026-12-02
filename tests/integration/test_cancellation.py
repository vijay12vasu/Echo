import unittest
import asyncio
import time
import os

from brain.agent.orchestrator import AgentOrchestrator
from brain.planner.planner import Planner
from brain.planner.executor import TaskExecutor
from brain.ai.router import AIRouter
from brain.memory.memory import Memory
from brain.perception.observer import Observer

from brain.agent.models import ActionResult

class MockToolExecutor:
    def execute_action(self, tool_name, args):
        if tool_name == "get_live_system_state":
            time.sleep(0.5)
            return ActionResult(success=True, action=tool_name, result="Woke up")
        return ActionResult(success=True, action=tool_name, result="Success")
        
    def execute(self, tool_name, args):
        return str(self.execute_action(tool_name, args).result)

    def take_pending(self):
        return None

class MockRouter(AIRouter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.generation_count = 0

    def generate(self, purpose: str, prompt: str) -> str:
        self.generation_count += 1
        time.sleep(0.5) # simulate LLM
        return "Mocked response"

    def _notify(self, msg: str, run_id: str = None):
        pass

    def _notify_event(self, event: dict):
        pass

class TestCancellation(unittest.TestCase):
    def setUp(self):
        self.memory = Memory()
        self.tool_executor = MockToolExecutor()
        self.router = MockRouter(self.tool_executor)
        self.planner = Planner(self.router)
        self.executor = TaskExecutor(self.tool_executor, self.router)
        self.observer = Observer()

        self.orchestrator = AgentOrchestrator(
            self.planner,
            self.executor,
            self.router,
            self.observer,
            self.memory
        )

    def test_cancel_during_planning(self):
        # We can simulate cancel during planning by subclassing Planner or just calling execute in a thread
        import threading

        def run_task():
            self.orchestrator.execute("Long task", {})

        t = threading.Thread(target=run_task)
        t.start()

        # Give it a moment to enter the planning phase (router.generate takes 0.5s)
        time.sleep(0.1)

        self.assertTrue(self.orchestrator.has_active_run())

        result = self.orchestrator.cancel()

        self.assertIn("cancelled", result.lower())
        self.assertFalse(self.orchestrator.has_active_run())

        t.join()

        # Verify it didn't continue execution after cancellation
        # The thread should have safely exited.
        self.assertFalse(self.orchestrator.has_active_run())

    def test_cancel_between_steps(self):
        # We can construct a mock plan
        import threading

        # We override create_plan to return a 3-step plan
        def mock_create_plan(task, ctx=None):
            from brain.planner.models import Plan, PlanStep
            plan = Plan(goal="Mock Goal")
            plan.steps = [
                PlanStep(description="Step 1", tool_name="get_live_system_state", arguments={}),
                PlanStep(description="Step 2", tool_name="get_live_system_state", arguments={}),
                PlanStep(description="Step 3", tool_name="get_live_system_state", arguments={})
            ]
            return plan

        self.planner.create_plan = mock_create_plan

        results = []
        def run_task():
            res = self.orchestrator.execute("Mock task", {})
            results.append(res)

        t = threading.Thread(target=run_task)
        t.start()

        # Wait for it to get to step 1 execution (sleep_tool takes 0.5s)
        time.sleep(0.2)

        # Cancel while it's blocking
        self.orchestrator.cancel()

        t.join()

        self.assertIn("cancelled", results[0].lower())

    def test_cancel_does_not_fail(self):
        import threading

        def mock_create_plan(task, ctx=None):
            from brain.planner.models import Plan, PlanStep
            plan = Plan(goal="Mock Goal")
            plan.steps = [
                PlanStep(description="Step 1", tool_name="get_live_system_state", arguments={})
            ]
            return plan

        self.planner.create_plan = mock_create_plan

        results = []
        def run_task():
            res = self.orchestrator.execute("Cancel test", {})
            results.append(res)

        t = threading.Thread(target=run_task)
        t.start()
        time.sleep(0.2)
        self.orchestrator.cancel()
        t.join()

        self.assertIn("cancelled", results[0].lower())
        self.assertNotIn("failed", results[0].lower())

if __name__ == '__main__':
    unittest.main()
