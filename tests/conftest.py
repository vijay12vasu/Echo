"""Shared pytest configuration for Echo desktop tests."""

import os
import sys
import pytest
from PySide6.QtWidgets import QApplication

import config.constants as constants


@pytest.fixture(scope="session", autouse=True)
def ensure_qapplication():
    """Ensure a QApplication exists before any QCoreApplication-only test runs."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


@pytest.fixture(autouse=True)
def isolate_echo_database(tmp_path_factory, monkeypatch):
    """Redirect all Echo persistent paths to a per-test temp directory.

    Prevents any unit, integration, or regression test from mutating the live
    production ``database/`` folder even if the test omits explicit monkeypatching.
    """
    test_db_dir = str(tmp_path_factory.mktemp("echo_db"))
    test_logs_dir = str(tmp_path_factory.mktemp("echo_logs"))
    paths = {
        "DATABASE_DIR": test_db_dir,
        "PROFILE_FILE": os.path.join(test_db_dir, "profile.json"),
        "CONVERSATIONS_FILE": os.path.join(test_db_dir, "conversations.json"),
        "EVENTS_FILE": os.path.join(test_db_dir, "events.json"),
        "PROJECTS_FILE": os.path.join(test_db_dir, "projects.json"),
        "IDENTITY_FILE": os.path.join(test_db_dir, "identity.json"),
        "INTENTIONS_FILE": os.path.join(test_db_dir, "intentions.json"),
        "UI_STATE_FILE": os.path.join(test_db_dir, "ui_state.json"),
        "PROACTIVE_STATE_FILE": os.path.join(test_db_dir, "proactive_state.json"),
        "ROUTINES_FILE": os.path.join(test_db_dir, "routines.json"),
        "PLAYBOOK_FILE": os.path.join(test_db_dir, "playbook.json"),
        "STYLE_PROFILE_FILE": os.path.join(test_db_dir, "style_profile.json"),
        "LOGS_DIR": test_logs_dir,
        "AI_TIMING_LOG_FILE": os.path.join(test_logs_dir, "ai.log"),
    }

    for attr, value in paths.items():
        monkeypatch.setattr(constants, attr, value, raising=False)

    module_bindings = {
        "brain.cognition.conversation_state": ("DATABASE_DIR",),
        "brain.cognition.summarizer": ("DATABASE_DIR",),
        "brain.memory.knowledge_base": ("DATABASE_DIR",),
        "brain.memory.semantic_cache": ("DATABASE_DIR",),
        "brain.memory.task_memory": ("DATABASE_DIR",),
        "brain.memory.conversation_memory": ("CONVERSATIONS_FILE",),
        "brain.memory.profile_memory": ("PROFILE_FILE",),
        "brain.memory.event_memory": ("EVENTS_FILE",),
        "brain.memory.project_memory": ("PROJECTS_FILE",),
        "brain.memory.identity_memory": ("IDENTITY_FILE",),
        "brain.memory.intention_memory": ("INTENTIONS_FILE",),
        "brain.cognition.proactive_engine": ("PROACTIVE_STATE_FILE",),
        "execution.routines": ("ROUTINES_FILE",),
        "brain.memory.playbook": ("PLAYBOOK_FILE",),
        "brain.memory.style_profile": ("STYLE_PROFILE_FILE",),
        "interfaces.qt_chat": ("UI_STATE_FILE",),
    }

    for mod_name, attrs in module_bindings.items():
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        for attr in attrs:
            monkeypatch.setattr(mod, attr, paths[attr], raising=False)
