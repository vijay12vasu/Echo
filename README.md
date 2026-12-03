# Echo

**An offline-first, personal AI desktop companion for Windows 11.**

![Release](https://img.shields.io/badge/release-v1.0.1-blue)
![Python](https://img.shields.io/badge/python-3.14%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%2011%20(ARM64%20%2F%20x64)-0078D4?logo=windows&logoColor=white)
![UI](https://img.shields.io/badge/UI-PySide6-41CD52)
![Architecture](https://img.shields.io/badge/architecture-Offline--First-1f2937)
![License](https://img.shields.io/badge/license-MIT-green)

Echo runs locally on your Windows PC—using local inference (`llama.cpp` / Ollama), local persistent memory, and bounded Windows tooling—so core chat, recall, system controls, and file operations work without an internet connection. Optional cloud providers (Groq, Gemini, Grok, NVIDIA NIM) act strictly as online accelerators and fallbacks.

---

## Overview & Key Features

- **Offline-First AI Routing (`brain/ai/router.py`)**: Serves replies via local `llama-server.exe` (`LocalLLMProvider`) and Ollama (`qwen3`, `phi4-mini`), automatically accelerating through configured cloud providers (`GroqModel`, `GeminiModel`, `GrokModel`, `NvidiaModel`) when online and recovering transient cooldowns once connectivity returns.
- **Word-by-Word Streaming**: Streams incremental tokens with `<think>` tag filtering across both local and cloud providers while keeping `ChatWindow` horizontally locked and monotonically expanding.
- **Persistent Local Memory (`brain/memory/`)**: Stores durable user facts/preferences (`database/profile.json`), 50-turn secret-redacted rolling exchanges (`database/conversations.json`), SQLite FTS5 archival search (`database/knowledge.db`), tasks, events, and identity state (`database/identity.json`).
- **Windows 11 Laptop Controls & Inspection (`execution/windows_master.py`, `execution/files.py`)**:
  - **Controls**: Display brightness (`WmiMonitorBrightnessMethods`), master audio volume & mute (`CoreAudio IAudioEndpointVolume`), Bluetooth radio, and Wi-Fi radio (`WinRT Radio` / `netsh`).
  - **Inspection & Files**: Live Bluetooth/Wi-Fi/volume/brightness/drive storage/battery/RAM/process checks, Echo self-resource monitoring (`get_echo_self_status`), multi-drive folder creation (`D:\...`, `Desktop\...`), and local file search/reading (`.txt`, `.py`, `.md`, `.csv`, `.json`, `.docx`, `.pdf`).
- **PySide6 Floating Composer & Offline Voice Dictation (`interfaces/`)**: Rounded dark chat window with `Ctrl+Shift+Space` global hotkey, file/image/screenshot attachments (`ChatComposer`), and offline Windows SAPI dictation (`VoiceInputManager`) staged for user review before sending.
- **Privacy & Idle Hygiene**: Strictly local-only handling of composer attachments (`=== ATTACHMENTS ===`), and automatic visible chat clearing after `30` minutes of inactivity or an OS reboot (`ECHO_CHAT_IDLE_CLEAR_MINUTES`) without deleting stored memory.

---

## Architecture

```mermaid
flowchart LR
    UI["PySide6 UI<br/>(ChatWindow / ChatComposer / Voice)"] --> Brain["Brain Mediator<br/>(Intent, Context, Preferences)"]
    Brain --> Router["AIRouter<br/>(Deterministic / Local / Online)"]
    Brain <--> Memory["Local Memory Store<br/>(profile.json, conversations.json, knowledge.db)"]
    Router --> Gateway["ToolExecutor<br/>(Security & Confirmation Gate)"]
    Gateway --> Tools["Windows Master, Files,<br/>Chrome IPC & System Tools"]
    Router --> LocalAI["Local Inference<br/>(llama-server.exe / Ollama)"]
    Router -. optional online only .-> CloudAI["Cloud Providers<br/>(Groq / Gemini / Grok / NVIDIA)"]
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete breakdown of request routing, process lifecycle, IPC authentication, and persistence.

---

## Quick Start

### Prerequisites
- **Windows 11** (verified on Qualcomm Snapdragon X ARM64 and compatible x64 systems)
- **Python 3.14+**
- **Local AI (for offline inference)**:
  - `llama_cpp/llama-server.exe` + a GGUF model (defaults to `models/qwen2.5-3b-instruct/qwen2.5-3b-instruct-q4_k_m.gguf`), and/or
  - [Ollama](https://ollama.com/) running locally (`qwen3:4b`, `phi4-mini`)

### Installation

```powershell
# 1. Clone and enter the repository
cd echo

# 2. Install runtime dependencies
pip install -r requirements.txt

# 3. Create your local environment config (optional cloud API keys + local paths)
Copy-Item .env.example .env

# 4. Run Echo with console logs
python main.py

# Or launch silently in the background with pythonw.exe
pythonw main.py
```

To start Echo automatically on Windows sign-in (`shell:startup`), run [install_autostart.ps1](install_autostart.ps1) once (and [uninstall_autostart.ps1](uninstall_autostart.ps1) to remove it).

---

## Shortcuts & Example Commands

| Action / Prompt | Behavior |
| :--- | :--- |
| `Ctrl+Shift+Space` | Toggle Echo chat window globally (`interfaces/hotkeys.py`) |
| `reduce the brightness to 20 percent` | Sets display brightness to `20%` via `set_brightness` |
| `set volume to 40%` / `mute` / `unmute` | Controls master audio output via CoreAudio (`set_volume` / `set_mute`) |
| `turn on bluetooth` / `is my wifi on?` | Toggles or inspects local radios (`set_bluetooth_state`, `get_wifi_info`) |
| `create new folder named sample in d drive` | Resolves `D:\sample` and executes `create_folder` via `ToolExecutor` |
| `how much ram processor u use` | Reports Echo & `llama-server` CPU/RAM, active route, and memory counts (`get_echo_self_status`) |
| `Remember that my favorite programming language is java` | Saves explicit durable preference to `database/profile.json` |
| `echo restart` / `restart echo` | Triggers authenticated parent-child handoff restart (`execution/lifecycle.py`) |

---

## Privacy & Safety Summary

- **Local-Only Attachments**: Prompts carrying `=== ATTACHMENTS ===` are restricted exclusively to local providers (`local_qwen`, `ollama`, `phi4_mini`) and never fall back to cloud APIs.
- **Confirmation-Gated Actions**: `ToolExecutor` + `config/permissions.py` hold destructive or system-modifying operations (deletions, overwrites, process termination, Windows service changes, high-risk commands) until the user explicitly confirms.
- **Protected OS Directories**: File creation, modification, moves, renames, and deletions inside `C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`, and `C:\ProgramData` are blocked.
- **Secret Redaction**: API keys and token patterns are scrubbed before writing conversation history or router error diagnostics.

See [SECURITY.md](SECURITY.md) for the full security model.

---

## Testing

Install development dependencies and run the suite:

```powershell
pip install -r requirements-dev.txt

# Fast offline/online v1 regression suite
python -m pytest tests/regression/test_offline_v1_live_bugs.py -v --tb=short

# Full automated suite (verified v1.0.1 baseline: 646 passed, 4 skipped)
python -m pytest tests/unit tests/integration tests/regression -q --tb=short
```

---

## Roadmap

### Completed (`v1.0.0` – `v1.0.1`)
- Offline-first hybrid routing (`llama.cpp` + Ollama + Groq/Gemini/Grok/NVIDIA) with streaming and `<think>` filtering
- Windows 11 ARM64 laptop controls, inspection tools, self-resource awareness, and authenticated self-restart
- Durable cross-mode `ProfileMemory` & `KnowledgeBase` FTS5 retrieval, local-only attachment isolation, and 30-minute idle/reboot visible chat reset
- PySide6 composer with `+` attachment menu and offline Windows SAPI dictation

### Planned (`v2`)
- Spoken TTS voice output and full-duplex voice conversation loops
- Direct image/vision model forwarding for attached composer images
- Enhanced companion personality refinements and an in-app memory viewer
- Cold-boot Windows Fast Startup autostart verification
