"""Fast, deterministic classification of user intent and tentative emotion."""

from dataclasses import dataclass
from enum import Enum
import re


class Intent(str, Enum):
    CASUAL_CONVERSATION = "CASUAL_CONVERSATION"
    EMOTIONAL_EXPRESSION = "EMOTIONAL_EXPRESSION"
    GENERAL_QUESTION = "GENERAL_QUESTION"
    REQUEST_FOR_ADVICE = "REQUEST_FOR_ADVICE"
    REQUEST_FOR_ACTION = "REQUEST_FOR_ACTION"
    TASK_CONTINUATION = "TASK_CONTINUATION"
    CLARIFICATION = "CLARIFICATION"
    CONFIRMATION_RESPONSE = "CONFIRMATION_RESPONSE"
    CANCELLATION = "CANCELLATION"
    GREETING = "GREETING"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class IntentAssessment:
    intent: Intent
    confidence: float
    emotion: str = "neutral"
    emotion_tentative: bool = True
    reason: str = "deterministic"
    referent_available: bool = False
    cancellation_target: str = ""


class IntentClassifier:
    """Classify obvious requests without another model call or external access."""

    _GREETINGS = {"hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo",
                  "good morning", "good afternoon", "good evening", "are you there"}
    _CONFIRMATIONS = {"yes", "yeah", "yep", "yup", "sure", "confirm", "go ahead",
                      "do it", "ok", "okay", "yes continue", "yes, continue",
                      "yes proceed", "yes, proceed"}
    _CANCELLATIONS = {"cancel", "cancel it", "cancel that", "cancel that task", "cancel task",
                      "stop", "abort", "don't proceed", "do not proceed"}
    _CONTINUATIONS = ("continue", "resume", "what now", "how is it going", "how's it going",
                      "what's next", "what is next", "what were we doing", "where were we",
                      "remind me what", "open it", "open that file", "open the file you just created")
    _ADVICE = ("tell me something interesting", "what should i do", "any advice", "what do you suggest",
               "recommend something", "suggest something", "give me an idea")
    _EMOTION_PATTERNS = (
        ("boredom", r"\b(?:i am|i'm|im|feeling)\s+(?:so\s+)?bored\b|\bthis is boring\b"),
        ("frustration", r"\b(?:this is|i am|i'm|im|feeling)\s+(?:so\s+)?(?:annoying|frustrated|frustrating)\b|\bthis sucks\b"),
        ("confusion", r"\b(?:i am|i'm|im|feeling)\s+confused\b|\bi don't understand\b"),
        ("excitement", r"\b(?:i am|i'm|im|feeling)\s+excited\b|\bso exciting\b"),
        ("disappointment", r"\b(?:i am|i'm|im|feeling)\s+disappointed\b|\bthat's disappointing\b"),
        ("sadness", r"\b(?:i am|i'm|im|feeling)\s+(?:sad|down)\b"),
        ("stress", r"\b(?:i am|i'm|im|feeling)\s+stressed\b|\boverwhelmed\b"),
        ("tiredness", r"\b(?:i am|i'm|im|feeling)\s+(?:so\s+)?(?:tired|exhausted|worn out)\b"),
        ("curiosity", r"\bi(?:'m| am) curious\b|\bwonder(?:ing)?\b"),
    )

    _ACTION_VERBS = {"open", "launch", "start", "close", "kill", "create", "make", "write",
                     "save", "run", "search", "find", "read", "delete", "remove", "send",
                     "click", "type", "move", "copy", "paste", "rename", "execute", "download",
                     "install", "build", "fix", "change", "update", "edit", "add", "navigate",
                     "restart", "reboot"}

    def classify(self, message, *, has_pending_confirmation=False, has_recent_file_result=False,
                 recent_file_count=0,
                 active_task_count=0):
        text = " ".join(str(message or "").strip().lower().split())
        normalized = re.sub(r"[.!?]+$", "", text).strip()
        if not normalized:
            return IntentAssessment(Intent.UNKNOWN, 0.0)

        emotion = self._emotion(normalized)
        target_match = re.fullmatch(r"(?:please )?(?:cancel|stop|abort) (?:the )?(.+?) task", normalized)
        if target_match and target_match.group(1) not in {"that", "current", "active"}:
            return IntentAssessment(Intent.CANCELLATION, 0.96, emotion,
                                    cancellation_target=target_match.group(1))
        if normalized in self._CANCELLATIONS or re.fullmatch(
            r"(?:please )?(?:cancel|stop|abort) (?:that|the task|task|it|(?:the )?(?:current |active )?task)", normalized
        ):
            return IntentAssessment(Intent.CANCELLATION, 1.0, emotion)
        if has_pending_confirmation:
            skeleton = re.sub(r"([a-z])\1+", r"\1", normalized.replace("'", ""))
            cancel_exact = {
                "no", "no thanks", "no thank you", "no need", "nope", "nah",
                "don't", "dont", "dont do", "don't do it", "dont do it",
                "umm dont do", "um dont do", "umm don't do", "um don't do",
                "never mind", "nevermind", "forget it", "leave it", "skip",
                "not now", "no don't", "no dont", "cancel", "stop", "abort",
            }
            cancel_skeletons = {re.sub(r"([a-z])\1+", r"\1", p.replace("'", "")) for p in cancel_exact}
            if (
                normalized in cancel_exact
                or skeleton in cancel_skeletons
                or re.fullmatch(
                    r"(?:(?:um+|uh+|no+)\s+)*(?:don'?t|do\s+not)(?:\s+(?:do|run)(?:\s+(?:it|that))?)?",
                    normalized,
                )
                or re.fullmatch(r"no+\s+(?:ned|thanks?|thank\s+you|way|need)", skeleton)
            ):
                return IntentAssessment(Intent.CANCELLATION, 0.98, emotion)
        if not has_pending_confirmation:
            if normalized in self._CONFIRMATIONS:
                return IntentAssessment(Intent.TASK_CONTINUATION, 0.85, emotion, reason="conversational_affirmation")
            if normalized in {"no", "nope", "nah", "no thanks", "not really"}:
                return IntentAssessment(Intent.TASK_CONTINUATION, 0.85, emotion, reason="conversational_negation")
        if normalized in self._CONFIRMATIONS and has_pending_confirmation:
            return IntentAssessment(Intent.CONFIRMATION_RESPONSE, 1.0, emotion)
        if normalized in self._GREETINGS:
            return IntentAssessment(Intent.GREETING, 1.0, emotion)

        # Strip a leading greeting vocative (e.g. "Hey Echo, who are you?")
        # so mixed greeting + question/action messages are not treated as greetings.
        vocative_match = re.match(
            r"^(?:hey|hi|hello)(?:\s+echo)?(?:\s*[,:-]+\s*|\s+)(.+)$",
            normalized,
        )
        effective = vocative_match.group(1).strip() if vocative_match else normalized

        if re.search(r"\b(?:i meant conversation, not a task|i wanted a conversation, not a task)\b", effective):
            return IntentAssessment(Intent.CLARIFICATION, 0.98, emotion)
        if re.search(r"\b(?:that's not what i meant|that is not what i meant|i meant something else)\b", effective):
            return IntentAssessment(Intent.CLARIFICATION, 0.9, emotion)

        if emotion != "neutral":
            return IntentAssessment(Intent.EMOTIONAL_EXPRESSION, 0.92, emotion)

        if effective in self._ADVICE or re.match(r"^(?:tell me|suggest|recommend)\s+(?:something|a|an)\b", effective):
            return IntentAssessment(Intent.REQUEST_FOR_ADVICE, 0.88, emotion)

        if re.match(r"^(?:what is|what's|who is|who's|who are|what are|where is|when is|why is|how does|how do|define|explain)\b", effective):
            if effective.startswith(("where is", "where's")) and re.search(
                r"\b(?:it|that|this|the\s+(?:\w+\s+)?(?:file|folder|document|task))\b",
                effective,
            ):
                return IntentAssessment(Intent.TASK_CONTINUATION, 0.82, emotion)
            return IntentAssessment(Intent.GENERAL_QUESTION, 0.88, emotion)

        if re.match(r"^(?:delete|remove|rename|move|copy)\s+(?:it|that|this|the file|the folder)\b", effective):
            return IntentAssessment(Intent.TASK_CONTINUATION, 0.88, emotion, referent_available=True)
        if re.match(r"^(?:open|show)\s+(?:it|that|this|the file)\b", effective):
            if re.search(r"\b(?:path|folder|directory|explorer|list|names)\b", effective):
                return IntentAssessment(Intent.TASK_CONTINUATION, 0.9, emotion, referent_available=True)
            if recent_file_count > 1:
                return IntentAssessment(Intent.CLARIFICATION, 0.93, emotion, reason="ambiguous recent file results")
            if has_recent_file_result:
                return IntentAssessment(Intent.TASK_CONTINUATION, 0.9, emotion, referent_available=True)
            return IntentAssessment(Intent.CLARIFICATION, 0.75, emotion, reason="no unambiguous recent file result")
        if any(effective == phrase or effective.startswith(phrase + " ") for phrase in self._CONTINUATIONS):
            return IntentAssessment(Intent.TASK_CONTINUATION, 0.86, emotion)
        if active_task_count and re.fullmatch(r"(?:continue|resume|keep going)(?: with it| that task)?", effective):
            return IntentAssessment(Intent.TASK_CONTINUATION, 0.84, emotion)

        if re.match(r"^(?:how much|how many|which)\b", effective):
            return IntentAssessment(Intent.GENERAL_QUESTION, 0.84, emotion)

        first = effective.split(" ", 1)[0]
        if first in self._ACTION_VERBS or effective.startswith(("please ", "could you ", "can you ")) and any(
            re.search(rf"\b{verb}\b", effective) for verb in self._ACTION_VERBS
        ):
            return IntentAssessment(Intent.REQUEST_FOR_ACTION, 0.85, emotion)

        if normalized in {"thanks", "thank you", "got it", "okay", "ok", "alright", "cool", "nice", "great"}:
            return IntentAssessment(Intent.CASUAL_CONVERSATION, 0.92, emotion)
        return IntentAssessment(Intent.CASUAL_CONVERSATION, 0.55, emotion, reason="default conversational")

    @classmethod
    def _emotion(cls, text):
        for label, pattern in cls._EMOTION_PATTERNS:
            if re.search(pattern, text):
                return label
        return "neutral"
