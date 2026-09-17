import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import os
import shutil
from brain.brain import Brain
from brain.local_ai.models import Intent
from brain.local_ai.intent_classifier import LocalIntentClassifier

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_stage4_local():
    print_step("Testing Stage 1: Local Intent Classifier")

    classifier = LocalIntentClassifier()

    # 1. Test OPEN_APPLICATION
    match = classifier.classify("open chrome")
    assert match.intent == Intent.OPEN_APPLICATION
    assert match.arguments["app_name"] == "chrome"
    assert match.confidence == 1.0

    # 2. Test CREATE_FOLDER
    match = classifier.classify("create a folder called college")
    assert match.intent == Intent.CREATE_FOLDER
    assert match.arguments["folder_path"] == "college"

    # 3. Test WORKFLOW_CREATION
    match = classifier.classify("save this as my dev setup")
    assert match.intent == Intent.WORKFLOW_CREATION
    assert match.arguments["workflow_name"] == "dev setup"

    # 4. Test UNKNOWN
    match = classifier.classify("what is the meaning of life?")
    assert match.intent == Intent.UNKNOWN
    assert match.confidence == 0.0

    print_step("Testing Stage 1: Brain Integration Fast-Path")
    brain = Brain()

    from brain.planner.models import StepStatus
    # Mock executor to just return success instead of actually opening chrome
    original_execute = brain.executor.run
    def mock_run(plan):
        # Mark steps complete
        for step in plan.steps:
            step.status = StepStatus.COMPLETED
        return f"Mock executed {plan.goal}"
    brain.executor.run = mock_run

    # Test that "open notepad" uses the fast path and doesn't call LLM
    res = brain.think("open notepad")
    assert "opened notepad" in res.lower()

    print_step("STAGE 1 LOCAL-FIRST TESTS PASSED!")

if __name__ == "__main__":
    test_stage4_local()
