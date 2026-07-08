import time

from brain.perception.observer import Observer
from brain.perception.event_detector import EventDetector

from brain.cognition.context_builder import ContextBuilder
from brain.cognition.attention import AttentionEngine
from brain.cognition.goal_detection import GoalDetector
from brain.cognition.decision import DecisionEngine
from brain.cognition.guardian import Guardian

from brain.memory.memory import Memory

from brain.cognition.profile_extractor import ProfileExtractor

from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from brain.ai.tools import AVAILABLE_TOOLS


class Brain:

    PROACTIVE_COOLDOWN_SECONDS = 600

    def __init__(self):

        # ==========================
        # Perception
        # ==========================
        self.observer = Observer()
        self.context_builder = ContextBuilder()
        self.event_detector = EventDetector()

        # ==========================
        # Memory
        # ==========================
        self.memory = Memory()

        # ==========================
        # Cognition
        # ==========================
        self.attention = AttentionEngine()
        self.goal_detector = GoalDetector()
        self.guardian = Guardian()
        self.decision = DecisionEngine()
        self.extractor = ProfileExtractor()

        # ==========================
        # AI + Tools
        # ==========================
        # One shared executor, so a tool flagged in config/permissions
        # as needing confirmation is respected no matter which AI
        # provider answers - see brain/ai/tool_executor.py.
        self.tool_executor = ToolExecutor()
        self.ai = AIRouter(self.tool_executor)

        # ==========================
        # Proactive state
        # ==========================
        self.last_proactive_time = 0

        self._tracked_window = None
        self._window_since = time.time()

        # Holds an action awaiting the user's "yes" across one message
        # boundary - set after a tool needing confirmation gets
        # requested, cleared as soon as it's confirmed or cancelled.
        self._pending_action = None

    def _track_window(self, context) -> float:

        current_window = context.get("current_window")

        if current_window != self._tracked_window:
            self._tracked_window = current_window
            self._window_since = time.time()

        return (time.time() - self._window_since) / 60

    def _is_confirmation(self, message: str) -> bool:
        """Exact match on purpose, not a substring check - "yesterday"
        contains "yes" but obviously isn't a confirmation. Requiring
        the whole message to be a clear affirmative keeps this from
        misfiring on unrelated messages that happen to contain one of
        these words.
        """

        affirmatives = {
            "yes", "yeah", "yep", "yup", "sure",
            "confirm", "go ahead", "do it", "ok", "okay"
        }

        return message.strip().lower() in affirmatives

    def think(self, user_message):

        # --------------------------------------------------
        # Confirmation check - runs before anything else. If a tool
        # was proposed last message and the user just said yes, run it
        # directly and skip the rest of the pipeline entirely - this
        # is a deterministic action, not something to ask the AI
        # about again. Anything other than a clear yes cancels the
        # pending action instead of leaving it hanging indefinitely.
        # --------------------------------------------------

        if self._pending_action and self._is_confirmation(user_message):

            result = self.tool_executor.run_pending(self._pending_action)

            self._pending_action = None

            self.memory.conversation.save(user_message, result)

            return result

        if self._pending_action:
            self._pending_action = None

        # --------------------------------------------------
        # Observe Environment
        # --------------------------------------------------

        perception = self.observer.observe()

        context = self.context_builder.build(perception)

        events = self.event_detector.detect(context)

        # --------------------------------------------------
        # Save Events
        # --------------------------------------------------

        for event in events:
            self.memory.events.add(event)

        # --------------------------------------------------
        # Thinking
        # --------------------------------------------------

        attention = self.attention.analyze(context)

        goal = self.goal_detector.detect(context)

        window_minutes = self._track_window(context)

        guardian = self.guardian.evaluate(
            context,
            attention,
            goal,
            window_minutes
        )

        decision = self.decision.decide(
            context,
            attention,
            goal
        )

        # --------------------------------------------------
        # Learn About User
        # --------------------------------------------------

        learned = self.extractor.extract(user_message)

        if learned:

            key, value = learned

            self.memory.profile.remember(
                key,
                value
            )

        # --------------------------------------------------
        # Load Memory
        # --------------------------------------------------

        profile = self.memory.profile_data()
        vscode = context.get("vscode")

        if vscode:

            self.memory.projects.remember(
                vscode.get("project")
            )

        projects = self.memory.project_data()

        history = self.memory.recent_conversation()

        recent_events = self.memory.recent_events()

        # --------------------------------------------------
        # Build Conversation History
        # --------------------------------------------------

        conversation = ""

        for item in history:

            conversation += (
                f"User: {item['user']}\n"
                f"Echo: {item['assistant']}\n"
            )

        # --------------------------------------------------
        # Summarize Context
        # --------------------------------------------------

        clipboard_text = context.get("clipboard") or ""

        if len(clipboard_text) > 200:
            clipboard_text = clipboard_text[:200] + " ...(truncated)"

        all_windows = context.get("all_windows") or []

        windows_text = ", ".join(all_windows[:15])

        if len(all_windows) > 15:
            windows_text += f", and {len(all_windows) - 15} more"

        context_summary = (
            f"Time: {context.get('time')}\n"
            f"Active window: {context.get('current_window')}\n"
            f"Other open windows: {windows_text}\n"
            f"Battery: {context.get('battery')}\n"
            f"Clipboard: {clipboard_text}\n"
            f"VS Code: {context.get('vscode')}"
        )

        # --------------------------------------------------
        # Prompt
        # --------------------------------------------------

        prompt = f"""
You are Echo.

You are an intelligent desktop AI assistant.

=========================
USER PROFILE
=========================
{profile}

=========================
KNOWN PROJECTS
=========================
{projects}

=========================
RECENT EVENTS
=========================
{recent_events}

=========================
RECENT CONVERSATION
=========================
{conversation}

=========================
CURRENT COMPUTER CONTEXT
=========================
{context_summary}

=========================
ATTENTION
=========================
{attention}

=========================
GOAL
=========================
{goal}

=========================
GUARDIAN
=========================
{guardian}

=========================
DECISION
=========================
{decision}

=========================
USER MESSAGE
=========================
{user_message}

Instructions:

- Speak naturally and warmly - you're a companion, not a customer
  support script.
- Read RECENT CONVERSATION above carefully before replying. If the
  user's current message only makes sense in light of what they said a
  few messages ago, resolve it using that history instead of treating
  it as a new, vague message.
- If the user gives you a direct, actionable request, actually do it.
  Give real content in your reply. Only ask a clarifying question when
  you genuinely cannot proceed without more information.
- The ATTENTION, GOAL, GUARDIAN, and DECISION sections above are
  internal signals for your own awareness only - never quote them back
  to the user directly.
- Use the profile and computer context when they're actually useful;
  don't force them into every reply.
- If asked to create, write, or save a document, be reminded of
  something, or open an application, use the available tool instead of
  just describing how you'd do it.
- If a tool's result tells you the action requires the user's
  confirmation first, clearly explain what you're about to do and ask
  the user to confirm - do NOT say the action is already done.
- Never invent information.
"""

        # --------------------------------------------------
        # AI
        # --------------------------------------------------

        response, tools_used = self.ai.generate_with_tools(
            prompt,
            tools=AVAILABLE_TOOLS
        )

        pending = self.tool_executor.take_pending()

        if pending:
            self._pending_action = pending

        if tools_used:

            self.memory.events.add({
                "type": "tool_used",
                "tools": tools_used
            })

        # --------------------------------------------------
        # Save Conversation
        # --------------------------------------------------

        self.memory.conversation.save(
            user_message,
            response
        )

        return response

    def check_in(self):

        now = time.time()

        if now - self.last_proactive_time < self.PROACTIVE_COOLDOWN_SECONDS:
            return None

        perception = self.observer.observe()
        context = self.context_builder.build(perception)

        attention = self.attention.analyze(context)
        goal = self.goal_detector.detect(context)

        window_minutes = self._track_window(context)

        guardian = self.guardian.evaluate(context, attention, goal, window_minutes)

        if not guardian["interrupt"]:
            return None

        profile = self.memory.profile_data()

        prompt = f"""
You are Echo, a desktop AI companion.

You've decided to speak up on your own, without the user asking you
anything, because: {guardian['reason']}

=========================
USER PROFILE
=========================
{profile}

=========================
CURRENT SITUATION
=========================
Active window: {context.get('current_window')}
Goal state: {goal.get('goal_state')}

Say something short and natural - one or two sentences - that fits the
reason above. Don't sound robotic, and don't just repeat the reason
back word for word.
"""

        message = self.ai.generate("chat", prompt)

        self.last_proactive_time = now

        self.memory.conversation.save(
            "[Echo spoke first, unprompted]",
            message
        )

        return message