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