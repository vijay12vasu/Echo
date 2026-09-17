import pytest
from unittest.mock import Mock, patch
from brain.ai.router import AIRouter
from brain.ai.health import HealthState
from config.settings import FORCE_LOCAL_MODE

@pytest.fixture
def mock_tool_executor():
    return Mock()

@pytest.fixture
def router(mock_tool_executor):
    with patch("brain.ai.router.GeminiModel") as gemini_mock, \
         patch("brain.ai.router.GroqModel") as groq_mock, \
         patch("brain.ai.router.NvidiaModel") as nvidia_mock, \
         patch("brain.ai.router.LocalLLMProvider") as local_mock, \
         patch("brain.ai.router.OllamaModel") as ollama_mock:
         
        # Set all online and available by default
        ollama_mock.return_value.is_offline = False
        gemini_mock.return_value.CAPABILITIES = {}
        groq_mock.return_value.CAPABILITIES = {}
        nvidia_mock.return_value.CAPABILITIES = {}
        local_mock.return_value.CAPABILITIES = {}
        ollama_mock.return_value.CAPABILITIES = {}
        
        # We also need to patch _has_internet to return True
        with patch("brain.ai.router._has_internet", return_value=True):
            with patch("config.settings.GEMINI_API_KEY", "mock_key"):
                with patch("config.settings.GROQ_API_KEY", "mock_key"):
                    with patch("config.settings.NVIDIA_API_KEY", "mock_key"):
                        r = AIRouter(mock_tool_executor)
                        # Remove the recovery thread so it doesn't cause issues
                        r._recovery_thread = None
                        return r

class TestAIRouterFallback:
    
    def test_primary_provider_success(self, router):
        # We patch classify to force a specific path
        router._classify = Mock(return_value="REASONING")
        router._get_provider_chain = Mock(return_value=[("groq", router.providers["groq"]), ("gemini", router.providers["gemini"])])
        
        router.providers["groq"].generate.return_value = "Groq Success"
        
        result = router.generate("test task", "test prompt")
        assert result == "Groq Success"
        router.providers["groq"].generate.assert_called_once()
        router.providers["gemini"].generate.assert_not_called()

    def test_fallback_chain_success(self, router):
        router._classify = Mock(return_value="REASONING")
        router._get_provider_chain = Mock(return_value=[
            ("groq", router.providers["groq"]), 
            ("gemini", router.providers["gemini"])
        ])
        
        router.providers["groq"].generate.side_effect = Exception("API Timeout")
        router.providers["gemini"].generate.return_value = "Gemini Success"
        
        result = router.generate("test task", "test prompt")
        assert result == "Gemini Success"
        router.providers["groq"].generate.assert_called_once()
        router.providers["gemini"].generate.assert_called_once()
        
        # Check health state
        assert router.health.get_health("groq").state == HealthState.DEGRADED

    def test_total_provider_failure(self, router):
        router._classify = Mock(return_value="REASONING")
        router._get_provider_chain = Mock(return_value=[
            ("groq", router.providers["groq"]), 
            ("gemini", router.providers["gemini"])
        ])
        
        router.providers["groq"].generate.side_effect = Exception("Groq Timeout")
        router.providers["gemini"].generate.side_effect = Exception("Gemini Timeout")
        
        result = router.generate("test task", "test prompt")
        
        # Ensure it returns the safe failure message, not raising an unhandled exception
        assert "unavailable" in result.lower() or "failed" in result.lower() or "timeout" in result.lower()
        router.providers["groq"].generate.assert_called_once()
        router.providers["gemini"].generate.assert_called_once()
        assert router.consecutive_failures == 1

    def test_offline_mode_returns_local_only(self, router):
        # Force offline mode
        router.force_local_mode = True
        
        chain = router._get_provider_chain("SIMPLE_CHAT", requires_tools=False)
        
        # Ensure no cloud providers are in the chain
        provider_names = [name for name, _ in chain]
        assert "gemini" not in provider_names
        assert "groq" not in provider_names
        assert "ollama" in provider_names or "local_qwen" in provider_names
