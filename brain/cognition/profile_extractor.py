import re


class ProfileExtractor:

    def extract(self, text):

        text = text.strip()

        # Name
        m = re.search(r"my name is (.+)", text, re.I)
        if m:
            return ("name", m.group(1).strip())

        # Favorite language
        m = re.search(r"my favorite language is (.+)", text, re.I)
        if m:
            return ("favorite_language", m.group(1).strip())

        # Goal
        m = re.search(r"my goal is (.+)", text, re.I)
        if m:
            return ("goal", m.group(1).strip())

        return None