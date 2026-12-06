import pytest
from unittest.mock import MagicMock
from brain.ai.router import AIRouter
from brain.ai.health import HealthState

def setup_router():
    executor = MagicMock()
    router = AIRouter(executor)

    # Mock providers
    for name, provider in router.providers.items():
        provider.generate = MagicMock(return_value=f"Response from {name}")
        if hasattr(provider, 'chat_with_tools'):
            provider.chat_with_tools = MagicMock(return_value=(f"Response from {name}", []))

    return router

def test_force_local_mode_isolates_cloud():
    router = setup_router()
    router.force_local_mode = True

    # Ensure cloud providers are healthy
    if "groq" in router.health.providers:
        router.health.get_health("groq").state = HealthState.HEALTHY
    if "cerebras" in router.health.providers:
        router.health.get_health("cerebras").state = HealthState.HEALTHY
    if "gemini" in router.health.providers:
        router.health.get_health("gemini").state = HealthState.HEALTHY

    chain = router._get_provider_chain("SIMPLE_CHAT", False)

    names = [name for name, _ in chain]
    assert "groq" not in names
    assert "cerebras" not in names
    assert "gemini" not in names

    # Only local models should be in the chain
    assert "local_qwen" in names or "ollama" in names

def test_local_mode_fallback():
    router = setup_router()
    router.force_local_mode = True

    # Mock local_qwen and phi4_mini to fail
    if "local_qwen" in router.providers:
        router.providers["local_qwen"].generate.side_effect = Exception("Local Qwen failed")
    if "phi4_mini" in router.providers:
        router.providers["phi4_mini"].generate.side_effect = Exception("phi4_mini failed")

    response = router.generate("SIMPLE_CHAT", "this is a test prompt")
    # If ollama is in the chain, it should pick it up
    if "ollama" in router.providers:
        assert "Response from ollama" in response
        assert router.consecutive_failures == 0 # successfully recovered

def test_local_mode_total_failure():
    router = setup_router()
    router.force_local_mode = True

    # All local models fail
    if "local_qwen" in router.providers:
        router.providers["local_qwen"].generate.side_effect = Exception("Fail")
    if "ollama" in router.providers:
        router.providers["ollama"].generate.side_effect = Exception("Fail")
    if "phi4_mini" in router.providers:
        router.providers["phi4_mini"].generate.side_effect = Exception("Fail")

    response = router.generate("SIMPLE_CHAT", "this is a test prompt")
    # Should not fall back to cloud, should return the local-specific failure message
    assert "Local inference engines are unavailable" in response or "failed to respond" in response

def test_normal_mode_preserves_routing():
    router = setup_router()
    router.force_local_mode = False
    router.online_provider_available = True

    if "cerebras" in router.health.providers:
        router.providers["cerebras"].api_key = "test-cerebras-key"
        router.health.get_health("cerebras").state = HealthState.HEALTHY

    chain = router._get_provider_chain("SIMPLE_CHAT", False)

    names = [name for name, _ in chain]
    assert "cerebras" in names  # Cloud is available

def test_conversational_toggles():
    router = setup_router()

    # Initial state could be false
    router.force_local_mode = False

    # Enable local
    router._deterministic_route("switch to local mode")
    assert router.force_local_mode is True

    # Back to normal
    router._deterministic_route("switch to normal mode")
    assert router.force_local_mode is False

def test_health_penalties_in_normal_mode():
    router = AIRouter(None)
    router.force_local_mode = False

    # In NORMAL mode, healthy cloud providers should be preferred over local
    chain = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
    names = [name for name, p in chain]

    # Cloud providers should be before local providers in NORMAL mode
    cloud_providers = [n for n in names if n in ("groq", "cerebras", "gemini")]
    local_providers = [n for n in names if n in ("local_qwen", "ollama")]

    if cloud_providers and local_providers:
        # All healthy cloud providers should appear before local fallbacks
        last_cloud_idx = max(names.index(n) for n in cloud_providers)
        first_local_idx = min(names.index(n) for n in local_providers)
        assert last_cloud_idx < first_local_idx, f"Cloud should be before local: {names}"

    # Qwen should still be before Ollama among local providers
    if "local_qwen" in names and "ollama" in names:
        assert names.index("local_qwen") < names.index("ollama")
    print("Normal mode correctly prefers cloud providers.")

def test_normal_mode_qwen_before_ollama_with_latency():
    """When cloud providers fail in NORMAL mode, LOCAL_QWEN must be attempted before Ollama when LOCAL_QWEN is healthy/configured."""
    router = setup_router()
    router.force_local_mode = False

    if "local_qwen" in router.health.providers and "ollama" in router.health.providers:
        # Simulate Qwen having a massive latency penalty
        router.health.record_success("local_qwen", "SIMPLE_CHAT", 30.0) # 30s latency -> -150 penalty

        # Simulate cloud providers being healthy but we only care about the relative order of qwen and ollama
        chain = router._get_provider_chain("SIMPLE_CHAT", False)
        names = [name for name, _ in chain]

        qwen_idx = names.index("local_qwen")
        ollama_idx = names.index("ollama")

        # Qwen MUST be attempted before Ollama, regardless of latency
        assert qwen_idx < ollama_idx
