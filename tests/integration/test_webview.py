import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
"""
Quick standalone smoke test for pywebview - NOT part of the real app.

Purpose: before rewriting interfaces/chat.py and interfaces/tray.py
around pywebview, confirm two things actually work on YOUR machine:

1. pywebview + the WebView2 engine run at all (Windows 11 ships
   WebView2 and it does have ARM64 builds, but this exact combo -
   Snapdragon X Copilot+ PC - hasn't been tried in this project yet).
2. CSS backdrop-filter (the actual "glass blur" effect) renders -
   this is the one CSS feature the whole redesign depends on. If it
   doesn't render, we need to know NOW, not after a full rewrite.

We force gui='edgechromium' explicitly rather than letting pywebview
auto-pick a backend - if WebView2 isn't available for some reason,
this fails loudly with a clear error instead of silently falling back
to the old Internet Explorer engine and rendering a flat, non-blurred
box that would make us think the CSS approach itself was broken when
it wasn't. Same "fail loud instead of silently degrading" philosophy
as the _extract_text() fix in brain/ai/gemini.py.

Same status as your existing test_*.py files - disposable, safe to
delete once confirmed, never imported by the real app.

Run with:
    pip install pywebview
    python test_webview.py
"""

import webview


HTML = """
<!DOCTYPE html>
<html>
<head>
<style>

    html, body {
        margin: 0;
        padding: 0;
        height: 100%;
        overflow: hidden;
        font-family: "Segoe UI", sans-serif;
    }

    body {
        background: radial-gradient(circle at 30% 20%, #3a2a4d, transparent 60%),
                    radial-gradient(circle at 80% 70%, #2a3a5d, transparent 60%),
                    linear-gradient(160deg, #120f1a 0%, #1a1420 50%, #241a2e 100%);
        display: flex;
        align-items: center;
        justify-content: center;
    }

    /* This draggable region is what lets you move a FRAMELESS window
       by clicking its header - there's no native Windows title bar
       here to do that for us. -webkit-app-region is a Chromium
       feature (same one Electron apps rely on) that WebView2 also
       understands, since it's Chromium-based under the hood. */
    #header {
        -webkit-app-region: drag;
        padding: 14px 18px;
        color: #dceefb;
        font-weight: 600;
        display: flex;
        justify-content: space-between;
        align-items: center;
    }

    #close-btn {
        -webkit-app-region: no-drag;
        cursor: pointer;
        color: #dceefb;
        opacity: 0.6;
    }

    #close-btn:hover {
        opacity: 1;
    }

    /* This panel is the actual thing under test. If it looks like
       frosted glass - soft, blurry, faintly see-through, with the
       background gradient bleeding through - backdrop-filter works
       and the whole redesign is viable on your machine. */
    .glass-panel {
        width: 360px;
        padding: 24px;
        border-radius: 18px;
        background: rgba(255, 255, 255, 0.07);
        backdrop-filter: blur(20px);
        -webkit-backdrop-filter: blur(20px);
        border: 1px solid rgba(255, 255, 255, 0.12);
        box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4);
        color: #dceefb;
    }

    .glass-panel h2 {
        margin-top: 0;
        font-weight: 600;
    }

</style>
</head>
<body>

    <div id="header">
        <span>ECHO (drag test)</span>
        <span id="close-btn" onclick="pywebview.api.close()">&#10005;</span>
    </div>

    <div class="glass-panel">
        <h2>If this looks frosted...</h2>
        <p>...blurry, soft-edged, slightly see-through, with the
        background gradient bleeding through it &mdash; backdrop-filter
        is working and the glassy look is achievable.</p>
        <p>Also try dragging the window by the "ECHO (drag test)" bar
        at the top.</p>
    </div>

</body>
</html>
"""


class TestAPI:
    """Exposed to JS as pywebview.api.* - just enough to prove the
    Python <-> JavaScript bridge itself works, in both directions,
    before we build the real one.
    """

    def close(self):
        window.destroy()


if __name__ == "__main__":
    api = TestAPI()

    window = webview.create_window(
        "Echo UI Test",
        html=HTML,
        js_api=api,
        frameless=True,
        width=450,
        height=400,
        background_color="#120f1a"
    )

    # debug=True enables right-click "Inspect" (Chrome DevTools) in case
    # the glass effect doesn't render and we need to see why. Turn this
    # off once we're past the experimental phase.
    webview.start(debug=True, gui="edgechromium")
