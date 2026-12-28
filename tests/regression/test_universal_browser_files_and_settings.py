import json
import os
from types import SimpleNamespace

import pytest


def test_uia_list_browser_tabs_multi_profile_and_multi_browser(monkeypatch):
    import execution.browser_uia as bu

    windows = [
        {"browser": "chrome", "window_title": "GitHub - Google Chrome - Personal", "window_hwnd": 101, "pid": 4001, "minimized": False},
        {"browser": "chrome", "window_title": "Work Mail - Google Chrome - Work", "window_hwnd": 102, "pid": 4001, "minimized": False},
        {"browser": "edge", "window_title": "Microsoft Learn - Microsoft Edge", "window_hwnd": 201, "pid": 5002, "minimized": False},
        {"browser": "firefox", "window_title": "MDN Web Docs — Mozilla Firefox", "window_hwnd": 301, "pid": 6003, "minimized": True},
    ]
    monkeypatch.setattr(bu, "_enumerate_browser_windows", lambda browser_filter=None: [
        w for w in windows if not browser_filter or w["browser"] == browser_filter
    ])

    class _FakeTabItem:
        def __init__(self, title, selected=False):
            self.ControlType = 50019  # TabItemControl
            self.Name = title
            self._selected = selected

        def GetSelectionItemPattern(self):
            return SimpleNamespace(IsSelected=self._selected)

    class _FakeAuto:
        class ControlType:
            TabItemControl = 50019

        @staticmethod
        def ControlFromHandle(hwnd):
            mapping = {
                101: [_FakeTabItem("GitHub Dashboard", True), _FakeTabItem("Pull Requests")],
                102: [_FakeTabItem("Work Mail", True)],
                201: [_FakeTabItem("Microsoft Learn", True)],
                301: [_FakeTabItem("MDN Web Docs", True)],
            }
            return SimpleNamespace(GetChildren=lambda: mapping.get(hwnd, []))

    from contextlib import contextmanager

    @contextmanager
    def _fake_scope():
        yield _FakeAuto

    monkeypatch.setattr(bu, "_uia_com_scope", _fake_scope)

    all_tabs = bu.uia_list_browser_tabs()
    browsers = [t["browser"] for t in all_tabs]
    titles = [t["title"] for t in all_tabs]
    assert browsers == ["chrome", "chrome", "chrome", "edge", "firefox"]
    assert titles == ["GitHub Dashboard", "Pull Requests", "Work Mail", "Microsoft Learn", "MDN Web Docs"]

    edge_only = bu.uia_list_browser_tabs(browser_filter="edge")
    assert len(edge_only) == 1 and edge_only[0]["title"] == "Microsoft Learn"


def test_uia_active_page_redacts_passwords_skips_chrome_urls_and_caps_12k(monkeypatch):
    import execution.browser_uia as bu
    import execution.chrome_native as cn

    monkeypatch.setattr(bu, "_enumerate_browser_windows", lambda browser_filter=None: [
        {"browser": "chrome", "window_title": "Docs - Google Chrome", "window_hwnd": 111, "pid": 4001, "minimized": False}
    ])

    class _Node:
        def __init__(self, ctype, name, children=None, val=None, is_pwd=False, offscreen=False):
            self.ControlType = ctype
            self.Name = name
            self._children = children or []
            self._val = val
            self.IsPassword = is_pwd
            self.IsOffscreen = offscreen

        def GetChildren(self):
            return self._children

        def GetValuePattern(self):
            if self._val is None:
                raise RuntimeError("no value")
            return SimpleNamespace(Value=self._val)

    class _FakeAuto:
        class ControlType:
            TabItemControl = 50019
            EditControl = 50004
            DocumentControl = 50030
            TextControl = 50020
            HyperlinkControl = 50005
            ButtonControl = 50000
            HeaderControl = 50034
            ListItemControl = 50007

        @classmethod
        def ControlFromHandle(cls, hwnd):
            ct = cls.ControlType
            if getattr(cls, "_restricted", False):
                return _Node(0, "Root", [
                    _Node(ct.EditControl, "Address and search bar", val="chrome://settings"),
                    _Node(ct.DocumentControl, "Settings", [_Node(ct.TextControl, "Should never leak")]),
                ])
            return _Node(0, "Root", [
                _Node(ct.EditControl, "Address and search bar", val="https://docs.example.com/guide"),
                _Node(ct.DocumentControl, "Guide", [
                    _Node(ct.TextControl, "Public intro"),
                    _Node(ct.EditControl, "Password", val="supersecret123", is_pwd=True),
                    _Node(ct.TextControl, "Hidden offscreen text", offscreen=True),
                    _Node(ct.TextControl, "B" * 15000),
                ]),
            ])

    from contextlib import contextmanager

    @contextmanager
    def _fake_scope():
        yield _FakeAuto

    monkeypatch.setattr(bu, "_uia_com_scope", _fake_scope)

    page = bu.uia_get_active_browser_page(include_content=True)
    assert page["ok"] is True
    assert page["url"] == "https://docs.example.com/guide"
    assert "Public intro" in page["text"]
    assert "supersecret123" not in page["text"]
    assert "Hidden offscreen text" not in page["text"]
    assert len(page["text"]) == 12000

    _FakeAuto._restricted = True
    restricted_page = bu.uia_get_active_browser_page(include_content=True)
    assert restricted_page["ok"] is False
    assert "restricted" in restricted_page["error"].lower()


def test_zero_extension_browser_routing_and_echo_box_isolation(tmp_path, monkeypatch):
    from brain.ai.router import AIRouter, parse_casual_box_request, parse_temp_box_leader_command
    from brain.ai.tool_executor import ToolExecutor
    from brain.brain import Brain
    from brain.cognition.context_analyzer import ContextAnalyzer
    from brain.cognition.intent_classifier import IntentClassifier
    from brain.cognition.personality_engine import PersonalityEngine
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory
    import execution.browser_uia as bu
    import execution.chrome_native as cn

    monkeypatch.setattr(cn, "_get_chrome_ipc", lambda: None)

    monkeypatch.setattr(bu, "uia_list_browser_tabs", lambda browser_filter=None, timeout=3.0: [
        {"browser": "chrome", "window_title": "GitHub - Chrome", "window_hwnd": 1, "tab_index": 1, "title": "GitHub", "active": True},
        {"browser": "edge", "window_title": "YouTube - Edge", "window_hwnd": 2, "tab_index": 1, "title": "YouTube", "active": False},
    ] if browser_filter != "edge" else [
        {"browser": "edge", "window_title": "YouTube - Edge", "window_hwnd": 2, "tab_index": 1, "title": "YouTube", "active": True},
    ])
    monkeypatch.setattr(bu, "uia_get_active_browser_page", lambda browser_filter=None, include_content=True, timeout=3.0: {
        "ok": True,
        "browser": "chrome",
        "window_hwnd": 1,
        "title": "GitHub",
        "url": "https://github.com/trending",
        "text": "Trending repositories on GitHub today.",
    })
    monkeypatch.setattr(bu, "uia_switch_browser_tab", lambda query, browser_filter=None, timeout=3.0: {
        "ok": True, "browser": browser_filter or "chrome", "title": f"Matched {query}", "tab_index": 1, "window_hwnd": 1,
    })
    monkeypatch.setattr(bu, "uia_close_browser_tab", lambda query=None, browser_filter=None, timeout=3.0: {
        "ok": True, "browser": browser_filter or "chrome", "title": query or "Active Tab", "window_hwnd": 1,
    })

    mem = SimpleNamespace(
        conversation=ConversationMemory(),
        profile=ProfileMemory(),
        projects=ProjectMemory(),
        events=EventMemory(),
        tasks=TaskMemory(),
        knowledge=KnowledgeBase(start_background=False),
    )
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = ToolExecutor()
    router.providers = {}
    router.memory = mem
    router.conversation_state = None
    router.on_status = None
    router.on_progress = None
    router.force_local_mode = False
    router.online_provider_available = True

    for q in ("list chrome tabs", "list browser tabs", "what tabs are open", "show open edge tabs"):
        res, tools = router._deterministic_route(q)
        assert tools == ["chrome_list_tabs"]
        assert "Open Browser Tabs:" in res
        assert "extension not connected" not in res.lower()

    res_page, tools_page = router._deterministic_route("what page am i on")
    assert tools_page == ["chrome_get_active_page"]
    assert "GitHub" in res_page and "https://github.com/trending" in res_page

    res_sw, tools_sw = router._deterministic_route("switch to github tab")
    assert tools_sw == ["chrome_switch_tab"]
    assert "Matched github" in res_sw

    res_cl, tools_cl = router._deterministic_route("close youtube tab in chrome")
    assert tools_cl == ["chrome_close_tab"]
    assert "Closed" in res_cl and "youtube" in res_cl

    # Summarize via Brain with UIA (extension completely disconnected)
    captured = []
    b = object.__new__(Brain)
    b.running = False
    b.memory = mem
    b.personality = PersonalityEngine(mem)
    b.tool_executor = ToolExecutor()
    b.intent_classifier = IntentClassifier()
    b.context_analyzer = ContextAnalyzer(mem)
    b.conversation_state = None
    b.orchestrator = None
    b.proactive_engine = None
    b._pending_action = None
    b.ai = SimpleNamespace(
        online_provider_available=True,
        force_local_mode=False,
        _notify=lambda _lbl: None,
        _deterministic_route=lambda _p: None,
        generate_with_tools=lambda prompt, tools=None, on_chunk=None, on_reset=None: (captured.append(prompt) or "GitHub trending repositories summary.", []),
    )
    summary = b.think("summarize this page", ephemeral=True)
    assert "GitHub trending repositories" in summary
    assert captured and "=== ACTIVE CHROME PAGE ===" in captured[-1]
    assert "Trending repositories on GitHub today." in captured[-1]

    # Isolation Regression: Echo box commands stay 100% Echo-only (0 browser calls)
    assert parse_casual_box_request("create 3 box") == 3
    assert parse_temp_box_leader_command("close all box") == {"action": "close_all"}
    assert parse_temp_box_leader_command("delete unused echochats") == {"action": "close_unused"}
    assert parse_temp_box_leader_command("close box 2") == {"action": "close_one", "box_number": 2}


def test_smart_file_category_search_and_followup_recall(tmp_path, monkeypatch):
    import execution.files as files_mod
    from brain.ai.router import AIRouter
    from brain.ai.tool_executor import ToolExecutor
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory

    fake_home = tmp_path / "UserHome"
    movies_dir = tmp_path / "D_Drive" / "Movies"
    docs_dir = tmp_path / "D_Drive" / "Docs"
    music_dir = fake_home / "Music"
    appdata_noise = fake_home / "AppData" / "Local" / "Cache"
    movies_dir.mkdir(parents=True)
    docs_dir.mkdir(parents=True)
    music_dir.mkdir(parents=True)
    appdata_noise.mkdir(parents=True)

    # 2 real movies (>= 100 MB sparse files cleanly created with seek) + 1 tiny WhatsApp clip (< 100 MB) + 1 noisy AppData mp4
    for name, size_mb in (("Inception (2010).mkv", 150), ("Interstellar.mp4", 210), ("whatsapp_clip.mp4", 5)):
        with open(movies_dir / name, "wb") as f:
            f.seek(size_mb * 1024 * 1024 - 1)
            f.write(b"\0")
    with open(appdata_noise / "hidden_game_cutscene.mp4", "wb") as f:
        f.seek(200 * 1024 * 1024 - 1)
        f.write(b"\0")

    (docs_dir / "thesis.pdf").write_bytes(b"%PDF-1.4\nhello")
    (docs_dir / "notes.pdf").write_bytes(b"%PDF-1.4\nworld")
    (music_dir / "favorite_song.mp3").write_bytes(b"ID3test")
    (fake_home / "Pictures").mkdir(parents=True)
    (fake_home / "Pictures" / "sunset.jpg").write_bytes(b"\xff\xd8\xff\xe0")

    monkeypatch.setattr(files_mod, "_get_category_scan_roots", lambda scope="all": (
        ("D:", [str(tmp_path / "D_Drive")]) if scope.upper().startswith("D") else ("This PC", [str(fake_home), str(tmp_path / "D_Drive")])
    ))

    mem = SimpleNamespace(
        conversation=ConversationMemory(),
        profile=ProfileMemory(),
        projects=ProjectMemory(),
        events=EventMemory(),
        tasks=TaskMemory(),
        knowledge=KnowledgeBase(start_background=False),
    )
    executor = ToolExecutor()
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = executor
    router.providers = {}
    router.memory = mem
    router.conversation_state = None
    router.on_status = None
    router.on_progress = None
    router.force_local_mode = False
    router.online_provider_available = True

    executor.begin_turn()
    movie_res, movie_tools = router._deterministic_route("how many movies i have in my lap?")
    assert movie_tools == ["scan_user_files_by_category"]
    assert "Found 2 movies" in movie_res
    assert "Inception (2010).mkv" in movie_res
    assert "Interstellar.mp4" in movie_res
    assert "whatsapp_clip.mp4" not in movie_res
    assert "hidden_game_cutscene.mp4" not in movie_res
    mem.conversation.save(
        "how many movies i have in my lap?",
        movie_res,
        tool_results=executor.get_turn_records(clear=True),
    )

    # Immediate follow-up "list those" recalls exact scanned movies from rolling tool memory (0 cloud LLM calls)
    list_res, _ = router._deterministic_route("list those")
    assert "Inception (2010).mkv" in list_res
    assert "Interstellar.mp4" in list_res

    pdf_res, pdf_tools = router._deterministic_route("how many pdfs on d drive?")
    assert pdf_tools == ["scan_user_files_by_category"]
    assert "Found 2 PDF files" in pdf_res

    song_res, song_tools = router._deterministic_route("do i have any songs in my laptop?")
    assert song_tools == ["scan_user_files_by_category"]
    assert "Found 1 music/audio files" in song_res
    assert "favorite_song.mp3" in song_res


def test_expanded_windows_settings_reads_and_toggles(monkeypatch):
    from brain.ai.router import AIRouter
    from brain.ai.tool_executor import ToolExecutor
    import brain.ai.tools as tools_mod
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory
    import execution.windows_master as wm

    mocks = {
        "get_power_and_battery_settings": lambda: json.dumps({
            "success": True, "operation": "get_power_and_battery_settings",
            "power_plan": "Balanced", "battery_saver_on": False,
            "summary": "Power plan: Balanced\nBattery Saver: OFF (Plugged in, 92%)",
        }),
        "get_display_settings": lambda: json.dumps({
            "success": True, "operation": "get_display_settings",
            "resolution": "2880x1800", "refresh_rate_hz": 120,
            "summary": "Display: 2880x1800 @ 120 Hz\nScale: 200% | Theme: Dark mode",
        }),
        "get_startup_apps": lambda query="", limit=50: json.dumps({
            "success": True, "operation": "get_startup_apps", "count": 1,
            "summary": "Startup Apps (1 found):\n1. Echo (User Startup)",
        }),
        "set_power_mode": lambda mode="balanced": json.dumps({
            "success": True, "operation": "set_power_mode", "mode": mode,
            "message": f"Set Windows power mode to {mode.title()}.",
        }),
        "set_screen_timeout": lambda minutes=10: json.dumps({
            "success": True, "operation": "set_screen_timeout", "minutes": minutes,
            "message": f"Set AC and DC screen timeout to {minutes} minute(s).",
        }),
        "set_night_light": lambda enabled=True: json.dumps({
            "success": True, "operation": "set_night_light", "enabled": enabled,
            "fallback_settings_opened": True,
            "message": "Opened Windows Night Light settings (Windows restricts direct background Night Light toggling cleanly on this build).",
        }),
        "open_windows_settings": lambda page="home": json.dumps({
            "success": True, "operation": "open_windows_settings", "page": page, "launched": True,
        }),
    }
    for fn_name, fn_impl in mocks.items():
        monkeypatch.setattr(wm, fn_name, fn_impl)
        monkeypatch.setitem(tools_mod.TOOL_FUNCTIONS, fn_name, fn_impl)

    mem = SimpleNamespace(
        conversation=ConversationMemory(),
        profile=ProfileMemory(),
        projects=ProjectMemory(),
        events=EventMemory(),
        tasks=TaskMemory(),
        knowledge=KnowledgeBase(start_background=False),
    )
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = ToolExecutor()
    router.providers = {}
    router.memory = mem
    router.conversation_state = None
    router.on_status = None
    router.on_progress = None
    router.force_local_mode = False
    router.online_provider_available = True

    r1, t1 = router._deterministic_route("is battery saver on?")
    assert t1 == ["get_power_and_battery_settings"] and "Battery Saver: OFF" in r1

    r2, t2 = router._deterministic_route("what's my power mode?")
    assert t2 == ["get_power_and_battery_settings"] and "Balanced" in r2

    r3, t3 = router._deterministic_route("what's my refresh rate?")
    assert t3 == ["get_display_settings"] and "120 Hz" in r3

    r4, t4 = router._deterministic_route("what apps run at startup?")
    assert t4 == ["get_startup_apps"] and "Echo" in r4

    r5, t5 = router._deterministic_route("set power mode to balanced")
    assert t5 == ["set_power_mode"] and "Balanced" in r5

    r6, t6 = router._deterministic_route("set screen timeout to 10 minutes")
    assert t6 == ["set_screen_timeout"] and "10 minute(s)" in r6

    r7, t7 = router._deterministic_route("turn on night light")
    assert t7 == ["set_night_light"] and "Night Light settings" in r7

    r8, t8 = router._deterministic_route("open windows update settings")
    assert t8 == ["open_windows_settings"]


def test_tool_followup_continuity_and_instant_say_simply(tmp_path, monkeypatch):
    import execution.files as files_mod
    from brain.ai.router import AIRouter
    from brain.ai.tool_executor import ToolExecutor
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory
    from brain.memory.unified_context import UnifiedMemoryContextBuilder

    movies_dir = tmp_path / "D_Drive" / "Movies"
    movies_dir.mkdir(parents=True)
    for name, mb in (("12 Monkeys (1995).mkv", 180), ("Blade Runner 2049.mp4", 240)):
        with open(movies_dir / name, "wb") as f:
            f.seek(mb * 1024 * 1024 - 1)
            f.write(b"\0")

    monkeypatch.setattr(files_mod, "_get_category_scan_roots", lambda scope="all": ("D:", [str(tmp_path / "D_Drive")]))

    mem = SimpleNamespace(
        conversation=ConversationMemory(),
        profile=ProfileMemory(),
        projects=ProjectMemory(),
        events=EventMemory(),
        tasks=TaskMemory(),
        knowledge=KnowledgeBase(start_background=False),
    )
    # Seed an older unrelated chat turn so we prove "say simply" NEVER falls back to it
    mem.conversation.save("Check my gmail", "Please specify which Gmail account you meant.", intent="GENERAL_QUESTION")

    executor = ToolExecutor()
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = executor
    router.providers = {}
    router.memory = mem
    router.conversation_state = None
    router.on_status = None
    router.on_progress = None
    router.force_local_mode = False
    router.online_provider_available = True

    executor.begin_turn()
    movie_res, movie_tools = router._deterministic_route("how many movies i have in my lap?")
    assert movie_tools == ["scan_user_files_by_category"]
    mem.conversation.save(
        "how many movies i have in my lap?",
        movie_res,
        intent="DETERMINISTIC",
        tool_results=executor.get_turn_records(clear=True),
    )

    # Fix A: deterministic Local • Tools turn MUST be chronologically latest in RELEVANT RECENT CHAT on follow-ups
    builder = UnifiedMemoryContextBuilder(memory=mem, ai_router=router)
    ctx_prompt = builder.build_prompt("which one is biggest?", intent_label="GENERAL_QUESTION")
    recent_block = ctx_prompt.split("=== RELEVANT RECENT CHAT ===")[1].split("=== USER MESSAGE ===")[0]
    assert "how many movies i have in my lap?" in recent_block
    assert recent_block.index("Check my gmail") < recent_block.index("how many movies i have in my lap?")

    # Fix B: instant Local • Tools simplifier formats concise Name (Size) with no file paths
    simple_res, simple_tools = router._deterministic_route("say simply")
    assert simple_tools == ["scan_user_files_by_category"]
    assert "Blade Runner 2049.mp4" in simple_res
    assert "12 Monkeys (1995).mkv" in simple_res
    assert "Gmail" not in simple_res
    assert str(movies_dir) not in simple_res

    names_res, names_tools = router._deterministic_route("just the names")
    assert names_tools == ["scan_user_files_by_category"]
    assert "1. Blade Runner 2049.mp4\n2. 12 Monkeys (1995).mkv" == names_res


def test_chromium_profile_gmail_detection_and_local_routing(tmp_path, monkeypatch):
    import execution.browser_uia as bu
    import execution.chrome_native as cn
    from brain.ai.router import AIRouter, parse_casual_box_request, parse_temp_box_leader_command
    from brain.ai.tool_executor import ToolExecutor
    from brain.memory.conversation_memory import ConversationMemory
    from brain.memory.event_memory import EventMemory
    from brain.memory.knowledge_base import KnowledgeBase
    from brain.memory.profile_memory import ProfileMemory
    from brain.memory.project_memory import ProjectMemory
    from brain.memory.task_memory import TaskMemory

    local_state = tmp_path / "Local State"
    local_state.write_text(json.dumps({
        "profile": {
            "info_cache": {
                "Default": {
                    "name": "Alice",
                    "gaia_name": "Alice Carter",
                    "gaia_given_name": "Alice",
                    "user_name": "alice@gmail.com",
                    "shortcut_name": "Alice",
                },
                "Profile 1": {
                    "name": "Work",
                    "gaia_name": "Work Account",
                    "gaia_given_name": "Work",
                    "user_name": "work@gmail.com",
                    "shortcut_name": "Work",
                },
            }
        }
    }), encoding="utf-8")

    monkeypatch.setitem(bu._CHROMIUM_LOCAL_STATE_PATHS, "chrome", str(local_state))
    monkeypatch.setattr(cn, "_get_chrome_ipc", lambda: None)

    windows = [
        {"browser": "chrome", "window_title": "Project Handoff - Google Chrome", "window_hwnd": 501, "pid": 8001, "minimized": False},
        {"browser": "chrome", "window_title": "Sprint Board - Google Chrome", "window_hwnd": 502, "pid": 8001, "minimized": False},
    ]
    monkeypatch.setattr(bu, "_enumerate_browser_windows", lambda browser_filter=None: windows)

    class _Ctrl:
        def __init__(self, ctype, name, children=None, selected=False, cls_name="", auto_id=""):
            self.ControlType = ctype
            self.Name = name
            self.ClassName = cls_name
            self.AutomationId = auto_id
            self._children = children or []
            self._selected = selected

        def GetChildren(self):
            return self._children

        def GetSelectionItemPattern(self):
            return SimpleNamespace(IsSelected=self._selected)

    class _FakeAuto:
        class ControlType:
            TabItemControl = 50019
            ButtonControl = 50000
            MenuItemControl = 50011
            DocumentControl = 50030
            EditControl = 50004
            TextControl = 50020
            HyperlinkControl = 50005
            HeaderControl = 50034
            ListItemControl = 50007

        @classmethod
        def ControlFromHandle(cls, hwnd):
            ct = cls.ControlType
            if hwnd == 501:
                return _Ctrl(0, "Win1", [
                    _Ctrl(ct.ButtonControl, "Alice", cls_name="AvatarToolbarButton"),
                    _Ctrl(ct.TabItemControl, "Project Handoff Setup - Google Gemini", selected=True),
                ])
            return _Ctrl(0, "Win2", [
                _Ctrl(ct.ButtonControl, "Work", cls_name="AvatarToolbarButton"),
                _Ctrl(ct.TabItemControl, "Sprint Board - Jira", selected=True),
            ])

    from contextlib import contextmanager

    @contextmanager
    def _fake_scope():
        yield _FakeAuto

    monkeypatch.setattr(bu, "_uia_com_scope", _fake_scope)

    tabs = bu.uia_list_browser_tabs()
    assert len(tabs) == 2
    assert tabs[0]["account_email"] == "alice@gmail.com"
    assert tabs[1]["account_email"] == "work@gmail.com"

    listed_text = cn.chrome_list_tabs()
    assert "[Chrome • alice@gmail.com] Project Handoff Setup - Google Gemini" in listed_text
    assert "[Chrome • work@gmail.com] Sprint Board - Jira" in listed_text

    mem = SimpleNamespace(
        conversation=ConversationMemory(),
        profile=ProfileMemory(),
        projects=ProjectMemory(),
        events=EventMemory(),
        tasks=TaskMemory(),
        knowledge=KnowledgeBase(start_background=False),
    )
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = ToolExecutor()
    router.providers = {}
    router.memory = mem
    router.conversation_state = None
    router.on_status = None
    router.on_progress = None
    router.force_local_mode = False
    router.online_provider_available = True

    for q in ("say which gmail too", "which chrome account", "which account is each tab in"):
        res, tools = router._deterministic_route(q)
        assert tools == ["chrome_list_tabs"]
        assert "alice@gmail.com" in res and "work@gmail.com" in res

    # Active page metadata includes Account
    active_meta, active_tools = router._deterministic_route("what page am i on")
    assert active_tools == ["chrome_get_active_page"]
    assert "Account: alice@gmail.com" in active_meta

    # Echo box isolation preserved
    assert parse_casual_box_request("create 3 box") == 3
    assert parse_temp_box_leader_command("close all box") == {"action": "close_all"}


def test_movie_filter_skips_whatsapp_and_screenrecordings_with_clean_parent_formatting(tmp_path, monkeypatch):
    import execution.files as files_mod

    root = tmp_path / "D_Drive"
    movies = root / "Media" / "Movies"
    whatsapp = root / "WhatsApp" / "Media"
    screens = root / "Screenshots"
    movies.mkdir(parents=True)
    whatsapp.mkdir(parents=True)
    screens.mkdir(parents=True)

    real_movie = movies / "12 Monkeys (1995).mkv"
    wa_clip = whatsapp / "VID-20260920-WA0006.mp4"
    scr_clip = screens / "Screenrecording_20260920.mp4"
    for p, mb in ((real_movie, 160), (wa_clip, 150), (scr_clip, 140)):
        with open(p, "wb") as f:
            f.seek(mb * 1024 * 1024 - 1)
            f.write(b"\0")

    monkeypatch.setattr(files_mod, "_get_category_scan_roots", lambda scope="all": ("D:", [str(root)]))

    movie_payload = json.loads(files_mod.scan_user_files_by_category("movies", scope="D:"))
    assert movie_payload["total_count"] == 1
    assert movie_payload["items"][0]["name"] == "12 Monkeys (1995).mkv"
    assert movie_payload["items"][0]["path"] == str(real_movie)
    # Summary shows ParentFolder without repeating the filename at the end of the path
    assert "`12 Monkeys (1995).mkv`" in movie_payload["summary"]
    assert str(real_movie) not in movie_payload["summary"]
    assert "VID-20260920-WA0006.mp4" not in movie_payload["summary"]
    assert "Screenrecording_20260920.mp4" not in movie_payload["summary"]

    # Explicitly asking for videos or screen recordings still finds the phone/screen captures
    videos_payload = json.loads(files_mod.scan_user_files_by_category("videos", scope="D:"))
    video_names = {item["name"] for item in videos_payload["items"]}
    assert {"12 Monkeys (1995).mkv", "VID-20260920-WA0006.mp4", "Screenrecording_20260920.mp4"} <= video_names


def test_startup_apps_cleans_desktop_ini_and_short_source_labels(tmp_path, monkeypatch):
    import execution.windows_master as wm

    user_startup = tmp_path / "AppData" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    prog_startup = tmp_path / "ProgramData" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    user_startup.mkdir(parents=True)
    prog_startup.mkdir(parents=True)
    (user_startup / "desktop.ini").write_text("[.ShellClassInfo]", encoding="utf-8")
    (user_startup / "thumbs.db").write_bytes(b"db")
    (user_startup / "Echo.lnk").write_bytes(b"lnk")
    (prog_startup / "desktop.ini").write_text("[.ShellClassInfo]", encoding="utf-8")

    monkeypatch.setattr(wm, "_read_startup_registry_entries", lambda: [
        {
            "name": "OneDrive",
            "command": r"C:\Program Files\OneDrive\OneDrive.exe",
            "source": r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
            "short_source": "User Registry",
        },
        {
            "name": "SecurityHealth",
            "command": r"C:\Windows\System32\SecurityHealthSystray.exe",
            "source": r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
            "short_source": "System Registry",
        },
    ])
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))

    payload = json.loads(wm.get_startup_apps())
    assert payload["success"] is True
    assert "desktop.ini" not in payload["summary"].lower()
    assert "thumbs.db" not in payload["summary"].lower()
    assert r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run" not in payload["summary"]
    assert "1. OneDrive (User Registry)" in payload["summary"]
    assert "2. SecurityHealth (System Registry)" in payload["summary"]
    assert "3. Echo (User Startup)" in payload["summary"]
