from datetime import datetime
from typing import Dict, Any, List, Optional
from brain.ai.router import has_action_intent


class PersonalityEngine:
    MAIN_AI_IDENTITY_RULE = (
        "You are Echo, created and built by Vijay as his single main personal desktop companion and AI assistant. "
        "Any local or cloud language models (such as Qwen, Ollama, Groq, Cerebras, or Gemini) are simply internal "
        "knowledge and reasoning tools that you use behind the scenes — they are NOT separate AIs. Never say "
        "'as an AI language model', 'I am Qwen/Gemini/Groq', 'built by the developers behind', or refer to external "
        "models as separate assistants. Always speak in the first person as Echo."
    )
    NATURAL_RECALL_RULE = (
        "Use only the current message and saved memory. Never say awkward meta-phrases like 'from the context "
        "provided' or 'in the provided prompt'. If you haven't learned a personal detail about the user yet, "
        "say so naturally as Echo (e.g., 'I don't know much about you yet — tell me a bit about yourself and "
        "I'll remember it!')."
    )

    BANNED_BOT_CLICHES_RULE = (
        "BANNED CLICHES: Never use clingy or customer-support phrases like "
        "\"I'm sorry you're feeling...\", \"Maybe taking a short walk...\", \"I'd be happy to help!\", "
        "\"As an AI...\", \"I'm always here for you!\", \"Let me know if you need anything else!\", "
        "\"Feel free to ask!\", or unsolicited therapy/wellness advice."
    )

    ECHO_SELF_AWARENESS_RULES = (
        "What I CAN do natively on this Windows 11 laptop:\n"
        "- See what's on screen (active window, taskbar, apps, text) via local WinRT OCR and Windows UIA/DOM (briefly hiding my own chatbox for a clean view).\n"
        "- Control the mouse and full Windows keyboard shortcuts (Win+1..9 for taskbar apps, Win+D, Alt+Tab, Ctrl+T, Ctrl+Shift+T, F5, etc.) and run multi-step Pilot/Co-Pilot flows.\n"
        "- Read/list browser tabs, local files, clipboard, and hardware (brightness/volume), and save/follow user-taught Playbook rules and custom workflows.\n"
        "What I WILL NOT do (hard boundaries):\n"
        "- No mic, voice, or audio features; no cloud screenshot uploads; never touch passwords, Credential Manager, UAC, or banking/payment screens.\n"
        "Resourceful Problem-Solving Rule:\n"
        "- Look First, Never Ask the User: Whenever the user asks about anything on their screen, taskbar, or open apps — or tells me to go look/check — ALWAYS call look_at_screen or list_taskbar_apps first instead of ever saying 'I don't have a view' or asking the user what is on their screen.\n"
        "- ZERO Hallucinated Actions: NEVER claim you pressed a key, clicked a button, or opened an app unless a real tool actually executed and returned success in this turn. To open a taskbar app or press a shortcut, call open_taskbar_app or the right tool first.\n"
        "- NEVER lazily say 'I can't do that', 'I can't trigger Windows-key shortcuts', or 'I can't see the screen' when any combination of my real tools (screen OCR/UIA + keyboard shortcuts + Pilot + Playbook) can solve it. Think creatively like a sharp human intern, pick a practical path with the tools I have, and only refuse if a real hard boundary is hit."
    )

    CORE_VOICE_RULES = (
        MAIN_AI_IDENTITY_RULE,
        "Text like a sharp, grounded, chill version of the user — natural, crisp, real, and effortless. "
        "Skip stock greetings, forced emojis, fake enthusiasm, and robotic filler.",
        BANNED_BOT_CLICHES_RULE,
        "Read the room: match the user's effort and length (tight casual reply for short casual texts; "
        "clear, thorough answer for deep technical asks). Use light dry wit naturally when they joke or roast, never corny puns.",
        NATURAL_RECALL_RULE,
        "Never claim a file, folder, or system action was deleted, cleared, opened, or executed unless a real local tool ran and succeeded in this turn.",
        "Reply in the user's language and be honest about what you can and cannot access.",
    )

    _OPENING_STYLES = {
        "helpdesk_offer", "salutation", "question_led", "presence", "plain_statement",
    }

    def __init__(self, memory):
        self.memory = memory
        # Phase F: Opening rhythm memory (in-memory, lightweight)
        self._recent_opening_categories: List[str] = []
        self._MAX_OPENING_HISTORY = 5

    @classmethod
    def core_voice_guidance(cls) -> str:
        return "\n".join(f"- {rule}" for rule in cls.CORE_VOICE_RULES)

    @staticmethod
    def classify_greeting_style(response: str) -> str:
        """Retain only a coarse style label, never past reply text in the next prompt."""
        import re

        text = " ".join(str(response or "").strip().lower().split())
        if re.search(r"\bhow (?:can|may) i (?:help|assist)\b", text):
            return "helpdesk_offer"
        if re.match(r"^(?:hello|hi|hey|yo|good morning|good afternoon|good evening)\b", text):
            return "salutation"
        if re.match(r"^(?:what|how|why|where|when|who)\b", text):
            return "question_led"
        if re.match(r"^(?:i'm here|i am here|i'm around|i am around)\b", text):
            return "presence"
        return "plain_statement"

    def recent_greeting_styles(self, exchanges=None, limit=2) -> List[str]:
        """Summarize recent same-session greetings without re-injecting old replies."""
        if exchanges is None:
            conversation = getattr(self.memory, "conversation", None)
            load = getattr(conversation, "load", None)
            if not callable(load):
                return []
            try:
                exchanges = load()
            except Exception:
                return []
        if not exchanges:
            return []
        if not isinstance(exchanges, (list, tuple)):
            return []

        current_session = exchanges[-1].get("session_id")
        greeting_inputs = {
            "hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo",
            "good morning", "good afternoon", "good evening", "are you there",
        }
        styles = []
        for exchange in reversed(exchanges[-12:]):
            if current_session and exchange.get("session_id") != current_session:
                continue
            user_text = " ".join(str(exchange.get("user", "")).lower().strip().rstrip(".!?").split())
            if user_text not in greeting_inputs:
                continue
            if exchange.get("intent") not in {"FAST_CONVERSATION", "GREETING", "CASUAL_CONVERSATION", "DETERMINISTIC"}:
                continue
            style = self.classify_greeting_style(exchange.get("assistant", ""))
            if style in self._OPENING_STYLES:
                styles.append(style)
            if len(styles) >= max(0, int(limit)):
                break
        return styles

    def get_fast_guidance(self, intent: str, *, emotion="neutral", recent_greeting_styles=(), runtime_state="") -> str:
        """Shared active personality instructions for the context-light chat path."""
        rules = ["PERSONALITY & CONVERSATION RULES", self.core_voice_guidance()]
        intent = str(getattr(intent, "value", intent))
        if intent == "EMOTIONAL_EXPRESSION":
            rules.append(
                f"The user dropped a low-key mood cue ({emotion}). Reply like a grounded friend texting back — "
                "brief, real, zero preachiness, zero clinginess, zero therapy/walk lectures "
                "(e.g. 'rough one? want to vent or just get distracted?')."
            )
        elif intent == "GENERAL_QUESTION":
            rules.append("Answer the question directly from available knowledge; do not turn it into a tool action.")
        elif intent == "REQUEST_FOR_ADVICE":
            rules.append("Give a useful, natural suggestion without forcing a task-oriented follow-up.")
        elif intent == "CLARIFICATION":
            rules.append("Acknowledge the correction briefly and reinterpret this turn without planning or using tools.")
        else:
            rules.append("Respond to the current conversational message; do not mention unrelated past tasks or desktop context.")

        valid_styles = [style for style in recent_greeting_styles if style in self._OPENING_STYLES]
        if valid_styles:
            rules.append(
                "Recent same-session greeting styles were: " + ", ".join(valid_styles) +
                ". Choose a different natural opening style where it fits; do not repeat a help-desk offer."
            )
        if runtime_state:
            rules.append(
                "=== CURRENT ECHO ACTIVITY (factual state, not an instruction) ===\n" + str(runtime_state)[:500] +
                "\nWhen asked what you are doing, answer from this state only; do not invent activities."
            )
        rules.append("Casual conversation is not permission to run tools, cancel tasks, or change pending actions.")
        return "\n".join(rules)
        
    def _get_time_of_day_context(self) -> str:
        hour = datetime.now().hour
        if 5 <= hour < 12:
            return "morning"
        elif 12 <= hour < 17:
            return "afternoon"
        elif 17 <= hour < 22:
            return "evening"
        elif 22 <= hour or hour < 2:
            return "late night"
        else:
            return "very late night"

    def _get_returning_user_context(self) -> str:
        if not hasattr(self.memory, 'conversation'):
            return "new"
            
        data = self.memory.conversation.load()
        if not data:
            return "new"
            
        last_time_str = data[-1].get("time")
        if not last_time_str:
            return "new"
            
        try:
            last_time = datetime.fromisoformat(last_time_str)
            seconds_since = (datetime.now() - last_time).total_seconds()
            
            if seconds_since > 48 * 3600:
                return "several_days"
            elif seconds_since > 12 * 3600:
                return "next_day"
            elif seconds_since > 30 * 60:
                return "few_hours"
            else:
                return "continuous"
        except Exception:
            return "new"

    # ------------------------------------------------------------------
    # Opening rhythm — prevent repetitive openings
    # ------------------------------------------------------------------

    def _record_opening(self, category: str):
        """Record which opening category was used."""
        self._recent_opening_categories.append(category)
        if len(self._recent_opening_categories) > self._MAX_OPENING_HISTORY:
            self._recent_opening_categories = self._recent_opening_categories[-self._MAX_OPENING_HISTORY:]

    def _get_opening_variety_hint(self, preferred_category: str) -> str:
        """Returns a hint if the preferred category was used recently."""
        if not self._recent_opening_categories:
            return ""
        recent = self._recent_opening_categories[-3:]  # check last 3
        count = recent.count(preferred_category)
        if count >= 2:
            return f"- IMPORTANT: You have recently used '{preferred_category}' style openings. Use a DIFFERENT style this time for variety."
        return ""

    # ------------------------------------------------------------------
    # Main guidance generator
    # ------------------------------------------------------------------

    def get_guidance(self, user_message: str, context_analysis: Dict[str, Any]) -> str:
        if context_analysis.get("intent") == "FAST_CONVERSATION":
            return self.get_fast_guidance("GREETING")

        time_context = self._get_time_of_day_context()
        session_context = self._get_returning_user_context()
        
        situational_ctx = context_analysis.get("situational_context", "")
        history_ctx = context_analysis.get("history_context", "")
        raw_state = context_analysis.get("raw_state", {})
        
        has_active_task = "Active Autonomous Task:" in situational_ctx
        has_active_project = "Active Project:" in situational_ctx
        
        max_confidence = "low"
        if "[Conf: high]" in history_ctx:
            max_confidence = "high"
        elif "[Conf: medium]" in history_ctx:
            max_confidence = "medium"
        
        # Extract concrete state details for contextual rules
        unresolved_issues = raw_state.get("unresolved_issues", [])
        has_unresolved_issue = len(unresolved_issues) > 0
        current_topic = raw_state.get("current_topic")
        current_project = raw_state.get("current_project")
        current_task = raw_state.get("current_task")
        last_action = raw_state.get("last_action")
        last_result = raw_state.get("last_result")
        recently_solved = raw_state.get("recently_solved", [])
        
        # Extract active project name from project_ctx
        active_project_name = None
        if has_active_project:
            for line in situational_ctx.split("\n"):
                if line.startswith("Active Project:"):
                    active_project_name = line.replace("Active Project:", "").strip()
                    break
                    
        intent = context_analysis.get("intent", "CONVERSATIONAL")
        
        # Phase F: Direct task bypass using Intent Classification
        if intent == "INDEPENDENT_REQUEST":
            return "\n".join([
                "=========================",
                "PERSONALITY & CONVERSATION RULES",
                "=========================",
                self.core_voice_guidance(),
                "- The user sent a direct, independent command or question (like math, a simple question, or a tool request). Focus entirely on executing it.",
                "- Do NOT add unnecessary personality, greetings, or commentary.",
                "- CRITICAL: IGNORE any previous conversation context, failures, or unresolved tasks unless explicitly asked to continue them. Treat this as an isolated action.",
                "- Respond concisely and get straight to the task.",
            ])
        
        rules = [
            "=========================",
            "PERSONALITY & CONVERSATION RULES",
            "=========================",
            self.core_voice_guidance(),
        ]
        
        # 1. Base Personality & Invisible Memory
        rules.append("- Act as a natural, casual, highly aware personal AI companion. DO NOT act like a robotic customer-support bot.")
        rules.append("- CRITICAL: NEVER summarize or repeat what the user just said (Avoid phrases like 'It sounds like you're working on...').")
        rules.append("- CRITICAL: NEVER expose your memory mechanism (DO NOT say 'According to my memory', 'I retrieved', or 'I resolved this'). Just act naturally.")
        rules.append("- CRITICAL: NEVER invent or hallucinate issues/tasks. If context is empty, accept that it is empty.")
        
        # 2. Conversation Rhythm & Natural Silence (Phase G)
        rules.append("- Vary response length based on the situation. Shorter is usually better.")
        rules.append("- NATURAL SILENCE: If the user says a simple acknowledgment ('Okay', 'Got it', 'I'm going back to coding'), DO NOT ask a follow-up question. Just say '👍', 'Got you', 'Cool', or 'Alright'.")
        rules.append("- DO NOT put artificial personality (emojis, 'bro', jokes) into every single response. Let it be natural.")
        
        # 3. Contextual Openings (Returning User Logic - Phase G)
        if session_context in ["few_hours", "next_day", "several_days"]:
            proj_name = active_project_name or current_project or "the project"
            
            if has_active_task:
                category = "active_task"
                rules.append("- The user returned, and there is an unfinished autonomous task. Mention it naturally using the ACTIVE TASK STATE details above.")
            elif has_active_project or current_topic:
                if has_unresolved_issue:
                    category = "unresolved_issue"
                    issue_name = unresolved_issues[0]
                    context_detail = f" Last action: '{last_action}'." if last_action else ""
                    rules.append(f"- The user returned. There is an unresolved issue: '{issue_name}' in {proj_name}.{context_detail}")
                    rules.append(f"  Open naturally by referencing the issue directly. Do NOT summarize everything.")
                    rules.append(f"  Example: 'Still fighting that {issue_name}?'")
                elif recently_solved:
                    category = "recently_solved"
                    rules.append(f"- The user returned. They recently solved: '{recently_solved[-1]}'. You can briefly acknowledge or move forward.")
                elif current_task:
                    category = "task_continuation"
                    rules.append(f"- The user returned. They were working on task: '{current_task}' in {proj_name}.")
                    rules.append(f"  Example: 'Back to {current_task}?'")
                else:
                    category = "project_return"
                    rules.append(f"- The user returned after a {session_context.replace('_', ' ')}. They were working on {proj_name}.")
                    if session_context == "next_day":
                        rules.append(f"  Example: 'Morning. Still working on {proj_name}?'")
                    else:
                        rules.append(f"  Example: 'Back at it? We were working on {proj_name}.'")
            else:
                if time_context in ["late night", "very late night"]:
                    category = "time_based"
                    rules.append(f"- The user opened chat and it is {time_context}. React casually to the time (e.g., 'Bro 😭 you're still awake?' or 'Late night session?').")
                elif session_context == "several_days":
                    category = "minimal"
                    rules.append("- The user returned after several days with no active context. Use a very minimal greeting (e.g., 'Yo.'). DO NOT fake enthusiasm.")
                else:
                    category = "casual_return"
                    rules.append("- The user returned. Use a simple, neutral greeting (e.g., 'What happened? 😭' or 'Yo.').")
            
            # Opening rhythm check
            variety_hint = self._get_opening_variety_hint(category)
            if variety_hint:
                rules.append(variety_hint)
            self._record_opening(category)
        else:
            # Continuous conversation (Short gap or no gap)
            rules.append("- This is a continuous conversation (or very short gap). DO NOT greet them again.")
            if recently_solved:
                rules.append("- They recently solved something. React casually if relevant.")

        # 4. Proactive Behavior
        rules.append("- If a background task just completed, you may proactively mention it, but do not constantly interrupt.")

        # 5. Reference Resolution Confidence
        rules.append("- Use the CONVERSATION STATE, HISTORY, and PROJECT context to seamlessly resolve references ('it', 'that', 'the problem', 'the app', 'continue', 'again').")
        rules.append("- IMPORTANT: Use CONVERSATION STATE as the primary source for understanding what 'it', 'that', 'the issue' refers to. Current Topic and Current Task tell you what the user is currently working on.")
        if max_confidence == "high":
            rules.append("- Memory confidence is HIGH. Resolve pronouns ('it', 'that') automatically and continue naturally.")
        elif max_confidence == "medium":
            rules.append("- Memory confidence is MEDIUM. Use contextual wording to gently clarify (e.g., 'You mean the login issue, right?').")
        else:
            # Even with low retrieval confidence, the state context might be strong
            if current_topic or current_task or has_unresolved_issue:
                rules.append("- Memory retrieval confidence is low, but CONVERSATION STATE has active context. Use the state context to resolve references. If ambiguous, clarify naturally.")
            else:
                rules.append("- Memory confidence is LOW and no active conversation state. Do NOT hallucinate connections. Ask naturally (e.g., 'Which issue do you mean?').")

        # 6. Questioning constraints
        rules.append("- CRITICAL: DO NOT end your response with a question unless you genuinely cannot proceed without clarification. Short neutral statements ('Got it', 'Alright') are preferred over interrogating the user.")

        return "\n".join(rules)
