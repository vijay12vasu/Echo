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

    # Invoke workflow directly -> quiet human reply, trace recorded for follow-up
    b.ai.generate_with_tools = MagicMock(side_effect=AssertionError("LLM must NOT run for deterministic workflow steps"))
    run_reply = b.think("study mode")
    assert run_reply == "Done."
    assert "Ran workflow" not in run_reply
    assert [c[0] for c in exec_calls] == ["set_mute", "set_brightness"]
    assert exec_calls[0][1] == {"muted": True}
    assert exec_calls[1][1] == {"level": 45}

    trace_reply = b.think("what did you just do?")
    assert "study mode" in trace_reply.lower()
    assert "mute volume" in trace_reply.lower()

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


def test_casual_playbook_teaching_saves_locally_and_overrides_builtin_chrome_routes(monkeypatch):
    b = _make_stub_brain()

    # Spy on low-level hotkey dispatch + Chrome/app openers so zero real keys/browsers run
    dispatched_hotkeys = []
    monkeypatch.setattr(
        "execution.keyboard._win32_keybd_combo",
        lambda keys: dispatched_hotkeys.append(list(keys)) or True,
    )

    orig_execute = b.tool_executor.execute
    chrome_or_app_calls = []

    def _spy_exec(tool_name, args=None):
        if tool_name in {"open_url_in_chrome", "open_application", "chrome_open_tab"}:
            chrome_or_app_calls.append((tool_name, dict(args or {})))
            raise AssertionError(f"Built-in opener {tool_name} must NOT override taught Playbook workflow!")
        if tool_name == "run_pilot_task":
            # Run PilotController safely with mocked screen inspection + patched keyboard hotkey
            res = PilotController().run(
                (args or {}).get("instruction", ""),
                inspector_fn=lambda **_kw: {"window_title": "Desktop", "url": "", "elements": []},
                start_monitor=False,
            )
            return json.dumps(res, ensure_ascii=False)
        return orig_execute(tool_name, args)

    b.tool_executor.execute = _spy_exec

    # 1. Exact casual teaching sentence saves locally to PLAYBOOK_FILE without hitting LLM
    taught = b.think("remember if i say youtube u need to click window +5...tthen it will open youtube shortcut oki")
    assert "Saved Playbook workflow 'youtube'" in taught
    assert "click window + 5" in taught

    saved_wfs = b.memory.playbook.list_entries(kind="workflow")
    assert len(saved_wfs) == 1
    assert saved_wfs[0]["trigger"] == "youtube"
    assert saved_wfs[0]["steps"] == ["click window + 5"]

    # 2. Saying "open youtube", "youtube", or "open yt" triggers the taught workflow (Win + 5) quietly, NEVER Chrome
    for invoke_phrase, expected_quiet in (
        ("open youtube", "Opened youtube."),
        ("youtube", "Done."),
        ("open yt", "Opened youtube."),
    ):
        dispatched_hotkeys.clear()
        out = b.think(invoke_phrase)
        assert out == expected_quiet, (invoke_phrase, out)
        assert "Pressed Win + 5" not in out
        assert "1. click window + 5" not in out
        assert b.ai._last_workflow_trace["trigger"] == "youtube"
        assert any("Pressed Win + 5." in s for s in b.ai._last_workflow_trace["steps"])
        assert dispatched_hotkeys == [["win", "5"]], (invoke_phrase, dispatched_hotkeys)
    assert chrome_or_app_calls == []

    # Asking what Echo did reveals the traced steps on demand
    explained = b.think("what did you do?")
    assert "youtube" in explained.lower()
    assert "Pressed Win + 5." in explained

    # 3. Question guard: "what is youtube?" stays answer-only and never runs Win + 5
    dispatched_hotkeys.clear()
    b.ai.generate_with_tools = MagicMock(return_value=("YouTube is a video platform.", []))
    q_ans = b.think("what is youtube?")
    assert "video platform" in q_ans
    assert dispatched_hotkeys == []


def test_casual_strategy_tip_saved_locally_without_cloud():
    b = _make_stub_brain()

    ack = b.think(
        "u can see taskbar ryt... so i say any apps from taskbar.. u can use window key shortcuts to open that app oki"
    )
    assert ack == "Noted — I'll remember that for taskbar apps."

    rules = b.memory.playbook.list_entries(kind="rule")
    assert len(rules) == 1
    assert rules[0]["topic"] == "taskbar apps"
    assert "window key shortcuts" in rules[0]["instruction"].lower()

    builder = UnifiedMemoryContextBuilder(b.memory)
    prompt_text = builder.build_prompt("open notepad from taskbar", intent_label="conversation")
    assert "=== LEARNED WORK PLAYBOOK (FOLLOW THESE) ===" in prompt_text
    assert "window key shortcuts" in prompt_text.lower()
