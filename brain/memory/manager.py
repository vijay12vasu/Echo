from datetime import datetime

from brain.memory.short_term import ShortTermMemory
from brain.memory.timeline import Timeline


class MemoryManager:

    def __init__(self):

        self.short_term = ShortTermMemory()
        self.timeline = Timeline()

    def update(self, context, events):

        context["timestamp"] = datetime.now().isoformat()

        self.short_term.add_snapshot(context)

        for event in events:

            event["timestamp"] = context["timestamp"]

            self.short_term.add_event(event)

            self.timeline.add(event)

    def latest_snapshot(self):

        return self.short_term.latest_snapshot()

    def latest_event(self):

        return self.short_term.latest_event()

    def snapshots(self):

        return self.short_term.snapshot_history()

    def events(self):

        return self.short_term.event_history()

    def timeline_history(self):

        return self.timeline.history()