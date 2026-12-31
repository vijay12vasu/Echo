"""Regression tests for Wave 1 OpenUltron-inspired features:
1. Pre-cloud secret, OTP & Luhn card scrubber (local stays unredacted)
2. 100% local screen & attachment vision (Ollama Vision + honest OCR fallback)
3. Zero-AI user routines, local clipboard reader, and safe close_application
4. No-rescan follow-ups on existing file/startup lists
"""

import json
import os
from unittest.mock import MagicMock, patch

from brain.ai import tools as tools_mod
from brain.ai.privacy_scrubber import (
    luhn_check,
    scrub_messages_for_cloud,
    scrub_text_for_cloud,
)
from brain.ai.router import AIRouter, parse_file_category_query
from brain.ai.tool_executor import ToolExecutor
from brain.brain import Brain
from brain.cognition.context_analyzer import ContextAnalyzer
from brain.cognition.intent_classifier import IntentClassifier
from brain.cognition.personality_engine import PersonalityEngine
from brain.cognition.profile_extractor import ProfileExtractor
from brain.memory.memory import Memory
from execution import applications as apps_mod
from execution import clipboard as clipboard_mod
from execution import screen_vision as vision_mod


def _make_router_with_providers(mem=None):
    router = AIRouter.__new__(AIRouter)
    router.memory = mem or Memory()
    router.conversation_state = None
    router.tool_executor = ToolExecutor()
    router.force_local_mode = False
    router.online_provider_available = True
    router.override_provider = None
    router.last_used_provider = None
    router.last_used_status = None
    router._last_notified_route = None
    router._last_used_status = None
    router.on_status = None
    router._status_listeners = []
    router.providers = {}
    router.ollama = MagicMock(is_offline=True)
    router.consecutive_failures = 0
    router._fallback_idx = 0
    from brain.ai.health import ProviderHealthManager
    router.health = ProviderHealthManager()
    return router


def test_pre_cloud_scrubber_redacts_keys_otp_cards_and_leaves_local_unredacted():
    # Known synthetic Luhn-valid Visa-shaped test number (not a real account)
    luhn_card = "4111-1111-1111-1111"
    non_luhn = "4111-1111-1111-1112"
    assert luhn_check("4111111111111111") is True
    assert luhn_check("4111111111111112") is False

    raw = (
        "Debug keys nvapi-1234567890abcdef sk-proj-abcdef123456 gsk_abcdef12345678 "
        "AIzaSyDummyGoogleKey123456 ghp_1234567890abcdef1234 Bearer eyJheader12.payload34.sig56 "
        f"Your OTP is 482913, password=hunter2, card {luhn_card}, order id {non_luhn}, "
        "file size 3.7 GB in 2026 and 15 * 14 = 210."
    )
    scrubbed = scrub_text_for_cloud(raw)
    for secret_tok in ("nvapi-1234567890abcdef", "sk-proj-abcdef123456", "gsk_abcdef12345678",
                       "AIzaSyDummyGoogleKey123456", "ghp_1234567890abcdef1234", "482913", "hunter2", luhn_card):
        assert secret_tok not in scrubbed
    assert "[REDACTED_API_KEY]" in scrubbed
    assert "[REDACTED_OTP]" in scrubbed
    assert "[REDACTED_CARD]" in scrubbed
    assert "[REDACTED_SECRET]" in scrubbed
    # Regular numbers, sizes, dates, and non-Luhn IDs stay intact
    assert "3.7 GB" in scrubbed
    assert "2026" in scrubbed
    assert "15 * 14 = 210" in scrubbed
    assert non_luhn in scrubbed

    # Verify AIRouter scrubs cloud prompt+messages while keeping local providers unredacted
    router = _make_router_with_providers()
    seen_cloud = {}
    cloud_groq = MagicMock()
    cloud_groq.CAPABILITIES = {"chat": True, "tools": True}
    cloud_groq.model = "qwen/qwen3-32b"
    cloud_groq.is_healthy.return_value = True

    def _fake_cloud_tools(prompt, tools, tool_executor, timeout=None, messages=None):
        seen_cloud["prompt"] = prompt
        seen_cloud["messages"] = messages
        return "Cloud reply", []

    cloud_groq.chat_with_tools.side_effect = _fake_cloud_tools
    router.providers["groq"] = cloud_groq

    secret_msg = "Check token gsk_secretTestKey12345 and OTP 918273"
    msgs = [{"role": "user", "content": secret_msg}]
    res, _ = router.generate_with_tools(secret_msg, tools=[], messages=msgs)
    assert res == "Cloud reply"
    assert "gsk_secretTestKey12345" not in seen_cloud["prompt"]
    assert "918273" not in seen_cloud["prompt"]
    assert "gsk_secretTestKey12345" not in seen_cloud["messages"][0]["content"]
    assert "[REDACTED_API_KEY]" in seen_cloud["messages"][0]["content"]
    assert "[REDACTED_OTP]" in seen_cloud["messages"][0]["content"]

    # Local provider receives original unredacted prompt + messages
    router_local = _make_router_with_providers()
    router_local.force_local_mode = True
    seen_local = {}
    local_qwen = MagicMock()
    local_qwen.CAPABILITIES = {"chat": True, "tools": True, "offline": True}
    local_qwen.is_healthy.return_value = True

    def _fake_local_tools(prompt, tools, tool_executor, timeout=None, messages=None):
        seen_local["prompt"] = prompt
        seen_local["messages"] = messages
        return "Local reply", []

    local_qwen.chat_with_tools.side_effect = _fake_local_tools
    router_local.providers["local_qwen"] = local_qwen
    router_local.generate_with_tools(secret_msg, tools=[], messages=msgs)
    assert "gsk_secretTestKey12345" in seen_local["prompt"]
    assert "918273" in seen_local["messages"][0]["content"]


def test_local_screen_and_attachment_vision_with_honest_ocr_fallback(tmp_path, monkeypatch):
    # Create a tiny valid PNG file via Pillow
    from PIL import Image
    shot_path = tmp_path / "screen_sample.png"
    Image.new("RGB", (64, 64), color=(10, 20, 30)).save(shot_path)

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
    b.ai = _make_router_with_providers(b.memory)
    b.ai.tool_executor = b.tool_executor
    statuses = []
    b.ai.on_status = statuses.append
    # Ensure cloud LLMs are NEVER called for local screen or image attachment vision
    cloud_spy = MagicMock(side_effect=AssertionError("Cloud LLM must NOT be called for local vision!"))
    b.ai.generate_with_tools = cloud_spy

    # Case A: Local Ollama vision model installed -> uses Ollama vision cleanly
    monkeypatch.setattr(vision_mod, "capture_screen_local", lambda hide_echo_window=True: str(shot_path))
    monkeypatch.setattr(vision_mod, "detect_ollama_vision_model", lambda host=vision_mod.OLLAMA_HOST: "qwen3.5:2b")
    ollama_calls = []

    def _fake_ollama_vision(img_b64, question, model, host=vision_mod.OLLAMA_HOST, timeout=45.0):
        ollama_calls.append((model, question, len(img_b64) > 10))
        return "You have VS Code open showing router.py with no visible errors."

    monkeypatch.setattr(vision_mod, "_call_ollama_vision", _fake_ollama_vision)

    screen_ans = b.think("what's on my screen?")
    assert "VS Code open" in screen_ans
    assert ollama_calls and ollama_calls[-1][0] == "qwen3.5:2b"
    assert any("Local • Vision" in s for s in statuses)
    cloud_spy.assert_not_called()

    # Case B: Attached image via === ATTACHMENTS === -> routes locally to analyze_image_locally
    att_msg = (
        f"Explain this screenshot\n\n=== ATTACHMENTS ===\n"
        f"[Attachment: screen_sample.png (1.0 KB) - Path: {shot_path}]\n"
        f"Image Details: 64x64 px, Color mode: RGB, Stored locally.\n"
    )
    att_ans = b.think(att_msg)
    assert "VS Code open" in att_ans
    assert len(ollama_calls) == 2
    cloud_spy.assert_not_called()

    # Case C: No local vision model installed -> clean OCR + window summary without nag, plus optional hint when OCR empty
    monkeypatch.setattr(vision_mod, "detect_ollama_vision_model", lambda host=vision_mod.OLLAMA_HOST: None)
    monkeypatch.setattr(vision_mod, "extract_ocr_text_local", lambda image_path, max_chars=1500: "TypeError: cannot unpack None")
    monkeypatch.setattr(vision_mod, "_local_active_window_summary", lambda *args, **kwargs: "PowerShell — pytest")

    fallback_ans = b.think("read my screen")
    assert "TypeError: cannot unpack None" in fallback_ans
    assert "ollama pull" not in fallback_ans
    assert not fallback_ans.strip().startswith("{")

    monkeypatch.setattr(vision_mod, "extract_ocr_text_local", lambda image_path, max_chars=1500: "")
    empty_ocr_ans = b.think("read my screen")
    assert "ollama pull qwen3.5:2b" in empty_ocr_ans
    cloud_spy.assert_not_called()


def test_zero_ai_routines_clipboard_and_safe_close_app(monkeypatch):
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
    b.ai = _make_router_with_providers(b.memory)
    b.ai.tool_executor = b.tool_executor
    b.ai.generate_with_tools = MagicMock(side_effect=AssertionError("LLM must NOT be called for zero-AI routines!"))

    exec_calls = []
    orig_execute = b.tool_executor.execute

    def _spy_execute(tool_name, args=None):
        exec_calls.append((tool_name, dict(args or {})))
        if tool_name in {"set_brightness", "set_mute", "open_application"}:
            return json.dumps({"success": True, "summary": f"Mocked {tool_name} -> {args}"})
        return orig_execute(tool_name, args)

    b.tool_executor.execute = _spy_execute

    # 1. Create -> List -> Run -> Delete routine with 0 LLM calls
    created = b.think("when I say focus mode, set brightness to 40, mute volume, open VS Code")
    assert 'Saved routine "focus mode"' in created

    listed = b.think("list routines")
    assert '"focus mode"' in listed

    ran = b.think("focus mode")
    assert 'Ran routine "focus mode"' in ran
    assert [c[0] for c in exec_calls] == ["set_brightness", "set_mute", "open_application"]
    assert exec_calls[0][1] == {"level": 40}
    assert exec_calls[1][1] == {"muted": True}
    assert exec_calls[2][1] == {"app_name": "VS Code"}

    deleted = b.think("delete routine focus mode")
    assert 'Deleted routine "focus mode"' in deleted

    # 2. Local clipboard reader
    monkeypatch.setattr(clipboard_mod, "read_clipboard", lambda: "Sample clipboard text 42")
    clip_reply = b.think("what's in my clipboard?")
    assert "Sample clipboard text 42" in clip_reply

    # 3. close_application blocks critical OS processes and Echo itself, closes normal app cleanly
    for protected in ("explorer.exe", "csrss.exe", "lsass.exe", "wininit.exe", "svchost.exe", "System", "pythonw", "echo"):
        blocked = apps_mod.close_application(protected)
        assert "Refused to close protected system or Echo process" in blocked

    fake_proc = MagicMock()
    fake_proc.info = {"pid": 999999, "name": "notepad.exe"}
    monkeypatch.setattr(apps_mod, "discover_application", lambda name: r"C:\Windows\System32\notepad.exe" if "notepad" in name.lower() else None)
    monkeypatch.setattr(apps_mod.psutil, "process_iter", lambda attrs=None: [fake_proc])
    closed_msg = b.think("close notepad")
    assert "Closed notepad." in closed_msg
    fake_proc.terminate.assert_called_once()


def test_no_rescan_followups_answer_from_context_without_disk_scan(monkeypatch):
    # Direct parser check
    assert parse_file_category_query("which of those movies are Tamil?") is None
    assert parse_file_category_query("only 2026 movies from that list") is None
    assert parse_file_category_query("how many of those are above 3 GB?") is None
    assert parse_file_category_query("how many pdfs do i have?") == {"category": "pdfs", "scope": "all"}
    assert parse_file_category_query("scan movies again") is not None

    scan_calls = []
    startup_calls = []

    def _fake_scan(category, scope="all", max_results=60, min_size_mb=0.0, deep=False):
        scan_calls.append((category, scope, deep))
        items = [
            {"name": "Khalifa The Ruler (2026) Tamil.mkv", "path": "D:\\Movies\\Khalifa.mkv", "size_bytes": int(3.2 * 1024**3)},
            {"name": "Meesaya Murukku 2 (2026) Tamil.mkv", "path": "D:\\Movies\\MM2.mkv", "size_bytes": int(3.2 * 1024**3)},
            {"name": "Obsession (2026) English.mkv", "path": "D:\\Movies\\Obsession.mkv", "size_bytes": int(1.9 * 1024**3)},
        ]
        return json.dumps({
            "success": True,
            "operation": "scan_user_files_by_category",
            "category": category,
            "scope": scope,
            "deep": bool(deep),
            "total_count": len(items),
            "count": len(items),
            "items": items,
            "summary": "Found 3 movies:\n1. Khalifa The Ruler (2026) Tamil.mkv (3.2 GB)\n2. Meesaya Murukku 2 (2026) Tamil.mkv (3.2 GB)\n3. Obsession (2026) English.mkv (1.9 GB)",
        })

    def _fake_startup(query="", limit=100):
        startup_calls.append((query, limit))
        return json.dumps({
            "success": True,
            "operation": "get_startup_apps",
            "apps": [
                {"name": "OneDrive", "source": "Registry (HKCU)", "publisher": "Microsoft"},
                {"name": "Spotify", "source": "Registry (HKCU)", "publisher": "Spotify"},
            ],
            "summary": "Startup apps (2):\n1. OneDrive [Microsoft]\n2. Spotify [Spotify]",
        })

    monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, "scan_user_files_by_category", _fake_scan)
    monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, "get_startup_apps", _fake_startup)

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
    b.ai = _make_router_with_providers(b.memory)
    b.ai.tool_executor = b.tool_executor

    seen_followup = []

    def _fake_chat(prompt, tools=None, is_planning=False, on_chunk=None, on_reset=None, messages=None):
        seen_followup.append((tools or [], messages or []))
        return "From that list, Khalifa The Ruler (2026) and Meesaya Murukku 2 (2026) are Tamil.", []

    b.ai.generate_with_tools = _fake_chat

    # 1. Initial movie scan runs once
    r1 = b.think("how many movies do i have?")
    assert "Khalifa The Ruler" in r1
    assert len(scan_calls) == 1

    # 2. Analytical follow-ups do NOT re-scan disk AND receive full list items in unified messages!
    for q in ("which of those movies are Tamil?", "only 2026 movies from that list", "how many of those are above 3 GB?"):
        ans = b.think(q)
        assert "Khalifa The Ruler" in ans
        assert len(scan_calls) == 1
        tools_offered, msgs = seen_followup[-1]
        assert "scan_user_files_by_category" not in {t.__name__ for t in tools_offered}
        sys_text = "\n".join(m["content"] for m in msgs if m["role"] == "system")
        assert "LATEST TOOL LIST DATA" in sys_text
        assert "Obsession (2026) English.mkv" in sys_text

    # 3. Startup apps scan once, then filter follow-up does NOT rescan startup entries
    s1 = b.think("what apps run on startup?")
    assert "OneDrive" in s1
    assert len(startup_calls) == 1
    b.think("which startup apps are from Microsoft?")
    assert len(startup_calls) == 1
    assert "get_startup_apps" not in {t.__name__ for t in seen_followup[-1][0]}

    # 4. Explicit new category still triggers scan_user_files_by_category normally
    b.think("how many pdfs do i have?")
    assert len(scan_calls) == 2
    assert scan_calls[-1][0] == "pdfs"
