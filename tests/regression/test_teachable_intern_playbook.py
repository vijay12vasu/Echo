import json
from unittest.mock import MagicMock

from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.intent_classifier import IntentClassifier
from brain.cognition.personality_engine import PersonalityEngine
from brain.cognition.profile_extractor import ProfileExtractor
from brain.memory.memory import Memory
from brain.memory.playbook import PlaybookStore
from brain.memory.unified_context import UnifiedMemoryContextBuilder
from execution.pilot_mode import PilotController


def _make_stub_brain():
    b = object.__new__(Brain)
    b.running = True
    b.memory = Memory()
    b.tool_executor = ToolExecutor()
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(b.memory)
    b.personality = PersonalityEngine(b.memory)
    b.extractor = ProfileExtractor()
    b.conversation_state = None
    b.summarizer = None
    b.orchestrator = None
    b.proactive_engine = None
    b._pending_action = None
    b._last_offered_action = None

    router = object.__new__(AIRouter)
    router.memory = b.memory
    router.tool_executor = b.tool_executor
    router._notification_callback = None
    router._last_used_provider = "local_qwen"
    router.last_used_provider = "local_qwen"
    router.last_used_status = "Local • Tools"
    router.online_provider_available = False
    router.force_local_mode = False
    router.generate_with_tools = MagicMock(side_effect=AssertionError("Cloud/LLM must NOT be called for Playbook commands"))
    b.ai = router
    return b


def test_playbook_rule_teach_update_context_and_pilot_injection(tmp_path):
    b = _make_stub_brain()

    # 1. Teach a rule
    reply = b.think("tip: when I ask about movies, always check D drive first")
    assert "movies" in reply.lower()
    assert "Saved Playbook rule" in reply

    rules = b.memory.playbook.list_entries(kind="rule")
    assert len(rules) == 1
    assert rules[0]["topic"] == "movies"

    # 2. Correct / update same-topic rule without duplicating
    update_reply = b.think("actually when I ask about movies, check D:\\Media\\Movies first")
    assert "Updated Playbook rule" in update_reply
    rules_after = b.memory.playbook.list_entries(kind="rule")
    assert len(rules_after) == 1
    assert "D:\\Media\\Movies" in rules_after[0]["instruction"]

    # 3. Verify UnifiedMemoryContextBuilder injects Playbook block cleanly (<= 6 lines)
    builder = UnifiedMemoryContextBuilder(b.memory)
    prompt_text = builder.build_prompt(
        "list my movies",
        intent_label="conversation",
    )
    assert "=== LEARNED WORK PLAYBOOK (FOLLOW THESE) ===" in prompt_text
    assert "Media\\Movies" in prompt_text
    msgs = builder.build_messages("list my movies", intent_label="conversation")
    assert "=== LEARNED WORK PLAYBOOK (FOLLOW THESE) ===" in msgs[0]["content"]

    # 4. Verify PilotController._plan_next_step includes Playbook block too
    captured_prompts = []
    mock_router = MagicMock()
    mock_router.memory = b.memory
    mock_router.generate.side_effect = lambda task, prompt, **kw: (
        captured_prompts.append(prompt) or '{"action": "done", "summary": "Checked movies"}'
    )
    ctrl = PilotController()
    plan = ctrl._plan_next_step(
        instruction="find my movies folder in Explorer",
        screen={"window_title": "File Explorer", "app": "explorer.exe", "url": "", "elements": []},
        history=[],
        step=1,
        ai_router=mock_router,
    )
    assert plan == {"action": "done", "summary": "Checked movies"}
    assert captured_prompts
    assert "=== LEARNED WORK PLAYBOOK (FOLLOW THESE) ===" in captured_prompts[0]
    assert "Media\\Movies" in captured_prompts[0]


def test_playbook_workflow_teach_run_inspect_and_forget():
    b = _make_stub_brain()
    exec_calls = []
    orig_exec = b.tool_executor.execute

    def _spy_exec(tool_name, args=None):
        exec_calls.append((tool_name, dict(args or {})))
        if tool_name in {"set_mute", "set_brightness"}:
            return json.dumps({"success": True, "summary": f"Mocked {tool_name} -> {args}"})
        return orig_exec(tool_name, args)

    b.tool_executor.execute = _spy_exec

    # Teach workflow
    teach_reply = b.think("whenever I say 'study mode', mute volume and set brightness to 45")
    assert "Saved Playbook workflow 'study mode'" in teach_reply

    # Inspect Playbook
    listed = b.think("what have I taught you?")
    assert "study mode" in listed.lower()
    assert "mute volume" in listed.lower()

    # Pure question about workflow name MUST NOT trigger execution
    b.ai.generate_with_tools = MagicMock(return_value=("Study mode is a workflow you taught me.", []))
    q_reply = b.think("what is study mode?")
    assert "Study mode is" in q_reply
    assert exec_calls == []

    # Invoke workflow directly
    b.ai.generate_with_tools = MagicMock(side_effect=AssertionError("LLM must NOT run for deterministic workflow steps"))
    run_reply = b.think("study mode")
    assert 'Ran workflow "study mode"' in run_reply
    assert [c[0] for c in exec_calls] == ["set_mute", "set_brightness"]
    assert exec_calls[0][1] == {"muted": True}
    assert exec_calls[1][1] == {"level": 45}

    # Forget workflow & confirm cleared
    forgot = b.think("forget the workflow study mode")
    assert "Forgot from Playbook" in forgot
    assert b.memory.playbook.list_entries(kind="workflow") == []


def test_playbook_forget_rule_security_refusal_and_question_isolation():
    b = _make_stub_brain()

    # Security boundary: refuse sensitive credential/banking workflows & rules cleanly (0 saved)
    refused_wf = b.think("whenever I say 'bank', open credential manager and fill my login")
    assert "can't" in refused_wf.lower() or "cannot" in refused_wf.lower() or "blocked" in refused_wf.lower()
    assert b.memory.playbook.list_entries() == []

    refused_rule = b.think("tip: always type my password into bank login automatically")
    assert "can't" in refused_rule.lower() or "cannot" in refused_rule.lower() or "blocked" in refused_rule.lower()
    assert b.memory.playbook.list_entries() == []

    # Question isolation: general how-to/why questions must NOT save bogus Playbook entries
    b.ai.generate_with_tools = MagicMock(return_value=("Install Python from python.org.", []))
    ans = b.think("how do I install python on Windows?")
    assert "python.org" in ans
    assert b.memory.playbook.list_entries() == []

    # Teach then forget rule by topic
    saved = b.think("tip: when I ask about movies, always check D drive first")
    assert "Saved Playbook rule" in saved
    assert len(b.memory.playbook.list_entries(kind="rule")) == 1

    forgot = b.think("forget the rule about movies")
    assert "Forgot from Playbook: movies" in forgot
    assert b.memory.playbook.list_entries(kind="rule") == []


def test_playbook_prompt_block_respects_max_six_items_and_recency(tmp_path):
    store = PlaybookStore(path=str(tmp_path / "playbook.json"))
    for i in range(1, 9):
        store.add_or_update_rule(f"topic_{i}", f"Follow instruction number {i} for topic_{i}")

    block = store.format_prompt_block(query="topic_2 topic_8", max_items=6)
    lines = [line for line in block.splitlines() if line.startswith("- ")]
    assert len(lines) == 6
    assert any("topic_2" in line for line in lines)
    assert any("topic_8" in line for line in lines)
