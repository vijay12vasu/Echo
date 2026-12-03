import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import time
from brain.planner.models import Plan, PlanStep, StepStatus, ExecutionState
from brain.planner.executor import TaskExecutor

class MockObserver:
    def __init__(self):
        self.context = {"all_windows": []}
        self.observe_calls = 0

    def observe(self):
        self.observe_calls += 1
        return self.context

class MockToolExecutor:
    def __init__(self):
        self.fail_next = False
        self.require_permission = False
        self.return_error = False

    def execute(self, tool_name, args):
        if self.require_permission:
            self.require_permission = False
            return "[This action requires the user to confirm]"

        if self.return_error:
            return "Error: File in use"

        if self.fail_next:
            self.fail_next = False
            return "Failed"

        return "Success"

class MockAIRouter:
    def _notify(self, msg):
        pass

    def generate(self, task_type, prompt):
        return "Summary complete."

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_stage3():
    print_step("Testing Stage 3: Observe -> Think -> Act -> Observe -> Verify")

    # Setup
    observer = MockObserver()
    tool_executor = MockToolExecutor()
    router = MockAIRouter()

    executor = TaskExecutor(tool_executor, router)
    executor.observer = observer

    # 1. Successful Verification (Open Application)
    print_step("Test: Successful Verification")
    plan = Plan(goal="Open notepad", steps=[
        PlanStep(description="Open notepad", tool_name="open_application", arguments={"app_name": "notepad"})
    ])
    # Pre-action it's not open. Post-action it is open.
    # We must mock the observer to change state after execute.
    original_execute = tool_executor.execute
    def mock_execute(tool_name, args):
        observer.context["all_windows"].append("notepad")
        return original_execute(tool_name, args)
    tool_executor.execute = mock_execute

    res = executor.run(plan)
    assert plan.state == ExecutionState.COMPLETED
    assert plan.steps[0].status == StepStatus.COMPLETED
    assert observer.observe_calls == 2 # Pre and Post

    # 2. Failed Verification & Re-observation
    print_step("Test: Failed Verification -> Re-observation")
    plan2 = Plan(goal="Open calc", steps=[
        PlanStep(description="Open calc", tool_name="open_application", arguments={"app_name": "calc"})
    ])

    observer.observe_calls = 0
    observer.context = {"all_windows": []}

    def mock_execute_fail_first(tool_name, args):
        # Only add calc on the SECOND try
        if observer.observe_calls >= 3:
            observer.context["all_windows"].append("calc")
        return "Executed"

    tool_executor.execute = mock_execute_fail_first
    res = executor.run(plan2)
    assert plan2.state == ExecutionState.COMPLETED
    # Observe calls:
    # Try 1: Pre (1), Post (2) -> Verify fails -> Retry
    # Try 2: Pre (3), Post (4) -> Verify succeeds
    assert observer.observe_calls == 4

    # 3. Safe Retry (Destructive action fails immediately)
    print_step("Test: Safe Retry / Destructive Actions")
    plan3 = Plan(goal="Delete file", steps=[
        PlanStep(description="Delete file", tool_name="execute_command", arguments={"command": "rm important.txt"})
    ])
    tool_executor.execute = original_execute
    tool_executor.return_error = True

    observer.observe_calls = 0
    res = executor.run(plan3)
    assert plan3.state == ExecutionState.FAILED
    assert "Destructive actions are not blindly retried" in res
    assert plan3.steps[0].retry_count == 0 # Did not retry!

    # 4. Permission Confirmation
    print_step("Test: Permission Confirmation")
    plan4 = Plan(goal="Click button", steps=[
        PlanStep(description="Click", tool_name="click_at", arguments={"x": 10, "y": 10})
    ])
    tool_executor.return_error = False
    tool_executor.require_permission = True

    res = executor.run(plan4)
    assert plan4.state == ExecutionState.WAITING_FOR_PERMISSION
    assert plan4.steps[0].status == StepStatus.PENDING

    # 5. Cancellation
    print_step("Test: Cancellation")
    plan5 = Plan(goal="Loop forever", steps=[
        PlanStep(description="Do thing", tool_name="open_application", arguments={"app_name": "notepad"})
    ])
    plan5.cancelled = True
    res = executor.run(plan5)
    assert plan5.state == ExecutionState.CANCELLED

    print_step("STAGE 3 TESTS PASSED!")

if __name__ == "__main__":
    test_stage3()
