class Guardian:
    """Decides whether Echo is allowed to interrupt you right now.

    Originally this only fired for one reason: distraction. That meant
    "speaking up" and "warning about distraction" were the same thing
    - Echo could go silent for hours as long as you stayed on a
    productive-looking app. Two more signals are added below so Echo
    can speak up for reasons that aren't a warning at all:

    - idle too long: you haven't touched the keyboard or mouse in a
      while - you actually stepped away.
    - long focused streak: you've been on the same productive window
      for a long stretch - a good moment for encouragement or a break
      suggestion, not a warning.

    window_minutes and idle_minutes are deliberately two different
    numbers, not one reused for both checks:

    - window_minutes = how long the active window title has stayed
      the same. Good for the "long streak" check - staying on one
      window for 30 minutes really does suggest focused work,
      regardless of whether you're actively typing every second.
    - idle_minutes = how long since Windows last saw a real keypress
      or mouse movement, system-wide. This is what "idle" should
      actually mean - typing steadily in the same editor for 20
      minutes is NOT idle, even though the window never changed.

    Using window_minutes for both (the old behavior) meant "still
    typing in the same app" and "walked away from the desk" looked
    identical to Guardian - both showed up as "window hasn't changed."
    That's the false "you seem stuck" nudge firing while you're
    clearly active.
    """

    IDLE_MINUTES = 8
    LONG_STREAK_MINUTES = 30

    def evaluate(self, context, attention, goal, window_minutes=0, idle_minutes=0):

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

        if idle_minutes >= self.IDLE_MINUTES:
            return {
                "interrupt": True,
                "reason": f"User hasn't touched the keyboard or mouse for about {int(idle_minutes)} minutes."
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