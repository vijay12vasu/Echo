"""Isolated process-level restart handoff tests.

These tests deliberately use a per-test Local mutex and temporary handoff
directory. They never create, release, or inspect Echo's production mutex.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import pytest


ROOT = Path(__file__).resolve().parents[2]
HARNESS = Path(__file__).with_name("restart_process_helper.py")


def _events(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _wait_for_event(path, event, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events = _events(path)
        if any(item.get("event") == event for item in events):
            return events
        time.sleep(0.1)
    return _events(path)


@pytest.mark.skipif(os.name != "nt", reason="Windows named-mutex handoff")
def test_restart_replaces_process_and_reaches_qt_ready_without_touching_echo_mutex(tmp_path):
    mutex_name = f"Local\\Echo_RestartTest_{uuid.uuid4().hex}"
    event_file = tmp_path / "events.jsonl"
    command = [
        sys.executable, str(HARNESS), "--role", "parent",
        "--mutex-name", mutex_name,
        "--handoff-dir", str(tmp_path),
        "--events", str(event_file),
    ]

    old_process = subprocess.Popen(command, cwd=ROOT)
    try:
        old_exit_code = old_process.wait(timeout=25)
    except subprocess.TimeoutExpired:
        old_process.kill()
        old_exit_code = old_process.wait(timeout=5)
        pytest.fail(f"Isolated old process did not shut down; pid={old_process.pid}, exit={old_exit_code}")

    deadline = time.monotonic() + 20
    events = _events(event_file)
    while time.monotonic() < deadline and not any(event.get("event") == "replacement_exit" for event in events):
        time.sleep(0.1)
        events = _events(event_file)

    old_ready = next((item for item in events if item.get("event") == "old_ready"), None)
    old_stopped = next((item for item in events if item.get("event") == "old_stopped"), None)
    replacement_ready = next((item for item in events if item.get("event") == "replacement_ui_ready"), None)
    replacement_notice = next((item for item in events if item.get("event") == "replacement_notification_delivered"), None)
    replacement_exit = next((item for item in events if item.get("event") == "replacement_exit"), None)

    assert old_exit_code == 0
    assert old_ready and old_stopped
    assert any(item.get("event") == "legacy_status_update" and
               item.get("values", {}).get("message") == "Restarting..." for item in events)
    assert old_ready["pid"] == old_process.pid or old_ready.get("ppid") == old_process.pid
    old_actual_pid = old_ready["pid"]
    assert old_stopped["exit_code"] == 0
    assert replacement_ready, events
    assert replacement_exit and replacement_exit["exit_code"] == 0
    assert replacement_ready["pid"] not in (old_process.pid, old_actual_pid)
    assert replacement_ready["mutex_acquired"] is True
    assert replacement_ready["qt_event_loop_running"] is True
    assert replacement_ready["controller_initialized"] is True
    assert replacement_notice and replacement_notice["pid"] == replacement_ready["pid"]
    assert replacement_notice["notification_type"] == "restart_complete"
    old_exit_index = next(i for i, item in enumerate(events) if item.get("event") == "old_main_exit")
    notice_index = next(i for i, item in enumerate(events) if item.get("event") == "replacement_notification_delivered")
    assert old_exit_index < notice_index, "replacement must notify after the old process exits"
    assert not list(tmp_path.glob("handoff_*.ready")), "acceptance marker was not consumed"
    assert not list(tmp_path.glob("handoff_*.ui_ready")), "readiness marker was not consumed"

    lifecycle_log = (tmp_path / "lifecycle.log").read_text(encoding="utf-8")
    assert f"parent_pid={old_actual_pid}" in lifecycle_log
    assert "old Qt shutdown requested" in lifecycle_log
    assert "replacement READY" in lifecycle_log
    assert "--secret [redacted]" in lifecycle_log


@pytest.mark.parametrize("first_mode", ["startup_failure", "stall"])
@pytest.mark.skipif(os.name != "nt", reason="Windows named-mutex handoff")
def test_replacement_failure_or_readiness_timeout_recovers_once(tmp_path, first_mode):
    mutex_name = f"Local\\Echo_RestartRecovery_{uuid.uuid4().hex}"
    event_file = tmp_path / "events.jsonl"
    old_process = subprocess.Popen([
        sys.executable, str(HARNESS), "--role", "parent",
        "--mutex-name", mutex_name,
        "--handoff-dir", str(tmp_path),
        "--events", str(event_file),
        "--first-mode", first_mode,
        "--ui-ready-timeout", "0.5",
    ], cwd=ROOT)
    try:
        old_exit_code = old_process.wait(timeout=25)
    except subprocess.TimeoutExpired:
        old_process.kill()
        old_process.wait(timeout=5)
        pytest.fail(f"Recovery handoff did not terminate old process {old_process.pid}")

    events = _wait_for_event(event_file, "replacement_ui_ready")
    ready = [item for item in events if item.get("event") == "replacement_ui_ready"]
    ready_pid = ready[0]["pid"] if ready else None
    deadline = time.monotonic() + 10
    while ready_pid is not None and time.monotonic() < deadline:
        events = _events(event_file)
        if any(item.get("event") == "replacement_exit" and item.get("pid") == ready_pid for item in events):
            break
        time.sleep(0.1)
    notices = [item for item in events if item.get("event") == "replacement_notification_delivered"]
    exits = [item for item in events if item.get("event") == "replacement_exit"]
    assert old_exit_code == 0
    assert len(ready) == 1, events
    assert ready[0]["pid"] not in (old_process.pid, old_ready_pid) if (old_ready_pid := next((i["pid"] for i in events if i.get("event") == "old_ready"), None)) else ready[0]["pid"] != old_process.pid
    assert ready[0]["mutex_acquired"] and ready[0]["qt_event_loop_running"]
    assert len(notices) == 1 and notices[0]["pid"] == ready[0]["pid"]
    assert notices[0]["notification_type"] == "restart_recovered"
    assert any(item["pid"] == ready[0]["pid"] and item["exit_code"] == 0 for item in exits)
    assert any("recovery replacement reached READY" in line for line in
               (tmp_path / "lifecycle.log").read_text(encoding="utf-8").splitlines())
    assert not list(tmp_path.glob("handoff_*.ready"))
    assert not list(tmp_path.glob("handoff_*.ui_ready"))


@pytest.mark.skipif(os.name != "nt", reason="Windows named-mutex handoff")
def test_replacement_that_never_authenticates_leaves_old_process_running(tmp_path):
    mutex_name = f"Local\\Echo_RestartReject_{uuid.uuid4().hex}"
    event_file = tmp_path / "events.jsonl"
    old_process = subprocess.Popen([
        sys.executable, str(HARNESS), "--role", "parent",
        "--mutex-name", mutex_name,
        "--handoff-dir", str(tmp_path),
        "--events", str(event_file),
        "--first-mode", "reject",
    ], cwd=ROOT)
    try:
        old_exit_code = old_process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        old_process.kill()
        old_process.wait(timeout=5)
        pytest.fail("Old process did not remain recoverable after rejected handoff")

    events = _events(event_file)
    assert old_exit_code == 0
    assert any(item.get("event") == "old_ready" and item.get("mutex_acquired") for item in events)
    assert any(item.get("event") == "restart_error" for item in events)
    assert any(item.get("event") == "replacement_rejected_before_handoff" for item in events)
    lifecycle_log = (tmp_path / "lifecycle.log").read_text(encoding="utf-8")
    assert "old Qt shutdown requested" not in lifecycle_log


def test_duplicate_restart_request_is_rejected_without_launch(tmp_path):
    from execution.lifecycle import LifecycleManager, _RESTART_GUARD

    class StatusStub:
        def update_status(self, **_kwargs):
            return True

    manager = LifecycleManager(
        status_manager_instance=StatusStub(), handoff_dir=str(tmp_path),
    )
    assert _RESTART_GUARD.acquire(blocking=False)
    try:
        assert manager.restart_echo() is None
    finally:
        _RESTART_GUARD.release()
    assert "duplicate restart request rejected" in (tmp_path / "lifecycle.log").read_text(encoding="utf-8")
