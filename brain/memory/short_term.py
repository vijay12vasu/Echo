from collections import deque


class ShortTermMemory:

    def __init__(self, max_snapshots=300, max_events=300):

        self.snapshots = deque(maxlen=max_snapshots)

        self.events = deque(maxlen=max_events)

    def add_snapshot(self, context):

        self.snapshots.append(context)

    def add_event(self, event):

        self.events.append(event)

    def latest_snapshot(self):

        if self.snapshots:
            return self.snapshots[-1]
        return None

    def latest_event(self):

        if self.events:
            return self.events[-1]
        return None

    def snapshot_history(self):

        return list(self.snapshots)

    def event_history(self):

        return list(self.events)