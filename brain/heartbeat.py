import threading
import time

from brain.brain import Brain
from interfaces.cli import Spinner


class Heartbeat:

    # How often the background watcher checks whether Echo has
    # something to say - short, so it feels responsive rather than on
    # a slow fixed schedule. This is just how often it *looks*; how
    # often it actually *speaks* is limited separately, inside
    # Brain.check_in().
    CHECK_INTERVAL_SECONDS = 15

    def __init__(self):

        self.brain = Brain()
        self.spinner = Spinner()
        self._stop_event = threading.Event()

    def start(self):

        print("=" * 50)
        print("❤️  Echo is Awake")
        print("Type 'exit' to quit.")
        print("=" * 50)

        watcher = threading.Thread(target=self._watch, daemon=True)
        watcher.start()

        while True:

            user = input("\nYou: ")

            if user.lower() in ("exit", "quit"):

                print("\nEcho: Goodbye, Vijay.")
                self._stop_event.set()
                break

            self.spinner.start()

            try:

                reply = self.brain.think(user)

                self.spinner.stop()

                print(f"\nEcho: {reply}")

            except Exception as e:

                self.spinner.stop()

                print("\nEcho Error:")
                print(e)

    def _watch(self):
        """Runs the whole time Echo is open, in the background, checking
        every few seconds whether Echo has something to say on its own.

        Same idea as the spinner - a second thread running alongside the
        main one - but instead of animating, it's quietly watching, and
        only writes to the screen when it actually has something worth
        saying.

        Known rough edge: a plain terminal isn't built for messages to
        pop in unprompted, so this will look a little abrupt next to
        your typing prompt. That's a real limitation of doing this in a
        black command window - a proper notification (the OS-style idea
        from before) will feel much more natural. This is the
        decision-making half of that feature, built now so it's ready
        to plug into a nicer display later.
        """

        while not self._stop_event.is_set():

            time.sleep(self.CHECK_INTERVAL_SECONDS)

            try:

                message = self.brain.check_in()

                if message:

                    print(f"\n\nEcho (unprompted): {message}\n\nYou: ", end="", flush=True)

            except Exception:

                # A failed background check should never crash the app -
                # just skip this round and try again next time.
                pass