# Echo Architecture Overview

Echo is built as a modular, offline-first Windows 11 desktop application combining a PySide6 interface, a cognitive mediator (`Brain`), an adaptive hybrid AI router (`AIRouter`), an authoritative tool security gateway (`ToolExecutor`), and local persistence.

---

## 1. Directory Structure

```text
echo/
├── main.py                     # Single-instance mutex entry, pythonw logging & restart handoff args
├── config/
│   ├── constants.py            # Canonical filesystem paths anchored to BASE_DIR
│   ├── permissions.py          # Confirmation rules (REQUIRES_CONFIRMATION) & write risk classes
│   └── settings.py             # .env-backed configuration flags & timeouts
├── brain/
│   ├── brain.py                # Central coordinator (perception, intent, memory, AI, orchestrator)
│   ├── ai/
│   │   ├── router.py           # Deterministic pre-router + adaptive offline/online provider routing
│   │   ├── tool_executor.py    # Sole tool execution gateway & confirmation state holder
│   │   ├── tools.py            # Exported Python tools & CANONICAL_TOOL_SCHEMAS
│   │   ├── registry.py         # Capability registry grouping tools by offline/online domain
│   │   ├── base_model.py       # Shared OpenAI SSE streamer & <think> tag filter
│   │   ├── local_llm.py        # Local llama-server.exe lifecycle manager & ARM64 tuning
│   │   ├── ollama.py           # Local Ollama client wrapper
│   │   └── groq/cerebras/gemini.py    # Optional cloud provider adapters
│   ├── agent/                  # Bounded multi-step task orchestrator & failure forensics
│   ├── cognition/              # IntentClassifier, ExecutiveGate, ContextAnalyzer, ProfileExtractor, PersonalityEngine
│   ├── memory/                 # ProfileMemory, ConversationMemory, KnowledgeBase (FTS5), SemanticCache, Task/Event/Identity stores
│   ├── presence/               # PresenceEventBus, proactive policy, UI specs
│   └── chrome/                 # Named Pipe IPC server & native browser action bridge
├── execution/                  # Windows hardware/OS controls, file ops, terminal, documents, lifecycle
├── interfaces/                 # PySide6 ChatWindow, ChatComposer, tray/hotkey controller, toasts
├── chrome_host/                # Chrome Native Messaging host executable manifest & bridge
└── tests/                      # Unit, integration, and regression test suites
```

---

## 2. Request Lifecycle

1. **Input Capture (`interfaces/qt_chat.py`, `interfaces/qt_composer.py`, `interfaces/qt_app.py`)**:
   - Messages submitted via the composer (plus optional local-extracted attachment text/screenshots) increment a generation counter (`_conversation_gen`) and run asynchronously on `WorkerPool` (`execution/scheduler.py`).
2. **Intent & Preference Extraction (`brain/brain.py`, `brain/cognition/`)**:
   - `IntentClassifier` separates greetings, confirmations, cancellations, clarifications, factual questions, and action requests.
   - `ProfileExtractor` extracts durable facts/preferences (e.g. `"Remember that my favorite programming language is java"`) directly into `database/profile.json`.
   - `SemanticCache` avoids stale/unsafe lookups across math, hardware state, creator/identity, and `"my ..."` personal queries.
3. **Three Execution Paths**:
   - **Deterministic Pre-Route (`AIRouter._deterministic_route`)**: Handles safe instant operations locally—arithmetic (`_evaluate_math_prompt`), laptop controls/status (`set_brightness`, `set_volume`, `set_bluetooth_state`, `get_wifi_info`, etc.), multi-drive folder creation (`D:\sample`), folder deletion (confirmation-gated), Echo self-status (`get_echo_self_status`), and self-restart (`_is_self_restart_command`). Skipped automatically for conceptual questions (`_is_conceptual_explanation_query`).
   - **Fast Conversational Path (`Brain._think_fast_conversation`)**: Skips heavy desktop/screen observation for direct chat, Q&A, identity/creator questions, and personal preference recall while injecting durable preferences and bounded same-session/FTS5 context.
   - **Tool / Agent Path (`Brain.think` + `ExecutiveGate` + `AgentOrchestrator`)**: Observes desktop context and dispatches bounded tool-enabled single actions or multi-step plans with confirmation gates.

---

## 3. Offline / Online Routing & Streaming

- **Network Sampling & Recovery**: A daemon monitor (`_network_monitor_loop`) samples connectivity without blocking the Qt thread. On `offline -> online` transitions, `_recover_online_providers()` clears transient `UNAVAILABLE` / `DEGRADED` / `OFFLINE` cooldowns on configured cloud providers (preserving `AUTH_ERROR` and `RATE_LIMITED` holds).
- **Provider Selection (`AIRouter._get_provider_chain`)**:
  - **Local-only / Offline** (`force_local_mode=True`, `online_provider_available=False`, or `=== ATTACHMENTS ===` present): Routes strictly within `_LOCAL_ONLY_PROVIDERS` (`local_qwen`, `ollama`, `phi4_mini`), preferring warm `local_qwen`.
  - **Online**: Prefers ready configured cloud providers (`groq` > `cerebras` > `gemini` for fast chat; `gemini` > `cerebras` > `groq` for reasoning/coding), falling back seamlessly to `local_qwen` / `ollama`.
- **Streaming**: Local and cloud providers expose `generate_stream(..., on_chunk=...)` guarded by `ThinkTagStreamFilter`; `ChatWindow.receive_chunk` updates bubbles incrementally with monotonic height growth and locked horizontal alignment.

---

## 4. `ToolExecutor` Security Boundary & Persistence

- **Sole Execution Gateway (`brain/ai/tool_executor.py`)**: Both LLM tool calls and deterministic routes execute through `ToolExecutor.execute()` / `execute_action()`. Tools in `REQUIRES_CONFIRMATION` (file writes/overwrites/deletes, process termination, service control, high-risk commands) are held in `pending_action` until explicit user confirmation.
- **Filesystem Protections (`execution/files.py`)**: Blocks directory traversal (`..`) and any create/write/append/rename/move/copy/delete inside `C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`, and `C:\ProgramData`.
- **Unified Persistence (`brain/memory/memory.py`)**: Both offline and online turns read/write the same `database/` stores (`profile.json`, `conversations.json`, `knowledge.db`, `events.json`, `identity.json`, `tasks.json`). `ChatWindow` records live interaction timestamps + OS boot time (`psutil.boot_time()`) in `database/ui_state.json` to clear only visible chat bubbles after inactivity/reboot.

---

## 5. Chrome Native Messaging IPC

`ChromeIPCServer` (`brain/chrome/ipc_server.py`) exposes a DACL-restricted Windows Named Pipe (`\\.\pipe\Echo_Chrome_IPC`) paired with rotating 32-byte hex authentication tokens (`data/chrome_token.txt`) and an explicit `ALLOWED_ACTIONS` allowlist (`get_state`, `navigate`, `new_tab`, `close_tab`, `list_tabs`, `activate_tab`, `inspect_webpage`, `click`, `type`, `read_webpage`, `scroll_webpage`, `go_back`).
