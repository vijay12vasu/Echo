# Echo — Project State (v1.0.1)

_Last updated: 2026-12-03_

## What Echo v1.0 Is

Echo is an **offline-first, autonomous personal AI desktop companion for Windows 11** (targeted at Qualcomm Snapdragon X ARM64, 16 GB RAM, no discrete GPU). Local AI inference, local persistent memory, and local Windows tooling operate independently of internet connectivity; cloud AI providers act strictly as optional accelerators and fallbacks.

---

## Architecture & Completed Milestones (v1.0)

### 1. Core Orchestration & Lifecycle (`main.py`, `brain/`, `execution/`)
- **Single-Instance Entry (`main.py`)**: Win32 named mutex (`Global\Echo_SingleInstance_Mutex`), `pythonw.exe` stream redirection, crash/startup logging, and automatic cleanup of orphaned restart markers (`cleanup_stale_handoff_signals`).
- **Central Mediator (`brain/brain.py`)**: Coordinates `Observer` perception, `ContextAnalyzer`, `IntentClassifier`, `Memory`, `ExecutiveGate`, `AIRouter`, `ToolExecutor`, `AgentOrchestrator`, and `ProactiveConversationEngine`.
- **Bounded Autonomy (`brain/agent/`)**: Explicit `TaskState` machine, step/time/recovery bounds, cooperative cancellation via `WorkerPool` (`execution/scheduler.py`), and `FailureForensics`.
- **Authenticated Self-Restart (`execution/lifecycle.py`, `execution/restart_handoff.py`)**: Parent-child UUID handoff (`--replacement-for` / `--secret` + `.ready` / `.ui_ready` signals) with fallback recovery and automatic stale marker cleanup.

### 2. Offline-First AI Routing (`brain/ai/router.py`)
- **Local Foundation**:
  - `LocalLLMProvider` (`brain/ai/local_llm.py`): Local `llama_cpp/llama-server.exe` serving `models/qwen2.5-3b-instruct/qwen2.5-3b-instruct-q4_k_m.gguf` on `127.0.0.1:8085`.
  - `OllamaModel` (`brain/ai/ollama.py`): Local daemon on `127.0.0.1:11434` (`qwen3:8b`, `qwen3:4b`, `phi4-mini:latest`).
- **Optional Cloud Providers**: `GroqModel` (`brain/ai/groq.py`), `GrokModel` (`brain/ai/grok.py`), `GeminiModel` (`brain/ai/gemini.py`), and `NvidiaModel` (`brain/ai/nvidia.py`).
- **Missing-Key, Attachment Privacy & Offline Safety**: Missing cloud API keys degrade cleanly at startup without exceptions; `AIRouter` filters out cloud providers when offline (`_has_internet` background monitor) or in `force_local_mode`, enforces strict local-only routing for private `ChatComposer` attachments/screenshots (`_contains_private_attachments`), and blocks live-web queries offline without failing core local functionality.
- **Retired Components**: Removed `colab.py`, `cloudflare.py`, `cerebras.py`, and their legacy tests/config constants from active routing and codebase.

### 3. Authoritative Tool Security & Windows Integration (`brain/ai/tool_executor.py`, `execution/`)
- **Shared Security Gateway**: `ToolExecutor` is the sole execution path across all providers and deterministic pre-routes (`_deterministic_route`). Confirmation-gated actions (`config/permissions.py`) require explicit user approval (`pending_action` / `take_pending()`).
- **Windows Master & Document Tooling**: System specs (`get_system_information`, `get_live_system_state`), process/service/network/disk inspection, UI automation (`execution/ui_automation.py`), and magic-byte validated PDF/XLSX/CSV reading (`SecureDocumentReader` in `execution/documents.py`).
- **Chrome Native Messaging (Phase 31)**: Local Native Messaging host (`chrome_host/host.py`, `chrome_host/com.echo.chrome.host.json`) communicating over an authenticated, DACL-restricted Named Pipe (`\\.\pipe\Echo_Chrome_IPC` in `brain/chrome/ipc_server.py`) with rotating tokens.

### 4. Local Memory & Cognition (`brain/memory/`, `brain/cognition/`)
- **Unified `Memory` Facade (`brain/memory/memory.py`)**: Anchored to `DATABASE_DIR` via `config/constants.py`. Includes `ConversationMemory` (50-turn rolling history with secret redaction), `ProfileMemory` (bounded preferences with TTL), `EventMemory`, `ProjectMemory`, `TaskMemory`, `IdentityMemory`, SQLite FTS5 `KnowledgeBase` (`database/knowledge.db`), and `SemanticCache` (`database/semantic_cache.db`).
- **Selective Context (`ContextAnalyzer`, `IntentClassifier`)**: Skips unrelated history/tasks on standalone greetings and independent general queries while preserving deep-retrieval expansion (`_needs_deep_retrieval`) and referent resolution for continuations.

### 5. Desktop UI, Composer & Voice (`interfaces/`)
- **PySide6 Controller (`interfaces/qt_app.py`)**: `EchoUIController`, queued `BrainBridge`, tray icon, `Ctrl+Shift+Space` global hotkey (`interfaces/hotkeys.py`), `StatusServer` (`127.0.0.1:8765`), `ITaskbarList3` progress bridge, and `PresenceEngine`.
- **Chat & Floating Composer (`interfaces/qt_chat.py`, `interfaces/qt_composer.py`)**: Rounded dark composer (`"Talk to Echo..."`), expandable `+` menu (`Upload File...`, `Add Image...`, `Capture Screenshot`), removable `AttachmentChip` tray, drag-and-drop validation, and local text extraction (`.txt`, `.py`, `.md`, `.csv`, `.json`, `.docx`, `.pdf`).
- **Offline Voice Dictation (`interfaces/voice_input.py`)**: Native Windows SAPI COM dictation (`VoiceInputManager`) in a background worker thread populating the composer for review prior to sending, with graceful device checks.

---

## Automated Verification Status (v1.0.1)

- **Full Suite Command**: `python -m pytest tests/unit tests/integration tests/regression -q --tb=short`
- **Full Suite Run**: **646 passed, 4 skipped** in `327.92s` (`0:05:27`).
  - The 4 skipped tests correspond to environment-gated features (Windows unprivileged symlink check, optional WinRT OCR package, etc.).
- **Live & Regression Checks**: Verified live Windows 11 ARM64 `set_brightness`, `set_volume`, `set_mute` (restored to original values), and `get_echo_self_status` execution through `ToolExecutor`, alongside offline/online parity and regression tests in `tests/regression/test_offline_v1_live_bugs.py`.

---

## Echo v1.0.1 Changelog

### 1. Offline & Online Deterministic Routing (`brain/ai/router.py`, `brain/brain.py`, `brain/cognition/`, `brain/memory/semantic_cache.py`, `execution/files.py`, `interfaces/qt_chat.py`)
- **Math & Semantic Cache Guards**: AST-based arithmetic evaluation (`_evaluate_math_prompt`), `SemanticCache.is_cache_safe()` / `_entity_overlap_ok()` / `_numeric_signature()` guards blocking cross-matching across math, hardware, creator/identity, `"my name"`, and `"my favorite"` queries.
- **Identity & Creator Recall**: Expanded `Brain._is_identity_question()` to handle mixed greeting + identity queries and creator/origin questions (`"who created you"`, `"who made you"`, `"who built you"`, `"who is your creator"`), injecting owner/creator context from `identity.json` / `profile.json` and ignoring stale recent turns.
- **Conceptual Guard & Word Boundaries**: Added `_is_conceptual_explanation_query()` before deterministic OS/hardware routes (`"Explain how Bluetooth works"`, `"How does RAM work?"`) and whole-word token boundaries (`"programming"` no longer triggers RAM/process tools).
- **Focused System Output & Natural Folder Paths**: Added `_format_focused_system_result()` for single-metric queries (e.g. battery), natural folder deletion extraction, multi-drive folder creation (`_extract_create_folder_target()`, `"create new folder named sample in d drive"` → `D:\sample`) via `ToolExecutor`, and `is_protected_system_path()` / `validate_writable_target_path()` blocking writes/deletes inside `C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`, and `C:\ProgramData`.
- **Natural Word-Order Self-Restart & UI Polish**: Added `_is_self_restart_command()` matching `"restart echo"` / `"echo restart"` / `"reboot echo"` / `"reload echo"` / `"restart yourself"` with strict boundaries, Markdown inline bold/code rendering in `MessageBubble` (`format_bubble_text`), and background state/summarizer calls isolated from online/internet-required gates.

### 2. Real Windows 11 ARM64 Controls & Self-Awareness Tools (`execution/windows_master.py`, `brain/ai/tools.py`, `brain/ai/registry.py`)
- **Action Controls (routed via `ToolExecutor` via `_try_hardware_control_route`)**: Added `set_brightness` (`WmiMonitorBrightnessMethods.WmiSetBrightness`), `set_volume` and `set_mute` (CoreAudio `IAudioEndpointVolume` via shared `_with_endpoint_volume` handling `RPC_E_CHANGED_MODE`), `set_bluetooth_state`, and `set_wifi_state` (WinRT `Windows.Devices.Radios.Radio` + `netsh` fallback with honest permission/elevation reporting), ensuring action verbs dispatch to setters instead of read-only getters.
- **Inspection & Echo Self-Status Tools**: Added `get_bluetooth_status`, `get_audio_status`, `get_brightness_status`, `get_storage_overview`, enhanced `get_wifi_info`, and read-only `get_echo_self_status()` reporting Echo's own process RAM/CPU, `llama-server` RAM/CPU, active route/mode, and saved preference/conversation counts without dumping unrelated battery or disk stats.

### 3. Local Inference Stability & Word-by-Word Streaming (`brain/ai/local_llm.py`, `brain/ai/base_model.py`, `brain/ai/gemini.py`, `brain/ai/groq.py`, `brain/ai/grok.py`, `brain/ai/nvidia.py`, `interfaces/qt_chat.py`)
- **Local Server Lifecycle & ARM64 Tuning**: `LocalInferenceManager` reuses healthy `127.0.0.1:8085` servers without duplicate spawns, cleans up owned subprocesses on `Brain.shutdown()`, and tunes ARM64 `--threads` and `-c 2048` while keeping warm `local_qwen` primary offline so Phi-4-mini is not cold-loaded unnecessarily.
- **Unified Streaming & UI Reflow**: Added `stream_openai_sse()` and incremental `generate_stream()` across local (`LocalLLMProvider`, `OllamaModel`) and online (`GeminiModel`, `GroqModel`, `GrokModel`, `NvidiaModel`) providers with `<think>` tag filtering; fixed `AIRouter._route_label()` so cloud providers display `Online • <Provider>` (even when Groq serves `qwen/qwen3.8-27b`), added `_recover_online_providers()` on offline→online transitions, and locked horizontal `x` + monotonic vertical height growth during `ChatWindow` streaming.

### 4. Shared Offline/Online Memory Parity, Concise Replies & Idle Chat Reset (`brain/cognition/profile_extractor.py`, `brain/brain.py`, `config/settings.py`, `interfaces/qt_chat.py`)
- **Preference Persistence & Shared Memory**: Expanded `ProfileExtractor.extract()` for multi-word favorites and `"Remember that my ... is ..."` facts, injected `_format_profile_preferences()` and trust-saved-facts guidance into both `_think_fast_conversation()` and `Brain.think()`, unified offline/online `Memory` persistence, and preserved strict local-only routing for `=== ATTACHMENTS ===`.
- **Concise Replies & Idle Chat Reset**: Added `clean_conversational_reply()` to trim generic chatbot follow-ups while keeping real questions/confirmations intact, and added `CHAT_IDLE_CLEAR_MINUTES` (default `30` minutes) plus OS reboot detection (`psutil.boot_time()`) to reset only visible `ChatWindow` bubbles on reopen (`clear_chat()`) while preserving 100% of `database/` memory.

---

## Deferred v2 Roadmap (Out of Scope for v1.0)

- Forwarding pixel/image payloads from `ChatComposer` attachments directly to vision models (`GeminiModel.describe_image` or local vision models).
- Voice output (TTS) and full-duplex voice conversation loops.
- Extended browser DOM automation workflows and automatic periodic screen-observation triggers.
- Confirming Windows autostart shortcut across a full cold shutdown/power-on cycle (Fast Startup check).
