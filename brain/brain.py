from brain.perception.observer import Observer
from brain.perception.event_detector import EventDetector

from brain.cognition.context_builder import ContextBuilder
from brain.cognition.attention import AttentionEngine
from brain.cognition.goal_detection import GoalDetector
from brain.cognition.decision import DecisionEngine
from brain.cognition.guardian import Guardian

from brain.memory.manager import MemoryManager
from brain.memory.memory_brain import MemoryBrain

from brain.cognition.profile_extractor import ProfileExtractor

from brain.ai.router import AIRouter


class Brain:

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
        self.memory = MemoryManager()
        self.memory_brain = MemoryBrain()

        # ==========================
        # Cognition
        # ==========================
        self.attention = AttentionEngine()
        self.goal_detector = GoalDetector()
        self.guardian = Guardian()
        self.decision = DecisionEngine()
        self.extractor = ProfileExtractor()

        # ==========================
        # AI
        # ==========================
        self.ai = AIRouter()

    def think(self, user_message):

        print("\n========== BRAIN ==========")

        # --------------------------------------------------
        # Observe Environment
        # --------------------------------------------------

        print("1. Observe")
        perception = self.observer.observe()

        print("2. Build Context")
        context = self.context_builder.build(perception)

        print("3. Detect Events")
        events = self.event_detector.detect(context)

        # --------------------------------------------------
        # Save Events
        # --------------------------------------------------

        for event in events:
            self.memory_brain.events.add(event)

        print("4. Update Memory")
        self.memory.update(context, events)

        # --------------------------------------------------
        # Thinking
        # --------------------------------------------------

        print("5. Analyze Attention")
        attention = self.attention.analyze(context)

        print("6. Detect Goal")
        goal = self.goal_detector.detect(context)

        print("7. Guardian")
        guardian = self.guardian.evaluate(
            context,
            attention,
            goal
        )

        print("8. Decision")
        decision = self.decision.decide(
            context,
            attention,
            goal
        )

        # --------------------------------------------------
        # Learn About User
        # --------------------------------------------------

        print("9. Learn User")

        learned = self.extractor.extract(user_message)

        if learned:

            key, value = learned

            self.memory_brain.profile.remember(
                key,
                value
            )

            print(f"Learned -> {key}: {value}")

        # --------------------------------------------------
        # Load Memory
        # --------------------------------------------------

        print("10. Load Memories")

        profile = self.memory_brain.profile_data()
        vscode = context.get("vscode")

        if vscode:

            self.memory_brain.projects.remember(
                vscode.get("project")
            )

        projects = self.memory_brain.project_data()

        history = self.memory_brain.recent_conversation()

        recent_events = self.memory_brain.recent_events()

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
        # Prompt
        # --------------------------------------------------

        print("11. Build Prompt")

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
{context}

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

- Speak naturally.
- Keep answers concise.
- Remember the user.
- Use the profile if useful.
- Use the computer context if useful.
- Use previous conversations naturally.
- Never invent information.
"""

        # --------------------------------------------------
        # AI
        # --------------------------------------------------

        print("12. Ask AI")

        response = self.ai.generate(
            "chat",
            prompt
        )

        # --------------------------------------------------
        # Save Conversation
        # --------------------------------------------------

        print("13. Save Conversation")

        self.memory_brain.conversation.save(
            user_message,
            response
        )

        print("14. Finished")

        return response