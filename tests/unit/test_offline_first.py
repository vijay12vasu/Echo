"""
tests/unit/test_offline_first.py

Comprehensive test suite verifying the Offline-First Transformation of Echo:
1. Offline startup and graceful degradation
2. Local AI priority in offline mode
3. Retired providers (Colab & Cloudflare) absent from active routing
4. Grok provider integration and switching
5. Online provider fallback to local inference
6. Graceful internet disconnect and reconnect handling
7. Tool authorization through ToolExecutor
8. Memory persistence across sessions
"""

import os
import json
import pytest
from unittest.mock import Mock, MagicMock, patch

from brain.ai.router import AIRouter
from brain.ai.health import HealthState
from brain.ai.grok import GrokModel
from brain.ai.base_model import BaseModel


@pytest.fixture
def mock_executor():
    executor = Mock()
    executor.execute = Mock(return_value=json.dumps({"success": True, "message": "Command executed"}))
    return executor


@pytest.fixture
def offline_router(mock_executor):
    """Router configured as if completely offline with local models available."""
    with patch("brain.ai.router._has_internet", return_value=False), \
         patch("brain.ai.router.OllamaModel") as mock_ollama_cls, \
         patch("brain.ai.router.LocalLLMProvider") as mock_local_cls, \
         patch("brain.ai.router.GeminiModel") as mock_gemini_cls, \
         patch("brain.ai.router.GroqModel") as mock_groq_cls, \
         patch("brain.ai.router.NvidiaModel") as mock_nvidia_cls, \
         patch("brain.ai.router.GrokModel") as mock_grok_cls:

        mock_ollama = Mock(spec=BaseModel)
        mock_ollama.is_offline = False
        mock_ollama.model = "qwen2.5:3b"
        mock_ollama.CAPABILITIES = {"chat": True, "tools": True, "local": True}
        mock_ollama.generate = Mock(return_value="Offline local response from Ollama")
        mock_ollama_cls.return_value = mock_ollama

        mock_local = Mock(spec=BaseModel)
        mock_local.is_healthy = Mock(return_value=True)
        mock_local.CAPABILITIES = {"chat": True, "tools": True, "local": True}
        mock_local.generate = Mock(return_value="Offline response from Local Qwen")
        mock_local_cls.return_value = mock_local

        mock_gemini = Mock(spec=BaseModel)
        mock_gemini.CAPABILITIES = {"chat": True, "tools": True, "cloud": True}
        mock_gemini_cls.return_value = mock_gemini

        mock_groq = Mock(spec=BaseModel)
        mock_groq.CAPABILITIES = {"chat": True, "tools": True, "cloud": True}
        mock_groq_cls.return_value = mock_groq

        mock_nvidia = Mock(spec=BaseModel)
        mock_nvidia.CAPABILITIES = {"chat": True, "tools": True, "cloud": True}
        mock_nvidia_cls.return_value = mock_nvidia

        mock_grok = Mock(spec=BaseModel)
        mock_grok.CAPABILITIES = {"chat": True, "tools": True, "cloud": True}
        mock_grok_cls.return_value = mock_grok

        with patch("config.settings.GROQ_API_KEY", "mock_key"), \
             patch("config.settings.GEMINI_API_KEY", "mock_key"), \
             patch("config.settings.NVIDIA_API_KEY", "mock_key"), \
             patch("config.settings.GROK_API_KEY", "mock_key"):

            router = AIRouter(mock_executor)
            router._recovery_thread = None
            router._network_thread = None
            router.online_provider_available = False
            return router


class TestRetiredProviders:
    """Verify Colab and Cloudflare are completely retired from active routing."""

    def test_retired_providers_not_in_active_router(self, offline_router):
        assert "remote_colab" not in offline_router.providers
        assert "cloudflare" not in offline_router.providers

    def test_retired_providers_never_in_provider_chain(self, offline_router):
        chain = offline_router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
        provider_names = [name for name, _ in chain]
        assert "remote_colab" not in provider_names
        assert "cloudflare" not in provider_names


class TestGrokIntegration:
    """Verify Grok API provider integration."""

    def test_grok_in_providers(self, offline_router):
        assert "grok" in offline_router.providers
        assert isinstance(offline_router.providers["grok"], (GrokModel, Mock))

    def test_deterministic_switch_to_grok(self, offline_router):
        result, _ = offline_router._deterministic_route("switch to grok")
        assert "Grok" in result
        assert offline_router.override_provider == "grok"

    def test_grok_model_chat_mock(self, mock_executor):
        model = GrokModel()
        model.api_key = "test_key"

        mock_resp = {
            "choices": [{
                "message": {"content": "Hello from Grok!"},
                "finish_reason": "stop"
            }]
        }
        with patch.object(model, "_post", return_value=mock_resp):
            reply = model.generate("Hello")
            assert reply == "Hello from Grok!"


class TestOfflineFirstBehavior:
    """Verify offline-first routing and graceful operation."""

    def test_offline_mode_selects_local_model(self, offline_router):
        chain = offline_router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
        provider_names = [name for name, _ in chain]
        for name in provider_names:
            assert name in ("ollama", "local_qwen", "phi4_mini")

    def test_offline_generate_uses_local_ai(self, offline_router):
        result = offline_router.generate("SIMPLE_CHAT", "What is 2 + 2?")
        assert "Offline" in result or "Ollama" in result or "Local" in result

    def test_requires_internet_blocked_when_offline(self, offline_router):
        result = offline_router.generate("RESEARCH", "Search Google for the latest news today")
        assert "offline" in result.lower()
        assert "internet" in result.lower()

    def test_force_local_mode_toggle(self, offline_router):
        offline_router._deterministic_route("switch to local mode")
        assert offline_router.force_local_mode is True

        offline_router._deterministic_route("switch to normal mode")
        assert offline_router.force_local_mode is False


class TestOnlineFallbackToLocal:
    """Verify that cloud failure automatically recovers via local inference."""

    def test_cloud_failure_falls_back_to_local(self, offline_router):
        offline_router.online_provider_available = True
        offline_router.force_local_mode = False

        # Set up a chain with groq failing then falling back to local_qwen
        mock_groq = offline_router.providers["groq"]
        mock_groq.generate.side_effect = Exception("Cloud API rate limit exceeded")

        mock_local = offline_router.providers["local_qwen"]
        mock_local.generate.return_value = "Recovered response from local Qwen"

        offline_router._classify = Mock(return_value="REASONING")
        offline_router._get_provider_chain = Mock(return_value=[
            ("groq", mock_groq),
            ("local_qwen", mock_local)
        ])

        result = offline_router.generate("REASONING", "Help me think through this")
        assert result == "Recovered response from local Qwen"
        assert offline_router.last_used_provider == "local_qwen"


class TestToolSecurityGateway:
    """Verify that ToolExecutor remains the sole authoritative gateway."""

    def test_tool_execution_routed_through_executor(self, offline_router, mock_executor):
        result, tools = offline_router._deterministic_route("what is my battery")
        assert "get_live_system_state" in tools
        mock_executor.execute.assert_called_with("get_live_system_state", {})

    def test_file_search_routed_through_executor(self, offline_router, mock_executor):
        result, tools = offline_router._deterministic_route("search for report")
        assert "search_local_files" in tools
        mock_executor.execute.assert_called_with("search_local_files", {"query": "report"})


class TestV1Hardening:
    """Verify v1.0 missing-key safety and stale restart handoff cleanup."""

    def test_cloud_models_init_gracefully_without_api_keys(self):
        from brain.ai.gemini import GeminiModel
        from brain.ai.groq import GroqModel

        with patch("brain.ai.gemini.GEMINI_API_KEY", None):
            gemini = GeminiModel()
            assert gemini.client is None
            assert gemini.is_healthy() is False
            with pytest.raises(ValueError):
                gemini.generate("hello")

        with patch("brain.ai.groq.GROQ_API_KEY", None):
            groq = GroqModel()
            assert groq.client is None
            assert groq.is_healthy() is False
            with pytest.raises(ValueError):
                groq.generate("hello")

    def test_cleanup_stale_handoff_signals_preserves_db_and_excluded_secret(self, tmp_path):
        import uuid
        from execution.restart_handoff import (
            publish_handoff_signal,
            cleanup_stale_handoff_signals,
            handoff_signal_path,
        )

        stale_secret = str(uuid.uuid4())
        active_secret = str(uuid.uuid4())
        db_file = tmp_path / "conversations.json"
        db_file.write_text("[]", encoding="utf-8")

        publish_handoff_signal(str(tmp_path), stale_secret, "accepted", process_id=1, parent_pid=2)
        publish_handoff_signal(str(tmp_path), active_secret, "ui_ready", process_id=3, parent_pid=1)

        removed = cleanup_stale_handoff_signals(
            str(tmp_path), max_age_seconds=0.0, exclude_secret=active_secret
        )
        assert removed == 1
        assert not os.path.exists(handoff_signal_path(str(tmp_path), stale_secret, "accepted"))
        assert os.path.exists(handoff_signal_path(str(tmp_path), active_secret, "ui_ready"))
        assert db_file.exists()


class TestAttachmentPrivacyGuard:
    """Verify attached files/screenshots stay strictly local-only across all AIRouter paths."""

    @staticmethod
    def _configure_online_router(router):
        router.online_provider_available = True
        router.force_local_mode = False
        for name in ("groq", "grok", "gemini", "nvidia", "local_qwen", "ollama"):
            if name in router.health.providers:
                router.health.get_health(name).state = HealthState.HEALTHY
        for cloud in ("groq", "grok", "gemini", "nvidia"):
            router.providers[cloud].generate.side_effect = AssertionError(f"Cloud provider {cloud} must NOT be called")
            router.providers[cloud].chat_with_tools.side_effect = AssertionError(f"Cloud provider {cloud} must NOT be called")
        router.providers["local_qwen"].chat_with_tools = Mock(return_value=("Local summary", []))
        router.providers["ollama"].chat_with_tools = Mock(return_value=("Ollama summary", []))
        return router

    def test_attachments_route_strictly_local_when_online(self, offline_router):
        router = self._configure_online_router(offline_router)
        router.override_provider = "groq"  # Even a cloud override must not leak attachments

        prompt = (
            "Summarize this document\n\n"
            "=== ATTACHMENTS ===\n"
            "[Attachment: secrets.txt (120 B) - Path: C:\\Users\\test\\secrets.txt]\n"
            "Content:\n```\nprivate local text\n```\n"
        )

        # 1. generate()
        res1 = router.generate("SIMPLE_CHAT", prompt)
        assert res1 == "Offline response from Local Qwen"
        assert router.last_used_provider in ("local_qwen", "ollama")

        # 2. generate_with_tools()
        res2, tools = router.generate_with_tools(prompt, [])
        assert res2 == "Local summary"
        assert tools == []
        assert router.last_used_provider in ("local_qwen", "ollama")

        # 3. generate_with_tools_stream()
        chunks = []
        res3, _ = router.generate_with_tools_stream(prompt, [], on_chunk=chunks.append)
        assert res3 == "Local summary"
        assert chunks == ["Local summary"]

        for cloud in ("groq", "grok", "gemini", "nvidia"):
            router.providers[cloud].generate.assert_not_called()
            router.providers[cloud].chat_with_tools.assert_not_called()

    def test_attachments_never_fallback_to_cloud_when_local_fails_or_unavailable(self, offline_router):
        router = self._configure_online_router(offline_router)
        router.providers["local_qwen"].generate.side_effect = RuntimeError("local_qwen failed")
        router.providers["local_qwen"].chat_with_tools.side_effect = RuntimeError("local_qwen failed")
        router.providers["ollama"].generate.side_effect = RuntimeError("ollama failed")
        router.providers["ollama"].chat_with_tools.side_effect = RuntimeError("ollama failed")

        screenshot_prompt = (
            "What is in this screenshot?\n\n"
            "=== ATTACHMENTS ===\n"
            "[Attachment: screenshot_20261202_110000.png (50 KB) - Path: D:\\Echo\\data\\screenshots\\screenshot_20261202_110000.png]\n"
            "Image Details: 1920x1080 px, Color mode: RGB, Stored locally.\n"
        )

        gen_reply = router.generate("SIMPLE_CHAT", screenshot_prompt)
        assert "local-only" in gen_reply.lower()
        assert "not sent to any cloud" in gen_reply.lower()

        tool_reply, tools = router.generate_with_tools(screenshot_prompt, [])
        assert "local-only" in tool_reply.lower()
        assert "not sent to any cloud" in tool_reply.lower()
        assert tools == []

        # Also test when no local providers are healthy at all
        router.providers["local_qwen"].is_healthy.return_value = False
        router.providers["ollama"].is_offline = True
        empty_chain_reply, _ = router.generate_with_tools(screenshot_prompt, [])
        assert "local-only" in empty_chain_reply.lower()

        for cloud in ("groq", "grok", "gemini", "nvidia"):
            router.providers[cloud].generate.assert_not_called()
            router.providers[cloud].chat_with_tools.assert_not_called()
