# Third-Party Notices

Echo incorporates adapted design patterns and non-voice Windows utility logic inspired by the following open-source project:

## OpenUltron (`codeWithNitish01/OpenUltron`)
- **Repository:** https://github.com/codeWithNitish01/OpenUltron
- **License:** Apache License 2.0 (January 2004, http://www.apache.org/licenses/)
- **Adapted Patterns & Areas:**
  1. **Pre-Cloud Secret, OTP & Payment Card Redaction** (`brain/ai/privacy_scrubber.py`): Regex + Luhn-validated redaction patterns adapted from `src/ultron/analytics/redaction.py` and `src/ultron/server/ultron_safety.py`.
  2. **Local Screen Capture, Ollama Multimodal Vision & Local OCR Fallback** (`execution/screen_vision.py`): Local screenshot capture, multimodal Ollama `/api/chat` invocation, and local OCR text extraction fallback adapted from `src/ultron/cli/_screen.py`, `src/ultron/engine/ollama.py`, and `src/ultron/server/screen_text.py`.
  3. **Zero-AI User-Defined Routines** (`execution/routines.py`): Deterministic multi-step trigger parsing and execution flow adapted from `frontend/src/lib/routines.ts`.
  4. **Protected OS / Self Process Guardrails for Closing Applications** (`execution/applications.py`): Protected critical Windows process blocklist adapted from `src/ultron/server/pc_control.py`.
