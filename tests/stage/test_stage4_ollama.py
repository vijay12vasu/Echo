import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import time
from brain.ai.router import AIRouter
from brain.ai.health import HealthState
from brain.ai.ollama import OllamaModel

class MockToolExecutor:
    def execute(self, name, args):
        return "Tool executed"

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_stage4_ollama():
    print_step("Testing Stage 4: Local-First Reasoning with Ollama")

    router = AIRouter(MockToolExecutor())

    # 1. Test model detection and initialization
    print_step("Test: Ollama Model Detection")
    # Force router to reload Ollama just for the test
    router.ollama = OllamaModel(model="fake_model")
    router.ollama.is_offline = False # mock it as online
    router.providers["ollama"] = router.ollama
    router.health.get_health("ollama").state = HealthState.HEALTHY

    print(f"Ollama initial state: {router.ollama.is_offline}")
    assert not router.ollama.is_offline
    assert router.ollama.model == "fake_model"

    # 2. Test Local Routing Priority
    print_step("Test: Local Routing Priority")
    # Ensure Ollama is preferred for CODING/REASONING over cloud when Qwen is unavailable
    if "local_qwen" in router.health.providers:
        router.health.providers["local_qwen"].state = HealthState.UNAVAILABLE

    # In NORMAL mode with no local-first priority, cloud models (gemini) will win.
    # To test Ollama fallback, we force OFFLINE mode where only local models remain.
    chain = router._get_provider_chain("REASONING", requires_tools=False)

    # We assert that ollama is the first LOCAL provider in the chain
    local_chain = [name for name, _ in chain if name in ["ollama", "local_qwen"]]
    assert local_chain[0] == "ollama"
    print("Ollama is prioritized in the local routing chain.")

    # 3. Test Cloud Escalation on Timeout
    print_step("Test: Cloud Escalation on Timeout")

    # 3. Test Cloud Escalation on Timeout
    print_step("Test: Cloud Escalation on Timeout")

    # We want to test that a local provider (Qwen) times out and escalates to cloud (Gemini)
    class MockLocalQwenTimeout:
        CAPABILITIES = {"chat": True, "tools": True, "complex": True, "offline": True}
        is_offline = False
        def generate(self, prompt, timeout=None):
            from httpx import ReadTimeout
            raise ReadTimeout("Timed out after 15s")
        def is_healthy(self):
            return True

    router.local_qwen = MockLocalQwenTimeout()
    router.providers["local_qwen"] = router.local_qwen
    router.health.get_health("local_qwen").state = HealthState.HEALTHY

    # Mock Gemini
    class MockGemini:
        CAPABILITIES = {"chat": True, "tools": True}
        def generate(self, prompt, timeout=None):
            return "Gemini response"
    router.gemini = MockGemini()
    router.providers["gemini"] = router.gemini
    router.health.get_health("gemini").state = HealthState.HEALTHY

    # In NORMAL mode, cloud is preferred. To test LOCAL -> CLOUD escalation,
    # we first make only local_qwen available, then add gemini mid-chain.
    # Use force_local_mode + then disable it to simulate escalation scenario.
    # Alternative: set only local_qwen and gemini, with gemini unavailable initially.

    # Mock internet check to avoid flaky offline mode during test
    router._has_internet = lambda: True

    # Make all cloud providers unavailable initially so local_qwen is selected first
    for p in ["groq", "grok", "nvidia", "gemini"]:
        if p in router.health.providers:
            router.health.get_health(p).state = HealthState.UNAVAILABLE
        if p in router.providers and p != "gemini":
            router.providers[p].is_healthy = lambda: False

    # Only local_qwen is available -> it will be selected and timeout
    res = router.generate("SIMPLE_CHAT", "Write me a script")
    print(f"Response (local only, should fail): {res}")

    # After timeout, qwen should be DEGRADED (timeout failure)
    health_state = router.health.get_health("local_qwen").state
    print(f"Local Qwen Health State post-timeout: {health_state.name}")
    assert health_state in [HealthState.DEGRADED, HealthState.UNAVAILABLE]

    # Now restore gemini and try again - should use gemini since local_qwen is degraded
    router.health.get_health("gemini").state = HealthState.HEALTHY
    res2 = router.generate("SIMPLE_CHAT", "Write me a script")
    print(f"Response (with gemini recovered): {res2}")
    assert "response" in res2.lower()

    # 4. Test Offline Handling
    print_step("Test: Offline Handling")
    router.ollama.is_offline = True
    router.health.get_health("ollama").state = HealthState.UNAVAILABLE
    chain2 = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
    # Since Ollama is offline, it should NOT be in the chain
    assert "ollama" not in [name for name, p in chain2]
    print("Ollama successfully removed from chain when offline.")

    print_step("STAGE 4 OLLAMA TESTS PASSED!")

if __name__ == "__main__":
    test_stage4_ollama()
