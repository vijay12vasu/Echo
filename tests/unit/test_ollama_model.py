from types import SimpleNamespace

from brain.ai import ollama as ollama_module
from brain.ai.ollama import OllamaModel
from brain.ai.router import _provider_error_summary


class FakeOllamaClient:
    models = []
    instances = []

    def __init__(self, timeout, host=None):
        self.timeout = timeout
        self.host = host
        self.__class__.instances.append(self)

    def list(self):
        return {"models": self.models}


def test_current_model_is_discovered_from_installed_models(monkeypatch):
    FakeOllamaClient.models = [
        {"name": "qwen3:4b", "model": "qwen3:4b"},
        {"name": "qwen3:8b", "model": "qwen3:8b"},
    ]
    FakeOllamaClient.instances = []
    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=FakeOllamaClient))

    monkeypatch.setattr(ollama_module.platform, "machine", lambda: "ARM64")
    arm_model = OllamaModel()
    assert arm_model.model == "qwen3:4b"
    assert arm_model.available_models == ("qwen3:4b", "qwen3:8b")
    assert arm_model.is_offline is False

    monkeypatch.setattr(ollama_module.platform, "machine", lambda: "AMD64")
    x64_model = OllamaModel()
    assert x64_model.model == "qwen3:8b"
    assert x64_model.is_offline is False


def test_explicit_phi_alias_resolves_only_if_installed(monkeypatch):
    FakeOllamaClient.models = [{"name": "phi4-mini:latest", "model": "phi4-mini:latest"}]
    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=FakeOllamaClient))

    model = OllamaModel(model="phi4-mini")

    assert model.model == "phi4-mini:latest"
    assert model.is_offline is False


def test_missing_explicit_model_is_unavailable(monkeypatch):
    FakeOllamaClient.models = [{"name": "qwen3:8b", "model": "qwen3:8b"}]
    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=FakeOllamaClient))

    model = OllamaModel(model="phi4-mini")

    assert model.model == "phi4-mini"
    assert model.is_offline is True


def test_ollama_unavailable_is_reported_without_startup_exception(monkeypatch):
    class UnavailableClient:
        def __init__(self, timeout, host=None):
            raise ConnectionError("local service is unavailable")

    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=UnavailableClient))

    model = OllamaModel(model="phi4-mini")

    assert model.is_offline is True
    assert model.available_models == ()


def test_per_request_timeout_does_not_override_ollama_generation_timeout(monkeypatch):
    class ChatClient(FakeOllamaClient):
        last_chat_kwargs = None

        def chat(self, **kwargs):
            self.__class__.last_chat_kwargs = kwargs
            return {"message": {"content": "ok"}}

    ChatClient.models = [{"name": "phi4-mini:latest", "model": "phi4-mini:latest"}]
    ChatClient.instances = []
    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=ChatClient))
    model = OllamaModel(model="phi4-mini")

    model._chat(timeout=0.25, model=model.model, messages=[])

    assert ChatClient.instances[-1].timeout == max(0.25, ollama_module.OLLAMA_TIMEOUT)


def test_request_diagnostics_log_shape_without_prompt_text(monkeypatch, capsys):
    class ChatClient(FakeOllamaClient):
        def chat(self, **kwargs):
            return {"message": {"content": "ok"}}

    ChatClient.models = [{"name": "phi4-mini:latest", "model": "phi4-mini:latest"}]
    ChatClient.instances = []
    monkeypatch.setattr(ollama_module, "ollama", SimpleNamespace(Client=ChatClient))
    model = OllamaModel(model="phi4-mini")

    model._chat(
        timeout=1,
        model=model.model,
        messages=[{"role": "user", "content": "PRIVATE conversation text"}],
        tools=[],
    )

    output = capsys.readouterr().out
    assert "roles=user" in output
    assert "messages=1" in output
    assert "PRIVATE conversation text" not in output


def test_ollama_timeout_errors_are_classified_for_logs():
    class ReadTimeout(Exception):
        pass

    summary = _provider_error_summary("phi4_mini", ReadTimeout("timed out"))

    assert "generation timeout" in summary
    assert "ReadTimeout" in summary


def test_ollama_missing_model_errors_are_classified_for_logs():
    class ResponseError(Exception):
        status_code = 404

    summary = _provider_error_summary("ollama", ResponseError("model not found"))

    assert "model unavailable" in summary
    assert "ResponseError" in summary
