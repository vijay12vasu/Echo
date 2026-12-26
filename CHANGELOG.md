# Changelog

All notable changes to Echo are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.0] - 2026-12-26

### Added
- **Unified Cross-Model Memory (`brain/memory/unified_context.py`, `brain/brain.py`)**: Added `UnifiedMemoryContextBuilder` ("One Brain, Many Voices") used across both `_think_fast_conversation()` and `Brain.think()`, giving `local_qwen`, `ollama`, `phi4_mini`, `groq`, `cerebras`, and `gemini` identical persona rules, `_echo_memory_summary_v1`, active topic stack, model-agnostic `ConversationMemory` windows (`6` offline with smart character budgeting / up to `10` online / 48h carryover), and hybrid retrieved memories, while `Brain._record_completed_turn()` persists every model's reply uniformly.
- **Distraction-Proof Multi-Topic Stack & Hybrid Offline Recall (`brain/cognition/conversation_state.py`, `brain/memory/knowledge_base.py`)**: Added persistent 5-slot `topic_stack` surviving math/hardware/side-question distractions and resuming prior threads (`"back to Docker..."`), plus pure-Python hybrid TF-IDF + stem/synonym + character 3-gram similarity and recent-history fallback scan (`~150` rows / `~30` summaries) blended with FTS5 BM25 and Ebbinghaus retention.
- **Memory Synthesizer & Contradiction Resolution (`brain/memory/memory_synthesizer.py`, `brain/memory/profile_memory.py`)**: Added deterministic extraction of implicit personal facts, roles, projects, goals, habits, and replacements (`"Actually I switched from Java to Python"`, `"My favorite language is Rust"`), updating conflicting sibling keys and synthesizing a compact `_echo_memory_summary_v1` portrait (`<= 600` chars).
- **Local-Only Personal Routing & Regression Suite (`brain/ai/router.py`, `tests/regression/test_v1_2_unified_brain_memory.py`)**: Added `is_personal_or_private_query()` to keep personal, preference, identity, goal, and stored-memory questions strictly local (`Local • Personal • <Engine>`) even when Wi-Fi is online, while stripping private personal summaries from non-personal cloud prompts and pairing with `echo_stable` Git worktree isolation (`scripts/promote_to_stable.ps1`).
- **Automated Test Verification**: Verified full suite at **669 passed, 4 skipped** (`tests/unit`, `tests/integration`, `tests/regression`).

## [1.1.0] - 2026-12-06

### Added
- **Human-Brain Memory Engine (`brain/memory/knowledge_base.py`, `brain/memory/profile_memory.py`, `brain/memory/conversation_memory.py`)**: Added additive `memory_metadata` SQLite table in `database/knowledge.db`, automatic `compute_memory_importance()` scoring, `compute_memory_strength()` Ebbinghaus retention decay (`stability_days` + retrieval reinforcement increments), `recent_summaries()`, `recent_substantive_exchanges()`, safe `prune_faded_memories()` (pruning only old unpinned, unreinforced low-importance chatter), and `ProfileMemory.touch_preferences()` reinforcement.
- **Chat Continuity & Topic Tracking (`brain/brain.py`, `brain/cognition/conversation_state.py`)**: Added synchronous substantive topic extraction protected against ephemeral deterministic math/volume turns, pronoun/follow-up search expansion (`_expand_memory_search_query()`), active conversation thread injection, temporal recall surfacing recent summaries and substantive exchanges, adaptive offline/online history windows, 24-hour cross-session carryover, and session rollover summarization (`summarizer.summarize_session_async()`).
- **Cerebras Provider (`brain/ai/cerebras.py`) & Regression Suite (`tests/regression/test_v1_1_human_memory.py`)**: Added stdlib `CerebrasModel` supporting chat, SSE streaming (`ThinkTagStreamFilter`), tool calling, and `reasoning_effort` tuning alongside comprehensive `v1.1.0` regression tests.

### Changed & Fixed
- **Groq / Cerebras / Gemini Cloud Stack & Startup Recovery (`config/settings.py`, `brain/ai/router.py`, `brain/ai/groq.py`, `brain/ai/gemini.py`, `brain/ai/health.py`, `brain/ai/local_llm.py`, `.env.example`)**: Tailored active online routing to **Groq** (`openai/gpt-oss-120b`), **Cerebras** (`gpt-oss-120b`), and **Gemini** (`gemini-3.5-flash-lite`), added first-turn startup network detection (`_ensure_network_sampled()`), moved HTTP `402` (`payment_required`) / `404` (`model_not_found`) into 15-minute `AUTH_ERROR` cooldowns, clamped Gemini deadlines (`>= 10_000ms`), added `LocalInferenceManager` startup retry on port-release races, and preserved strict local-only `=== ATTACHMENTS ===` isolation.
- **100% Silent Text-Only UI & Max-2-Bubble Rule (`interfaces/qt_chat.py`, `interfaces/qt_composer.py`, `interfaces/notifications.py`)**: Removed all microphone UI and SAPI speech modules (`interfaces/voice_input.py`), silenced Windows toast notifications (`ToastAudio(silent=True)`), enforced immediate pruning on user submit (max `1` bubble while thinking, `2` with reply), and added a 60s open-window idle reset timer.
- **v1.0.1 Audit Fixes (`main.py`, `brain/memory/conversation_memory.py`, `execution/documents.py`)**: Replaced hardcoded startup log path with root-relative `_ROOT_DIR`, preserved 50-turn history in `annotate_latest_selection()`, and allowed safe non-system data-drive (`D:\`) reads while blocking UNC, traversal, protected OS directories, and `.env`/credential paths.
- **Automated Test Verification**: Verified full suite at **664 passed, 4 skipped** (`tests/unit`, `tests/integration`, `tests/regression`).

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
