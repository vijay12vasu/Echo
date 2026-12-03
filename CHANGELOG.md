# Changelog

All notable changes to Echo are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.1] - 2026-12-03

### Added
- **Windows 11 ARM64 Control & Self-Status Tools (`execution/windows_master.py`, `brain/ai/tools.py`, `brain/ai/registry.py`)**: Added `set_brightness`, `set_volume`, `set_mute`, `set_bluetooth_state`, `set_wifi_state`, `get_bluetooth_status`, `get_audio_status`, `get_brightness_status`, `get_storage_overview`, `get_echo_self_status`, and enhanced `get_wifi_info`, all routed through `ToolExecutor`.
- **Online Word-by-Word Streaming (`brain/ai/base_model.py`, `gemini.py`, `groq.py`, `grok.py`, `nvidia.py`, `local_llm.py`)**: Shared `stream_openai_sse()` helper with `ThinkTagStreamFilter` across OpenAI-compatible SSE endpoints alongside `GeminiModel.generate_stream()` and `GroqModel.generate_stream()`.
- **Idle Chat Reset & Drive Creation Guards (`config/settings.py`, `interfaces/qt_chat.py`, `execution/files.py`)**: Added `CHAT_IDLE_CLEAR_MINUTES` (30m inactivity and OS boot-time visible bubble reset preserving stored databases) plus `is_protected_system_path()` / `validate_writable_target_path()` blocking writes/deletes in `C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`, and `C:\ProgramData`.
- **Regression Coverage (`tests/regression/test_offline_v1_live_bugs.py`)**: Added targeted regression coverage for live deterministic routing, hardware controls, drive folder creation, self-status, online/offline memory parity, streaming, and idle reset.

### Fixed
- **Deterministic Routing Precision (`brain/ai/router.py`)**: Fixed conceptual explanation hijacking (`_is_conceptual_explanation_query`), whole-word boundaries (`programming` no longer matching RAM/program rules), AST math evaluation (`_evaluate_math_prompt`), single-metric focused hardware responses, natural word-order self-restart (`_is_self_restart_command`), and multi-drive folder creation (`_extract_create_folder_target`).
- **Identity, Creator Recall & Cache Safety (`brain/brain.py`, `brain/memory/semantic_cache.py`)**: Recognized mixed greeting + identity and creator questions (`"who created you"`, `"who made you"`) via `_is_identity_question()`, prevented stale name parroting, expanded `ProfileExtractor.extract()`, and prevented `SemanticCache` collisions across math, hardware, identity, and personal queries.
- **Online/Offline Routing Parity & Status Labels (`brain/ai/router.py`)**: Fixed `_route_label()` so cloud providers serving Qwen models report `Online • <Provider>` instead of `Local • Qwen`, skipped unconfigured cloud providers, and added `_recover_online_providers()` on offline → online transitions.
- **Local Server Stability & Streaming UI Reflow (`brain/ai/local_llm.py`, `interfaces/qt_chat.py`)**: Prevented duplicate `llama-server.exe` launches, cleaned up child inference processes on shutdown, tuned ARM64 `--threads` / `-c 2048`, rendered Markdown bold/code safely in `MessageBubble`, and eliminated horizontal jitter / non-monotonic bounce during streaming.

### Changed
- **Automated Test Verification**: Verified full suite baseline at **646 passed, 4 skipped** (`tests/unit`, `tests/integration`, `tests/regression`) plus live Windows 11 ARM64 tool execution.

## [1.0.0] - 2026-12-02

### Added
- **Offline-First Core & Authenticated Restart (`main.py`, `execution/lifecycle.py`, `execution/restart_handoff.py`)**: Single-instance mutex (`Global\Echo_SingleInstance_Mutex`), `pythonw.exe` stream logging, and parent-child UUID restart handoff.
- **Attachment Privacy Guard (`brain/ai/router.py`, `interfaces/qt_composer.py`)**: Enforced local-only inference across all `AIRouter` chains whenever `=== ATTACHMENTS ===` markers are present.
- **Desktop Composer & Offline Dictation (`interfaces/qt_composer.py`, `interfaces/voice_input.py`)**: Floating dark composer with `+` attachment menu, drag-and-drop local extraction, and Windows SAPI dictation (`VoiceInputManager`).
- **Chrome Native Messaging IPC (`brain/chrome/ipc_server.py`, `chrome_host/host.py`)**: DACL-restricted Named Pipe IPC with rotating authentication tokens.

### Removed
- **Retired Legacy Providers**: Removed `brain/ai/colab.py`, `brain/ai/cloudflare.py`, and `brain/ai/cerebras.py` from active routing and codebase.
