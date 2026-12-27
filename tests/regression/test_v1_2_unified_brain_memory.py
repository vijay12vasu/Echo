"""Echo v1.2 regression suite: Unified cross-model memory, multi-topic continuity & local personal routing."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from brain.ai.router import AIRouter, is_personal_or_private_query
from brain.cognition.conversation_state import ConversationState
from brain.cognition.intent_classifier import Intent, IntentAssessment
from brain.cognition.personality_engine import PersonalityEngine
from brain.memory.conversation_memory import ConversationMemory
from brain.memory.knowledge_base import KnowledgeBase, compute_hybrid_similarity
from brain.memory.memory_synthesizer import MemorySynthesizer
from brain.memory.profile_memory import ProfileMemory
from brain.memory.unified_context import UnifiedMemoryContextBuilder


def _mock_cloud_provider(name: str, reply: str):
    provider = MagicMock()
    provider.model = f"mock-{name}"
    provider.api_key = f"dummy-{name}-key"
    provider.is_offline = False
    provider.CAPABILITIES = {"chat": True, "reasoning": True, "coding": True, "tools": True}
    provider.is_healthy.return_value = True
    provider.generate.return_value = reply
    provider.generate_stream.side_effect = lambda prompt, on_chunk=None, timeout=None: (
        on_chunk(reply) if on_chunk else None,
        iter([reply]),
    )[1]
    provider.chat_with_tools.return_value = (reply, [])
    return provider


def _mock_local_provider(name: str, model: str, reply: str):
    provider = MagicMock()
    provider.model = model
    provider.is_offline = False
    provider.CAPABILITIES = {"chat": True, "reasoning": True, "coding": True, "tools": True}
    provider.is_healthy.return_value = True
    provider.generate.return_value = reply
    provider.generate_stream.side_effect = lambda prompt, on_chunk=None, timeout=None: (
        on_chunk(reply) if on_chunk else None,
        iter([reply]),
    )[1]
    provider.chat_with_tools.return_value = (reply, [])
    return provider


def _build_real_memory(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(tmp_path / "conversations.json"))
    monkeypatch.setattr("brain.cognition.conversation_state.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)
    profile = ProfileMemory()
    conv = ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=True)
    events = MagicMock()
    identity = MagicMock()
    identity.load.return_value = {"creator": "Vijay"}
    return SimpleNamespace(conversation=conv, profile=profile, knowledge=kb, events=events, identity=identity, projects=None)


def test_cross_model_shared_memory_one_brain_many_voices(tmp_path, monkeypatch):
    from brain.brain import Brain

    mem = _build_real_memory(tmp_path, monkeypatch)
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = MagicMock()
    from brain.ai.health import ProviderHealthManager
    router.health = ProviderHealthManager()
    router.force_local_mode = False
    router.override_provider = None
    router.online_provider_available = True
    router._network_probe_done = MagicMock()
    router._network_probe_done.is_set.return_value = True
    router.consecutive_failures = 0
    router._fallback_idx = 0
    router.last_used_provider = None
    router.last_used_status = None
    router.on_status = None
    router.on_progress = None
    router.memory = mem

    groq = _mock_cloud_provider("groq", "Noted from Groq: Python microservice architecture looks solid.")
    ollama = _mock_local_provider("ollama", "qwen3:4b", "Noted from Ollama: FastAPI works well for it.")
    local_qwen = _mock_local_provider("local_qwen", "qwen2.5-3b-instruct", "Noted from Local Qwen: uvicorn runs ASGI.")
    gemini = _mock_cloud_provider("gemini", "Noted from Gemini: add pytest integration coverage.")
    router.ollama = ollama
    router.local_qwen = local_qwen
    router.groq = groq
    router.cerebras = _mock_cloud_provider("cerebras", "cerebras")
    router.gemini = gemini
    router.phi4_mini = _mock_local_provider("phi4_mini", "phi4-mini", "phi")
    router.providers = {
        "groq": groq,
        "cerebras": router.cerebras,
        "gemini": gemini,
        "local_qwen": local_qwen,
        "ollama": ollama,
        "phi4_mini": router.phi4_mini,
    }
    for pname, pprov in router.providers.items():
        router.health.register_provider(pname, pprov.CAPABILITIES)

    brain = Brain.__new__(Brain)
    brain.ai = router
    brain.memory = mem
    brain.tool_executor = router.tool_executor
    brain.orchestrator = None
    brain.summarizer = None
    brain._pending_action = None
    brain.extractor = None
    brain.personality = PersonalityEngine(mem)
    brain.conversation_state = ConversationState(router, None)
    brain.conversation_state.trigger_background_update = (
        lambda u, a, p=None: brain.conversation_state._apply_deterministic_updates(u, a, p, datetime.now().timestamp())
    )
    brain.memory_synthesizer = MemorySynthesizer(mem.profile, mem.knowledge)
    brain.unified_context = UnifiedMemoryContextBuilder(
        memory=mem,
        conversation_state=brain.conversation_state,
        personality=brain.personality,
        ai_router=router,
    )

    q_assess = IntentAssessment(Intent.GENERAL_QUESTION, 0.9)

    # Turn 1 -> Groq
    router.override_provider = "groq"
    r1 = brain._think_fast_conversation("Explain microservice architecture in Python", assessment=q_assess)
    assert "Groq" in r1

    # Turn 2 -> Ollama (must receive Turn 1 even though Groq answered it)
    router.override_provider = "ollama"
    r2 = brain._think_fast_conversation("Which web framework fits this architecture?", assessment=q_assess)
    assert "Ollama" in r2
    ollama_prompt = ollama.chat_with_tools.call_args.args[0]
    assert "Explain microservice architecture in Python" in ollama_prompt
    assert "Groq" in ollama_prompt

    # Turn 3 -> local_qwen (must receive Turns 1 & 2 from Groq and Ollama)
    router.override_provider = "local_qwen"
    r3 = brain._think_fast_conversation("How should we run it in production?", assessment=q_assess)
    assert "Local Qwen" in r3
    lq_prompt = local_qwen.chat_with_tools.call_args.args[0]
    assert "Explain microservice architecture in Python" in lq_prompt
    assert "FastAPI works well for it." in lq_prompt

    # Turn 4 -> Gemini (must receive Turns 1, 2, & 3 from all prior providers)
    router.override_provider = "gemini"
    r4 = brain._think_fast_conversation("What testing strategy fits this service?", assessment=q_assess)
    assert "Gemini" in r4
    gemini_prompt = gemini.chat_with_tools.call_args.args[0]
    assert "Explain microservice architecture in Python" in gemini_prompt
    assert "FastAPI works well for it." in gemini_prompt
    assert "uvicorn runs ASGI." in gemini_prompt

    saved = mem.conversation.load()
    assert [ex.get("provider") for ex in saved] == ["groq", "ollama", "local_qwen", "gemini"]


def test_topic_stack_survives_distractions_and_resumes_docker(tmp_path, monkeypatch):
    from brain.brain import Brain

    monkeypatch.setattr("brain.cognition.conversation_state.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(tmp_path / "conversations.json"))
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))

    kb = KnowledgeBase(start_background=False)
    profile = ProfileMemory()
    conv = ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=True)
    mem = SimpleNamespace(conversation=conv, profile=profile, knowledge=kb, events=MagicMock(), identity=MagicMock())

    cs = ConversationState(MagicMock(), None)
    cs._apply_deterministic_updates("Explain Docker in 2 short sentences", "Docker runs isolated containers.", None, 100.0)
    assert cs.state["current_topic"] == "Docker"

    # Math distraction must not push onto topic_stack
    cs._apply_deterministic_updates("what is 15 * 14?", "210", None, 101.0)
    assert cs.state["current_topic"] == "Docker"

    # Quick side topic pushes onto index 0 while Docker stays preserved in topic_stack[1]
    cs._apply_deterministic_updates("Explain pour-over coffee", "Pour-over coffee brews slowly.", None, 102.0)
    assert cs.state["current_topic"].lower() == "pour-over coffee"
    topics = [e["topic"] for e in cs.get_active_topics()]
    assert len(topics) >= 2 and any("docker" in t.lower() for t in topics)

    # Resume Docker seamlessly -> Docker promoted back to index 0
    expanded = cs.expand_query("back to Docker, how do I run a container?")
    assert "docker" in expanded.lower()
    cs._apply_deterministic_updates("back to Docker, how do I run a container?", "Use docker run -d.", None, 103.0)
    assert cs.state["current_topic"] == "Docker"

    brain = Brain.__new__(Brain)
    brain.ai = MagicMock()
    brain.ai.force_local_mode = False
    brain.ai.online_provider_available = True
    brain.ai.generate_with_tools.return_value = ("Use docker run -d image.", [])
    brain.memory = mem
    brain.conversation_state = cs
    brain.summarizer = None
    brain.orchestrator = None
    brain.personality = PersonalityEngine(mem)
    brain._think_fast_conversation("back to Docker, how do I run a container?", assessment=IntentAssessment(Intent.GENERAL_QUESTION, 0.9))

    prompt = brain.ai.generate_with_tools.call_args.args[0]
    assert "=== ACTIVE TOPICS ===" in prompt
    assert "[active] Docker" in prompt
    assert "coffee" in prompt.lower()


def test_rephrased_hybrid_recall_works_offline(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    kb = KnowledgeBase(start_background=False)
    now_iso = datetime.now().isoformat()

    kb.add_conversation_exchange(
        session_id="s_venv",
        project="echo",
        user_msg="Explain Python virtual environments",
        ai_reply="Virtual environments keep Python packages isolated per project using venv.",
        timestamp=now_iso,
        intent="GENERAL_QUESTION",
    )
    kb.add_conversation_exchange(
        session_id="s_other",
        project="general",
        user_msg="Tell me a fun fact about penguins",
        ai_reply="Emperor penguins can dive deeper than 500 meters.",
        timestamp=now_iso,
        intent="CASUAL_CONVERSATION",
    )

    # Zero exact keyword overlap with "virtual environments" ("isolated", "virtualenv", "dependencies")
    # Note: still triggers hybrid fallback scan reliably when FTS5 returns < 2 matches
    assert compute_hybrid_similarity("isolated virtualenv dependencies in py", "Virtual environments keep Python packages isolated using venv") > 0.20

    hits = kb.search_conversations("that isolated dependency virtualenv setup", limit=2)
    assert len(hits) >= 1
    assert "virtual" in hits[0]["user_msg"].lower() or "venv" in hits[0]["ai_reply"].lower()


def test_memory_synthesizer_extracts_without_remember_and_resolves_contradictions(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    pm = ProfileMemory()
    synth = MemorySynthesizer(pm)

    # Implicit fact synthesis without saying "Remember..."
    summary1 = synth.consolidate_turn(
        "I'm a computer science student building a desktop AI called Echo in Python",
        "That sounds like a great engineering project!",
    )
    assert "computer science student" in summary1.lower()
    assert "echo" in summary1.lower()
    assert len(summary1) <= 600
    assert "=== ABOUT THIS USER ===" not in summary1  # Raw summary text itself stays clean

    # Explicit favorite followed by non-"Remember" update & contradiction resolution
    pm.remember_preference("favorite_programming_language", "Java", source="explicit", confidence=1.0)
    summary2 = synth.consolidate_turn("My favorite language is Rust", "Rust is fast and memory-safe.")
    prefs2 = {p["key"]: p["value"] for p in pm.preferences()}
    assert prefs2.get("favorite_language") == "Rust"
    assert "favorite_programming_language" not in prefs2
    assert "Rust" in summary2
    assert "Java" not in summary2

    # Explicit "Actually I switched from Rust to Go"
    summary3 = synth.consolidate_turn("Actually I switched from Rust to Go", "Go has great concurrency.")
    prefs3 = {p["key"]: p["value"] for p in pm.preferences()}
    assert "Go" in str(prefs3.values())
    assert "Rust" not in str(prefs3.values())
    assert "Go" in summary3
    assert "Rust" not in summary3


def test_personal_queries_force_local_even_when_online_and_cloud_strips_private_bio(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(tmp_path / "conversations.json"))
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.cognition.conversation_state.DATABASE_DIR", str(tmp_path))

    pm = ProfileMemory()
    pm.remember("name", "Vijay")
    pm.remember_preference("favorite_programming_language", "Python", source="explicit", confidence=1.0)
    pm.remember_preference("response_length", "concise", source="explicit", confidence=1.0)
    pm.set_memory_summary("Name: Vijay; Role: computer science student; Project: Echo AI; Goal: ship offline privacy assistant")

    # Hardware/web checks must NOT be hijacked as personal queries
    assert is_personal_or_private_query("What is my current battery level?", pm) is False
    assert is_personal_or_private_query("latest news today", pm) is False
    assert is_personal_or_private_query("Explain quantum computing", pm) is False

    # Personal / stored-memory queries MUST trigger local-only routing
    assert is_personal_or_private_query("What is my favorite programming language?", pm) is True
    assert is_personal_or_private_query("Tell me what you know about me", pm) is True
    assert is_personal_or_private_query("Based on my goals, what should I focus on?", pm) is True

    from brain.ai.health import ProviderHealthManager
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = MagicMock()
    router.health = ProviderHealthManager()
    router.force_local_mode = False
    router.override_provider = None
    router.online_provider_available = True
    router._network_probe_done = MagicMock()
    router._network_probe_done.is_set.return_value = True
    router.consecutive_failures = 0
    router._fallback_idx = 0
    router.last_used_provider = None
    router.last_used_status = None
    router.on_status = None
    router.on_progress = None
    router.memory = SimpleNamespace(profile=pm)

    groq = _mock_cloud_provider("groq", "Quantum bits use superposition.")
    cerebras = _mock_cloud_provider("cerebras", "Quantum bits...")
    gemini = _mock_cloud_provider("gemini", "Quantum bits...")
    local_qwen = _mock_local_provider("local_qwen", "qwen2.5-3b-instruct", "Your favorite programming language is Python.")
    ollama = _mock_local_provider("ollama", "qwen3:4b", "Python.")
    router.groq = groq
    router.cerebras = cerebras
    router.gemini = gemini
    router.local_qwen = local_qwen
    router.ollama = ollama
    router.providers = {
        "groq": groq,
        "cerebras": cerebras,
        "gemini": gemini,
        "local_qwen": local_qwen,
        "ollama": ollama,
    }
    for pname, pprov in router.providers.items():
        router.health.register_provider(pname, pprov.CAPABILITIES)

    builder = UnifiedMemoryContextBuilder(memory=router.memory, ai_router=router)

    # 1. Personal query while Wi-Fi is ON -> strictly local, full personal context, zero cloud calls
    personal_prompt = builder.build_prompt(
        "What is my favorite programming language?",
        intent_label="GENERAL_QUESTION",
        personal_query=True,
    )
    assert "=== ABOUT THIS USER ===" in personal_prompt
    assert "computer science student" in personal_prompt
    assert "favorite_programming_language: Python" in personal_prompt

    reply_personal, _ = router.generate_with_tools(personal_prompt, tools=[])
    assert "Python" in reply_personal
    local_qwen.chat_with_tools.assert_called_once()
    groq.chat_with_tools.assert_not_called()
    cerebras.chat_with_tools.assert_not_called()
    gemini.chat_with_tools.assert_not_called()
    assert router.last_used_status == "Local • Personal • Qwen"

    # 2. General question while online -> routes to Groq and strips sensitive bio facts
    general_prompt = builder.build_prompt(
        "Explain quantum computing",
        intent_label="GENERAL_QUESTION",
        personal_query=False,
    )
    assert "=== ABOUT THIS USER ===" not in general_prompt
    assert "computer science student" not in general_prompt
    assert "favorite_programming_language" not in general_prompt
    assert "response_length: concise" in general_prompt

    reply_general, _ = router.generate_with_tools(general_prompt, tools=[])
    assert "superposition" in reply_general
    groq.chat_with_tools.assert_called_once()


def test_echo_main_ai_identity_and_empty_profile_natural_recall(tmp_path, monkeypatch):
    from brain.brain import Brain
    from brain.memory.identity_memory import IdentityMemory

    monkeypatch.setattr("brain.memory.profile_memory.PROFILE_FILE", str(tmp_path / "profile.json"))
    monkeypatch.setattr("brain.memory.conversation_memory.CONVERSATIONS_FILE", str(tmp_path / "conversations.json"))
    monkeypatch.setattr("brain.memory.knowledge_base.DATABASE_DIR", str(tmp_path))
    monkeypatch.setattr("brain.cognition.conversation_state.DATABASE_DIR", str(tmp_path))

    empty_pm = ProfileMemory()
    id_mem = IdentityMemory(file_path=str(tmp_path / "identity.json"))
    assert "NOT separate AIs" in id_mem.core_identity_summary()

    mem = SimpleNamespace(
        profile=empty_pm,
        conversation=ConversationMemory(file_path=str(tmp_path / "conversations.json"), archive=False),
        knowledge=None,
        events=MagicMock(),
        identity=id_mem,
    )
    pe = PersonalityEngine(mem)
    assert "NOT separate AIs" in pe.core_voice_guidance()
    assert "from the context provided" in pe.core_voice_guidance()

    # Both Brain and UnifiedMemoryContextBuilder detect model-identity questions
    for q in ("Who are you?", "Are you Groq?", "Are you Gemini or Qwen?", "What models do you use?"):
        assert UnifiedMemoryContextBuilder.is_identity_question(q) is True
        assert Brain._is_identity_question(q) is True

    builder = UnifiedMemoryContextBuilder(memory=mem, personality=pe)
    for use_guidance in (pe.get_fast_guidance(Intent.GENERAL_QUESTION), ""):
        model_q_prompt = builder.build_prompt(
            "Are you Groq or Gemini?",
            intent_label="GENERAL_QUESTION",
            guidance=use_guidance,
        )
        assert "single main" in model_q_prompt
        assert "NOT separate AIs" in model_q_prompt
        assert "internal knowledge and reasoning tools" in model_q_prompt
        assert "=== ECHO IDENTITY ===" in model_q_prompt
        assert "from the context provided" in model_q_prompt
        assert "from the supplied context" not in model_q_prompt

    # Empty profile + "What do you know about me?" gives natural warm guidance locally
    assert is_personal_or_private_query("What do you know about me?", empty_pm) is True
    empty_personal_prompt = builder.build_prompt(
        "What do you know about me?",
        intent_label="GENERAL_QUESTION",
        guidance=pe.get_fast_guidance(Intent.GENERAL_QUESTION),
        personal_query=True,
    )
    assert "No personal user facts or preferences are saved yet" in empty_personal_prompt
    assert "from the supplied context" not in empty_personal_prompt

