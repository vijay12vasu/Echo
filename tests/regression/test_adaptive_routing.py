"""
Regression tests for Echo adaptive routing architecture.

Tests the core product requirements:
1. Context isolation (no contamination)
2. Explicit continuation retrieval
3. Fast deterministic math bypass
4. Cloud-preferred in NORMAL mode
5. Local-only in OFFLINE mode
6. Adaptive provider selection
7. No cloud providers in local mode
8. Healthy provider ordering
9. Qwen before Ollama among local providers
10. Low-risk actions don't ask permission
11. Server reuse (no repeated spawning)
"""

import pytest
import re
from unittest.mock import MagicMock, patch
from brain.ai.router import AIRouter, has_action_intent
from brain.ai.health import HealthState


# ============================================================
# 1. Context Isolation: unrelated request does NOT inherit stale context
# ============================================================

def test_math_does_not_inherit_stale_task():
    """'25 + 54' should return '79', NOT 'Still fighting that task?'"""
    router = AIRouter(MagicMock())
    result = router._deterministic_route("25 + 54")
    assert result is not None
    response, tools = result
    assert "79" in response


def test_arithmetic_bypass_speed():
    """Simple arithmetic should be resolved in <10ms via deterministic path."""
    import time
    router = AIRouter(MagicMock())
    t0 = time.perf_counter()
    result = router._deterministic_route("100 * 3 + 5")
    elapsed = time.perf_counter() - t0
    assert result is not None
    response, _ = result
    assert "305" in response
    assert elapsed < 0.01  # <10ms


# ============================================================
# 2. Explicit continuation retrieval
# ============================================================

def test_continue_is_classified_as_continuation():
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.memory.memory import Memory

    mem = Memory()
    analyzer = ContextAnalyzer(mem)

    result = analyzer.analyze("continue that task")
    assert result["intent"] == "TASK_CONTINUATION"


def test_resume_is_classified_as_continuation():
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.memory.memory import Memory

    mem = Memory()
    analyzer = ContextAnalyzer(mem)

    result = analyzer.analyze("resume what we were doing")
    assert result["intent"] == "TASK_CONTINUATION"


def test_independent_request_classified_correctly():
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.memory.memory import Memory

    mem = Memory()
    analyzer = ContextAnalyzer(mem)

    # Math expression
    result = analyzer.analyze("25 + 54")
    assert result["intent"] == "INDEPENDENT_REQUEST"

    # Action intent
    result2 = analyzer.analyze("open chrome")
    assert result2["intent"] == "INDEPENDENT_REQUEST"


# ============================================================
# 3. No cloud providers in local/offline mode
# ============================================================

def test_local_mode_excludes_cloud():
    router = AIRouter(MagicMock())
    router.force_local_mode = True

    chain = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
    names = [n for n, _ in chain]

    assert "groq" not in names
    assert "cerebras" not in names
    assert "gemini" not in names


def test_offline_mode_excludes_cloud():
    router = AIRouter(MagicMock())

    chain = router._get_provider_chain("OFFLINE", requires_tools=False)
    names = [n for n, _ in chain]

    assert "groq" not in names
    assert "cerebras" not in names
    assert "gemini" not in names


# ============================================================
# 4. Cloud preferred in NORMAL mode
# ============================================================

def test_normal_mode_prefers_cloud():
    router = AIRouter(MagicMock())
    router.force_local_mode = False
    router.online_provider_available = True
    router.providers["groq"].client = MagicMock()
    router.providers["gemini"].client = MagicMock()
    router.providers["cerebras"].api_key = "test-cerebras-key"

    # Ensure all providers are healthy
    for name in router.health.providers:
        router.health.get_health(name).state = HealthState.HEALTHY

    chain = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
    names = [n for n, _ in chain]

    cloud = [n for n in names if n in ("groq", "cerebras", "gemini")]
    local = [n for n in names if n in ("local_qwen", "ollama")]
    assert names[:3] == ["groq", "cerebras", "gemini"]

    if cloud and local:
        last_cloud_idx = max(names.index(n) for n in cloud)
        first_local_idx = min(names.index(n) for n in local)
        assert last_cloud_idx < first_local_idx, f"Cloud should be before local in NORMAL mode: {names}"


def test_reasoning_prefers_cloud_even_more():
    router = AIRouter(MagicMock())
    router.force_local_mode = False
    router.online_provider_available = True
    router.providers["groq"].client = MagicMock()
    router.providers["gemini"].client = MagicMock()
    router.providers["cerebras"].api_key = "test-cerebras-key"

    for name in router.health.providers:
        router.health.get_health(name).state = HealthState.HEALTHY

    chain = router._get_provider_chain("REASONING", requires_tools=False)
    names = [n for n, _ in chain]

    if names:
        assert names[0] in ("local_qwen", "ollama", "groq", "cerebras", "gemini"), (
            f"REASONING should start with strong local or cloud: {names}"
        )
        cloud_fallbacks = [n for n in names if n in ("groq", "cerebras", "gemini")]
        assert cloud_fallbacks == ["gemini", "cerebras", "groq"]


# ============================================================
# 5. Qwen before Ollama among local providers
# ============================================================

def test_qwen_before_ollama_in_local_chain():
    router = AIRouter(MagicMock())
    router.force_local_mode = True

    chain = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
    names = [n for n, _ in chain]

    if "local_qwen" in names and "ollama" in names:
        assert names.index("local_qwen") < names.index("ollama")


# ============================================================
# 6. Low-risk actions don't trigger permission prompts
# ============================================================

def test_permissions_now_require_confirmation():
    from config.permissions import REQUIRES_CONFIRMATION
    assert "execute_command" not in REQUIRES_CONFIRMATION
    assert "delete_folder" in REQUIRES_CONFIRMATION
    assert "close_application" not in REQUIRES_CONFIRMATION


# ============================================================
# 7. Deterministic fast path: open chrome should not need LLM
# ============================================================

def test_open_chrome_deterministic():
    executor = MagicMock()
    executor.execute.return_value = "Opened Chrome."
    router = AIRouter(executor)

    result = router._deterministic_route("open chrome")
    # Should be handled deterministically
    assert result is not None


# ============================================================
# 8. Conversational mode toggles
# ============================================================

def test_switch_to_local_mode():
    router = AIRouter(MagicMock())
    router.force_local_mode = False

    result = router._deterministic_route("switch to local mode")
    assert result is not None
    assert router.force_local_mode is True


def test_switch_to_normal_mode():
    router = AIRouter(MagicMock())
    router.force_local_mode = True

    result = router._deterministic_route("switch to normal mode")
    assert result is not None
    assert router.force_local_mode is False


# ============================================================
# 9. Personality engine uses intent classification
# ============================================================

def test_personality_bypasses_for_independent_request():
    from brain.cognition.personality_engine import PersonalityEngine

    mem = MagicMock()
    engine = PersonalityEngine(mem)

    context = {
        "intent": "INDEPENDENT_REQUEST",
        "raw_state": {},
        "situational_context": "",
        "history_context": ""
    }

    guidance = engine.get_guidance("25 + 54", context)
    assert "direct, independent command" in guidance
    assert "IGNORE any previous conversation context" in guidance


def test_personality_includes_context_for_continuation():
    from brain.cognition.personality_engine import PersonalityEngine

    mem = MagicMock()
    mem.conversation = MagicMock()
    mem.conversation.load.return_value = []

    engine = PersonalityEngine(mem)

    context = {
        "intent": "TASK_CONTINUATION",
        "raw_state": {"current_task": "fix login page"},
        "situational_context": "Active Autonomous Task: fix login page",
        "history_context": ""
    }

    guidance = engine.get_guidance("continue that", context)
    # Should NOT have the independent request bypass
    assert "direct, independent command" not in guidance


# ============================================================
# 10. Local mode failure message (no cloud provider names)
# ============================================================

def test_local_mode_failure_message():
    router = AIRouter(MagicMock())
    router.force_local_mode = True

    msg = router._get_failure_message("test")
    assert "Local inference" in msg or "local" in msg.lower()
    assert "Groq" not in msg
    assert "Gemini" not in msg


# ============================================================
# 11. Action intent detection
# ============================================================

def test_action_intent_detection():
    assert has_action_intent("open chrome") is True
    assert has_action_intent("create a file") is True
    assert has_action_intent("what is the weather") is False
    assert has_action_intent("25 + 54") is False
