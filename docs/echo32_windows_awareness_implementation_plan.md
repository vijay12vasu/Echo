# Echo 32 — Windows Awareness & Desktop Control Implementation Plan

## 1. Objective
Turn Echo 32 from a terminal-capable assistant into a Windows-aware desktop assistant that can understand applications, files, folders, processes, windows, and its own execution/project context while preserving security boundaries.

## 2. Current Architecture
The current execution flow for system and desktop tasks is as follows:
User → Qt UI → Brain/Router/ExecutiveGate → Tool registry → ToolExecutor → Execution layer → Windows/terminal/application/filesystem actions → Result → UI

Currently, tools and discovery rely on ad-hoc or simplistic methods (e.g., hardcoded aliases, simplistic App Paths registry lookups, assumption of CWD for project root).

## 3. Confirmed Root Causes

| Issue | Evidence | Root Cause | Files | Planned Fix |
|---|---|---|---|---|
| **Tray right-click menu broken** | Menu never shows on some Qt builds | `QMenu` actions use `QAction()` without a parent. This breaks native context menu lifecycle on some Windows setups. | `qt_app.py` | Assign `QMenu` as parent to `QAction` objects and ensure correct menu lifecycle management. |
| **Tray left-click does nothing** | Missing signal handler | No `self.tray.activated.connect(...)` handler exists for left-click activation. | `qt_app.py` | Add `activated` signal handler to process `ActivationReason.Trigger` (left click) to open Chat. |
| **Chat window not draggable** | User cannot drag chat window | `ChatWindow` has no `mousePressEvent` or `mouseMoveEvent` handlers. | `qt_chat.py` | Implement window dragging by capturing mouse events on empty spaces/header, avoiding the `QLineEdit` input area. |
| **Raw JSON appearing in UI/Taskbar** | Dictionary serialized to string | `brain.think()` returns `UISpec` (dict), but `handle_user_message` expects a `"result"` key. `UISpec` uses `"summary"` or `"body"`, falling back to `str(res)`. | `qt_app.py` | Implement a single, robust normalization path that handles `UISpec` dictionaries and extracts text for UI/Taskbar safely. |
| **Dock crash ACTION_REQUIRED** | Reference to undefined state | `DockState.ACTION_REQUIRED` is checked in `paintEvent` but missing from the enum definition. | `qt_dock.py` | Add `ACTION_REQUIRED` to the `DockState` enum. |
| **App discovery failure (Telegram)** | `open_application("telegram")` fails | `discover_application` only checks HKLM App Paths and Start Menu links via COM. Misses MSIX/Store, user-local installs, and registry uninstall keys. | `applications.py` | Rebuild generic app discovery using Windows Uninstall keys (HKLM/HKCU, 32/64-bit), MSIX packages, and robust alias matching. |
| **Self-awareness / project root failure** | Cannot identify own project | No context injection or discovery of `BASE_DIR`. Assumes CWD is the project root. | `brain.py`, `constants.py` | Implement robust filesystem self-awareness using `__file__`, `.git` directory detection, and explicit `BASE_DIR` logic. |

## 4. Windows Awareness Architecture
The architecture will cleanly separate discovery concerns into reusable modules without creating new frameworks. The hierarchy is:
```text
Computer Context
        |
        +-- Applications (execution/applications.py)
        +-- Processes (execution/system.py)
        +-- Windows (execution/windows.py)
        +-- Filesystem (execution/files.py)
        +-- Drives (execution/system.py)
        +-- Known Folders (execution/system.py)
        +-- Echo Self Context (config/constants.py & brain/brain.py)
```
Existing files will be extended; no redundant abstractions will be created.

## 5. Application Discovery
`execution/applications.py` will be overhauled to support a generic application discovery architecture.
**Sources to scan:**
- HKLM & HKCU Uninstall registry keys (both 32-bit and 64-bit views)
- Start Menu shortcuts (ProgramData and AppData)
- MSIX/Appx packages (using PowerShell `Get-AppxPackage` or generic registry checks)
- Desktop shortcuts
- App Paths registry
**Schema:**
```python
class ApplicationInfo:
    name: str
    display_name: str
    publisher: str
    install_location: str
    executable: str
    source: str
```
**Resolution Flow:**
`resolve_application(query)` will handle exact matches, case-insensitive matches, aliases, and partial matches. If multiple distinct applications match, the router will prompt the user to clarify.

## 6. Process / Window Awareness
**Processes:** Extend `execution/system.py` or `execution/applications.py` to support `get_running_applications()` and `is_application_running(name)`.
Fields: `pid`, `name`, `executable_path`.
**Windows:** Extend `execution/windows.py` to list windows contextually.
Fields: `hwnd`, `title`, `pid`, `visibility`.
No continuous screenshots will be used.

## 7. Filesystem Awareness
Extend `execution/files.py` to support structured intents:
- `list_directory(path)`
- `count_directory_items(path, type)`
- `get_file_metadata(path)`
- `get_drives()`
- `get_known_folders()`
We will strictly bound recursive searches (e.g., depth limits, timeout) and handle permission/reparse point errors gracefully to avoid scanning the entire C:\ drive.

## 8. Echo Self-Awareness
In `config/constants.py` and `brain/brain.py`:
- Reliably detect `ECHO_PROJECT_ROOT` using the location of `constants.py` and searching upwards for `.git` or `main.py`.
- Define `USER_HOME`, `DESKTOP`, `DOWNLOADS`, `DOCUMENTS`.
- Inject this context into the deterministic router and LLM prompt context safely so Echo knows where it is installed.

## 9. Intent Routing
Integrate structured routing into `brain/ai/router.py` (Deterministic Route) and the tool registry (`brain/ai/tools.py`).
**Intents:**
- `OPEN_APPLICATION`, `CLOSE_APPLICATION`, `LIST_APPLICATIONS`, `LIST_RUNNING_APPLICATIONS`, `CHECK_APPLICATION_RUNNING`, `LIST_WINDOWS`, `GET_ACTIVE_WINDOW`, `LIST_DIRECTORY`, `COUNT_DIRECTORY_ITEMS`, `SEARCH_FILES`, `GET_FILE_METADATA`, `GET_SYSTEM_INFO`, `GET_DRIVES`.
This will bypass the LLM for direct queries (e.g., "open telegram") while using the LLM for complex queries via `ToolExecutor`.

## 10. UI Fixes
**Tray Lifecycle (`qt_app.py`):**
- Ensure `QAction` instances have the `QMenu` as their parent.
- Connect `self.tray.activated` to handle `QSystemTrayIcon.Trigger` (left-click).
- Prevent duplicate trays and handle clean shutdown.
**Chat Dragging (`qt_chat.py`):**
- Implement `mousePressEvent` and `mouseMoveEvent` on the main container (excluding `QLineEdit` and `QScrollArea`) to allow smooth window dragging.
**Dock State (`qt_dock.py`):**
- Add `ACTION_REQUIRED = "action_required"` to `DockState` enum.
**Raw JSON / UISpec (`qt_app.py`):**
- Create `_normalize_response_text(res)` in `qt_app.py` that handles `UISpec` (dict), string, or tool results, extracting `"summary"` or `"body"` without leaking internal serialization JSON (like `"protocol":"1.0"`).

## 11. Taskbar / Status
The taskbar integration (`taskbar_bridge.py`, `status_manager.py`) works via COM and `ITaskbarList3`. The JSON leak was caused by `qt_app.py` directly stringifying `UISpec` dictionaries into the chat response, which was then mirrored or visible. The fix in Section 10 handles this by ensuring only human-readable text is pushed to the UI and taskbar. We will preserve the existing `ITaskbarList3` and Windhawk architecture.

## 12. Security Boundaries
**Tier 1 (Safe Metadata):**
- App names, process lists, window titles, drives, folder listings, file metadata. (Auto-accessible)
**Tier 2 (Normal User Content):**
- Documents, project files, standard read operations. (Requires explicit user request / ToolExecutor checks)
**Tier 3 (Sensitive Data):**
- Credentials, tokens, private keys. (Protected. Never automatically harvested. Explicit rejection if queried autonomously).

## 13. Testing Strategy
- **App Discovery:** Test registry parsing, MSIX parsing, and deduplication.
- **Resolution:** Test exact, partial, and missing matches.
- **Launch:** Test mock launches.
- **Filesystem:** Test directory counts on temp directories, bounded recursion, and project root detection.
- **Router:** Test deterministic mappings for natural language phrases ("open X", "count files in Y").
- **UI:** Test tray instantiation, left/right clicks, window dragging, and UISpec normalization.
*(All tests will be executed natively on Windows).*

## 14. Implementation Sequence
- **Stage A:** UI Regressions (Tray lifecycle, Chat dragging, DockState crash, UISpec normalization).
- **Stage B:** Self-Awareness (Project root, Known folders).
- **Stage C:** Application Discovery (Uninstall registry, MSIX, Resolution engine).
- **Stage D:** Process/Window/Filesystem (Structured tools).
- **Stage E:** Intent Routing (Deterministic routing integration).
- **Stage F:** Regression and Real Application Validation.

## 15. Explicitly Out-of-Scope
- Chrome Master / Browser automation
- Tor automation
- Browser extensions / Native Messaging
- Continuous screen monitoring
- Broad architectural rewrites (No LangChain/AutoGen)
- Unrestricted credential harvesting

## 16. Files to Modify / Create
**Modify:**
- `interfaces/qt_app.py` (Tray, UISpec)
- `interfaces/qt_chat.py` (Dragging)
- `interfaces/qt_dock.py` (DockState)
- `config/constants.py` (Self-awareness)
- `brain/brain.py` (Context injection)
- `brain/ai/router.py` (Intents)
- `brain/ai/tools.py` (Registry)
- `execution/applications.py` (App Discovery)
- `execution/system.py` (Process/Drives)
- `execution/windows.py` (Window Discovery)
- `execution/files.py` (Filesystem awareness)

**New Files:**
- Focused test files under `tests/` for UI, application discovery, and filesystem boundaries.
