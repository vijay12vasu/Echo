# Security & Privacy Policy

Echo is designed as an **offline-first local desktop assistant** where sensitive user data, attached files, and OS execution remain under explicit local control.

---

## 1. Local Privacy Guarantees

- **Strict Local-Only Attachment Routing (`=== ATTACHMENTS ===`)**:
  Whenever a prompt contains `=== ATTACHMENTS ===` from `ChatComposer` (uploaded documents, extracted text, images, or captured screenshots), `AIRouter` enforces `local_only=True`. All cloud providers (`groq`, `grok`, `gemini`, `nvidia`) are stripped from every provider chain and fallback path. If local inference (`local_qwen`, `ollama`, `phi4_mini`) is unavailable, Echo fails closed with a local-only error rather than forwarding private context to external APIs.
- **Offline Integrity**:
  When offline (`online_provider_available is False` or `FORCE_LOCAL_MODE=true`), web-dependent requests fail explicitly instead of silently attempting external calls.
- **Secret Redaction**:
  API keys, bearer tokens, and secret patterns are automatically redacted (`[REDACTED_SECRET]`) in `ConversationMemory` before persistence and masked in `AIRouter` provider error diagnostics.

---

## 2. Execution Security Boundaries

- **Single Tool Gateway (`brain/ai/tool_executor.py`)**:
  All system, filesystem, clipboard, UI automation, terminal, and laptop control actions execute strictly through `ToolExecutor.execute()`. Model arguments cannot supply or spoof `bypass_confirmation` flags.
- **Mandatory Confirmation Gate (`config/permissions.py`)**:
  Destructive or consequential operations—`delete_file`, `delete_folder`, file overwrites/appends (`write_file`, `append_file`), `rename_file`, `move_file`, `copy_file`, `terminate_process`, `manage_windows_service`, GUI input synthesis (`click`, `type_text`, `hotkey`, `press_key`), and high-risk terminal commands—require explicit user confirmation before execution.
- **Protected Windows OS Directories (`execution/files.py`)**:
  `validate_writable_target_path()` blocks creating, modifying, moving, renaming, or deleting paths inside:
  - `C:\Windows` (`%WINDIR%` / `%SystemRoot%`)
  - `C:\Program Files` (`%ProgramFiles%`)
  - `C:\Program Files (x86)` (`%ProgramFiles(x86)%`)
  - `C:\ProgramData` (`%ProgramData%`)
- **Document & Path Validation (`execution/documents.py`, `execution/files.py`)**:
  Blocks `..` path traversal and UNC network paths in `SecureDocumentReader`, validates file sizes (`50 MB` limit) and magic bytes (`%PDF`, OOXML `PK\x03\x04`), and keeps Chrome Native Messaging restricted to a DACL-secured local Named Pipe (`\\.\pipe\Echo_Chrome_IPC`) with short-lived rotating hex tokens.

---

## 3. Credential Hygiene & Reporting

- Never commit `.env`, `database/*.json`, `database/*.db`, `data/`, `logs/`, `llama_cpp/`, or `models/` (all ignored in `.gitignore`).
- Use `.env.example` as a template with empty API key fields.
- If you discover a security issue in Echo, please open a minimal report describing reproduction steps and affected components without posting credentials, personal files, or private tokens.
