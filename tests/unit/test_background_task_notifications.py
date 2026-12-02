import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QCoreApplication

from brain.agent.models import ActionResult, TaskState, TaskStatus
from brain.agent.orchestrator import AgentOrchestrator
from brain.agent.models import ActionRecord
from brain.memory.task_memory import TaskMemory
from brain.memory.conversation_memory import ConversationMemory
from brain.planner.models import ExecutionState, Plan, PlanStep, StepStatus
from brain.cognition.context_analyzer import ContextAnalyzer
from interfaces.qt_app import BrainBridge
from interfaces.status_manager import status_manager


def _process_queued(app, predicate):
    for _ in range(100):
        app.processEvents()
        if predicate():
            return
        time.sleep(0.005)


def test_terminal_task_status_is_marshaled_while_presence_owns_announcements():
    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread = threading.get_ident()

    class ChatStub:
        def __init__(self):
            self.status_updates = []
            self.messages = []

        def set_status(self, text):
            self.status_updates.append((text, threading.get_ident()))

        def append_message(self, text, is_system=False):
            self.messages.append((text, threading.get_ident()))

        def isActiveWindow(self):
            return False

        def isMinimized(self):
            return True

        def receive_response(self, text, generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)
    status_manager._init_state()
    status_manager.mark_ready(
        qt_event_loop_running=True, controller_initialized=True,
        core_components_ready=True, action_gateway_available=True,
        router_available=True, offline_supported=True, internet_available=False,
    )
    event = {
        "task_id": "task-123",
        "event": "task_completed",
        "task": "Create and copy a file",
        "status": "COMPLETED",
        "result_summary": "Created and verified the copied file.",
    }

    with patch("interfaces.notifications.notification_manager.notify_task_update") as toast:
        worker = threading.Thread(target=lambda: (bridge.publish_progress(event), bridge.publish_progress(event)))
        worker.start()
        worker.join()
        _process_queued(app, lambda: bool(chat.status_updates))

    assert chat.messages == []
    assert chat.status_updates[-1] == ("Ready", gui_thread)
    toast.assert_not_called()
    state = json.loads(status_manager.get_status_json())
    assert state["message"] == "Ready"
    assert state["task_active"] is False


def test_confirmation_progress_updates_status_without_duplicating_presence_event():
    app = QCoreApplication.instance() or QCoreApplication([])

    class ChatStub:
        def __init__(self):
            self.messages = []

        def set_status(self, text):
            self.status = text

        def append_message(self, text, is_system=False):
            self.messages.append(text)

        def isActiveWindow(self):
            return False

        def isMinimized(self):
            return False

        def receive_response(self, text, generation):
            pass

    chat = ChatStub()
    bridge = BrainBridge(chat)
    status_manager._init_state()
    status_manager.mark_ready(
        qt_event_loop_running=True, controller_initialized=True,
        core_components_ready=True, action_gateway_available=True,
        router_available=True, offline_supported=True, internet_available=False,
    )
    with patch("interfaces.notifications.notification_manager.notify_task_update") as toast:
        bridge.publish_progress({
            "task_id": "task-confirm",
            "event": "task_started",
            "task": "Delete a file",
        })
        bridge.publish_progress({
            "task_id": "task-confirm",
            "event": "task_waiting_confirmation",
            "task": "Delete a file",
            "steps": [{"text": "Delete C:\\temp\\item.txt", "status": "active"}],
        })
        _process_queued(app, lambda: getattr(chat, "status", None) == "Waiting for confirmation")

    assert chat.status == "Waiting for confirmation"
    assert chat.messages == []
    toast.assert_not_called()
    state = json.loads(status_manager.get_status_json())
    assert state["requires_confirmation"] is True


def test_terminal_event_emitted_once_and_result_is_persisted():
    class Events:
        def __init__(self):
            self.items = []

        def add(self, item):
            self.items.append(item)

    class Memory:
        events = Events()

    class AI:
        def __init__(self):
            self.events = []

        def _notify_event(self, item):
            self.events.append(item)

    orchestrator = AgentOrchestrator.__new__(AgentOrchestrator)
    orchestrator.ai = AI()
    orchestrator.memory = Memory()
    orchestrator._terminal_event_lock = threading.RLock()
    orchestrator._terminal_events_emitted = set()
    task = TaskState(
        task_id="task-finished",
        original_task="Copy a file",
        status=TaskStatus.COMPLETED,
        final_result="The copy was verified.",
    )

    orchestrator._emit_terminal_progress(task, None)
    orchestrator._emit_terminal_progress(task, None)

    assert len(orchestrator.ai.events) == 1
    assert orchestrator.ai.events[0]["event"] == "task_completed"
    assert orchestrator.ai.events[0]["task_id"] == "task-finished"
    assert orchestrator.ai.events[0]["result_summary"] == "The copy was verified."
    assert len(orchestrator.memory.events.items) == 1
    assert orchestrator.memory.events.items[0]["result"] == "The copy was verified."


def test_completed_task_details_are_available_for_follow_up(tmp_path):
    memory = TaskMemory(str(Path(tmp_path) / "tasks.json"))
    task = TaskState(
        task_id="task-file",
        original_task="Create EchoRenamed.txt on the Desktop",
        status=TaskStatus.COMPLETED,
        final_result="Created and verified EchoRenamed.txt.",
        action_history=[ActionRecord(
            step_index=4,
            action="rename_file",
            result="Renamed to C:\\Users\\Vijay\\Desktop\\EchoRenamed.txt",
        )],
    )
    memory.save_task(task)

    summary = memory.get_recent_completed_summary()

    assert summary["task_id"] == "task-file"
    assert "EchoRenamed.txt" in summary["original_task"]
    assert "C:\\Users\\Vijay\\Desktop\\EchoRenamed.txt" in summary["actions"][0]


def test_confirmed_file_workflow_resumes_once_and_persists_openable_final_path(tmp_path, monkeypatch):
    from execution import files

    desktop = tmp_path / "Desktop"
    downloads = tmp_path / "Downloads"
    desktop.mkdir()
    downloads.mkdir()
    monkeypatch.setattr(files, "_known_user_folder", lambda folder: str(tmp_path / folder))
    source = Path(files.resolve_user_path(r"Desktop\EchoTest.txt"))
    copied = Path(files.resolve_user_path(r"Downloads\EchoTest.txt"))
    renamed = Path(files.resolve_user_path(r"Desktop\EchoRenamed.txt"))

    steps = [
        PlanStep("Create EchoTest.txt", "write_file", arguments={"path": r"Desktop\EchoTest.txt", "content": "echo test"}),
        PlanStep("Verify Desktop copy", "check_file_exists", arguments={"path": r"Desktop\EchoTest.txt"}),
        PlanStep("Copy to Downloads", "copy_file", arguments={"source": r"Desktop\EchoTest.txt", "destination": r"Downloads\EchoTest.txt"}),
        PlanStep("Verify Downloads copy", "check_file_exists", arguments={"path": r"Downloads\EchoTest.txt"}),
        PlanStep("Rename Desktop copy", "rename_file", arguments={"old_path": r"Desktop\EchoTest.txt", "new_path": r"Desktop\EchoRenamed.txt"}),
        PlanStep("Verify renamed file", "check_file_exists", arguments={"path": r"Desktop\EchoRenamed.txt"}),
    ]
    plan = Plan(goal="Create, copy, verify, and rename EchoTest.txt", steps=steps)
    plan.state = ExecutionState.WAITING_FOR_PERMISSION
    serialized_steps = []
    for step in steps:
        item = step.__dict__.copy()
        item["status"] = step.status.value
        item.pop("_ui_status", None)
        serialized_steps.append(item)

    class Events:
        def __init__(self):
            self.items = []

        def add(self, item):
            self.items.append(item)

    class Memory:
        def __init__(self):
            self.tasks = TaskMemory(str(tmp_path / "tasks.json"))
            self.conversation = ConversationMemory(str(tmp_path / "conversations.json"), archive=False)
            self.events = Events()

        def recent_conversation(self):
            return []

    class AI:
        def __init__(self):
            self.progress = []

        def _notify(self, *args, **kwargs):
            pass

        def _notify_event(self, event):
            self.progress.append(event)

    class ToolExecutorStub:
        def __init__(self):
            self.confirmed_calls = 0
            self.remaining_calls = []

        def run_pending_action(self, action):
            self.confirmed_calls += 1
            result = files.write_file(**action["arguments"])
            return ActionResult(result.startswith("Successfully"), action["name"], result=result)

        def execute_action(self, name, arguments):
            self.remaining_calls.append(name)
            if name == "check_file_exists":
                result = files.check_file_exists(**arguments)
                return ActionResult(result.startswith("True:"), name, result=result)
            if name == "copy_file":
                result = files.copy_file(**arguments)
                return ActionResult(result.startswith("Successfully"), name, result=result)
            if name == "rename_file":
                result = files.rename_file(**arguments)
                return ActionResult(result.startswith("Successfully"), name, result=result)
            raise AssertionError(f"Unexpected step: {name}")

    class Observer:
        class Snapshot:
            def to_dict(self):
                return {}

        def get_snapshot(self, *args, **kwargs):
            return self.Snapshot()

    class Executor:
        def __init__(self):
            self.tool_executor = ToolExecutorStub()

        def verify_action(self, *args, **kwargs):
            return True, "Verified"

    memory = Memory()
    ai = AI()
    executor = Executor()
    orchestrator = AgentOrchestrator.__new__(AgentOrchestrator)
    orchestrator.ai = ai
    orchestrator.executor = executor
    orchestrator.observer = Observer()
    orchestrator.memory = memory
    orchestrator.active_runs = {}
    orchestrator._run_state_lock = threading.RLock()
    orchestrator._terminal_event_lock = threading.RLock()
    orchestrator._terminal_events_emitted = set()
    run = TaskState(
        task_id="workflow-123",
        original_task="Create EchoTest.txt, copy it to Downloads, verify it, then rename the Desktop copy to EchoRenamed.txt.",
        status=TaskStatus.WAITING_CONFIRMATION,
        current_step=1,
        total_steps=len(steps),
        max_steps=10,
        current_plan_dict={"goal": plan.goal, "state": ExecutionState.WAITING_FOR_PERMISSION.value, "steps": serialized_steps},
    )
    orchestrator.active_runs[run.task_id] = run

    pending = {"task_id": run.task_id, "name": "write_file", "arguments": steps[0].arguments.copy()}
    scheduled = []
    with patch("execution.scheduler.scheduler.submit", side_effect=lambda priority, function, *args, **kwargs: scheduled.append(function)):
        result = orchestrator.resume_and_run_pending(run.task_id, pending)
        assert run.status == TaskStatus.EXECUTING
        assert run.task_id in orchestrator.active_runs
        assert "Confirmation received" in result
        active_snapshot = memory.tasks._load_all()["active_tasks"][run.task_id]
        assert active_snapshot["status"] == "executing"
        assert active_snapshot["current_plan_dict"]["steps"][0]["status"] == "running"
        duplicate = orchestrator.resume_and_run_pending(run.task_id, pending)
        assert "not waiting for confirmation" in duplicate
        assert len(scheduled) == 1
        scheduled[0]()

    assert executor.tool_executor.confirmed_calls == 1
    assert executor.tool_executor.remaining_calls == [
        "check_file_exists", "copy_file", "check_file_exists", "rename_file", "check_file_exists"
    ]
    assert run.status == TaskStatus.COMPLETED
    confirmation_events = [event for event in ai.progress if event["event"] in (
        "task_confirmation_received", "action_started"
    )]
    assert [event["event"] for event in confirmation_events[:2]] == [
        "task_confirmation_received", "action_started"
    ]
    assert confirmation_events[0]["status"] == "EXECUTING"
    assert renamed.is_file() and copied.is_file() and not source.exists()
    assert copied.read_text(encoding="utf-8") == "echo test"
    assert "YourUsername" not in str(renamed)
    completed = memory.tasks._load_all()["history"][-1]
    assert completed["status"] == "completed"
    assert completed["task_id"] == run.task_id
    assert len(completed["action_history"]) == 6
    latest = memory.conversation.latest_tool_result(list_result=None)
    assert latest["result"]["entities"][0]["path"] == str(renamed)

    analyzer = ContextAnalyzer.__new__(ContextAnalyzer)
    analyzer.memory = memory
    analysis = analyzer.analyze("Where is the renamed file?")
    assert analysis["intent"] == "TASK_CONTINUATION"
    assert str(renamed) in analysis["result_context"]

    from brain.ai.router import AIRouter
    router = AIRouter.__new__(AIRouter)
    router.memory = memory
    router._run_windows_tool = MagicMock(return_value="Opened file")
    response, tools_used = router._resolve_result_reference("Open it.")
    assert response == "Opened file"
    assert tools_used == ["open_file"]
    router._run_windows_tool.assert_called_once_with("open_file", {"path": str(renamed)})


def test_failed_confirmed_step_becomes_terminal_failed_and_is_persisted(tmp_path):
    step = PlanStep("Create file", "write_file", arguments={"path": str(tmp_path / "failed.txt"), "content": "x"})
    run = TaskState(
        task_id="failed-confirmation",
        original_task="Create a test file",
        status=TaskStatus.WAITING_CONFIRMATION,
        current_step=1,
        total_steps=1,
        current_plan_dict={
            "goal": "Create a test file",
            "state": ExecutionState.WAITING_FOR_PERMISSION.value,
            "steps": [{**step.__dict__, "status": StepStatus.PENDING.value}],
        },
    )

    class Events:
        def add(self, item):
            pass

    class Memory:
        def __init__(self):
            self.tasks = TaskMemory(str(tmp_path / "failed-tasks.json"))
            self.events = Events()

    ai = MagicMock()
    ai._notify_event = MagicMock()
    orchestrator = AgentOrchestrator.__new__(AgentOrchestrator)
    orchestrator.ai = ai
    orchestrator.memory = Memory()
    orchestrator.active_runs = {run.task_id: run}
    orchestrator._run_state_lock = threading.RLock()
    orchestrator._terminal_event_lock = threading.RLock()
    orchestrator._terminal_events_emitted = set()
    orchestrator.executor = MagicMock()
    orchestrator.executor.tool_executor.run_pending_action.return_value = ActionResult(
        False, "write_file", error="disk full", result="Failed to write file: disk full"
    )

    scheduled = []
    pending = {"task_id": run.task_id, "name": "write_file", "arguments": step.arguments}
    with patch("execution.scheduler.scheduler.submit", side_effect=lambda priority, function, *args, **kwargs: scheduled.append(function)):
        result = orchestrator.resume_and_run_pending(run.task_id, pending)
        assert run.status == TaskStatus.EXECUTING
        assert "Confirmation received" in result
        scheduled[0]()

    assert run.status == TaskStatus.FAILED
    assert "Step 1/1" in run.final_result
    assert "disk full" in run.final_result
    assert ai._notify_event.call_args[0][0]["event"] == "task_failed"
    saved = orchestrator.memory.tasks._load_all()["history"][-1]
    assert saved["status"] == "failed"
    assert saved["final_result"] == run.final_result


def test_waiting_task_can_be_cancelled_without_running_confirmed_action(tmp_path):
    run = TaskState(
        task_id="cancel-waiting",
        original_task="Create a protected file",
        status=TaskStatus.WAITING_CONFIRMATION,
    )
    orchestrator = AgentOrchestrator.__new__(AgentOrchestrator)
    orchestrator.active_runs = {run.task_id: run}
    orchestrator._run_state_lock = threading.RLock()
    orchestrator._terminal_event_lock = threading.RLock()
    orchestrator._terminal_events_emitted = set()
    orchestrator.ai = MagicMock()
    orchestrator.ai._notify_event = MagicMock()
    orchestrator.memory = None

    with patch("execution.terminal.cancel_all_processes"):
        result = orchestrator.cancel(run.task_id)

    assert "cancelled" in result.lower()
    assert run.status == TaskStatus.CANCELLED
    assert run.cancellation_requested is True
    assert not orchestrator.active_runs
    assert orchestrator.ai._notify_event.call_args[0][0]["event"] == "task_cancelled"
