class EventDetector:

    def __init__(self):

        self.last_context = None

    def detect(self, context):

        events = []

        if self.last_context is None:

            events.append({
                "type": "startup",
                "message": "Echo started observing."
            })

        else:

            if self.last_context["current_window"] != context["current_window"]:

                events.append({

                    "type": "window_changed",

                    "from": self.last_context["current_window"],

                    "to": context["current_window"]

                })

            if self.last_context["clipboard"] != context["clipboard"]:

                events.append({

                    "type": "clipboard_changed"

                })

        self.last_context = context

        return events