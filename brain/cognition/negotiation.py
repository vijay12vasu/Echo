class NegotiationEngine:

    def negotiate(self, reason):

        if not reason:

            return False

        reason = reason.lower()

        valid = [

            "food",
            "eat",
            "lunch",
            "dinner",
            "family",
            "call",
            "bathroom",
            "rest",
            "water",
            "sleep"

        ]

        for word in valid:

            if word in reason:

                return True

        return False