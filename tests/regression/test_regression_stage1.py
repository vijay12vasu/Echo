import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from brain.brain import Brain
import sys

def test_regression():
    try:
        # Just instantiate the brain, which initializes the observer, planner, and AIRouter.
        print("Initializing Brain...")
        brain = Brain()
        print("Brain initialized successfully.")

        # We can't easily run a full chat without triggering API keys,
        # but we can ensure the methods exist and don't syntax error.
        assert hasattr(brain, "think")
        assert brain.ai is not None
        assert brain.planner is not None

        print("Regression test passed: Brain integration is intact.")
    except Exception as e:
        print(f"Regression failed: {e}")
        sys.exit(1)

if __name__ == "__main__":
    test_regression()
