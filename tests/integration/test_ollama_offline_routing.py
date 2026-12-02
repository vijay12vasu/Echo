import ipaddress
import socket
from unittest.mock import MagicMock, patch

import pytest

from brain.ai.health import HealthState, ProviderHealthManager
from brain.ai.ollama import OllamaModel
from brain.ai.router import AIRouter
from brain.brain import Brain


def test_fast_greeting_reaches_real_local_phi_without_external_network(monkeypatch):
    pytest.importorskip("ollama")

    original_connect = socket.socket.connect
    original_getaddrinfo = socket.getaddrinfo

    def is_loopback_host(host):
        try:
            return ipaddress.ip_address(str(host).split("%", 1)[0]).is_loopback
        except ValueError:
            return str(host).lower() == "localhost"

    def resolve_loopback_only(host, *args, **kwargs):
        if host is not None and not is_loopback_host(host):
            raise AssertionError(f"Unexpected external DNS lookup for {host!r}")
        return original_getaddrinfo(host, *args, **kwargs)

    def connect_to_loopback_only(sock, address):
        host = address[0] if isinstance(address, tuple) else ""
        if not is_loopback_host(host):
            raise AssertionError(f"Unexpected non-local network connection to {host!r}")
        return original_connect(sock, address)

    monkeypatch.setattr(socket, "getaddrinfo", resolve_loopback_only)
    monkeypatch.setattr(socket.socket, "connect", connect_to_loopback_only)
    monkeypatch.setattr(
        "brain.ai.router._has_internet",
        lambda: (_ for _ in ()).throw(AssertionError("Internet probe reached FAST_RESPONSE")),
    )

    phi = OllamaModel(model="phi4-mini")
    qwen = OllamaModel()
    if phi.is_offline or qwen.is_offline:
        pytest.skip("A local Ollama service with Phi-4-mini and Qwen is required")

    router = AIRouter.__new__(AIRouter)
    router.phi4_mini = phi
    router.ollama = qwen
    router.providers = {"phi4_mini": phi, "ollama": qwen}
    router.health = ProviderHealthManager()
    for name, provider in router.providers.items():
        router.health.register_provider(name, provider.CAPABILITIES)
        router.health.get_health(name).state = HealthState.HEALTHY
    router.force_local_mode = False
    router.override_provider = None
    router.tool_executor = MagicMock()
    router.memory = None
    router.orchestrator = None
    router.on_status = None
    router.on_progress = None
    router.last_used_provider = None
    router.consecutive_failures = 0

    brain = Brain.__new__(Brain)
    brain.orchestrator = None
    brain._pending_action = None
    brain.tool_executor = MagicMock()
    brain.ai = router
    brain.memory = MagicMock()
    brain.memory.conversation.save.return_value = ("session", None)
    brain.conversation_state = MagicMock()

    response = brain.think("hello echo")

    assert response.strip()
    assert router.last_used_provider == "phi4_mini"
