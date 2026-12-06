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
│   │   ├── groq.py / cerebras.py / gemini.py  # Optional cloud provider adapters (stdlib HTTPS/SSE)
│   │   └── health.py           # Provider cooldown state (UNAVAILABLE / RATE_LIMITED / AUTH_ERROR)
│   ├── agent/                  # Bounded multi-step task orchestrator & failure forensics
│   ├── cognition/              # IntentClassifier, ConversationState, ExecutiveGate, ProfileExtractor
│   ├── memory/                 # ProfileMemory, ConversationMemory, KnowledgeBase (FTS5 + decay), SemanticCache
│   ├── presence/               # PresenceEventBus, proactive policy, UI specs
│   └── chrome/                 # Named Pipe IPC server & native browser action bridge
├── execution/                  # Windows hardware/OS controls, file ops, terminal, documents, lifecycle
├── interfaces/                 # PySide6 ChatWindow, ChatComposer, tray/hotkey controller, toasts
├── chrome_host/                # Chrome Native Messaging host executable manifest & bridge
└── tests/                      # Unit, integration, and regression test suites
```

---

## 2. Request Lifecycle

1. **Input Capture (`interfaces/qt_chat.py`, `interfaces/qt_composer.py`, `interfaces/qt_app.py`, `interfaces/notifications.py`)**:
   - Messages submitted via the 100% silent text-only composer (plus optional local-extracted attachment text/screenshots) increment `_conversation_gen`, prune prior visible bubbles so at most `1` bubble appears while thinking and `2` appear with the reply, and run asynchronously on `WorkerPool` (`execution/scheduler.py`). Windows toasts use `ToastAudio(silent=True)`.
2. **Intent, Topic Continuity & Memory Retrieval (`brain/brain.py`, `brain/cognition/`)**:
   - `IntentClassifier` separates greetings, confirmations, cancellations, clarifications, factual questions, and action requests.
   - `ConversationState` maintains synchronous substantive topic tracking (shielded from ephemeral deterministic math/volume turns), supporting pronoun/follow-up search expansion (`_expand_memory_search_query`) and active thread anchoring.
   - `ProfileExtractor` extracts durable facts/preferences into `database/profile.json`, reinforced via `ProfileMemory.touch_preferences()`.
   - `SemanticCache` avoids stale/unsafe lookups across math, hardware state, creator/identity, and `"my ..."` personal queries.
3. **Three Execution Paths**:
   - **Deterministic Pre-Route (`AIRouter._deterministic_route`)**: Handles safe instant operations locally—arithmetic (`_evaluate_math_prompt`), laptop controls/status (`set_brightness`, `set_volume`, `set_bluetooth_state`, `get_wifi_info`, etc.), multi-drive folder creation (`D:\sample`), folder deletion (confirmation-gated), Echo self-status (`get_echo_self_status`), and self-restart (`_is_self_restart_command`). Skipped automatically for conceptual questions (`_is_conceptual_explanation_query`).
   - **Fast Conversational Path (`Brain._think_fast_conversation`)**: Skips heavy desktop/screen observation for direct chat, Q&A, identity/creator questions, and recall while injecting durable preferences, active topic state, 24-hour cross-session carryover, temporal recall (`recent_summaries`, `recent_substantive_exchanges`), adaptive offline/online history budgets, and asynchronous rollover summaries.
   - **Tool / Agent Path (`Brain.think` + `ExecutiveGate` + `AgentOrchestrator`)**: Observes desktop context and dispatches bounded tool-enabled single actions or multi-step plans with confirmation gates.

---

## 3. Offline / Online Routing & Streaming

- **Network Sampling & Recovery**: A daemon monitor (`_network_monitor_loop`) samples connectivity without blocking the Qt thread, and `_ensure_network_sampled()` refreshes stale startup network state on the first turn so already-online sessions do not stay stuck on `Local • Qwen`. On `offline -> online` transitions, `_recover_online_providers()` clears transient `UNAVAILABLE` / `DEGRADED` / `OFFLINE` cooldowns on configured cloud providers while quarantining HTTP `401`/`402`/`403`/`404` failures into 15-minute `AUTH_ERROR` cooldowns and clamping Gemini deadlines (`>= 10_000ms`).
- **Provider Selection (`AIRouter._get_provider_chain`)**:
  - **Local-only / Offline** (`force_local_mode=True`, `online_provider_available=False`, or `=== ATTACHMENTS ===` present): Routes strictly within `_LOCAL_ONLY_PROVIDERS` (`local_qwen`, `ollama`, `phi4_mini`), preferring warm `local_qwen` with cold-start retry in `LocalInferenceManager`.
  - **Online**: Prefers ready configured cloud providers (`groq` `openai/gpt-oss-120b` > `cerebras` `gpt-oss-120b` > `gemini` `gemini-3.5-flash-lite` for fast chat; `gemini` > `cerebras` > `groq` for reasoning/coding), falling back seamlessly to `local_qwen` / `ollama`.
- **Streaming**: Local and cloud providers expose `generate_stream(..., on_chunk=...)` guarded by `ThinkTagStreamFilter`; `ChatWindow.receive_chunk` updates bubbles incrementally with monotonic height growth and locked horizontal alignment.

---

## 4. `ToolExecutor` Security Boundary & Persistence

- **Sole Execution Gateway (`brain/ai/tool_executor.py`)**: Both LLM tool calls and deterministic routes execute through `ToolExecutor.execute()` / `execute_action()`. Tools in `REQUIRES_CONFIRMATION` (file writes/overwrites/deletes, process termination, service control, high-risk commands) are held in `pending_action` until explicit user confirmation.
- **Filesystem & Document Protections (`execution/files.py`, `execution/documents.py`)**: Blocks directory traversal (`..`) and any create/write/append/rename/move/copy/delete inside `C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`, and `C:\ProgramData`. `SecureDocumentReader` permits reads in safe user home folders and mounted non-system data drives (`D:\`) while blocking UNC paths, protected OS folders, `AppData`/`.ssh`/`.aws`/`.gemini`, and `.env`/credential files.
- **Unified Persistence & Ebbinghaus Memory (`brain/memory/memory.py`, `brain/memory/knowledge_base.py`)**: Both offline and online turns share `database/` stores (`profile.json`, `conversations.json` with 50-turn preserved selection annotations, `knowledge.db` with `memory_metadata` importance scoring, Ebbinghaus decay, retrieval reinforcement, and safe trivial-chatter pruning, `conversation_state.json`, `events.json`, `identity.json`, `tasks.json`). `ChatWindow` runs a 60s open-window idle check and persists interaction timestamps + OS boot time (`psutil.boot_time()`) in `database/ui_state.json` to clear only visible chat bubbles after inactivity/reboot.

---

## 5. Chrome Native Messaging IPC

`ChromeIPCServer` (`brain/chrome/ipc_server.py`) exposes a DACL-restricted Windows Named Pipe (`\\.\pipe\Echo_Chrome_IPC`) paired with rotating 32-byte hex authentication tokens (`data/chrome_token.txt`) and an explicit `ALLOWED_ACTIONS` allowlist (`get_state`, `navigate`, `new_tab`, `close_tab`, `list_tabs`, `activate_tab`, `inspect_webpage`, `click`, `type`, `read_webpage`, `scroll_webpage`, `go_back`).
