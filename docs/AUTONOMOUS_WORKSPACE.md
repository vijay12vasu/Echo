# Autonomous Workspace & Virtual Cursor — Design Doc

_Companion to PROJECT_STATE.md. Read that first for current architecture;
this doc covers one feature area: Echo's own workspace presence._

## Mission (unchanged from the original proposal)

Echo should never interrupt your work unless absolutely necessary, and
when it does act visibly, it should look like Echo doing it — not a
second mouse cursor, not a mystery window stealing focus.

## Where this fits in what already exists

Nothing here replaces the Brain / mediator pattern. It adds one new
capability, following the same layering PROJECT_STATE.md already
describes:

```
User
  |
Brain  (decides WHAT to do — unchanged)
  |
ToolExecutor  (existing confirmation gate — reused, not replaced)
  |
[ tool function ]
  |
ExecutionModeRouter   <-- new: decides WHERE it runs
  |
CursorController      <-- new: shows Echo doing it (or shows nothing)
  |
Operating System
```

`Brain` still never calls execution code directly, and execution code
still never imports from `interfaces/` — the router only ever talks
to a `CursorController` *protocol*, and the interfaces layer is the one
that supplies a real implementation at startup. Same dependency
direction as `ChatWindow` owning `Brain`, not the other way around.

## What's actually built in this slice

| File | Status |
|---|---|
| `execution/automation.py` | New — `ExecutionModeRouter`, `AutomationTask`, `CursorController` protocol |
| `interfaces/virtual_cursor.py` | New — `VirtualCursorWindow`, the real cursor |
| `interfaces/web/cursor.html/.css/.js` | New — the orb's rendering |
| `interfaces/tray.py` | Modified — creates the cursor window, registers it |
| `requirements.txt` | Modified — added `pywebview` (was already an undeclared dependency of `chat.py`) |

Modes 1 (Background) and 4 (Shared Desktop) work end to end. Modes 2
and 3 raise `NotImplementedError` on purpose — the roadmap section
below explains what each actually needs before it can be built for real.

**Not yet tested on a live Windows session** — I don't have a Windows
environment available to run this in, so the pywebview/win32 pieces
are written carefully but unverified. The one thing to manually check
before trusting it: run Echo, trigger a Mode 4 task, and confirm a
real click on a window under the orb reaches that window, not the orb
(see the docstring on `_apply_click_through()` in `virtual_cursor.py`).

## The Execution Mode Router

| Mode | Built? | What it does |
|---|---|---|
| 1. Background | Yes | No screen interruption. No cursor shown. This is the router's default whenever `AutomationTask.requires_ui` is `False`. |
| 2. Hidden Workspace | No | Minimized/off-screen browser context. Needs a real headless-but-controllable browser (e.g. Playwright launched off-screen), not built yet. |
| 3. Virtual Desktop | No | A separate Windows virtual desktop. Windows has no *public* Win32 API for this — the common approach is `pyvda` (wraps the undocumented `IVirtualDesktopManager` COM interface). Worth prototyping in isolation before wiring in, since undocumented COM interfaces can change between Windows builds. |
| 4. Shared Desktop | Yes | Runs on your real screen, cursor visible, **permission-gated**. |

### Why Mode 4 doesn't need a new permission system

`config/permissions.py` already has exactly the right mechanism:
`REQUIRES_CONFIRMATION`, checked by `ToolExecutor.execute()` before any
tool runs, holding the action until you say yes via
`ToolExecutor.run_pending()`. A future UI-touching tool (e.g. "fill
out this form") should:

1. Get added to `REQUIRES_CONFIRMATION` in `config/permissions.py`,
   exactly like any other tool that needs a yes/no first.
2. Inside its own function body, once it's actually running (meaning
   you already said yes), call `mode_router.run(task, action)`.

That's it — Mode 4's "ask before touching your screen" requirement in
the original proposal is just the existing confirmation flow, reused,
not a second system living in `automation.py`.

### Example: how a future tool would use this

```python
# execution/some_future_tool.py
from execution.automation import AutomationTask, mode_router

def fill_out_form(url: str, values: dict) -> str:
    """(docstring the AI model reads to know when to call this)"""

    task = AutomationTask(
        name=f"Filling out form at {url}",
        requires_ui=True,
        steps=["Open browser", "Navigate to form", "Fill fields", "Submit"],
        estimated_seconds=45,
    )

    def action(cursor):
        cursor.set_thinking(True)
        # ... open the page, find the form fields ...
        cursor.set_thinking(False)

        for field_x, field_y in [...]:
            cursor.move_to(field_x, field_y)
            cursor.set_typing(True)
            # ... actually type into the field ...
            cursor.set_typing(False)

        cursor.move_to(submit_x, submit_y)
        cursor.click()
        # ... actually click submit ...
        cursor.success()

        return "Form submitted."

    return mode_router.run(task, action)
```

Note what this example *doesn't* do: it doesn't call any real
mouse/keyboard input APIs. This slice draws the orb; it doesn't yet
synthesize real clicks or keystrokes at a target window. That's a
separate, still-unbuilt piece — see "Real input synthesis" below.

Then register it exactly like every other tool today: add to
`AVAILABLE_TOOLS` in `brain/ai/tools.py`, add a `GROQ_TOOL_SCHEMAS`
entry, and add `"fill_out_form"` to `REQUIRES_CONFIRMATION`.

## The Virtual Cursor

A full-virtual-screen, click-through, always-on-top overlay window
(one extra `pywebview` window alongside the existing chat window),
rendering a single animated orb (`interfaces/web/cursor.*`), styled
with the same purple/pink palette as the chat window's `style.css` so
it reads as the same character.

States implemented: idle (hidden), moving (CSS-eased glide, driven by
`move_to()`), click (expanding ring pulse), typing (quick tap loop),
thinking (slow breathing pulse), success (green flash), fade-out.

**Click-through** is the one piece doing real OS-level work: after the
window loads, its extended window style gets `WS_EX_LAYERED |
WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW` patched in via `pywin32`/`ctypes`
— same "reach past the GUI library into the real Windows API" pattern
`brain/perception/input_activity.py` already uses for idle detection.
This is what guarantees your real cursor and your real clicks are
never intercepted, per the original proposal's non-negotiable design
goal.

## What's genuinely NOT built yet (roadmap, in rough priority order)

1. **Real input synthesis.** Nothing here moves the *actual* OS mouse
   or sends real keystrokes — the orb is a visualization layered over
   wherever real automation happens. Real automation would most
   naturally live behind the same `CursorController.move_to()` /
   `.click()` calls (so a tool's code doesn't change), by having the
   real implementation *also* call something like `pyautogui` or raw
   `SendInput` at the same coordinates. Not added as a dependency yet
   since nothing calls it — add it when the first real Mode-4 tool
   needs to actually interact with a UI element, not before.
2. **Transparency / task-plan panel.** `ExecutionModeRouter.plan_summary()`
   already builds the text block from the original proposal
   ("Downloading Unreal Engine / [ ] Open browser / ..."), but nothing
   displays it yet. Natural next step: a `_push_message()`-style call
   in `interfaces/chat.py` before a Mode 4 task's confirmation prompt.
3. **Mode 2 — Hidden Workspace.** Needs a real off-screen/minimized
   browser worker (Playwright is the natural fit — the original
   proposal explicitly prefers it over vision-based automation, and
   it fits the "Screen Understanding priority: Native APIs → UI
   Automation → Browser Automation → Vision, last resort" ordering
   from the vision doc).
4. **Mode 3 — Virtual Desktop.** Needs `pyvda` or equivalent, and
   should be prototyped standalone (create desktop, move a window to
   it, switch back) before touching `automation.py` at all.
5. **Action Graph / Action Memory.** The "learn a workflow once, run
   it instantly next time, no LLM required" idea from the vision doc.
   This wants its own storage (a new `database/actions.json` or
   similar, following the existing `database/*.json` convention) and
   is independent of the router — reasonable to build any time after
   Modes 2/3 exist, since there's nothing to memorize yet.
6. **World Model / Event-based wake-up / Confidence scoring / Local
   AI routing / Predictive habits.** All genuinely part of the
   original vision, all much larger pieces of work than the workspace
   feature itself, and all deliberately out of scope for this pass —
   flagged here so a future session doesn't need to rediscover that
   they were considered and intentionally deferred, not forgotten.

## Testing this slice

`tests/` currently has empty stub files (per PROJECT_STATE.md). The
one thing here that's actually unit-testable without Windows or a
GUI at all is `ExecutionModeRouter` — `choose_mode()` and `run()` only
depend on the `CursorController` protocol, so a fake in-memory cursor
(just recording which methods got called) is enough to test mode
selection and the background/shared-desktop branches without ever
opening a real window. That's a reasonable first entry for
`tests/test_execution.py` if you pick the automated-tests item back up.
