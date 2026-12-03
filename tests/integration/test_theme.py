import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
"""
test_theme.py - standalone check for interfaces/system_theme.py.

Same disposable-script status as test_ollama.py, test_webview.py, etc.
- never imported by the real app, safe to delete anytime.

Prints the colors we're about to feed into Echo's CSS, so you can
eyeball them against Windows' own accent color before we trust this
silently inside the real app - same "verify against something real,
not an assumption" habit as everything else in this project.

Quick way to compare: Settings > Personalization > Colors shows your
current accent color swatch directly. You should be able to tell at a
glance whether --accent-1 below is clearly the same color, or clearly
wrong (e.g. it prints orange but your accent swatch is blue) - if it's
wrong, the registry byte-order assumption in system_theme.py needs
revisiting.

Run with:
    python test_theme.py
"""

from interfaces.system_theme import get_theme_colors


colors = get_theme_colors()

for name, value in colors.items():
    print(f"{name}: {value}")
