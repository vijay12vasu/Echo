# Third-Party Notices

Echo incorporates adapted design patterns and non-voice Windows utility logic inspired by the following open-source project:

## OpenUltron (`codeWithNitish01/OpenUltron`)
- **Repository:** https://github.com/codeWithNitish01/OpenUltron
- **License:** Apache License 2.0 (January 2004, http://www.apache.org/licenses/)
- **Adapted Patterns & Areas:**
  1. **Pre-Cloud Secret, OTP & Payment Card Redaction** (`brain/ai/privacy_scrubber.py`): Regex + Luhn-validated redaction patterns adapted from `src/ultron/analytics/redaction.py` and `src/ultron/server/ultron_safety.py`.
  2. **Local Screen Capture, Windows WinRT OCR, Ollama Multimodal Vision & Fallback** (`execution/ocr.ps1`, `execution/screen_vision.py`, `execution/pilot_screen.py`): Built-in `Windows.Media.Ocr` PowerShell runner, local screen capture, multimodal Ollama `/api/chat` invocation, and UIA-first/OCR-second control extraction adapted from `src/ultron/server/ocr.ps1`, `src/ultron/server/screen_text.py`, `src/ultron/cli/_screen.py`, and `src/ultron/engine/ollama.py`.
  3. **Safe Windows Pilot Mode & Human-Override Safety Guardrails** (`execution/pilot_mode.py`, `interfaces/qt_pilot_overlay.py`): UIA step planner, password/banking hard block, double-`Esc`/mouse-move kill switch, risky-action confirmation gating, and top status pill UX adapted from `src/ultron/server/pilot_mode.py`, `src/ultron/server/desktop_control.py`, `src/ultron/pilot_pill.py`, and `src/ultron/pilot_cursor.py`.
  4. **Zero-AI User-Defined Routines** (`execution/routines.py`): Deterministic multi-step trigger parsing and execution flow adapted from `frontend/src/lib/routines.ts`.
  5. **Protected OS / Self Process Guardrails for Closing Applications** (`execution/applications.py`): Protected critical Windows process blocklist adapted from `src/ultron/server/pc_control.py`.
