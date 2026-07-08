"""
Broader perception than active_window.py - returns the titles of every
open window, not just whichever one has focus. Uses pygetwindow, same
library active_window.py already depends on - no new install needed.
"""

import pygetwindow as gw


def get_all_windows() -> list[str]:

    try:
        windows = gw.getAllWindows()
    except Exception:
        return []

    titles = []

    for window in windows:

        title = window.title.strip()

        if title:
            titles.append(title)

    return titles