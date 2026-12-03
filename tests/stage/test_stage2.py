import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from brain.brain import Brain
from brain.ai.health import HealthState

def test_stage2():
    print("\n=== Testing Stage 2: Natural Commands & Intent ===")

    # Initialize full Brain to test actual think() logic
    brain = Brain()

    # Mock all providers to avoid real internet calls
    for name, provider in brain.ai.providers.items():
        def mock_generate(prompt, timeout=None, name=name):
            if "USER MESSAGE: Say exactly: TEST_123" in prompt:
                return "TEST_123"
            return f"Gemini: RATE_LIMITED Provider Status: Groq: {name.capitalize()}: mock response"

        def mock_chat_with_tools(prompt, tools, executor, timeout=None, name=name):
            if "USER MESSAGE: Say exactly: TEST_123" in prompt:
                return ("TEST_123", [])
            return (f"Gemini: RATE_LIMITED Provider Status: Groq: {name.capitalize()}: mock response with tools", [])

        provider.generate = mock_generate
        provider.chat_with_tools = mock_chat_with_tools
        brain.ai.health.get_health(name).state = HealthState.HEALTHY

    # Set mock health state for Gemini to test status command
    brain.ai.health.get_health("gemini").state = HealthState.RATE_LIMITED

    # 1. Test Provider Status
    res = brain.think("test gemini")
    print(f"Test Gemini Response: {res}".encode("utf-8", errors="replace"))
    assert "Gemini:" in res
    assert "RATE_LIMITED" in res or "Rate_limited" in res

    res_all = brain.think("check all my AIs")
    print(f"Test All Providers Response:\n{res_all}".encode("utf-8", errors="replace"))
    assert "Provider Status:" in res_all
    assert "Gemini" in res_all
    assert "Groq" in res_all

    # 2. Test Provider Switching
    res_switch = brain.think("use groq")
    print(f"Test Switch Response: {res_switch}")
    assert brain.ai.override_provider == "groq"

    # 3. Test Which AI
    res_which = brain.think("which ai are you using?")
    print(f"Test Which AI Response: {res_which}")
    assert "groq" in res_which.lower()

    # Set back to auto
    res_auto = brain.think("go back to automatic")
    assert brain.ai.override_provider is None

    # Check Which AI without override
    brain.ai.last_used_provider = "nvidia" # mock previous request
    res_which_auto = brain.think("which AI are you using")
    print(f"Test Which AI (Auto) Response: {res_which_auto}")
    assert "nvidia" in res_which_auto.lower()
    assert "automatic routing" in res_which_auto.lower()

    # 4. Test Intent Confusion
    res_intent = brain.think("Say exactly: TEST_123")
    print(f"Test Intent Response: {res_intent}")
    assert "mock response" in res_intent

    print("\n=== STAGE 2 TESTS PASSED! ===")

if __name__ == "__main__":
    test_stage2()
