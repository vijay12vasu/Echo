"""
execution/automation.py

The Execution Mode Router - the piece that decides *where* and *how
visibly* a task runs, per the four-mode model in the Autonomous
Workspace design doc (docs/AUTONOMOUS_WORKSPACE.md):

    Mode 1  Background        - no screen interruption at all
    Mode 2  Hidden Workspace   - minimized/off-screen browser or app
    Mode 3  Virtual Desktop    - a separate Windows virtual desktop
    Mode 4  Shared Desktop     - user's current screen, permission-gated

Only Modes 1 and 4 are implemented in this slice. Modes 2 and 3 need
real OS-level workspace management (hidden browser contexts, Windows
Virtual Desktop COM APIs) that hasn't been built yet - see the
NotImplementedError branches below, which exist so a future task can
fail loudly and specifically instead of silently misbehaving in the
wrong mode.

Why this file, not a method on Brain or a new Worker class yet: Brain
should keep deciding *what* to do; this decides *where a decided task
physically runs*. Keeping it a separate, small module means a future
tool (e.g. "fill out this form", "download this installer") can ask
the router for a mode and a cursor, without Brain or ToolExecutor
needing to know anything about pywebview, virtual desktops, or window
handles - same separation of concerns as execution/screen.py knowing
about screenshots so nothing else has to.

How this reuses infrastructure that already exists rather than
building a second permission system: config/permissions.py already
lets a tool opt into "ask the user before running"
(REQUIRES_CONFIRMATION) via ToolExecutor's pending-action flow. A
Mode 4 task is exactly "ask the user before running" - so a future
UI-touching tool should be added to REQUIRES_CONFIRMATION like any
other confirmation-gated tool, and reach for
ExecutionModeRouter.run(...) *inside* its own function body once
confirmed. This module doesn't re-implement confirmation; it assumes
the caller already has permission to proceed and focuses only on
"now that this is allowed to run, where does it run, and does the
cursor show up."
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional, Protocol


class ExecutionMode(Enum):

    BACKGROUND = "background"
    HIDDEN_WORKSPACE = "hidden_workspace"
    VIRTUAL_DESKTOP = "virtual_desktop"
    SHARED_DESKTOP = "shared_desktop"


@dataclass
class AutomationTask:
    """Describes one automation job before it runs - enough for the
    router to pick a mode, and enough for a future transparency panel
    (see plan_summary() below) to show the user what's about to
    happen, per the "Downloading Unreal Engine / ✓ Open browser / ✓
    Download installer..." example in the design doc.

    requires_ui is the one field that actually drives mode selection
    right now. estimated_seconds and steps are display-only in this
    slice - wired for the transparency panel, not yet read by any UI.
    """

    name: str
    requires_ui: bool = False
    steps: List[str] = field(default_factory=list)
    estimated_seconds: Optional[int] = None


class CursorController(Protocol):
    """The interface execution-layer code depends on, not the
    concrete pywebview implementation. interfaces/virtual_cursor.py
    provides the real one; nothing in execution/ imports interfaces/
    directly, keeping the existing dependency direction (interfaces ->
    brain/execution, never the reverse) intact.
    """

    def show(self) -> None: ...
    def hide(self) -> None: ...
    def move_to(self, x: int, y: int, duration: float = 0.4) -> None: ...
    def click(self) -> None: ...
    def set_typing(self, active: bool) -> None: ...
    def set_thinking(self, active: bool) -> None: ...
    def success(self) -> None: ...
    def fade_out(self) -> None: ...


class _NullCursor:
    """Default cursor controller before anything real is registered -
    every call is a harmless no-op. Exists so BACKGROUND-mode tasks
    (the vast majority) and any code path that runs before the UI
    layer has started up never has to null-check a cursor object
    before touching it, and so tests can exercise
    ExecutionModeRouter.run() with zero GUI involved at all.
    """

    def show(self) -> None: pass
    def hide(self) -> None: pass
    def move_to(self, x: int, y: int, duration: float = 0.4) -> None: pass
    def click(self) -> None: pass
    def set_typing(self, active: bool) -> None: pass
    def set_thinking(self, active: bool) -> None: pass
    def success(self) -> None: pass
    def fade_out(self) -> None: pass


_cursor: CursorController = _NullCursor()


def set_cursor_controller(controller: CursorController) -> None:
    """Registers the real VirtualCursorWindow once the UI layer has
    created one. Same injection pattern already used for
    reminder_manager.notify in interfaces/chat.py - the lower layer
    holds a slot, the higher layer fills it in at startup.
    """

    global _cursor
    _cursor = controller


class ExecutionModeRouter:

    def choose_mode(self, task: AutomationTask) -> ExecutionMode:
        """Narrow-slice decision: no UI needed -> background, straight
        away. UI needed -> shared desktop, since that's the only
        UI-capable mode built so far. A real implementation of Modes 2
        and 3 would insert themselves here as better options *before*
        falling back to shared desktop - e.g. "requires_ui and a
        browser is enough" -> hidden workspace; "requires_ui and the
        user is actively working" -> virtual desktop.
        """

        if not task.requires_ui:
            return ExecutionMode.BACKGROUND

        return ExecutionMode.SHARED_DESKTOP

    def run(self, task: AutomationTask, action: Callable[[CursorController], str]) -> str:
        """Runs action(cursor), choosing the cursor's visibility to
        match the chosen mode.

        action receives the active CursorController so it can drive
        move_to()/click()/set_typing()/etc. itself while it works -
        this function doesn't try to guess what the task is doing
        internally, it just makes sure the *right cursor* (real or
        null) is available and visible/hidden at the right moments
        around it.

        Callers must assume this can raise NotImplementedError for
        modes that don't exist yet - that's deliberate, not a bug to
        catch and swallow, since the design doc requires you know when
        a required mode doesn't work rather than have it silently do
        the wrong thing (using shared_desktop's screen when you asked
        for hidden_workspace's invisibility would be a policy
        violation, not a benign fallback).
        """

        mode = self.choose_mode(task)

        if mode is ExecutionMode.BACKGROUND:
            return action(_NullCursor())

        if mode is ExecutionMode.SHARED_DESKTOP:

            _cursor.show()

            try:
                return action(_cursor)
            finally:
                # Runs even if action() raises, so a failed task never
                # leaves the orb stranded on screen.
                _cursor.fade_out()

        if mode is ExecutionMode.HIDDEN_WORKSPACE:
            raise NotImplementedError(
                "Hidden Workspace (Mode 2) isn't built yet - needs a "
                "minimized/off-screen browser context (e.g. a "
                "Playwright browser launched headed-but-hidden, or a "
                "second, minimized window). See 'Mode 2' in "
                "docs/AUTONOMOUS_WORKSPACE.md for the intended design "
                "before building this."
            )

        if mode is ExecutionMode.VIRTUAL_DESKTOP:
            raise NotImplementedError(
                "Virtual Desktop (Mode 3) isn't built yet - needs "
                "Windows' undocumented Virtual Desktop COM interfaces "
                "(no public Win32 API exists for desktop-switching as "
                "of this writing; pyvda is the common community "
                "wrapper). See 'Mode 3' in "
                "docs/AUTONOMOUS_WORKSPACE.md before building this."
            )

        raise AssertionError(f"Unhandled ExecutionMode: {mode}")

    def plan_summary(self, task: AutomationTask) -> str:
        """Builds the plain-text transparency block from the design
        doc's example ("Downloading Unreal Engine / [ ] Open browser /
        [ ] Download installer / ..."). Not yet wired into the chat
        window - interfaces/chat.py would need a new
        _push_message()-style call to actually show this before a
        Mode 4 task runs. Built now so that wiring is a small, later
        change instead of a new design decision.
        """

        lines = [task.name]

        for step in task.steps:
            lines.append(f"  [ ] {step}")

        mode = self.choose_mode(task)
        lines.append(f"Execution Mode: {mode.value}")

        if task.estimated_seconds is not None:
            minutes = max(1, round(task.estimated_seconds / 60))
            lines.append(f"Estimated time: {minutes} min")

        return "\n".join(lines)


# One shared instance, same convention as reminder_manager in
# execution/reminders.py - a future tool imports this directly rather
# than constructing its own router.
mode_router = ExecutionModeRouter()
