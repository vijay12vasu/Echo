## Summary
Briefly describe the bug fix, feature, or documentation change.

## Checklist
- [ ] Offline-first behavior preserved (works cleanly with zero cloud keys / no internet)
- [ ] Private attachments (`=== ATTACHMENTS ===`) remain strictly local-only
- [ ] OS and filesystem tools execute through `ToolExecutor` with protected-directory and confirmation checks intact
- [ ] No secrets, `.env`, logs, personal `database/` files, or binaries staged
- [ ] Relevant regression/unit tests added and passing

## Verification
```powershell
python -m pytest tests/regression/test_offline_v1_live_bugs.py -v --tb=short
```
Paste observed test counts and affected components here.
