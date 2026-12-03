"""
interfaces/system_theme.py

Reads Windows' own accent color and derives Echo's UI-accent palette
from it - used for the send button and your message bubbles.

The header logo ring no longer uses any of this - it's now a FIXED
rainbow gradient (in style.css), on purpose: a logo is a brand
identity mark, not a UI accent, so it stays the same regardless of
your wallpaper - the same reason the Windows/Apple logo doesn't
recolor itself to match your desktop. --accent-3 existed only to feed
that ring in the previous version and has no other consumer, so it's
removed here rather than left as unused dead code.
"""

import colorsys
import winreg


_FALLBACK_RGB = (123, 92, 255)

# How far around the color wheel we rotate the system accent to get a
# second, complementary tone for message bubbles/send button gradient.
_SECOND_HUE_OFFSET_DEGREES = 35


def _read_system_accent_rgb():
    """Reads HKCU\\Software\\Microsoft\\Windows\\DWM\\AccentColor.
    Packed in legacy COLORREF order (blue, green, red, from most to
    least significant byte, with alpha on top) - an old Win32/GDI
    convention, not a typo in the shifts below.
    """

    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM")

    try:
        value, _ = winreg.QueryValueEx(key, "AccentColor")
    finally:
        winreg.CloseKey(key)

    red = value & 0xFF
    green = (value >> 8) & 0xFF
    blue = (value >> 16) & 0xFF

    return (red, green, blue)


def _rotate_hue(rgb, degrees):
    """Shifts an RGB color around the color wheel by `degrees`,
    keeping its original lightness/saturation - hue is an angle, and
    plain RGB has nowhere to store one, so we convert through HLS,
    adjust hue alone, then convert back.
    """

    r, g, b = (c / 255 for c in rgb)

    h, l, s = colorsys.rgb_to_hls(r, g, b)
    h = (h + degrees / 360) % 1.0

    r2, g2, b2 = colorsys.hls_to_rgb(h, l, s)

    return (round(r2 * 255), round(g2 * 255), round(b2 * 255))


def _to_hex(rgb):
    r, g, b = rgb
    return f"#{r:02x}{g:02x}{b:02x}"


def _to_rgba(rgb, alpha):
    r, g, b = rgb
    return f"rgba({r}, {g}, {b}, {alpha})"


def get_theme_colors():
    """Returns CSS custom-property names -> values, derived from your
    Windows accent color - consumed by #send-btn and .msg-row.user
    .msg-bubble in style.css. Interfaces/chat.py applies whatever keys
    this returns without naming them individually, so this function
    stays the one place that decides what the "system accent" palette
    contains.
    """

    try:
        primary_rgb = _read_system_accent_rgb()

    except Exception:
        primary_rgb = _FALLBACK_RGB

    secondary_rgb = _rotate_hue(primary_rgb, _SECOND_HUE_OFFSET_DEGREES)

    return {
        "--accent-1": _to_hex(primary_rgb),
        "--accent-2": _to_hex(secondary_rgb),
        "--glow-1": _to_rgba(primary_rgb, 0.25),
        "--glow-2": _to_rgba(secondary_rgb, 0.18),
    }