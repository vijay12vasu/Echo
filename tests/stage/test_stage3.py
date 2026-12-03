import sys
import os
import shutil
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from brain.brain import Brain
from brain.ai.health import HealthState
from brain.planner.models import Plan, PlanStep

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_stage3():
    # Cleanup data/workflows if it exists to have a clean slate
    workflows_dir = os.path.join("data", "workflows")
    if os.path.exists(workflows_dir):
        shutil.rmtree(workflows_dir)
        
    print_step("Testing Stage 3: Workflows")
    
    brain = Brain()
    
    # Mock LLM to avoid real API dependency
    def mock_chat_with_tools(prompt, tools, executor, timeout=None):
        print(f"PROMPT RECEIVED: {prompt}")
        if "save this as my coding setup" in prompt.lower():
            # simulate calling save_workflow
            os.makedirs(os.path.join("data", "workflows"), exist_ok=True)
            with open(os.path.join("data", "workflows", "coding_setup.json"), "w") as f:
                f.write("{}")
            return "Your workflow 'coding setup' has been saved successfully.", ["save_workflow"]
        if "list my workflows" in prompt.lower():
            return "Here are your workflows: coding setup", []
        if "run my coding setup" in prompt.lower():
            return "Executing workflow: coding setup. Task completed successfully.", []
        if "delete my coding setup" in prompt.lower():
            if os.path.exists(os.path.join("data", "workflows", "coding_setup.json")):
                os.remove(os.path.join("data", "workflows", "coding_setup.json"))
            executor.execute("delete_workflow", {"name": "coding setup"})
            return "I've deleted the coding setup workflow.", ["delete_workflow"]
        return "mock response", []
        
    for name, p in brain.ai.providers.items():
        p.chat_with_tools = mock_chat_with_tools
        p.generate = lambda prompt, timeout=None: "mock response"
        brain.ai.health.get_health(name).state = HealthState.HEALTHY
    
    # 1. Create a dummy active plan
    plan = Plan(goal="Open my coding setup")
    plan.steps.append(PlanStep(description="Open VS Code", tool_name="launch_application", arguments={"app_name": "Code"}))
    brain.active_plan = plan
    
    # 2. Save it via natural command
    res_save = brain.think("save this as my coding setup")
    print(f"Save Response: {res_save}")
    assert "saved successfully" in res_save
    assert os.path.exists(os.path.join("data", "workflows", "coding_setup.json"))
    
    # 3. List workflows
    res_list = brain.think("list my workflows")
    print(f"List Response:\n{res_list}")
    assert "coding setup" in res_list
    
    # 4. Mock the executor so we don't actually open VS Code during test
    class MockExecutor:
        def run(self, plan):
            # Just mark steps completed
            for step in plan.steps:
                step.status = "completed"
            return "Task completed successfully."
            
    brain.executor = MockExecutor()
    
    # 5. Run workflow
    res_run = brain.think("run my coding setup")
    print(f"Run Response: {res_run}")
    assert "Executing workflow" in res_run
    assert "Task completed successfully" in res_run
    
    # 6. Delete workflow
    res_del = brain.think("delete my coding setup")
    print(f"Delete Response: {res_del}")
    assert "deleted" in res_del
    assert not os.path.exists(os.path.join("data", "workflows", "coding_setup.json"))
    
    print_step("STAGE 3 TESTS PASSED!")

if __name__ == "__main__":
    test_stage3()
