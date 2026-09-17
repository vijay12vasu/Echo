import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import time
from brain.ai.health import ProviderHealthManager, HealthState
from brain.ai.router import AIRouter

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_stage1():
    print_step("Testing Health Manager")
    health = ProviderHealthManager()
    health.register_provider("groq", {"chat": True})
    health.register_provider("nvidia", {"chat": True})

    # Simulate success
    health.record_success("groq", "SIMPLE_CHAT", 0.5)
    groq_health = health.get_health("groq")
    assert groq_health.state == HealthState.HEALTHY
    assert groq_health.stats["SIMPLE_CHAT"].average_latency == 0.5
    print("Health success tracking OK.")

    # Simulate rate limit failure
    health.record_failure("nvidia", "SIMPLE_CHAT", Exception("429 Too Many Requests"))
    nvidia_health = health.get_health("nvidia")
    assert nvidia_health.state == HealthState.RATE_LIMITED
    assert not nvidia_health.is_available()
    print("Health rate limit tracking OK.")

    print_step("Testing Router Fallback")

    class MockToolExecutor:
        pass

    router = AIRouter(MockToolExecutor())

    # Force health states to healthy to bypass API KEY unavailable checks
    router.health.get_health("nvidia").state = HealthState.HEALTHY
    router.health.get_health("groq").state = HealthState.HEALTHY
    router.health.get_health("gemini").state = HealthState.HEALTHY
    router.health.get_health("ollama").state = HealthState.UNAVAILABLE
    router.health.get_health("ollama").cooldown_until = time.time() + 9999

    class MockProvider:
        def __init__(self, name, throws=False):
            self.name = name
            self.throws = throws
            self.CAPABILITIES = {"chat": True, "tools": True, "complex": True}
        def generate(self, prompt, timeout=None):
            if self.throws:
                raise Exception("429 Too Many Requests Rate Limit")
            return f"{self.name} response"

    router.nvidia = MockProvider("nvidia", throws=True)
    router.nvidia.CAPABILITIES["complex"] = True

    router.groq = MockProvider("groq", throws=False)
    router.groq.CAPABILITIES["complex"] = False

    # Only include nvidia initially so it is selected and fails
    router.providers = {"nvidia": router.nvidia}

    # Test router with CODING task — nvidia is the only provider so it's selected and fails
    res = router.generate("CODING", "Hello")

    # Should return failure message since nvidia is the only provider and it throws
    # Check that Nvidia was marked rate limited
    nvidia_state = router.health.get_health("nvidia").state
    assert nvidia_state == HealthState.RATE_LIMITED
    print("Router fallback and health update OK.")

    # Now add groq as fallback and try again
    router.providers = {"nvidia": router.nvidia, "groq": router.groq}

    # Second call should skip Nvidia (rate limited + cooldown) and use Groq
    res2 = router.generate("CODING", "Hello again")
    assert "response" in res2
    print(f"Skip response received: {res2}")

    print_step("STAGE 1 TESTS PASSED!")

if __name__ == "__main__":
    test_stage1()
