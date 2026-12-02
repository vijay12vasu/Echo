# Echo — Project State (v1.0 Release Freeze)

_Last updated: 2026-12-02_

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

## Automated Verification Status (v1.0)

- **Full Suite Command**: `python -m pytest tests/unit tests/integration tests/regression -q --tb=short`
- **Targeted Privacy & Offline-First Suite**: `python -m pytest tests/unit/test_offline_first.py -v` -> **16 passed, 0 failed**.
- **Full Suite Run**: **583 passed, 4 skipped, 1 timing-jitter failure** (`test_arithmetic_bypass_speed`: 48ms vs `<10ms` after 14m44s multi-suite background thread accumulation); immediate `python -m pytest tests/regression -v --tb=short` verification passed **19 passed, 0 failed** (including `test_arithmetic_bypass_speed`).
  - The 4 skipped tests correspond to environment-gated features (Windows unprivileged symlink check, optional WinRT OCR package, etc.).
- **Empty-Key Startup, Offline & Shutdown Smoke Check**: Verified `AIRouter`, `EchoUIController`, `StatusServer` (`127.0.0.1:8765`), `ChromeIPCServer`, `ChatComposer`, and `VoiceInputManager` start cleanly with zero cloud API keys set and shut down with zero lingering non-daemon threads.

---

## Deferred v2 Roadmap (Out of Scope for v1.0)

- Forwarding pixel/image payloads from `ChatComposer` attachments directly to vision models (`GeminiModel.describe_image` or local vision models).
- Voice output (TTS) and full-duplex voice conversation loops.
- Extended browser DOM automation workflows and automatic periodic screen-observation triggers.
- Confirming Windows autostart shortcut across a full cold shutdown/power-on cycle (Fast Startup check).
