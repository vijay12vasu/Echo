class Guardian:
    """Decides whether Echo is allowed to interrupt you right now.

    Originally this only fired for one reason: distraction. That meant
    "speaking up" and "warning about distraction" were the same thing
    - Echo could go silent for hours as long as you stayed on a
    productive-looking app. Two more signals are added below so Echo
    can speak up for reasons that aren't a warning at all:

    - idle too long: the active window hasn't changed in a while -
      maybe you stepped away, or got stuck on something.
    - long focused streak: you've been on the same productive window
      for a long stretch - a good moment for encouragement or a break
      suggestion, not a warning.

    window_minutes is a cheap proxy, not a perfect one - it can't tell
    "still reading the same page" apart from "actually away from the
    keyboard." Good enough to start with; a real idle detector (mouse/
    keyboard activity) would be the upgrade if this fires at the wrong
    times.
    """

    IDLE_MINUTES = 8
    LONG_STREAK_MINUTES = 30

    def evaluate(self, context, attention, goal, window_minutes=0):

        if goal["goal_state"] == "distracted":
            return {
                "interrupt": True,
                "reason": "User is distracted."
            }

        if goal["goal_state"] == "working" and window_minutes >= self.LONG_STREAK_MINUTES:
            return {
                "interrupt": True,
                "reason": f"User has been working the same thing for about {int(window_minutes)} minutes straight."
            }

        if window_minutes >= self.IDLE_MINUTES:
            return {
                "interrupt": True,
                "reason": f"Nothing on screen has changed for about {int(window_minutes)} minutes."
            }

        if goal["goal_state"] == "working":
            return {
                "interrupt": False,
                "reason": "User is working."
            }

        return {
            "interrupt": False,
            "reason": "Continue observing."
        }