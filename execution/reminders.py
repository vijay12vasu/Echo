"""
Reminder tool - lets Echo remember something you asked it to say later,
and actually say it when the time comes.

Design: reminders persist to disk (database/reminders.json) so they
survive Echo restarting, same pattern as every other memory file. A
background thread checks periodically for anything due and calls a
"notify" function when one fires. By default that's just print(), but
whichever interface starts Echo (tray, gui, cli) can swap that in for
something better - see interfaces/chat.py, which points it at a real
popup.

Why one shared instance (`reminder_manager`) instead of building this
fresh wherever it's needed? Two very different pieces of code need the
*same* list of reminders: the AI tool (called from brain/ai/tools.py,
which adds reminders) and whichever UI is running (which needs to know
when one fires). A singleton guarantees they're both looking at the
same data without threading a manager object through Brain's
constructor just for this.

Known limitation, on purpose for now: this uses a relative path
("database/reminders.json"), same as the other memory files did before
config/constants.py fixed the cross-launcher path bug. If your current
constants.py exposes a BASE_DIR, tell me its exact name and I'll point
this at it too - didn't want to guess at an import that might not
exist.
"""

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta


class ReminderManager:

    CHECK_INTERVAL_SECONDS = 10

    def __init__(self, filepath="database/reminders.json"):

        self.filepath = filepath
        self._lock = threading.Lock()

        # Plain print until a UI attaches something better - keeps this
        # class usable on its own (e.g. in tests) without needing a
        # tray icon to exist first.
        self.notify = self._default_notify

        if not os.path.exists(self.filepath):
            self._save([])

        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------

    def _load(self):

        with self._lock:
            with open(self.filepath, "r") as f:
                return json.load(f)

    def _save(self, reminders):

        with self._lock:
            with open(self.filepath, "w") as f:
                json.dump(reminders, f, indent=4)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def add(self, message: str, when: str) -> str:
        """Parses `when` and stores the reminder. Returns a short
        confirmation string - this is what lets the AI actually say
        "okay" back to you instead of silently doing something.
        """

        due = self._parse_time(when)

        if due is None:
            return (
                f"I couldn't understand the time '{when}'. Try "
                f"something like '2pm', '14:30', or 'in 20 minutes'."
            )

        reminders = self._load()

        reminders.append({
            "message": message,
            "due": due.isoformat(),
            "fired": False
        })

        self._save(reminders)

        return f"Okay, I'll remind you at {due.strftime('%I:%M %p')}: {message}"

    def pending(self):

        return [r for r in self._load() if not r["fired"]]

    def stop(self):

        self._stop_event.set()

    # ------------------------------------------------------------------
    # Time parsing - deliberately simple, no extra dependency yet
    # ------------------------------------------------------------------

    def _parse_time(self, when: str):
        """Handles two common phrasings: a clock time today ("2pm",
        "14:30") and a relative offset ("in 20 minutes", "in 1 hour").
        Anything fancier (dates, "next Tuesday") is out of scope for
        now. If this turns out to matter a lot day to day, the real
        upgrade is the `dateutil` library, which parses almost any
        human time expression - hand-rolling the two most common cases
        first keeps this dependency-free until we know it's worth it.
        """

        when = when.strip().lower()

        relative = re.match(r"in\s+(\d+)\s*(minute|min|hour|hr)s?", when)

        if relative:

            amount = int(relative.group(1))
            unit = relative.group(2)

            if unit.startswith("hour") or unit == "hr":
                return datetime.now() + timedelta(hours=amount)

            return datetime.now() + timedelta(minutes=amount)

        for fmt in ("%I%p", "%I:%M%p", "%H:%M"):

            try:

                parsed = datetime.strptime(when.replace(" ", ""), fmt)

                due = datetime.now().replace(
                    hour=parsed.hour,
                    minute=parsed.minute,
                    second=0,
                    microsecond=0
                )

                # If that clock time already passed today, assume
                # tomorrow - "remind me at 2pm" at 5pm shouldn't fire
                # immediately.
                if due < datetime.now():
                    due += timedelta(days=1)

                return due

            except ValueError:
                continue

        return None

    # ------------------------------------------------------------------
    # Background watcher
    # ------------------------------------------------------------------

    def _watch(self):

        while not self._stop_event.is_set():

            time.sleep(self.CHECK_INTERVAL_SECONDS)

            reminders = self._load()
            changed = False

            for reminder in reminders:

                if reminder["fired"]:
                    continue

                due = datetime.fromisoformat(reminder["due"])

                if datetime.now() >= due:

                    reminder["fired"] = True
                    changed = True

                    try:
                        self.notify(reminder["message"])
                    except Exception:
                        pass

            if changed:
                self._save(reminders)

    def _default_notify(self, message: str):

        print(f"\n🔔 Reminder: {message}\n")


# One shared instance - see module docstring for why this must be a
# singleton rather than built fresh per caller.
reminder_manager = ReminderManager()


def set_reminder(message: str, when: str) -> str:
    """Tool function exposed to the AI. Schedules a reminder that Echo
    will bring up on its own once it's due. `when` can be a clock time
    (e.g. '2pm', '14:30') or a relative offset (e.g. 'in 20 minutes').
    """

    return reminder_manager.add(message, when)