"""
interfaces/virtual_cursor.py

Echo's own on-screen presence while it's working - a small glowing
orb, not a second Windows mouse cursor. Rebuilt in Tkinter after
empirically proving pywebview/WebView2 cannot support transparency for
this kind of overlay - WebView2 renders through its own GPU compositor,
which ignores classic Windows colorkey transparency, confirmed by
watching SetLayeredWindowAttributes report success while the screen
stayed solid pink regardless.

Tkinter renders through classic Win32/GDI painting - the exact
substrate colorkey transparency was built for - and exposes it as a
genuine first-class feature (-transparentcolor), not something we have
to hand-roll with raw ctypes calls against a framework that was never
designed to support it.

THREAD SAFETY: Tkinter is not thread-safe, same as the project's
original chat.py. Every public method here hands its real work to the
main thread via root.after(0, ...) before touching the canvas -
identical reasoning to why the old chat.py needed window.after(0, ...)
everywhere a background thread touched the UI.

Trade-off, stated plainly: Canvas has no real blur, so the soft CSS
glow is approximated with overlapping ovals of shrinking size and
fading color - a well-worn trick, visibly less silky than true CSS
blur, in exchange for transparency that actually works.

NOT currently wired into the real app - tray.py doesn't create one.
Exercised only through quick_test.py. Keeps the same protocol shape
(show/hide/move_to/click/set_typing/set_thinking/success/fade_out/
is_visible) as the pywebview version, so whatever eventually wires
this in doesn't need to care which implementation is underneath.
"""

import math
import time
import tkinter as tk


# Tkinter's OWN colorkey mechanism uses this exact value - any pixel
# drawn in this color becomes genuinely invisible AND click-through at
# the real Windows level, no manual style bits or separate
# click-through step required.
_CHROMA_KEY = "#ff00ff"

_ORB_RADIUS = 13
_GLOW_RINGS = 4
_GLOW_STEP = 6
_GLOW_BASE_ALPHA = 0.35

_MOVE_DURATION_SECONDS = 0.35
_TAP_PERIOD_SECONDS = 0.35
_THINK_PERIOD_SECONDS = 1.6
_CLICK_RING_DURATION = 0.5
_SUCCESS_FLASH_DURATION = 0.6
_FADE_DURATION = 0.25

_FRAME_MS = 16  # ~60fps for all animation loops below

_ACCENT_1 = (123, 92, 255)   # matches --accent-1 from the web theme
_ACCENT_2 = (255, 111, 199)  # matches --accent-2
_SUCCESS = (87, 227, 154)    # matches --success


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp_color(c1, c2, t):
    return tuple(round(_lerp(c1[i], c2[i], t)) for i in range(3))


def _to_hex(rgb):
    r, g, b = (max(0, min(255, c)) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


class VirtualCursorWindow:

    def __init__(self):

        self.root = tk.Tk()
        self.root.withdraw()

        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", _CHROMA_KEY)
        self.root.config(bg=_CHROMA_KEY)

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()

        self.root.geometry(f"{screen_w}x{screen_h}+0+0")

        self.canvas = tk.Canvas(
            self.root,
            width=screen_w,
            height=screen_h,
            bg=_CHROMA_KEY,
            highlightthickness=0,
            bd=0
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self._x = screen_w // 2
        self._y = screen_h // 2

        self._visible = False
        self._state = "idle"
        self._anim_generation = 0

        self._orb_items = []
        self._click_ring_item = None

        self._draw_orb(self._x, self._y)

        self._pulse_phase = 0.0
        self._pulse_last_tick = time.perf_counter()

        self._tick()

    # ---- drawing ----

    def _draw_orb(self, x, y):

        for item in self._orb_items:
            self.canvas.delete(item)

        self._orb_items = []

        for i in range(_GLOW_RINGS, 0, -1):

            radius = _ORB_RADIUS + i * _GLOW_STEP
            alpha = _GLOW_BASE_ALPHA * (1 - i / (_GLOW_RINGS + 1))

            color = _lerp_color(_ACCENT_1, _ACCENT_2, 0.5)
            blended = _lerp_color((18, 15, 26), color, alpha)

            item = self.canvas.create_oval(
                x - radius, y - radius, x + radius, y + radius,
                fill=_to_hex(blended), outline=""
            )
            self._orb_items.append(item)

        orb_color = _lerp_color(_ACCENT_1, _ACCENT_2, 0.5)

        item = self.canvas.create_oval(
            x - _ORB_RADIUS, y - _ORB_RADIUS, x + _ORB_RADIUS, y + _ORB_RADIUS,
            fill=_to_hex(orb_color), outline=""
        )
        self._orb_items.append(item)

    # ---- CursorController protocol (public, thread-safe entry points) ----

    def show(self) -> None:
        self.root.after(0, self._show_impl)

    def _show_impl(self):
        self.root.deiconify()
        self._visible = True

    def hide(self) -> None:
        self.root.after(0, self._hide_impl)

    def _hide_impl(self):
        self.root.withdraw()
        self._visible = False

    def move_to(self, x: int, y: int, duration: float = _MOVE_DURATION_SECONDS) -> None:
        self.root.after(0, lambda: self._move_to_impl(x, y, duration))

    def _move_to_impl(self, x, y, duration):

        if not self._visible:
            self._show_impl()

        self._anim_generation += 1
        my_generation = self._anim_generation

        start_x, start_y = self._x, self._y
        start_time = time.perf_counter()

        def step():

            if my_generation != self._anim_generation:
                return

            elapsed = time.perf_counter() - start_time
            fraction = min(elapsed / duration, 1.0)
            eased = 1 - (1 - fraction) ** 3

            self._x = round(_lerp(start_x, x, eased))
            self._y = round(_lerp(start_y, y, eased))

            self._draw_orb(self._x, self._y)

            if fraction < 1.0:
                self.root.after(_FRAME_MS, step)

        step()

    def click(self) -> None:
        self.root.after(0, self._click_impl)

    def _click_impl(self):

        if self._click_ring_item:
            self.canvas.delete(self._click_ring_item)

        self._click_ring_item = self.canvas.create_oval(
            self._x - _ORB_RADIUS, self._y - _ORB_RADIUS,
            self._x + _ORB_RADIUS, self._y + _ORB_RADIUS,
            outline=_to_hex(_ACCENT_2), width=2
        )

        start_time = time.perf_counter()

        def animate():

            elapsed = time.perf_counter() - start_time
            fraction = min(elapsed / _CLICK_RING_DURATION, 1.0)

            radius = _ORB_RADIUS + fraction * (_ORB_RADIUS * 3)

            self.canvas.coords(
                self._click_ring_item,
                self._x - radius, self._y - radius,
                self._x + radius, self._y + radius
            )

            if fraction < 1.0:
                self.root.after(_FRAME_MS, animate)
            else:
                self.canvas.delete(self._click_ring_item)
                self._click_ring_item = None

        animate()

    def set_typing(self, active: bool) -> None:
        self.root.after(0, lambda: setattr(self, "_state", "typing" if active else "idle"))

    def set_thinking(self, active: bool) -> None:
        self.root.after(0, lambda: setattr(self, "_state", "thinking" if active else "idle"))

    def success(self) -> None:
        self.root.after(0, self._success_impl)

    def _success_impl(self):

        start_time = time.perf_counter()

        def animate():

            elapsed = time.perf_counter() - start_time
            fraction = elapsed / _SUCCESS_FLASH_DURATION

            if fraction >= 1.0:
                return

            intensity = max(0.0, 1 - abs(fraction - 0.4) / 0.6)

            base = _lerp_color(_ACCENT_1, _ACCENT_2, 0.5)
            flashed = _lerp_color(base, _SUCCESS, intensity)

            if self._orb_items:
                self.canvas.itemconfig(self._orb_items[-1], fill=_to_hex(flashed))

            self.root.after(_FRAME_MS, animate)

        animate()

    def fade_out(self) -> None:
        self.root.after(0, self._fade_out_impl)

    def _fade_out_impl(self):

        start_time = time.perf_counter()
        start_radius = _ORB_RADIUS

        def animate():

            elapsed = time.perf_counter() - start_time
            fraction = min(elapsed / _FADE_DURATION, 1.0)

            radius = start_radius * (1 - fraction)

            if self._orb_items:
                self.canvas.coords(
                    self._orb_items[-1],
                    self._x - radius, self._y - radius,
                    self._x + radius, self._y + radius
                )

            if fraction < 1.0:
                self.root.after(_FRAME_MS, animate)
            else:
                self._hide_impl()
                self._draw_orb(self._x, self._y)  # restored full-size for next show()

        animate()

    @property
    def is_visible(self) -> bool:
        return self._visible

    # ---- idle pulse loop (thinking/typing) ----

    def _tick(self):

        now = time.perf_counter()
        dt = now - self._pulse_last_tick
        self._pulse_last_tick = now

        if self._state == "thinking":

            self._pulse_phase += dt / _THINK_PERIOD_SECONDS
            scale = 1 + 0.18 * math.sin(self._pulse_phase * 2 * math.pi)
            self._apply_pulse_scale(scale)

        elif self._state == "typing":

            self._pulse_phase += dt / _TAP_PERIOD_SECONDS
            scale = 1 - 0.15 * max(0, math.sin(self._pulse_phase * 2 * math.pi))
            self._apply_pulse_scale(scale)

        self.root.after(_FRAME_MS, self._tick)

    def _apply_pulse_scale(self, scale):

        if not self._orb_items:
            return

        radius = _ORB_RADIUS * scale

        self.canvas.coords(
            self._orb_items[-1],
            self._x - radius, self._y - radius,
            self._x + radius, self._y + radius
        )

    def run(self):
        """Only used by quick_test.py's standalone demo. The real app
        doesn't call this yet - Tkinter's mainloop() would conflict
        with pywebview's own event loop already running the chat
        window, and that integration question is out of scope right
        now (the feature that would actually use this cursor is
        parked).
        """

        self.root.mainloop()