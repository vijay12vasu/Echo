import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import os
import shutil
import time
from brain.brain import Brain
from brain.planner.models import Plan, PlanStep, ExecutionState

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_stage4():
    brain = Brain()
    
    print_step("Testing Stage 4: Execution State Machine")
    
    # 1. Test successful action + verification (Filesystem)
    plan = Plan(goal="Create a test file")
    plan.steps.append(PlanStep(
        description="Create hello.txt",
        tool_name="write_file",
        arguments={"path": "hello.txt", "content": "Hello World"}
    ))
    brain.active_plan = plan
    
    # Mock tool executor to bypass permission and actually create the file
    original_execute = brain.tool_executor.execute
    def mock_execute_success(tool_name, args):
        if tool_name == "write_file":
            with open(args["path"], "w") as f:
                f.write(args["content"])
            return "File created."
        return original_execute(tool_name, args)
    brain.tool_executor.execute = mock_execute_success
    
    res = brain.executor.run(plan)
    brain.tool_executor.execute = original_execute
    print("Executor Result:", repr(res))
    assert os.path.exists("hello.txt")
    assert plan.state == ExecutionState.COMPLETED
    os.remove("hello.txt")
    print("Filesystem verification OK.")
    
    # 2. Test failed verification + retry + recovery (simulated)
    # We will mock verify_action to always fail for this test
    brain = Brain()
    plan_fail = Plan(goal="Do impossible task")
    plan_fail.steps.append(PlanStep(
        description="Do something",
        tool_name="write_file",
        arguments={"path": "never_created.txt", "content": "Nope"}
    ))
    
    # Mock tool executor to return success, but verify will fail because file isn't actually created 
    # (wait, our real write_file DOES create it. So we mock write_file).
    original_execute = brain.tool_executor.execute
    def mock_execute(tool_name, args):
        return "Success"
    brain.tool_executor.execute = mock_execute
    
    res_fail = brain.executor.run(plan_fail)
    assert plan_fail.state == ExecutionState.FAILED
    assert "Verification failed" in res_fail
    assert plan_fail.steps[0].retry_count >= 2
    print("Failed verification and retry limits OK.")
    
    # Restore tool executor
    brain.tool_executor.execute = original_execute
    
    # 3. Test Permission pause/resume
    brain = Brain()
    plan_perm = Plan(goal="Dangerous task")
    plan_perm.steps.append(PlanStep(
        description="Delete file",
        tool_name="delete_file",
        arguments={"path": "somefile.txt"}
    ))
    
    # Mock tool executor to return permission block
    def mock_execute_perm(tool_name, args):
        return "[This action requires the user to confirm]"
    brain.tool_executor.execute = mock_execute_perm
    
    res_perm = brain.executor.run(plan_perm)
    assert plan_perm.state == ExecutionState.WAITING_FOR_PERMISSION
    assert plan_perm.steps[0].status == "pending"
    assert "requires confirmation" in res_perm
    print("Permission pause OK.")
    
    # 4. Test Cancellation
    brain = Brain()
    from brain.agent.models import TaskState, TaskStatus
    run = TaskState(
        task_id="test-id",
        original_task="test",
        status=TaskStatus.EXECUTING
    )
    brain.orchestrator.active_runs[run.task_id] = run
    
    res_cancel = brain.think("cancel")
    print(f"Cancel Response: {repr(res_cancel)}")
    assert "cancel" in str(res_cancel).lower() or "stop" in str(res_cancel).lower()
    assert run.task_id not in brain.orchestrator.active_runs
    assert run.status.value == "cancelled"
    print("Cancellation OK.")
    
    print_step("STAGE 4 TESTS PASSED!")

if __name__ == "__main__":
    test_stage4()
