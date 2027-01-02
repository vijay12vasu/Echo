"""
Shared, absolute file-system locations for the whole project.

Why this file exists: every memory file (profile, conversations,
events, projects) was being opened with a relative path, like
"database/profile.json". A relative path is resolved against whatever
folder the program happened to be *launched from* - not the folder the
project actually lives in. That works as long as you always start Echo
the exact same way, but breaks silently the moment you don't (a
different terminal location, an IDE's Run button, a desktop shortcut) -
Echo quietly starts reading and writing a different, empty set of
files, instead of throwing an error you'd notice.

BASE_DIR below is computed from this file's own location on disk, which
never changes no matter how or from where Echo gets started.
"""

import os

# __file__ is this file's own path. Going up two folders
# (config/constants.py -> config/ -> project root) gives the project's
# real location, regardless of the current working directory.
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DATABASE_DIR = os.path.join(BASE_DIR, "database")
GENERATED_FILES_DIR = os.path.join(BASE_DIR, "generated_files")

PROFILE_FILE = os.path.join(DATABASE_DIR, "profile.json")
CONVERSATIONS_FILE = os.path.join(DATABASE_DIR, "conversations.json")
EVENTS_FILE = os.path.join(DATABASE_DIR, "events.json")
PROJECTS_FILE = os.path.join(DATABASE_DIR, "projects.json")
IDENTITY_FILE = os.path.join(DATABASE_DIR, "identity.json")
INTENTIONS_FILE = os.path.join(DATABASE_DIR, "intentions.json")

LOGS_DIR = os.path.join(BASE_DIR, "logs")

# Records which AI provider actually answered each message and how
# long it took (see brain/ai/router.py). The app runs windowed with no
# visible console, so this is the only way to see, after the fact,
# whether a slow reply came from Gemini, Groq, or the local Ollama
# fallback - rather than guessing.
AI_TIMING_LOG_FILE = os.path.join(LOGS_DIR, "ai.log")
UI_STATE_FILE = os.path.join(DATABASE_DIR, "ui_state.json")
PROACTIVE_STATE_FILE = os.path.join(DATABASE_DIR, "proactive_state.json")
ROUTINES_FILE = os.path.join(DATABASE_DIR, "routines.json")
PLAYBOOK_FILE = os.path.join(DATABASE_DIR, "playbook.json")
STYLE_PROFILE_FILE = os.path.join(DATABASE_DIR, "style_profile.json")
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "data", "screenshots")
