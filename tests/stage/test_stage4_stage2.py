import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import os
from brain.ai.router import AIRouter
from brain.ai.health import HealthState

def print_step(msg):
    print(f"\n=== {msg} ===")

def test_escalation():
    print_step("Testing Stage 2: Adaptive escalation engine")

    class MockToolExecutor:
        pass

    router = AIRouter(MockToolExecutor())

    # Force all providers available
    for p in router.health.providers.values():
        p.state = HealthState.HEALTHY

    chain = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
    names = [c[0] for c in chain]
    print(f"Provider chain: {names}")

    # In NORMAL mode with all providers healthy, cloud should be preferred for speed
    cloud_providers = [n for n in names if n in ("groq", "nvidia", "gemini")]
    local_providers = [n for n in names if n in ("local_qwen", "ollama")]

    assert len(cloud_providers) >= 1, "Cloud providers should be in the chain"
    assert len(local_providers) >= 1, "Local providers should be fallbacks"

    # Cloud should come before local in NORMAL mode
    if cloud_providers and local_providers:
        last_cloud = max(names.index(n) for n in cloud_providers)
        first_local = min(names.index(n) for n in local_providers)
        assert last_cloud < first_local, f"Cloud should be before local: {names}"

    print_step("STAGE 2 ADAPTIVE ESCALATION ENGINE TESTS PASSED!")

if __name__ == "__main__":
    test_escalation()
