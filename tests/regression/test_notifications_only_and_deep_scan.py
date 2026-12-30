"""Regression tests for notifications-only Echo-initiated messages and bare deep-scan routing."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from brain.ai import tools as tools_mod
from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.memory.memory import Memory
from execution import files as files_mod
from interfaces.qt_app import BrainBridge, ChatState, EchoUIController
from interfaces.qt_chat import ChatWindow


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def _make_brain_local(mem=None, *, orchestrator=None):
    b = Brain.__new__(Brain)
    b.memory = mem or Memory()
    b.tool_executor = ToolExecutor()
    router = AIRouter.__new__(AIRouter)
    router.memory = b.memory
    router.conversation_state = None
    router.tool_executor = b.tool_executor
    router.force_local_mode = False
    router.online_provider_available = True
    router.last_used_provider = None
    router._last_notified_route = None
    router._last_used_status = None
    router.last_used_status = None
    router.on_status = None
    router._status_listeners = []
    router.providers = {}
    b.ai = router
    b.orchestrator = orchestrator
    b._pending_action = None
    b._last_offered_action = None
    b.conversation_state = None
    b.summarizer = None
    b.extractor = None
    b.ai.generate_with_tools = MagicMock(side_effect=AssertionError("Cloud/LLM call must NOT happen!"))
    b.ai.generate = MagicMock(side_effect=AssertionError("Cloud/LLM generate must NOT happen!"))
    return b


def test_echo_initiated_messages_only_notify_and_never_inject_or_open_chat():
    _ensure_qapp()
    mem = Memory()
    brain = _make_brain_local(mem)

    chat = ChatWindow(brain=brain)
    chat.hide()
    chat.show = MagicMock()
    chat.append_message = MagicMock(wraps=chat.append_message)
    chat.append_restart_notice = MagicMock(wraps=chat.append_restart_notice)

    ctrl = EchoUIController.__new__(EchoUIController)
    ctrl.chat = chat
    ctrl.chat_state = ChatState.HIDDEN
    ctrl.brain = brain
    ctrl.presence = MagicMock()
    ctrl._restart_completion_notified = False
    ctrl._recent_task_notifs = {}
    ctrl.tray = MagicMock()
    ctrl.tray.showMessage = MagicMock()
    ctrl._sync_presence_focus = MagicMock()

    bridge = BrainBridge(chat)
    bridge.proactive_notify_handler = ctrl.notify_proactive
    bridge.proactive_chat_handler = ctrl._on_proactive_chat_message
    ctrl.bridge = bridge

    sent_toasts = []
    with patch(
        "interfaces.notifications.notification_manager.notify_task_update",
        side_effect=lambda msg, **kw: sent_toasts.append((msg, kw)) or True,
    ):
        # 1. Proactive conversational nudge
        ctrl._on_proactive_chat_message(
            SimpleNamespace(event_id="ev-1", type="proactive_conversation", data={}),
            "Want me to finish that review?",
        )
        # 2. Presence SYSTEM EVENT via bridge
        bridge._on_proactive_message(
            SimpleNamespace(event_id="ev-2", type="battery_changed", data={}),
            "Battery is low at 15%.",
        )
        # 3. Restart-complete notice
        ctrl._announce_restart_result("I'm back! Restart complete.", "restart_complete")
        # 4. Presence toast wrapper (storage alert)
        ctrl._show_presence_toast(
            SimpleNamespace(event_id="ev-3", type="storage_warning", data={}, message="C: drive is low")
        )

    assert len(sent_toasts) == 4
    chat.show.assert_not_called()
    assert ctrl.chat_state == ChatState.HIDDEN
    assert chat.messages_layout.count() == 0
    chat.append_message.assert_not_called()
    chat.append_restart_notice.assert_not_called()

    # Fallback check: when WindowsToaster returns False, tray_icon.showMessage handles it cleanly
    with patch("interfaces.notifications.notification_manager.notify_task_update", return_value=False):
        ctrl._on_proactive_chat_message(
            SimpleNamespace(event_id="ev-4", type="reminder_due", data={}),
            "Reminder: check backups.",
        )
    ctrl.tray.showMessage.assert_called_once()
    assert chat.messages_layout.count() == 0
    chat.show.assert_not_called()

    # Contrast: direct user-initiated response displays normally in ChatWindow
    chat._conversation_gen = 1
    chat.append_message("What is 2 + 2?", is_user=True)
    chat.receive_response("4", gen=1)
    assert chat.messages_layout.count() == 2
    chat.close()


def test_bare_deeper_scan_followup_routes_locally_to_last_category_and_clarifies_without_history(tmp_path, monkeypatch):
    movies_dir = tmp_path / "D_Videos"
    movies_dir.mkdir()
    (movies_dir / "Inception.2010.mkv").write_bytes(b"m" * (2 * 1024 * 1024))
    (movies_dir / "Interstellar.2014.mkv").write_bytes(b"m" * (2 * 1024 * 1024))

    fake_orch = MagicMock()
    fake_orch.active_runs = {}
    fake_orch.execute = MagicMock(side_effect=AssertionError("AgentOrchestrator must NOT run for deep scan!"))

    # Case A: NO prior category scan -> asks briefly without invoking Orchestrator or LLM
    fresh_brain = _make_brain_local(Memory(), orchestrator=fake_orch)
    route_statuses_fresh = []
    fresh_brain.ai.on_status = route_statuses_fresh.append
    clarify = fresh_brain.think("run a deeper scan")
    assert "what type of files" in clarify.lower()
    assert "working on your task" not in clarify.lower()
    fake_orch.execute.assert_not_called()
    assert any("Local • Tools" in s for s in route_statuses_fresh)

    # Case B: Prior movies scan -> bare "run a deeper scan" runs deep=True locally for "movies"
    mem = Memory()
    brain = _make_brain_local(mem, orchestrator=fake_orch)
    route_statuses = []
    brain.ai.on_status = route_statuses.append

    scan_calls = []

    def _fake_scan(category, scope="all", max_results=60, min_size_mb=0.0, deep=False):
        scan_calls.append((category, scope, bool(deep)))
        items = [
            {"name": "Inception.2010.mkv", "path": str(movies_dir / "Inception.2010.mkv"), "size_bytes": 2 * 1024 * 1024},
            {"name": "Interstellar.2014.mkv", "path": str(movies_dir / "Interstellar.2014.mkv"), "size_bytes": 2 * 1024 * 1024},
        ]
        summary = (
            "Found 2 movies across your laptop." if deep
            else "Found 1 movie across your laptop.\nQuick scan hit the 4s limit — reply 'yes' or say 'run a deeper scan' to search all drives thoroughly."
        )
        return json.dumps({
            "success": True,
            "operation": "scan_user_files_by_category",
            "category": category,
            "scope": scope,
            "deep": bool(deep),
            "truncated": not deep,
            "total_count": 2 if deep else 1,
            "count": 2 if deep else 1,
            "items": items if deep else items[:1],
            "summary": summary,
        })

    monkeypatch.setattr(files_mod, "scan_user_files_by_category", _fake_scan)
    monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, "scan_user_files_by_category", _fake_scan)

    first = brain.think("how many movies i have in my lap?")
    assert "Found 1 movie" in first
    # Clear _last_offered_action so routing relies purely on router + recent_tool_results()
    brain._last_offered_action = None

    for phrase in ("run a deeper scan", "do a deeper scan", "deep scan", "scan deeper", "check all drives"):
        ans = brain.think(phrase)
        assert "Found 2 movies" in ans
        assert "working on your task" not in ans.lower()

    assert scan_calls[0] == ("movies", "all", False)
    assert all(call == ("movies", "all", True) for call in scan_calls[1:])
    fake_orch.execute.assert_not_called()
    assert any("Local • Tools" in s for s in route_statuses)


def test_background_task_completion_replaces_working_bubble_and_never_injects_unsolicited():
    _ensure_qapp()
    mem = Memory()
    brain = _make_brain_local(mem)
    chat = ChatWindow(brain=brain)
    bridge = BrainBridge(chat)
    notifs = []
    bridge.proactive_notify_handler = lambda title, msg, **kw: notifs.append((title, msg, kw))

    # User started a task and got the placeholder bubble; chat is currently hidden
    chat.hide()
    chat.append_message("scan C drive slowly", is_user=True)
    chat.append_message("🔄 Echo is working on your task...", is_user=False)

    bridge._on_progress({
        "event": "task_completed",
        "task_id": "t-done-1",
        "task": "scan C drive slowly",
        "result_summary": "Done scanning 42 files.",
    })

    assert chat._last_assistant_bubble is not None
    assert "working on your task" not in chat._last_assistant_bubble._text.lower()
    assert "Done scanning 42 files." in chat._last_assistant_bubble._text
    assert len(notifs) == 1
    assert notifs[0][2]["notification_type"] == "task_completed"

    # Without an active working placeholder, background task completion must NEVER add a bubble
    chat.clear_chat()
    assert chat.messages_layout.count() == 0
    bridge._on_progress({
        "event": "task_completed",
        "task_id": "t-bg-2",
        "task": "background job",
        "result_summary": "Background cleanup done.",
    })
    assert chat.messages_layout.count() == 0
    assert len(notifs) == 2
    chat.close()
