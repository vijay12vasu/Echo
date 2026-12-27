"""Regression suite for Echo's local read-only drive & junk storage analyzer."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from brain.ai.health import ProviderHealthManager
from brain.ai.registry import CapabilityRegistry
from brain.ai.router import AIRouter, _extract_drive_analysis_target, requires_internet
from brain.ai.tool_executor import ToolExecutor
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS, TOOL_FUNCTIONS
from brain.brain import Brain
from brain.cognition.personality_engine import PersonalityEngine
from config.permissions import REQUIRES_CONFIRMATION
from execution.storage_analyzer import analyze_drive_storage


def test_drive_analyzer_tool_registered_and_read_only():
    assert "analyze_drive_storage" in TOOL_FUNCTIONS
    assert any(s["function"]["name"] == "analyze_drive_storage" for s in CANONICAL_TOOL_SCHEMAS)
    assert "analyze_drive_storage" not in REQUIRES_CONFIRMATION
    CapabilityRegistry._instance = None
    reg = CapabilityRegistry()
    cap = reg.capabilities["windows_local_inspection"]
    assert "analyze_drive_storage" in cap.tools


def test_drive_analysis_routes_locally_without_cloud_calls():
    statuses = []
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = MagicMock()
    router.tool_executor.execute.side_effect = lambda name, args: json.dumps({
        "success": True,
        "operation": name,
        "drive": f"{args.get('drive', 'C')}:",
        "summary": f"**Drive {args.get('drive', 'C')}: Usage**: 100 GB used",
    })
    router.tool_executor.take_pending.return_value = None
    router.health = ProviderHealthManager()
    router.force_local_mode = False
    router.override_provider = None
    router.online_provider_available = True
    router.on_status = statuses.append
    router.on_progress = None
    router.last_used_provider = None
    router.last_used_status = None
    router.groq = MagicMock()
    router.cerebras = MagicMock()
    router.gemini = MagicMock()
    router.local_qwen = MagicMock()
    router.ollama = MagicMock()
    router.providers = {"groq": router.groq, "cerebras": router.cerebras, "gemini": router.gemini}

    brain = Brain.__new__(Brain)
    brain.ai = router
    brain.tool_executor = router.tool_executor
    brain.memory = MagicMock()
    brain.memory.conversation.save.return_value = ("s1", None)
    brain.memory.profile.preferences.return_value = []
    brain.conversation_state = MagicMock()
    brain.summarizer = None
    brain.orchestrator = None
    brain.personality = PersonalityEngine(brain.memory)
    brain._pending_action = None
    brain._answer_proactive_history = lambda _m: None

    cases = [
        ("analyse my c drive and say what are tthe studd need to delete..and which all useless", "C"),
        ("what is filling up my D drive?", "D"),
        ("scan C drive for junk files", "C"),
    ]
    for idx, (prompt, expected_drive) in enumerate(cases):
        assert not requires_internet(prompt)
        router.online_provider_available = (idx != 2)
        reply = brain.think(prompt)
        assert f"Drive {expected_drive}:" in reply
        last_call = router.tool_executor.execute.call_args_list[-1]
        assert last_call.args == ("analyze_drive_storage", {"drive": expected_drive})

    router.groq.chat_with_tools.assert_not_called()
    router.cerebras.chat_with_tools.assert_not_called()
    router.gemini.chat_with_tools.assert_not_called()
    assert statuses == ["Local • Tools", "Local • Tools", "Offline • Local • Tools"]


def test_drive_analysis_non_regression_on_delete_and_basic_storage():
    assert _extract_drive_analysis_target("delete the echotest folder on my desktop", "delete the EchoTest folder on my Desktop") is None
    assert _extract_drive_analysis_target("how much storage do i have", "how much storage do I have?") is None
    assert _extract_drive_analysis_target("drive storage on c drive", "What is the drive storage on my C drive?") is None

    router = AIRouter.__new__(AIRouter)
    router.tool_executor = MagicMock()
    router.tool_executor.execute.return_value = json.dumps({"success": True, "requires_confirmation": True})
    router.memory = MagicMock()

    _res_del, tools_del = router._deterministic_route("delete the EchoTest folder on my Desktop")
    assert tools_del == ["delete_folder"]
    router.tool_executor.execute.assert_called_with("delete_folder", {"path": r"Desktop\EchoTest"})

    router.tool_executor.execute.return_value = json.dumps({
        "success": True, "ram_total_bytes": 16 * 1024**3,
        "local_drives": [{"drive": "C:", "total_bytes": 256 * 1024**3, "free_bytes": 50 * 1024**3}],
    })
    _res_stor, tools_stor = router._deterministic_route("how much storage do I have?")
    assert tools_stor == ["get_system_information"]

    # Conceptual drive question must NOT trigger storage analyzer
    assert router._deterministic_route("How does a hard drive work?") is None


def test_storage_analyzer_isolated_tmp_tree_read_only_and_protected_exclusions(tmp_path, monkeypatch):
    # Create an isolated directory layout mapped to drive letter via tmp_path
    home_dir = tmp_path / "Users" / "testuser"
    temp_dir = tmp_path / "Temp"
    local_app = home_dir / "AppData" / "Local"
    downloads = home_dir / "Downloads"
    videos = home_dir / "Videos"
    pip_cache = local_app / "pip" / "Cache"
    crash_dumps = local_app / "CrashDumps"

    # Simulated protected folders that MUST NEVER be recommended
    echo_models = home_dir / "Documents" / "models"
    echo_db = home_dir / "Documents" / "database"
    echo_llama = home_dir / "Documents" / "llama_cpp"
    echo_runtime = home_dir / "Documents" / "echo_runtime"

    for d in (temp_dir, downloads, videos, pip_cache, crash_dumps, echo_models, echo_db, echo_llama, echo_runtime):
        d.mkdir(parents=True, exist_ok=True)

    # Create junk/cache files (sparse/real bytes via seek+write for realistic size with zero bloat)
    junk_temp = temp_dir / "stale.tmp"
    junk_temp.write_bytes(b"a" * (2 * 1024 * 1024))
    pip_whl = pip_cache / "cached.whl"
    pip_whl.write_bytes(b"b" * (3 * 1024 * 1024))
    dump_file = crash_dumps / "app.dmp"
    dump_file.write_bytes(b"c" * (1 * 1024 * 1024))

    # Sparse large installer (60 MB) and large video (120 MB)
    installer = downloads / "setup_app.exe"
    with open(installer, "wb") as f:
        f.truncate(60 * 1024 * 1024)
    big_video = videos / "recording.mp4"
    with open(big_video, "wb") as f:
        f.truncate(120 * 1024 * 1024)

    # Protected Echo payload (150 MB) that MUST be skipped cleanly
    protected_gguf = echo_models / "qwen.gguf"
    with open(protected_gguf, "wb") as f:
        f.truncate(150 * 1024 * 1024)
    protected_db = echo_db / "knowledge.db"
    protected_db.write_bytes(b"x" * (5 * 1024 * 1024))

    drive_letter = os.path.splitdrive(str(tmp_path))[0].rstrip(":").upper() or "C"
    fake_usage = SimpleNamespace(total=250 * 1024**3, used=150 * 1024**3, free=100 * 1024**3, percent=60.0)
    monkeypatch.setattr("execution.storage_analyzer.psutil.disk_usage", lambda _p: fake_usage)

    res = analyze_drive_storage(
        drive_letter,
        home_dir=str(home_dir),
        system_drive=f"{drive_letter}:",
        temp_dir=str(temp_dir),
        local_appdata_dir=str(local_app),
        time_budget_seconds=4.5,
        include_recycle_bin=False,
    )

    assert res["success"] is True
    labels = {item["label"]: item["size_bytes"] for item in res["safe_to_clean"]}
    assert labels["User Temp"] == 2 * 1024 * 1024
    assert labels["pip Cache"] == 3 * 1024 * 1024
    assert labels["Crash Dumps"] == 1 * 1024 * 1024
    assert labels["Large Downloads Installers/Archives (>=50 MB)"] == 60 * 1024 * 1024
    assert res["total_reclaimable_bytes"] == 66 * 1024 * 1024

    folder_names = [f["name"] for f in res["large_folders"]]
    assert "Videos" in folder_names
    large_file_names = [f["name"] for f in res["large_files"]]
    assert "recording.mp4" in large_file_names
    assert "qwen.gguf" not in large_file_names
    assert not any(
        any(prot in item["path"].lower() for prot in ("models", "database", "llama_cpp", "echo_runtime"))
        for item in (*res["safe_to_clean"], *res["large_folders"], *res["large_files"])
    )
    assert "Nothing was deleted automatically" in res["summary"]

    # Confirm strictly read-only: every file created still exists untouched
    for p in (junk_temp, pip_whl, dump_file, installer, big_video, protected_gguf, protected_db):
        assert p.exists()


def test_live_readonly_c_drive_smoke_under_budget():
    te = ToolExecutor()
    raw = te.execute("analyze_drive_storage", {"drive": "C"})
    data = json.loads(raw)
    assert data["success"] is True
    assert data["drive"] == "C:"
    assert data["elapsed_seconds"] < 6.0
    assert "**Drive C: Usage**" in data["summary"]
    assert "**Safe to Clean (Junk & Caches)**" in data["summary"]
    assert "**Large Items to Review**" in data["summary"]
