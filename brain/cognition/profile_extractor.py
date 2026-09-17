import re
from typing import Tuple, Optional, Any

class ProfileExtractor:
    """
    Extracts explicit user preferences and corrections.
    Follows Memory V2 constraints: only runs expensive parsing if deterministic
    heuristics suggest the presence of a meaningful correction or preference.
    """
    def __init__(self, ai_router=None, memory=None):
        self.ai = ai_router
        self.memory = memory

    def extract(self, text: str) -> Optional[Tuple[str, str, str]]:
        """
        Returns (scope, key, value) if a preference is found.
        Scopes: "USER_PERSISTENT", "CURRENT_PROJECT", "TEMPORARY"
        """
        text = text.strip()
        text_lower = text.lower()

        # 1. Very fast deterministic legacy regexes
        m = re.search(r"my name is (.+)", text, re.I)
        if m: return ("USER_PERSISTENT", "name", m.group(1).strip())
        
        # 2. Heuristic check: is this a correction or preference?
        preference_markers = [
            "always do", "never do", "always use", "never use", 
            "prefer", "make sure to", "next time", "from now on",
            "stop doing", "don't do that", "instead, use", "remember to",
            "i like it when"
        ]
        
        temporary_markers = ["just for now", "this time", "ignore that", "nvm", "nevermind"]
        
        if not any(m in text_lower for m in preference_markers):
            return None
            
        if any(m in text_lower for m in temporary_markers):
            return None # Temporary correction, do not store
            
        # 3. If we have AI and memory, do a lightweight extraction
        if self.ai and self.memory:
            prompt = f"""
You are Echo's Preference Extraction Module.
The user just provided a correction or preference.
User message: "{text}"

Categorize this preference.

Respond strictly with ONE line in this format:
SCOPE|KEY|VALUE

Where SCOPE is one of:
- USER_PERSISTENT (General preference for all tasks, e.g., "always be concise")
- CURRENT_PROJECT (Preference specific to current coding or work context)
- TEMPORARY (Only applies right now, do not save long-term)

Keep KEY short (e.g., "response_style", "preferred_tool").
Keep VALUE concise but actionable.

If it's not a real preference, return: TEMPORARY|none|none
"""
            try:
                # Use fast generation
                result = self.ai.generate(prompt, prompt)
                if "|" in result:
                    parts = result.strip().split("|")
                    if len(parts) >= 3:
                        scope = parts[0].strip().upper()
                        key = parts[1].strip()
                        val = parts[2].strip()
                        if scope in ["USER_PERSISTENT", "CURRENT_PROJECT"] and key.lower() != "none":
                            return (scope, key, val)
            except:
                pass

        return None