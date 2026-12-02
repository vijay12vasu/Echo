"""
brain/ai/router.py

Intelligent AI Router with dynamic fallback and health awareness.
"""

import socket
import time
import re
import os
import threading
import json
import ntpath
from datetime import datetime
from typing import Optional, Callable

from brain.ai.ollama import OllamaModel
from brain.ai.gemini import GeminiModel
from brain.ai.groq import GroqModel
from brain.ai.nvidia import NvidiaModel
from brain.ai.grok import GrokModel
from brain.ai.local_llm import LocalLLMProvider
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS
from brain.ai.health import ProviderHealthManager, HealthState
from config.constants import AI_TIMING_LOG_FILE

_FAST_CONVERSATION_MESSAGES = frozenset({
    "hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo",
    "good morning", "good afternoon", "good evening", "how are you",
    "how are you echo", "what's up", "whats up", "thanks", "thank you",
    "thanks echo", "thank you echo", "got it", "okay", "ok", "alright",
    "cool", "nice", "great", "are you there",
})


def is_fast_conversation(prompt: str) -> bool:
    """Recognize standalone greetings and acknowledgments that need no task memory."""
    normalized = re.sub(r"[.!?,]+$", "", prompt.lower().strip())
    return " ".join(normalized.split()) in _FAST_CONVERSATION_MESSAGES


def requires_internet(prompt: str) -> bool:
    """Identify live-web intent from the user's request, not injected context."""
    user_message = re.search(
        r"===\s*USER MESSAGE\s*===\s*(.*?)(?=\n===\s*[A-Z][A-Z _-]*\s*===|\Z)",
        prompt,
        re.IGNORECASE | re.DOTALL,
    )
    text = " ".join((user_message.group(1) if user_message else prompt).lower().split())
    if not text:
        return False

    # Transformations of supplied material remain local even when the supplied
    # text itself mentions web searches or current events.
    if re.match(
        r"^(?:summari[sz]e|rewrite|rephrase|translate|explain|review)\s+(?:this|the following|my)\s+(?:text|paragraph|passage|code|snippet|document)\b",
        text,
    ):
        return False

    remote_action = re.search(
        r"\b(?:search|browse|look\s+up|google)\b.{0,100}\b(?:google|web|online|internet|latest|news|weather|price|vulnerabilit(?:y|ies))\b"
        r"|\b(?:browse|surf)\s+(?:the\s+)?(?:web|internet)\b"
        r"|\b(?:open|visit|go\s+to|check)\s+(?:https?://|www\.|(?:youtube|google)(?:\.com)?\b)"
        r"|\bcheck\s+(?:this|the)\s+(?:website|webpage|web\s+page|site)\b"
        r"|\bhttps?://\S+|\bwww\.\S+",
        text,
    )
    if remote_action:
        return True

    # Current/latest phrasing asks for time-sensitive facts. Ordinary factual
    # questions have no such marker and stay eligible for local model knowledge.
    if re.search(r"\b(?:latest|current(?:ly)?|most\s+recent|real[ -]time|live)\b", text):
        return True

    if re.search(r"\b(?:today|today's|todays|right\s+now)\b", text):
        return bool(
            re.search(
                r"\b(?:news|weather|price|score|headlines|traffic|stock|bitcoin|happened|happening|latest|version|release)\b",
                text,
            )
        )

    return False


_LOCAL_ONLY_PROVIDERS = frozenset({"ollama", "local_qwen", "phi4_mini"})
_ATTACHMENT_MARKER_RE = re.compile(r"^\s*\[Attachment:\s+.+\]", re.MULTILINE)


def _contains_private_attachments(prompt: str) -> bool:
    """Detect ChatComposer attachment blocks or markers that must remain local-only."""
    if not prompt or not isinstance(prompt, str):
        return False
    return "=== ATTACHMENTS ===" in prompt or bool(_ATTACHMENT_MARKER_RE.search(prompt))


def _log_timing(line: str):
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(AI_TIMING_LOG_FILE, "a") as f:
            f.write(f"[{timestamp}] {line}\n")
    except Exception:
        pass


def _provider_error_summary(name: str, error: Exception) -> str:
    """Return useful, credential-free provider diagnostics for router logs."""
    error_type = type(error).__name__
    detail = str(error)
    category = "provider exception"

    if name in ("ollama", "phi4_mini"):
        lowered_type = error_type.lower()
        lowered_detail = detail.lower()
        status_code = getattr(error, "status_code", None)
        if "timeout" in lowered_type or "timed out" in lowered_detail or "timeout" in lowered_detail:
            category = "generation timeout"
        elif "connection refused" in lowered_detail:
            category = "connection refused"
        elif error_type in ("ConnectError", "ConnectionError", "OSError"):
            category = "Ollama unreachable"
        elif status_code == 404 or "model" in lowered_detail and "not found" in lowered_detail:
            category = "model unavailable"
        elif status_code is not None or "status code" in lowered_detail or "http error" in lowered_detail:
            category = "HTTP error"
        elif error_type in ("JSONDecodeError", "DecodeError"):
            category = "malformed response"

    return f"{category} ({error_type}): {detail}"


def _has_internet(timeout: float = 1.5) -> bool:
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=timeout).close()
        return True
    except OSError:
        return False


def has_action_intent(prompt: str) -> bool:
    """Detects if the user is explicitly requesting a computer action (open, close, create, etc.)."""
    prompt = prompt.lower().strip()

    # Common action verbs that require tools
    action_verbs = [
        "open", "launch", "start", "close", "kill", "create", "make",
        "write", "run", "search", "find", "read", "delete", "remove",
        "send", "click", "type", "move", "copy", "paste", "rename", "execute",
        "save", "list", "add", "change", "edit"
    ]

    # 1. Imperative mood: starts with an action verb (e.g. "Open Chrome", "Find the file")
    first_word = prompt.split()[0] if prompt.split() else ""
    if first_word in action_verbs:
        return True

    # 2. Polite imperative (e.g. "Can you open Chrome?", "Please open Chrome")
    if prompt.startswith("can you ") or prompt.startswith("could you ") or prompt.startswith("please ") or prompt.startswith("could we "):
        for verb in action_verbs:
            if f" {verb} " in f" {prompt} ":
                return True

    # 3. Explicit task phrasing
    task_phrases = ["fix the bug", "set up", "configure", "install", "download", "remind me"]
    if any(phrase in prompt for phrase in task_phrases):
        return True

    # Prevent false positives like "I'm using Google Drive"
    if prompt.startswith("i'm using ") or prompt.startswith("we're using "):
        return False

    return False

def is_multi_step(prompt: str) -> bool:
    """Lightweight deterministic check if a prompt contains multiple sequential actions or complex tasks."""
    prompt = prompt.lower()

    if not has_action_intent(prompt):
        return False

    # Explicit sequential markers
    sequential_markers = [" and then ", " next ", " finally ", " after that ", " step 1 ", " first ", " second "]
    if any(marker in prompt for marker in sequential_markers):
        return True

    action_words = [
        "create", "open", "write", "run", "search", "find", "read", "delete", "send",
        "click", "type", "move", "copy", "paste", "rename", "execute", "launch", "close",
        "add", "change", "edit"
    ]
    found_actions = sum(1 for w in action_words if w in prompt.split())
    if found_actions >= 2 and (" and " in prompt or "," in prompt):
        return True

    return False


class AIRouter:

    def __init__(self, tool_executor):
        self.ollama = OllamaModel()
        self.gemini = GeminiModel()
        self.groq = GroqModel()
        self.nvidia = NvidiaModel()
        self.grok = GrokModel()
        self.local_qwen = LocalLLMProvider()

        self.providers = {
            "gemini": self.gemini,
            "grok": self.grok,
            "groq": self.groq,
            "nvidia": self.nvidia,
            "local_qwen": self.local_qwen,
        }

        # Add Ollama only if it's online
        if not self.ollama.is_offline:
            self.providers["ollama"] = self.ollama

        self.phi4_mini = OllamaModel(model="phi4-mini")
        if not self.phi4_mini.is_offline:
            self.phi4_mini.CAPABILITIES = self.phi4_mini.CAPABILITIES.copy()
            self.phi4_mini.CAPABILITIES["tools"] = False  # Phi-4-mini is unreliable for tools
            self.providers["phi4_mini"] = self.phi4_mini
        self.local_ollama_available = bool(
            getattr(self.ollama, "available_models", ())
            or getattr(self.phi4_mini, "available_models", ())
        )
        if str(getattr(self.ollama, "model", "")).lower().startswith("phi4-mini"):
            self.ollama.CAPABILITIES = self.ollama.CAPABILITIES.copy()
            self.ollama.CAPABILITIES["tools"] = False

        self.health = ProviderHealthManager()
        for name, provider in self.providers.items():
            self.health.register_provider(name, provider.CAPABILITIES)

        # Optional: check if API keys are set. We can mock this for now or check imported keys.
        from config.settings import GROQ_API_KEY, NVIDIA_API_KEY, GEMINI_API_KEY, GROK_API_KEY, FORCE_LOCAL_MODE
        if not GROQ_API_KEY:
            self.health.get_health("groq").state = HealthState.UNAVAILABLE
        if not NVIDIA_API_KEY:
            self.health.get_health("nvidia").state = HealthState.UNAVAILABLE
        if not GEMINI_API_KEY:
            self.health.get_health("gemini").state = HealthState.UNAVAILABLE
        if not GROK_API_KEY:
            self.health.get_health("grok").state = HealthState.UNAVAILABLE

        self.tool_executor = tool_executor
        self.orchestrator = None # Injected by Brain
        self.memory = None       # Injected by Brain

        self.on_status = None
        self.on_progress = None
        self.override_provider = None
        self.force_local_mode = FORCE_LOCAL_MODE
        self.last_used_provider = None
        self.last_used_status = None
        self.consecutive_failures = 0
        # Connectivity is sampled off the request/UI thread. Unknown is treated
        # optimistically until the first sample completes; local routes never
        # depend on this state.
        self.online_provider_available = None

        self._network_thread = threading.Thread(target=self._network_monitor_loop, daemon=True)
        self._network_thread.start()
        self._recovery_thread = threading.Thread(target=self._recovery_loop, daemon=True)
        self._recovery_thread.start()

    def _network_monitor_loop(self):
        while True:
            try:
                self._sample_network_availability()
            except Exception as exc:
                # A failed probe leaves the last known state intact; it never
                # interrupts local inference or kills the monitor thread.
                print(f"[Router] Network availability sample failed: {type(exc).__name__}")
            time.sleep(3.0)

    def _sample_network_availability(self):
        previous = self.online_provider_available
        current = _has_internet()
        self.online_provider_available = current
        if previous is not None and current != previous:
            try:
                from brain.presence.event_bus import PresenceEventBus, PresenceEvent
                from brain.presence.proactive_policy import EventType
                PresenceEventBus().emit(PresenceEvent(
                    type=EventType.NETWORK_CHANGED.value,
                    source="connectivity_monitor",
                    priority=2,
                    data={
                        "online": bool(current),
                        "previous_online": bool(previous),
                        "internet_task_active": self._has_active_internet_task(),
                    },
                    deduplication_key=f"network:{'online' if current else 'offline'}",
                    deduplication_seconds=60,
                    expires_at=time.time() + 3600,
                ))
            except Exception:
                pass
        return self.online_provider_available

    def _has_active_internet_task(self):
        """Inspect current task descriptions only; use the cached network sample."""
        orchestrator = getattr(self, "orchestrator", None)
        active_runs = getattr(orchestrator, "active_runs", {}) or {}
        try:
            for run in tuple(active_runs.values()):
                if getattr(run, "is_terminal", lambda: False)():
                    continue
                if requires_internet(getattr(run, "original_task", "")):
                    return True
        except Exception:
            return False
        return False

    def availability_state(self):
        """Expose coarse provider reachability without credentials or secrets."""
        return {
            "local_ollama": "LOCAL_OLLAMA_AVAILABLE" if self.local_ollama_available else "LOCAL_OLLAMA_UNAVAILABLE",
            "online_provider": (
                "ONLINE_PROVIDER_UNKNOWN" if self.online_provider_available is None else
                "ONLINE_PROVIDER_AVAILABLE" if self.online_provider_available else
                "ONLINE_PROVIDER_UNAVAILABLE"
            ),
        }

    def _recovery_loop(self):
        while True:
            time.sleep(10)
            for name, provider in self.providers.items():
                health = self.health.get_health(name)
                if not health or health.state == HealthState.HEALTHY:
                    continue

                # Check if cooldown has expired or provider was unconfigured/unavailable
                should_probe = (
                    (health.cooldown_until > 0 and time.time() >= health.cooldown_until)
                    or (health.state == HealthState.UNAVAILABLE and getattr(provider, "is_configured", False))
                )
                if should_probe:
                    try:
                        # Attempt lightweight ping
                        if provider.is_healthy():
                            health.state = HealthState.HEALTHY
                            health.cooldown_until = 0.0
                            health.consecutive_failures = 0
                            print(f"[Router] Background Recovery: {name.upper()} is healthy again!")
                        else:
                            # Still failing, extend cooldown using adaptive logic via record_failure
                            print(f"[Router] Background Recovery: {name.upper()} ping failed, extending cooldown.")
                            self.health.record_failure(name, "background_ping", Exception("Ping failed"))
                    except Exception as e:
                        print(f"[Router] Background Recovery: {name.upper()} ping error: {e}")
                        self.health.record_failure(name, "background_ping", e)

    def is_failing(self) -> bool:
        # Local providers can answer with no internet. Do not make connectivity
        # a hard gate for thinking; individual routes handle provider fallback.
        return not any(
            not getattr(provider, "is_offline", False)
            for name, provider in self.providers.items()
            if name in ("ollama", "phi4_mini", "local_qwen")
        )

    def _get_local_context_summary(self) -> str:
        if hasattr(self, 'conversation_state'):
            state = self.conversation_state.get_context()
            task = state.get("current_task")
            topic = state.get("current_topic")
            issues = state.get("unresolved_issues", [])
            decisions = state.get("recent_decisions", [])

            parts = []
            if task or topic:
                desc = task if task else topic
                parts.append(f"We were working on {desc}")

            if decisions:
                decs = [d.replace("Fixed: ", "") for d in decisions if d]
                if decs:
                    parts.append(f"mainly focusing on {' and '.join(decs[:2])}")

            if issues:
                parts.append(f"specifically looking at the {' and '.join(issues[:2])} issue")

            if parts:
                return ", ".join(parts) + "."

        return "I don't have enough recent context to determine that."

    def _get_failure_message(self, prompt: str = "") -> str:
        prompt_clean = "".join(c for c in prompt.lower() if c.isalnum() or c.isspace()).strip()

        # 1. Conversational acknowledgments
        if prompt_clean in ["ok", "okay", "got it", "alright", "cool", "understood", "fine"]:
            return "👍"

        # 2. Return greetings
        if prompt_clean in ["im back", "back", "hello again", "i returned", "im here", "hello", "hi", "are you back", "are you working"]:
            return "Welcome back 😄 (Cloud providers are still unavailable though 🔌)"

        # 3. Explanations for why it's failing
        if "why" in prompt_clean and ("answer" in prompt_clean or "fail" in prompt_clean or "work" in prompt_clean):
            return "Because my AI providers aren't responding right now. I'm still here though."

        if "what happened" in prompt_clean or "what is wrong" in prompt_clean:
            return "The cloud providers are timing out right now. I can still handle local tasks while they recover."

        if prompt_clean in ["what were we doing", "what was i doing", "where were we", "continue", "remind me what we were doing"]:
            return self._get_local_context_summary()

        # Look at the end of the prompt for the actual user message
        if prompt:
            prompt_lower = prompt.lower()
            if "why" in prompt_lower.split()[-10:]:
                if self.force_local_mode:
                    return "Because the local models failed to respond or timed out, and cloud fallback is disabled in Local Mode."
                return "Because my connection to the AI provider failed. All backup servers also timed out."

        if self.force_local_mode:
            return "Local inference engines are unavailable. (Cloud fallback is disabled in Local Mode)"

        failures = [
            "I'm sorry, but all my AI providers are currently unavailable. Please check your internet connection or try again later.",
            "I couldn't reach any of my language models (Groq, Gemini, or Ollama).",
            "Network timeout. All AI providers failed to respond."
        ]
        import random
        return random.choice(failures)

    def _local_model_failure(self) -> str:
        return "Local models are unavailable right now. Please check that Ollama is running and a local model is installed."

    def _attachment_local_failure(self) -> str:
        return (
            "Your attached files are kept strictly local-only for privacy and were not sent to any cloud AI provider, "
            "but no local AI model responded right now. Please check that Ollama or the local Qwen model is running."
        )

    @staticmethod
    def _enforce_local_chain(chain: list, local_only: bool) -> list:
        if not local_only:
            return chain
        return [(name, provider) for name, provider in chain if name in _LOCAL_ONLY_PROVIDERS]

    def _notify(self, text: str, run_id: str = None):
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:
                pass

        # Emit to Presence Event Bus
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            bus = PresenceEventBus()
            bus.emit(PresenceEvent(
                type="status_thinking",
                source="router",
                priority=3,  # Low — just status text
                data={"text": text, "provider": text},
            ))
        except Exception:
            pass

    @staticmethod
    def _route_label(name: str, provider) -> str:
        raw_model = str(getattr(provider, "model", "") or "")
        model = raw_model.lower()
        if name == "phi4_mini" or model.startswith("phi4-mini"):
            return "Local • Phi-4-mini"
        if name == "local_qwen" or "qwen" in model:
            return "Local • Qwen"
        if name == "ollama":
            local_model_name = raw_model.split(":", 1)[0].replace("-", " ").replace("_", " ").title()
            return f"Local • {local_model_name or 'Local model'}"
        return f"Online • {name.capitalize()}"

    def _used_route_label(self, name: str, provider) -> str:
        label = self._route_label(name, provider)
        if getattr(self, "online_provider_available", None) is False and label.startswith("Local •"):
            return f"Offline • {label}"
        return label

    def _notify_event(self, event_data: dict):
        if self.on_progress:
            try:
                self.on_progress(event_data)
            except Exception:
                pass

        # Emit to Presence Event Bus
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            bus = PresenceEventBus()

            task_event = event_data.get("event", "")
            if task_event in ("task_completed", "task_failed", "task_cancelled"):
                priority = 1  # High — completion events
            else:
                priority = 2  # Normal — progress updates

            bus.emit(PresenceEvent(
                type="task_progress",
                source="orchestrator",
                priority=priority,
                data=event_data,
                coalesce_key=f"task_progress_{event_data.get('run_id', '')}" if priority == 2 else "",
            ))
        except Exception:
            pass

    def _classify(self, task: str, prompt: str, has_tools: bool) -> str:
        if has_tools:
            return "TOOL_USE"

        routing_prompt = prompt
        user_message = re.search(
            r"===\s*USER MESSAGE\s*===\s*(.*?)(?=\n===\s*[A-Z][A-Z _-]*\s*===|\Z)",
            prompt,
            re.IGNORECASE | re.DOTALL,
        )
        if user_message:
            routing_prompt = user_message.group(1)
        if is_fast_conversation(routing_prompt):
            return "FAST_RESPONSE"
        prompt_text = routing_prompt.lower().strip()
        compact_prompt = " ".join(prompt_text.strip(" .,!?").split())
        strong_request_markers = (
            "complex", "step by step", "multi-step", "trade-off", "tradeoff",
            "compare", "analyze", "analyse", "reason through", "plan the",
            "design a plan", "evaluate options",
        )
        if any(marker in prompt_text for marker in strong_request_markers):
            return "REASONING"
        greeting = compact_prompt in {
            "hi", "hello", "hey", "hello echo", "hey echo", "hi echo",
            "good morning", "good afternoon", "good evening", "how are you",
            "how are you echo", "what's up", "whats up",
        }
        short_math = (
            len(prompt_text.split()) <= 24
            and ("how many" in prompt_text or "if i have" in prompt_text)
            and any(character.isdigit() for character in prompt_text)
        )
        structured_json = "json" in prompt_text and len(prompt_text.split()) <= 40
        if greeting or short_math or structured_json:
            return "FAST_RESPONSE"

        task = task.lower()

        if "code" in task or "coding" in task:
            return "CODING"

        if "reason" in task or "plan" in task or "complex" in task:
            return "REASONING"

        fact_match = re.match(
            r"^(?:what is|what's|define)\s+(?:a |an |the )?[\w-]+",
            compact_prompt,
        )
        time_sensitive_terms = ("latest", "current", "recent", "today", "news", "weather", "stock", "price")
        if fact_match and len(prompt_text.split()) <= 12 and not any(term in prompt_text for term in time_sensitive_terms):
            return "LOCAL_FACT"

        cloud_tasks = {"vision", "image", "ocr", "web", "search"}
        if any(t in task for t in cloud_tasks):
            return "RESEARCH"

        if "fast" in task:
            return "FAST_RESPONSE"

        return "SIMPLE_CHAT"

    def _reference_followup(self, prompt: str) -> bool:
        text = " ".join(prompt.lower().strip().rstrip(".!?").split())
        ordinal = r"(?:first|second|third|fourth|fifth|largest|last|[1-9](?:st|nd|rd|th)?)"
        return bool(re.fullmatch(
            rf"(?:say those names|show those again|how many(?: are there| were there)?|"
            rf"run that again|show me the full output|"
            rf"(?:what|which) (?:[\w.-]+ )?process (?:was|is) using (?:it|that|the port)|"
            rf"what was the size|how big is it|what about the {ordinal} one|"
            rf"(?:the )?{ordinal} one|"
            rf"(?:activate|switch to|open) (?:it|that tab|the first tab|the second tab)|"
            rf"(?:terminate|kill|stop) (?:it|that|that process|the first process|the second process)|"
            rf"open (?:it|that|this|the first|the second|the third|the last|the largest|the {ordinal} one|that file|that folder|that path|the path|the first (?:file|pdf)|the second (?:file|pdf)|the largest one)|"
            rf"show (?:me )?(?:that folder|those files|(?:the )?{ordinal} one|(?:the )?first(?: \d+| two| three| four| five| six| seven| eight| nine| ten)?)|"
            rf"go there|open the path|delete it|delete that|move it(?: to (?:desktop|downloads|documents))?|"
            rf"copy (?:it|that one|this file)(?: to (?:desktop|downloads|documents))?|"
            rf"move (?:it|this file)(?: to (?:desktop|downloads|documents))?|"
            rf"rename (?:it|this file)(?: to .+)?)", text
        ))

    def _resolve_result_reference(self, prompt: str):
        """Resolve a short follow-up against a compact, unexpired tool result."""
        if not self._reference_followup(prompt):
            return None
        if not self.memory or not getattr(self.memory, "conversation", None):
            return "The previous result is no longer available. Please repeat the search or listing.", []

        text = " ".join(prompt.lower().strip().split())
        conversational = any(phrase in text for phrase in ("say those names", "show those again", "how many", "show me the first", "what about", "the first", "the second", "largest one"))
        list_result = self.memory.conversation.latest_tool_result(list_result=True) if conversational else None
        latest = list_result or self.memory.conversation.latest_tool_result(list_result=None)
        if not latest:
            return "The previous result is no longer available. Please repeat the search or listing.", []

        snapshot = latest["result"]
        entities = snapshot.get("entities", [])
        if not snapshot.get("success", True):
            return "The previous local operation did not complete successfully, so there is no verified result to use.", []

        if text in {"run that again", "run that again please"}:
            if snapshot.get("operation") != "execute_command":
                return "The previous result was not a terminal command. Please repeat the request you want to run.", []
            terminal_result = snapshot.get("result", {})
            command = str(terminal_result.get("command", ""))
            if not command or "[REDACTED]" in command:
                return "The previous command cannot be safely repeated from its redacted record.", []
            return self._run_windows_tool("execute_command", {
                "command": command, "shell": terminal_result.get("shell", "powershell"),
                "session_id": terminal_result.get("task_id", "default"),
            }), ["execute_command"]
        if text == "show me the full output":
            if snapshot.get("operation") != "execute_command":
                return "The latest result is not a terminal command output.", []
            terminal_result = snapshot.get("result", {})
            output = terminal_result.get("stdout", "") or "The command returned no standard output."
            if terminal_result.get("stderr"):
                output += "\nStandard error:\n" + terminal_result["stderr"]
            if terminal_result.get("truncated"):
                output += "\nOnly the bounded saved output is available; the command output was truncated."
            return output, []

        if "how many" in text:
            return str(snapshot.get("count", len(entities))), []
        if "say those names" in text or "show those again" in text:
            if not entities:
                return "The previous result contained no items.", []
            return "\n".join(f"{i}. {entity.get('name', '')}" for i, entity in enumerate(entities, 1)), []
        show_match = re.search(r"\bfirst\s+(\d+|two|three|four|five|six|seven|eight|nine|ten)\b", text)
        if show_match and text.startswith("show"):
            count_value = show_match.group(1)
            count_value = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                           "seven": 7, "eight": 8, "nine": 9, "ten": 10}.get(count_value, count_value)
            count = max(1, min(int(count_value), 20))
            return "\n".join(f"{i}. {entity.get('name', '')} — {entity.get('path', '')}"
                             for i, entity in enumerate(entities[:count], 1)), []

        selected = snapshot.get("selected_entity")
        ordinal = re.search(r"\b(first|second|third|fourth|fifth|last|largest|[1-9](?:st|nd|rd|th)?)\b", text)
        entity = None
        if ordinal:
            label = ordinal.group(1)
            index = {"first": 0, "1": 0, "1st": 0, "second": 1, "2": 1, "2nd": 1,
                     "third": 2, "3": 2, "3rd": 2, "fourth": 3, "4": 3, "4th": 3,
                     "fifth": 4, "5": 4, "5th": 4}.get(label)
            if label == "last" and entities:
                index = len(entities) - 1
            if label == "largest" and entities:
                index = max(range(len(entities)), key=lambda i: entities[i].get("metadata", {}).get("size_bytes", -1))
            if index is not None and 0 <= index < len(entities):
                entity = entities[index]
        if entity is None:
            entity = selected or (entities[0] if len(entities) == 1 else None)

        if re.search(r"\b(?:what|which)\s+(?:[\w.-]+\s+)?process\s+(?:was|is)\s+using\b", text):
            process_entities = [item for item in entities if item.get("type") == "process"]
            if len(process_entities) == 1:
                process = process_entities[0]
                pid = process.get("metadata", {}).get("pid")
                port = process.get("metadata", {}).get("local_port")
                return f"{process.get('name', 'The process')} (PID {pid}) was using local port {port}.", []
            if not process_entities and snapshot.get("operation") == "get_port_usage":
                return f"No process was using local port {snapshot.get('port')} in the saved result.", []
            return "The saved result contains more than one process; specify which result you mean.", []

        open_requested = bool(re.search(r"\bopen\b|\bgo there\b", text))
        delete_requested = bool(re.search(r"\bdelete\b", text))
        activate_requested = bool(re.search(r"\b(?:activate|switch to)\b", text))
        stop_process_requested = bool(re.search(r"\b(?:terminate|kill|stop)\b", text))
        rename_requested = bool(re.search(r"\brename\b", text))

        if "what was the size" in text:
            entity = entity or (entities[0] if entities else None)
            size = (entity or {}).get("metadata", {}).get("size_bytes")
            if size is None:
                return "The previous result did not include a file size for that item.", []
            return f"{entity.get('name')}: {size:,} bytes ({size / (1024 ** 2):.2f} MB).", []

        if "how big is it" in text:
            entity = entity or (entities[0] if len(entities) == 1 else None)
            size = (entity or {}).get("metadata", {}).get("size_bytes")
            if size is None:
                return "The previous result did not include a file size for that item.", []
            return f"{entity.get('name')}: {size:,} bytes ({size / (1024 ** 2):.2f} MB).", []

        if "what about" in text:
            if entity:
                self.memory.conversation.annotate_latest_selection(entity.get("id"))
                metadata = entity.get("metadata", {})
                size = metadata.get("size_bytes", metadata.get("memory_bytes"))
                detail = f" — {size:,} bytes" if size is not None else ""
                if entity.get("type") == "process" and metadata.get("pid"):
                    detail = f" — PID {metadata['pid']}" + detail
                return f"{entity.get('name')}{detail}\n{entity.get('path', '')}", []
            return "I couldn't resolve that item in the previous result.", []

        if re.search(r"\b(?:move|copy)\b", text) and entity:
            self.memory.conversation.annotate_latest_selection(entity.get("id"))
            verb = "move" if "move" in text else "copy"
            destination = re.search(r"\b(?:to|into)\s+(.+?)[.!?]*$", text)
            if destination:
                target_path = entity.get("path")
                folder = destination.group(1).strip().strip('"')
                if folder.casefold() in {"desktop", "downloads", "documents", "pictures", "videos"}:
                    tool = "move_file" if verb == "move" else "copy_file"
                    return self.tool_executor.execute(tool, {"source": target_path, "destination": folder}), [tool]
            return f"I found {entity.get('path')}. Where should I {verb} it?", []

        if rename_requested and entity:
            new_name_match = re.search(r"\brename\s+(?:it|this file)\s+to\s+(.+?)[.!?]*$", prompt, re.I)
            if not new_name_match:
                return f"I found {entity.get('path')}. What should I rename it to?", []
            old_path = entity.get("path", "")
            new_name = new_name_match.group(1).strip().strip('"')
            if not old_path or re.search(r'[\\/:*?"<>|]', new_name) or new_name in {".", ".."}:
                return "That new filename is not valid. Nothing was renamed.", []
            old_extension = ntpath.splitext(ntpath.basename(old_path))[1]
            if old_extension and not ntpath.splitext(new_name)[1]:
                new_name += old_extension
            new_path = ntpath.join(ntpath.dirname(old_path), new_name)
            tool = "rename_file"
            return self.tool_executor.execute(tool, {"old_path": old_path, "new_path": new_path}), [tool]

        if (not open_requested and not delete_requested and not activate_requested
                and not stop_process_requested and not rename_requested
                and not re.search(r"\b(?:move|copy)\b", text) and entity):
            self.memory.conversation.annotate_latest_selection(entity.get("id"))
            size = entity.get("metadata", {}).get("size_bytes")
            detail = f" — {size:,} bytes" if size is not None else ""
            return f"{entity.get('name')}{detail}\n{entity.get('path', '')}", []

        folder_reference = "folder" in text or "go there" in text or "the path" in text or "that path" in text
        if folder_reference:
            target = snapshot.get("path") or (entity or {}).get("path")
            if not target:
                return "The previous result did not contain a path to open.", []
            tool = "open_path_in_explorer" if "path" in text else "open_folder"
            return self._run_windows_tool(tool, {"path": target}), [tool]

        if entity:
            self.memory.conversation.annotate_latest_selection(entity.get("id"))
            target = entity.get("path")
            kind = entity.get("type")
            metadata = entity.get("metadata", {})
            if kind == "chrome_tab" and (activate_requested or open_requested):
                tab_id = metadata.get("tab_id")
                if tab_id is None:
                    return "The selected tab did not include a usable tab ID.", []
                tool = "activate_tab"
                return self._run_windows_tool(tool, {"tab_id": tab_id}), [tool]
            if kind == "process" and stop_process_requested:
                pid = metadata.get("pid")
                if pid is None:
                    return "The selected process did not include a usable PID. Nothing was stopped.", []
                tool = "terminate_process"
                return self.tool_executor.execute(tool, {"identifier": str(pid)}), [tool]
            if delete_requested:
                tool = "delete_folder" if kind == "folder" else "delete_file"
                return self.tool_executor.execute(tool, {"path": target}), [tool]
            if open_requested:
                tool = "open_folder" if kind == "folder" else "open_file"
                return self._run_windows_tool(tool, {"path": target}), [tool]

        if delete_requested:
            return "I couldn't resolve a verified file or folder in the previous result. Nothing was deleted.", []
        if open_requested:
            return "I couldn't resolve a unique item from the previous result. Ask for the first, second, or largest item.", []
        return "I couldn't resolve that reference in the previous result.", []

    def _run_windows_tool(self, name: str, arguments: dict) -> str:
        """Execute through the shared gateway and format structured local results."""
        raw = self.tool_executor.execute(name, arguments)
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if not isinstance(data, dict):
            return raw
        if name == "execute_command":
            status = data.get("status", "FAILED")
            if status != "SUCCEEDED":
                detail = data.get("stderr") or f"Terminal command status: {status}."
                return f"{status}: {detail}"
            output = data.get("stdout") or "The command completed with no output."
            if data.get("truncated") and "Output was truncated." not in output:
                output += "\nOutput was truncated."
            return output
        if not data.get("success", False):
            return data.get("message") or raw

        def size(value):
            value = float(value or 0)
            for unit in ("B", "KB", "MB", "GB", "TB"):
                if value < 1024 or unit == "TB":
                    return f"{value:.1f} {unit}"
                value /= 1024

        if name == "get_drive_info":
            return (f"{data['drive']} storage — Total: {size(data['total_bytes'])}; "
                    f"Used: {size(data['used_bytes'])}; Free: {size(data['free_bytes'])}; "
                    f"Usage: {data['usage_percent']:.1f}%.")
        if name == "find_largest_files":
            lines = [f"Largest files in {data['path']}:"]
            lines.extend(f"{i}. {item['name']} — {size(item['size_bytes'])} — {item['path']}"
                         for i, item in enumerate(data.get("files", []), 1))
            if not data.get("files"):
                lines.append("No files were found in the directory that was searched.")
            if data.get("truncated"):
                lines.append(f"Search was bounded; {data['files_examined']} entries were inspected and some may remain.")
            if data.get("inaccessible_entries"):
                lines.append(f"{data['inaccessible_entries']} entries could not be accessed.")
            return "\n".join(lines)
        if name == "search_files_by_extension":
            matches = data.get("matches", [])
            lines = [f"Found {data.get('match_count', len(matches))} {data['extension']} file(s) in {data['path']}:"]
            lines.extend(f"- {path}" for path in matches)
            if data.get("truncated"):
                lines.append("Search reached its safety bound; more matches may remain.")
            if data.get("inaccessible_entries"):
                lines.append(f"{data['inaccessible_entries']} entries could not be accessed.")
            if not data.get("match_count") and data.get("inaccessible_entries"):
                lines.append("The search was incomplete because some entries could not be accessed.")
            return "\n".join(lines)
        if name == "get_top_memory_processes":
            lines = ["Top processes by RAM:"]
            lines.extend(f"{i}. {item['name']} — PID {item['pid']} — {size(item['memory_bytes'])}"
                         for i, item in enumerate(data.get("processes", []), 1))
            return "\n".join(lines)
        if name == "get_port_usage":
            connections = data.get("connections", [])
            if not connections:
                return f"Nothing is using local port {data.get('port')}."
            lines = [f"Local port {data.get('port')} is in use:"]
            lines.extend(
                f"{item.get('protocol')} {item.get('status') or 'active'} — "
                f"{item.get('name')} (PID {item.get('pid') or 'unknown'}) at "
                f"{item.get('local_address')}:{item.get('local_port')}"
                for item in connections
            )
            if data.get("inaccessible_processes"):
                lines.append(f"Process names were unavailable for {data['inaccessible_processes']} connection(s).")
            return "\n".join(lines)
        if name == "get_wifi_info":
            fields = [("Adapter", ", ".join(item['adapter'] + (" (connected)" if item['connected'] else " (disconnected)") for item in data.get("adapters", []))),
                      ("SSID", data.get("ssid")), ("State", data.get("state")), ("Signal", data.get("signal")),
                      ("IPv4", ", ".join(a for item in data.get("adapters", []) for a in item.get("ipv4", []))),
                      ("IPv6", ", ".join(a for item in data.get("adapters", []) for a in item.get("ipv6", []))),
                      ("Gateway", ", ".join(data.get("gateway", []))), ("DNS", ", ".join(data.get("dns", []))),
                      ("MAC", ", ".join(item["mac"] for item in data.get("adapters", []) if item.get("mac")))]
            populated = [f"{label}: {value}" for label, value in fields if value]
            if data.get("local_command_error"):
                populated.append(f"Some local Wi-Fi details were unavailable: {data['local_command_error']}")
            return "Wi-Fi configuration:\n" + ("\n".join(populated) if populated else "No Wi-Fi adapter details were available.")
        if name in {"open_file", "open_folder", "open_path_in_explorer"}:
            return f"Opened {data.get('path')} in the requested application." if data.get("success") else data.get("message", "The path could not be opened.")
        if name == "get_system_information":
            lines = [f"Device: {data.get('device_model') or 'Unavailable'}",
                     f"Windows: {data.get('windows_release')} {data.get('windows_version')}",
                     f"CPU: {data.get('cpu')} ({data.get('physical_cores')} physical / {data.get('logical_cores')} logical cores)",
                     f"RAM: {data.get('ram_total_bytes', 0) / (1024 ** 3):.1f} GB total",
                     f"GPU: {', '.join(data['gpus']) if data.get('gpus') else 'Unavailable'}",
                     f"Screen: {' × '.join(map(str, data['screen_resolution'])) if data.get('screen_resolution') else 'Unavailable'}"]
            if data.get("local_drives"):
                lines.append("Storage: " + "; ".join(f"{drive.get('drive')} {size(drive.get('total_bytes'))} total / {size(drive.get('free_bytes'))} free" for drive in data["local_drives"]))
            elif data.get("primary_storage"):
                lines.append(f"C: storage: {size(data['primary_storage'].get('total_bytes'))} total, {size(data['primary_storage'].get('free_bytes'))} free")
            lines.append(f"Battery: {data.get('battery_percent')}% ({'charging' if data.get('battery_charging') else 'not charging'})" if data.get("battery_detected") else "Battery: not detected")
            return "\n".join(lines)
        list_fields = {
            "get_port_usage": ("connections", lambda item: f"{item.get('protocol')} {item.get('status')} — {item.get('name')} (PID {item.get('pid')}) at {item.get('local_address')}:{item.get('local_port')}"),
            "get_processes": ("processes", lambda item: f"{item.get('name')} — PID {item.get('pid')} — {item.get('memory_bytes', 0) / (1024 ** 2):.1f} MB RAM — {item.get('cpu_percent', 0):.1f}% CPU"),
            "list_windows_services": ("services", lambda item: f"{item.get('DisplayName', item.get('Name'))} ({item.get('Name')}) — {item.get('Status')}"),
            "list_installed_applications": ("applications", lambda item: f"{item.get('name')} {item.get('version', '')}".strip()),
            "list_startup_programs": ("programs", lambda item: f"{item.get('name')} — {item.get('command')}"),
            "get_recent_windows_events": ("events", lambda item: f"{item.get('timestamp')} — {item.get('source')} event {item.get('event_id')} ({item.get('level')}): {item.get('message', '')}"),
            "list_scheduled_tasks": ("tasks", lambda item: f"{item.get('TaskPath')}{item.get('TaskName')} — {item.get('State')}"),
            "get_network_adapters": ("adapters", lambda item: f"{item.get('name')} — {'Up' if item.get('is_up') else 'Down'} — {', '.join(addr.get('address', '') for addr in item.get('addresses', []))}"),
            "get_dns_configuration": ("dns_servers", lambda item: f"{item.get('adapter')}: {item.get('server')}"),
            "find_largest_folders": ("folders", lambda item: f"{item.get('path')} — {size(item.get('size_bytes'))}"),
            "find_large_files": ("files", lambda item: f"{item.get('path')} — {size(item.get('size_bytes'))}"),
        }
        if name in list_fields:
            key, render = list_fields[name]
            items = data.get(key, [])
            if not items:
                return "No matching items were found."
            heading = f"Matching processes use {size(data.get('total_memory_bytes'))} RAM in total.\n" if name == "get_processes" and data.get("name_query") else ""
            formatted = heading + f"{data.get('count', len(items))} result(s):\n" + "\n".join(f"{i}. {render(item)}" for i, item in enumerate(items, 1))
            return formatted + ("\nThe scan was bounded and may be incomplete." if data.get("truncated") else "")
        if name == "inspect_environment_variables":
            return "Environment variables:\n" + "\n".join(f"{item['name']}={item['value']}" for item in data.get("variables", []))
        if name == "inspect_application_installation":
            return f"{data.get('application')}: {'installed' if data.get('installed') else 'not installed'}" + (f" — {data['version']}" if data.get("version") else "")
        if name == "get_folder_size":
            return f"{data.get('path')} uses {size(data.get('size_bytes'))}" + (" (scan was bounded and may be incomplete)." if data.get("truncated") else ".")
        if name == "compare_text_files":
            return "The files are identical." if data.get("identical") else data.get("diff", "The files differ, but no concise diff was available.")
        if name == "test_network_reachability":
            if not data.get("attempted"):
                return data.get("reason", "No network reachability test was attempted.")
            return f"{data.get('target')} is {'reachable' if data.get('reachable') else 'not reachable'} ({data.get('dependency')} test)."
        if name == "open_windows_settings":
            return f"Opened Windows Settings: {data.get('page')}." if data.get("success") else data.get("message", raw)
        return raw

    def _deterministic_route(self, prompt: str):
        """Pre-router for instant local-first execution of predictable intents."""
        import re
        import threading

        p = prompt.lower().strip()

        p = p.lower().strip()

        # Remove punctuation for easier matching
        p_clean = re.sub(r'[^\w\s]', '', p)

        reference_result = self._resolve_result_reference(prompt)
        if reference_result:
            return reference_result

        # Local Windows questions use bounded local inspection tools directly;
        # an LLM never supplies raw PowerShell or executable paths here.
        if any(term in p for term in ("laptop specifications", "laptop specs", "how much ram do i have",
                                      "what cpu", "which cpu", "what windows version",
                                      "battery left", "is my laptop charging", "screen resolution", "what gpu", "which gpu")):
            return self._run_windows_tool("get_system_information", {}), ["get_system_information"]

        if re.search(r"\b(?:ip configuration|ipconfig|ip config)\b", p) and any(
            term in p for term in ("show", "check", "what is", "display")
        ):
            return self._run_windows_tool("execute_command", {"command": "ipconfig /all", "shell": "cmd"}), ["execute_command"]
        if re.search(r"\b(?:what'?s|what is|show|tell me)\s+(?:my\s+)?hostname\b", p):
            return self._run_windows_tool("execute_command", {"command": "hostname", "shell": "cmd"}), ["execute_command"]
        if re.search(r"\bwho am i logged in as\b|\bwhoami\b", p):
            return self._run_windows_tool("execute_command", {"command": "whoami", "shell": "cmd"}), ["execute_command"]
        port_match = re.search(r"\b(?:port|local port)\s+(\d{1,5})\b", p)
        if port_match and any(term in p for term in ("using", "listening", "check", "what is")):
            return self._run_windows_tool("get_port_usage", {"port": int(port_match.group(1))}), ["get_port_usage"]

        app_version = re.search(r"(?:what version of|which version of)\s+(python|java|ollama)\b|"
                                r"(?:what|which)\s+(python|java|ollama)\s+version\b|"
                                r"is\s+(python|java|ollama)\s+installed|"
                                r"whether\s+(python|java|ollama)\s+is\s+installed", p)
        if app_version:
            app_name = next(value for value in app_version.groups() if value)
            return self._run_windows_tool("inspect_application_installation", {"app_name": app_name}), ["inspect_application_installation"]
        if any(term in p for term in ("what applications are installed", "list installed applications", "installed apps")):
            return self._run_windows_tool("list_installed_applications", {"limit": 50}), ["list_installed_applications"]
        if any(term in p for term in ("startup programs", "startup applications", "starts automatically", "in startup")):
            query = "echo" if "echo" in p else ""
            return self._run_windows_tool("list_startup_programs", {"query": query, "limit": 100}), ["list_startup_programs"]
        environment_name = re.search(r"\b(?:what is|show)\s+(?:my\s+)?(path|userprofile|java_home)\b", p)
        if any(term in p for term in ("environment variable", "what is my path", "what is path", "is java_home", "python-related environment")) or environment_name:
            query = environment_name.group(1).upper() if environment_name else ("PATH" if "path" in p else ("USERPROFILE" if "userprofile" in p else ("JAVA_HOME" if "java_home" in p else ("python" if "python" in p else ""))))
            return self._run_windows_tool("inspect_environment_variables", {"query": query}), ["inspect_environment_variables"]
        if any(term in p for term in ("recent windows errors", "recent system errors", "latest critical errors", "application crash", "why did an application crash")):
            level = "critical" if "critical" in p else "error"
            log_name = "Application" if "application" in p or "crash" in p else "System"
            return self._run_windows_tool("get_recent_windows_events", {"level": level, "log_name": log_name, "limit": 10}), ["get_recent_windows_events"]
        if "scheduled task" in p or "scheduled tasks" in p or "scheduled to start" in p:
            query = "echo" if "echo" in p else ""
            return self._run_windows_tool("list_scheduled_tasks", {"query": query, "limit": 100}), ["list_scheduled_tasks"]

        service_action = re.search(r"\b(restart|start|stop)\s+(?:the\s+)?(.+?)\s+service\b", p)
        if service_action:
            name = service_action.group(2).strip()
            return self.tool_executor.execute("manage_windows_service", {"service_name": name, "action": service_action.group(1)}), ["manage_windows_service"]
        service_status = re.search(r"is\s+(?:my\s+)?(.+?)\s+running", p)
        if service_status:
            return self._run_windows_tool("list_windows_services", {"query": service_status.group(1).strip(), "state": "all", "limit": 30}), ["list_windows_services"]
        if "service" in p and any(term in p for term in ("show", "list", "running", "is ")):
            query_match = re.search(r"(?:related to|named|called)\s+(.+?)(?:\s+service)?[.!?]*$", p)
            query = query_match.group(1).strip() if query_match else ""
            state = "running" if "running" in p else "all"
            return self._run_windows_tool("list_windows_services", {"query": query, "state": state, "limit": 50}), ["list_windows_services"]

        process_stop = re.search(r"\bterminate\s+(?:the\s+)?(.+?)(?:\s+process)?[.!?]*$", p)
        if process_stop and process_stop.group(1) not in {"it", "that"}:
            return self.tool_executor.execute("terminate_process", {"identifier": process_stop.group(1).strip()}), ["terminate_process"]
        if "process" in p and any(term in p for term in ("most ram", "most memory", "most cpu", "using the most")):
            sort_by = "cpu" if "cpu" in p else "memory"
            if sort_by == "memory":
                return self._run_windows_tool("get_top_memory_processes", {"limit": 10}), ["get_top_memory_processes"]
            return self._run_windows_tool("get_processes", {"sort_by": sort_by, "limit": 10}), ["get_processes"]
        process_ram = re.search(r"how much ram is\s+(.+?)\s+using", p)
        if process_ram:
            return self._run_windows_tool("get_processes", {"name_query": process_ram.group(1).strip(), "limit": 50}), ["get_processes"]
        process_pid = re.search(r"pid of\s+(.+?)(?:\s+process)?[.!?]*$", p)
        if process_pid:
            return self._run_windows_tool("get_processes", {"name_query": process_pid.group(1).strip(), "limit": 20}), ["get_processes"]
        process_filter = re.search(r"(?:show|list|find)\s+(?:all\s+)?(.+?)\s+processes\b", p)
        if process_filter:
            return self._run_windows_tool("get_processes", {"name_query": process_filter.group(1).strip(), "limit": 50}), ["get_processes"]
        if "process" in p and any(term in p for term in ("list", "show", "processes")):
            return self._run_windows_tool("get_processes", {"limit": 30}), ["get_processes"]

        if "dns" in p and any(term in p for term in ("show", "check", "configuration", "config")):
            return self._run_windows_tool("get_dns_configuration", {}), ["get_dns_configuration"]
        if any(term in p for term in ("network adapters", "network adapter", "internet not working", "why is my internet")):
            tool = "test_network_reachability" if "internet not working" in p or "why is my internet" in p else "get_network_adapters"
            args = {"target": "google"} if tool == "test_network_reachability" else {}
            return self._run_windows_tool(tool, args), [tool]
        if "ping" in p and "router" in p:
            return self._run_windows_tool("test_network_reachability", {"target": "router"}), ["test_network_reachability"]
        if "google" in p and any(term in p for term in ("reachable", "reachability", "ping")):
            return self._run_windows_tool("test_network_reachability", {"target": "google"}), ["test_network_reachability"]
        if "how much storage do i have" in p:
            return self._run_windows_tool("get_system_information", {}), ["get_system_information"]

        if "largest folders" in p or "biggest folders" in p or "what is using" in p and "drive" in p or "what is using the most space" in p:
            drive = re.search(r"\b([a-z]):", p)
            root = f"{drive.group(1).upper()}:\\" if drive else "C:\\"
            return self._run_windows_tool("find_largest_folders", {"directory": root, "limit": 10, "timeout_seconds": 6}), ["find_largest_folders"]
        if "files larger than" in p or "larger than 1 gb" in p:
            drive = re.search(r"\b([a-z]):", p)
            root = f"{drive.group(1).upper()}:\\" if drive else "C:\\"
            gb = re.search(r"(\d+(?:\.\d+)?)\s*(?:gb|gigabytes?)", p)
            minimum = int(float(gb.group(1)) * 1024 ** 3) if gb else 1024 ** 3
            return self._run_windows_tool("find_large_files", {"directory": root, "minimum_bytes": minimum, "limit": 50, "timeout_seconds": 6}), ["find_large_files"]
        folder_size = re.search(r"how much space is (?:my )?(downloads|desktop|documents|pictures|videos) using", p)
        if folder_size:
            return self._run_windows_tool("get_folder_size", {"directory": folder_size.group(1).title()}), ["get_folder_size"]
        largest_count = re.search(r"(\d+)\s+largest files", p)
        if largest_count and ("drive" in p or re.search(r"\b[a-z]:", p)):
            drive = re.search(r"\b([a-z]):", p)
            root = f"{drive.group(1).upper()}:\\" if drive else "C:\\"
            return self._run_windows_tool("find_largest_files", {"directory": root, "limit": min(50, int(largest_count.group(1)))}), ["find_largest_files"]

        settings_match = re.search(r"\b(?:open|go to)\s+(?:windows\s+)?(bluetooth|wifi|wi-fi|network|windows update|display|sound|apps) settings\b", p)
        if settings_match or re.fullmatch(r"\s*open settings[.!]?\s*", p):
            page = settings_match.group(1).replace("wi-fi", "wifi") if settings_match else "home"
            return self._run_windows_tool("open_windows_settings", {"page": page}), ["open_windows_settings"]
        if re.fullmatch(r"(?:please )?click (?:the )?start button[.!]?", p):
            element = json.dumps({"type": "Button", "name": "Start"})
            return self.tool_executor.execute("click_ui_element", {"element_description": element}), ["click_ui_element"]
        app_match = re.fullmatch(r"\s*open\s+(notepad|calculator|chrome|vs code|vscode|command prompt|cmd|powershell|task manager)[.!]?\s*", p)
        if app_match:
            app_name = app_match.group(1)
            app_name = {"cmd": "Command Prompt", "vscode": "VS Code"}.get(app_name, app_name.title())
            return self.tool_executor.execute("open_application", {"app_name": app_name}), ["open_application"]

        # Common Windows Master requests use the existing ToolExecutor as
        # the only execution gateway. These routes are local-only and avoid
        # depending on a model to emit a tool call for predictable requests.
        if any(term in p_clean for term in ("drive storage", "disk space", "storage on my", "storage for my")):
            drive_match = re.search(r"\b([a-z])\s*(?:drive)?\b", p, re.I)
            drive = f"{drive_match.group(1).upper()}:" if drive_match else "C:"
            return self._run_windows_tool("get_drive_info", {"drive": drive}), ["get_drive_info"]

        if "largest" in p_clean and "file" in p_clean:
            directory = "Downloads" if "download" in p_clean else None
            if directory:
                return self._run_windows_tool("find_largest_files", {"directory": directory, "limit": 10}), ["find_largest_files"]

        if "desktop" in p_clean and any(term in p_clean for term in ("show", "list", "what is in", "files on")):
            return self.tool_executor.execute("list_directory", {"path": "Desktop"}), ["list_directory"]

        if any(term in p_clean for term in ("wifi", "wi fi", "wireless")) and any(term in p_clean for term in ("configuration", "config", "network", "show")):
            return self._run_windows_tool("get_wifi_info", {}), ["get_wifi_info"]

        if "process" in p_clean and any(term in p_clean for term in ("ram", "memory")):
            return self._run_windows_tool("get_top_memory_processes", {"limit": 10}), ["get_top_memory_processes"]

        pdf_match = re.search(r"\b(?:find|search)\b.*?\bpdf\b.*?\bin\s+(.+?)\s*$", prompt, re.I)
        if pdf_match:
            directory = pdf_match.group(1).strip().strip('"')
            if directory.endswith((".", ",", "!", "?")):
                directory = directory[:-1]
            return self._run_windows_tool("search_files_by_extension", {"directory": directory, "extension": ".pdf"}), ["search_files_by_extension"]

        create_match = re.search(r"\bcreate\s+(?:a\s+)?folder\s+(?:called|named)\s+([\w .-]+?)\s+(?:on|in)\s+(?:my\s+)?desktop\b", prompt, re.I)
        if create_match:
            folder_name = create_match.group(1).strip().rstrip(".")
            if folder_name and folder_name not in (".", "..") and not re.search(r"[\\/:*?\"<>|]", folder_name):
                return self.tool_executor.execute("create_folder", {"path": "Desktop\\" + folder_name}), ["create_folder"]

        delete_match = re.fullmatch(r"\s*delete\s+(.+?)\s*[.!]?\s*", prompt, re.I)
        if delete_match:
            target = delete_match.group(1).strip().strip('"')
            # A bare name resolves to the Desktop item created by the
            # corresponding natural-language request; explicit paths remain exact.
            if not re.search(r"[\\/:]", target) and not re.search(r"[\\/:*?\"<>|]", target) and target not in (".", ".."):
                target = "Desktop\\" + target
            return self.tool_executor.execute("delete_folder", {"path": target}), ["delete_folder"]

        # 0.5 Fast Math
        math_match = re.match(r"^([\d\s\+\-\*\/\(\)\.]+)$", p)
        if math_match:
            try:
                # safe eval
                expr = math_match.group(1).strip()
                if expr and any(c.isdigit() for c in expr):
                    result = str(eval(expr, {"__builtins__": None}, {}))
                    return result, ["fast_math"]
            except Exception:
                pass


        # 1. System state queries
        battery_keywords = ["battery", "how much battery", "is my laptop charging", "is it charging", "what is my battery", "whats my battery"]
        if p_clean in battery_keywords or "battery" in p_clean:
            return self.tool_executor.execute("get_live_system_state", {}), ["get_live_system_state"]

        ram_keywords = ["ram", "how much ram", "memory usage", "how much memory", "what is my ram", "whats my ram"]
        if p_clean in ram_keywords or "ram" in p_clean.split():
            return self.tool_executor.execute("get_live_system_state", {}), ["get_live_system_state"]

        cpu_keywords = ["cpu usage", "is my cpu high", "cpu", "whats my cpu", "what is my cpu"]
        if p_clean in cpu_keywords:
            return self.tool_executor.execute("get_hardware_profile", {}), ["get_hardware_profile"]

        # 2. Local memory queries (must bypass screen context)
        memory_queries = [
            "what were we doing", "what was i doing", "where were we",
            "continue", "remind me what we were doing",
            "what were we working on", "what were we working on?",
            "whats my current task", "what's my current task", "what is my current task",
            "where did we stop", "what did we just do"
        ]
        if p_clean in memory_queries:
            return self._get_local_context_summary(), ["local_memory"]

        # 3. Restart commands
        restart_keywords = ["restart echo", "restart yourself", "reboot echo", "restart the assistant", "restart the app", "restart the application"]
        if p_clean in restart_keywords or p_clean.startswith("restart echo"):
            accepted_at = datetime.now().isoformat(timespec="milliseconds")
            print(f"[Echo lifecycle] restart request accepted at={accepted_at} pid={os.getpid()}", flush=True)

            def _do_restart():
                print(f"[Echo lifecycle] restart worker started at={datetime.now().isoformat(timespec='milliseconds')} pid={os.getpid()}", flush=True)
                time.sleep(0.25)  # Allow the acknowledgement to reach the chat UI.
                try:
                    from execution.lifecycle import LifecycleManager
                    result = LifecycleManager(self.orchestrator).restart_echo()
                    if result:
                        from interfaces.notifications import notification_manager
                        notification_manager.notify_task_update(
                            result,
                            is_focused=False,
                            notification_type="restart_failed",
                        )
                except Exception as exc:
                    print(f"[Echo lifecycle] restart worker failed at={datetime.now().isoformat(timespec='milliseconds')} pid={os.getpid()} error={type(exc).__name__}", flush=True)

            threading.Thread(target=_do_restart, name="EchoRestart", daemon=False).start()
            return "Got it! I'll restart now. See you in a moment.", ["restart_echo"]

        # 3. Deterministic Selection
        selection_match = re.match(r"^(1|2|3|4|5|6|7|8|9|first|second|third|number [1-9])$", p_clean)
        if selection_match and self.memory and hasattr(self.memory.conversation, 'pending_selection') and self.memory.conversation.pending_selection:
            # We bypass LLM and resolve the selection
            sel = p_clean.replace("number ", "").replace("first", "1").replace("second", "2").replace("third", "3")
            try:
                idx = int(sel) - 1
                if 0 <= idx < len(self.memory.conversation.pending_selection):
                    target = self.memory.conversation.pending_selection[idx]
                    self.memory.conversation.pending_selection = None
                    tool = "open_folder" if os.path.isdir(target) else "open_file"
                    return self._run_windows_tool(tool, {"path": target}), [tool]
            except Exception:
                pass

        # 4. Application / Object launching (Tiered resolution)
        explorer_match = re.match(r"^open\s+(.+?)\s+in\s+(?:file\s+)?explorer\s*[.!?]*$", prompt.strip(), re.I)
        if explorer_match:
            target = explorer_match.group(1).strip().strip('"')
            if target.lower().startswith("my "):
                target = target[3:]
            target = re.sub(r"\s+folder$", "", target, flags=re.I)
            return self._run_windows_tool("open_path_in_explorer", {"path": target}), ["open_path_in_explorer"]

        open_in_match = re.match(r"^open\s+(.*?)\s+in\s+(.+)$", prompt.strip(), re.I)
        if open_in_match:
            obj = open_in_match.group(1).strip()
            app = open_in_match.group(2).strip()
            return self.tool_executor.execute("open_folder_in_app", {"folder_path": obj, "app_name": app}), ["open_folder_in_app"]

        open_match = re.match(r"^open\s+(.+)$", prompt.strip(), re.I)
        if open_match:
            target = open_match.group(1).strip().strip('"').rstrip(".!?,")
            target_lower = target.lower()
            if target_lower.startswith("my "):
                target = target[3:]
                target_lower = target.lower()
            target = re.sub(r"\s+folder$", "", target, flags=re.I)
            target_lower = target.lower()
            if " and " not in target:
                from execution.applications import discover_application
                # A. Known application
                if discover_application(target):
                    return self.tool_executor.execute("open_application", {"app_name": target}), ["open_application"]

                # B. Known Windows folder
                special_folders = {
                    "downloads": "Downloads",
                    "documents": "Documents",
                    "desktop": "Desktop",
                    "pictures": "Pictures",
                    "videos": "Videos",
                    "home": "Home",
                    "home folder": "Home",
                }
                if target_lower in special_folders:
                    return self._run_windows_tool("open_folder", {"path": special_folders[target_lower]}), ["open_folder"]

                # C. Existing path (File or Folder)
                if os.path.exists(target):
                    tool = "open_folder" if os.path.isdir(target) else "open_file"
                    return self._run_windows_tool(tool, {"path": target}), [tool]

                # A filename from the previous structured tool result can be
                # opened by name without exposing a shell command.
                conversation = getattr(getattr(self, "memory", None), "conversation", None)
                previous = conversation.latest_tool_result(list_result=True) if conversation else None
                if previous:
                    match = next((item for item in previous["result"].get("entities", [])
                                  if item.get("name", "").lower() == target_lower), None)
                    if match:
                        tool = "open_folder" if match.get("type") == "folder" else "open_file"
                        conversation.annotate_latest_selection(match.get("id"))
                        return self._run_windows_tool(tool, {"path": match.get("path")}), [tool]

                # A fully specified local path is routed through validation.
                if re.match(r"^[a-zA-Z]:[\\/]", target) or target.startswith("\\\\"):
                    tool = "open_folder" if os.path.isdir(target) else "open_file"
                    return self._run_windows_tool(tool, {"path": target}), [tool]

                # D. If it doesn't match deterministically, we let the LLM handle it
                pass

        # 5. File Search (Find [File])
        find_match = re.match(r"^(find|search for)\s+(.+)$", p_clean)
        if find_match:
            query = find_match.group(2).strip()
            if " and " not in query:
                return self.tool_executor.execute("search_local_files", {"query": query}), ["search_local_files"]

        # 6. Hardware Profile Queries
        hw_keywords = ["what is my cpu", "whats my processor", "what gpu", "do i have an npu", "windows version", "my computer specs"]
        if any(p_clean == kw for kw in hw_keywords) or (len(p_clean.split()) <= 2 and p_clean in ["cpu", "gpu", "npu"]):
            return self.tool_executor.execute("get_hardware_profile", {}), ["get_hardware_profile"]

        # 7. Provider commands
        local_keywords = ["switch to local mode", "use local ai", "go offline", "enable local mode", "offline mode"]
        if p_clean in local_keywords:
            self.force_local_mode = True
            self.override_provider = None
            return "Switched to Local/Offline Mode. Cloud providers are now disabled.", []

        normal_keywords = ["switch to normal mode", "use cloud ai", "go online", "enable normal mode", "disable local mode", "switch back to normal mode"]
        if p_clean in normal_keywords:
            self.force_local_mode = False
            self.override_provider = None
            return "Switched to Normal Mode. Cloud providers are now available.", []

        if p_clean in ["go back to automatic", "go back to auto", "let echo choose", "choose the best ai"]:
            self.override_provider = None
            self.force_local_mode = False
            return "Switched back to automatic routing.", []

        provider_match = re.match(r"^(?:use|switch to|try)\s+(groq|nvidia|gemini|grok|ollama|local_qwen|auto|local model|local ai)$", p_clean)
        if provider_match:
            provider = provider_match.group(1).strip()
            if provider in ["local model", "local ai"]:
                provider = "ollama"
            elif provider == "auto":
                self.override_provider = None
                self.force_local_mode = False
                return "Switched back to automatic routing.", []

            self.override_provider = provider
            return f"Switched to {provider.capitalize()}.", []

        if p_clean in ["which ai are you using", "what model is this", "what ai is this", "current ai"]:
            mode_text = "Local/Offline Mode" if self.force_local_mode else "Normal Mode"
            if self.override_provider:
                return f"I'm currently locked to {self.override_provider.capitalize()} ({mode_text}).", []
            else:
                last_used = self.last_used_provider or "none"
                return f"I'm using automatic routing ({mode_text}). The last used provider was {last_used.capitalize()}.", []

        return None

    def _get_provider_chain(self, classification: str, requires_tools: bool, *, local_only: bool = False) -> list:
        # If user forced a provider, put it first (or only), unless privacy requires local-only.
        if self.override_provider and self.override_provider in self.providers:
            if not local_only or self.override_provider in _LOCAL_ONLY_PROVIDERS:
                return [(self.override_provider, self.providers[self.override_provider])]

        # Benchmarks show Phi is useful for short conversation, small arithmetic,
        # and JSON, but not reliable for callable tools. Keep one bounded local
        # fallback to Echo's existing Ollama model for those fast requests.
        if classification == "FAST_RESPONSE" and not requires_tools:
            fast_chain = []
            phi = getattr(self, "phi4_mini", None)
            phi_health = self.health.get_health("phi4_mini")
            if phi and "phi4_mini" in self.providers and not phi.is_offline and (not phi_health or phi_health.is_available()):
                fast_chain.append(("phi4_mini", phi))
            qwen_health = self.health.get_health("ollama")
            qwen_model = str(getattr(self.ollama, "model", "")).lower().startswith("qwen")
            if qwen_model and "ollama" in self.providers and not self.ollama.is_offline and (not qwen_health or qwen_health.is_available()):
                fast_chain.append(("ollama", self.ollama))
            if "local_qwen" in self.providers:
                lq_health = self.health.get_health("local_qwen")
                if not lq_health or lq_health.is_available():
                    fast_chain.append(("local_qwen", self.providers["local_qwen"]))
            if fast_chain:
                return self._enforce_local_chain(fast_chain, local_only)

        is_offline = (
            local_only
            or classification == "OFFLINE"
            or self.force_local_mode
            or getattr(self, "online_provider_available", None) is False
        )

        if is_offline:
            offline_chain = []
            # Stable, short facts can use Phi first while offline; retain the
            # existing Qwen provider as the bounded fallback. Complex and
            # tool-driven work stays on Echo's stronger local providers.
            if classification == "LOCAL_FACT":
                phi = getattr(self, "phi4_mini", None)
                phi_health = self.health.get_health("phi4_mini")
                if phi and not phi.is_offline and (not phi_health or phi_health.is_available()):
                    offline_chain.append(("phi4_mini", phi))

            if "local_qwen" in self.providers and self.providers["local_qwen"].is_healthy():
                offline_chain.append(("local_qwen", self.providers["local_qwen"]))
            if not self.ollama.is_offline and (not self.health.get_health("ollama") or self.health.get_health("ollama").is_available()):
                offline_chain.append(("ollama", self.ollama))

            return offline_chain

        # Filter available providers
        available = []
        for name, provider in self.providers.items():
            health = self.health.get_health(name)
            if health and not health.is_available():
                if health.cooldown_until > 0 and time.time() >= health.cooldown_until:
                    try:
                        if provider.is_healthy():
                            health.state = HealthState.HEALTHY
                            health.cooldown_until = 0.0
                            health.consecutive_failures = 0
                        else:
                            continue
                    except Exception:
                        continue
                else:
                    continue
            if requires_tools and not provider.CAPABILITIES.get("tools"):
                continue
            available.append((name, provider))

        # Sort based on adaptive scoring
        def get_score(p_tuple):
            name, provider = p_tuple
            health = self.health.get_health(name)

            capability_score = 0.0
            health_score = 50.0 - (health.consecutive_failures * 5.0)
            reliability_score = 0.0
            latency_score = 0.0

            # --- NORMAL MODE SCORING ---
            # In normal online mode, prefer the healthiest/fastest cloud provider.
            # Local providers are available as fallbacks but not prioritized.

            # Base capability scores
            if name == "groq":
                capability_score += 200.0  # Fastest cloud provider
            elif name == "grok":
                capability_score += 190.0  # Grok API
            elif name == "gemini":
                capability_score += 180.0  # Strong all-around
            elif name == "nvidia":
                capability_score += 160.0  # Good cloud option
            elif name == "local_qwen":
                capability_score += 80.0   # Local fallback
            elif name == "ollama":
                capability_score += 70.0   # Local fallback

            # Task-specific bonuses for complex tasks (cloud excels)
            if classification in ("RESEARCH",):
                if name == "gemini":
                    capability_score += 300.0  # Gemini is best for research
                elif name in ("groq", "nvidia", "grok"):
                    capability_score += 200.0

            if classification in ("REASONING", "CODING"):
                if name in ("groq", "nvidia", "gemini", "grok"):
                    capability_score += 250.0  # Cloud is much better at complex reasoning

            if classification in ("SIMPLE_CHAT", "FAST_RESPONSE"):
                # For simple tasks, speed is king
                if name == "groq": capability_score += 50.0
                elif name == "grok": capability_score += 45.0
                elif name == "nvidia": capability_score += 30.0
                elif name == "gemini": capability_score += 20.0

            # Historical reliability and latency
            if classification in health.stats:
                stats = health.stats[classification]
                reliability_score += (stats.ewma_success_rate * 20.0)
                if stats.p95_latency > 0:
                    # Do NOT penalize local models for latency (latency != intelligence)
                    if name not in ("local_qwen", "ollama"):
                        latency_score -= (stats.p95_latency * 5.0)

            provider_score = capability_score + health_score + reliability_score + latency_score
            return provider_score

        available.sort(key=get_score, reverse=True)
        if classification in ("LOCAL_FACT", "REASONING", "CODING", "TOOL_USE"):
            # Prefer the installed Ollama Qwen for stable facts and stronger
            # reasoning. For tool work it drafts proposals only; ToolExecutor
            # remains the sole execution gateway.
            local_strong = [item for item in available if item[0] in ("ollama", "local_qwen")]
            if local_strong:
                return local_strong + [item for item in available if item not in local_strong]
        return available

    def generate(
        self,
        task: str,
        prompt: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ):
        private_attachments = _contains_private_attachments(prompt)
        if not private_attachments and requires_internet(prompt) and getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Internet required")
            return "This request needs an internet connection, but this device is offline. I haven't searched or opened any online service."
        classification = self._classify(task, prompt, has_tools=False)
        try:
            chain = self._get_provider_chain(classification, requires_tools=False, local_only=private_attachments)
        except TypeError:
            chain = self._get_provider_chain(classification, requires_tools=False)
        chain = self._enforce_local_chain(chain, private_attachments)

        mode_str = "LOCAL_ONLY" if private_attachments or self.force_local_mode or classification == "OFFLINE" or getattr(self, "online_provider_available", None) is False else "NORMAL"
        print(f"[Router] Task: {classification} | Mode: {mode_str}")
        if not chain:
            if private_attachments:
                self._notify("Local-only privacy • Local model unavailable")
                return self._attachment_local_failure()
            if classification == "FAST_RESPONSE" or getattr(self, "online_provider_available", None) is False:
                self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
                return self._local_model_failure()
            return self._get_failure_message(prompt)

        for name, provider in chain:
            health = self.health.get_health(name)

            # Calculate dynamic timeout based on P95 latency
            p95 = 0.0
            if classification in health.stats:
                p95 = health.stats[classification].p95_latency

            hard_cap = 15.0 if classification in ("CODING", "REASONING", "RESEARCH") else 10.0
            dynamic_timeout = max(10.0, min(hard_cap, p95 * 1.5 + 1.0))

            identity = getattr(provider, "model", None) or name
            effective_timeout = dynamic_timeout
            if name in ("ollama", "phi4_mini"):
                from config.settings import OLLAMA_TIMEOUT
                effective_timeout = max(dynamic_timeout, OLLAMA_TIMEOUT)
            elif name == "grok":
                effective_timeout = max(dynamic_timeout, 10.0)
            print(f"[Router] Selected: {identity} | Health: {health.state.name} | Timeout: {effective_timeout:.1f}s")
            start = time.perf_counter()
            chunks_emitted = 0

            def chunk_cb(c: str):
                nonlocal chunks_emitted
                chunks_emitted += 1
                if on_chunk:
                    on_chunk(c)

            try:
                if on_chunk is not None and hasattr(provider, "generate_stream"):
                    stream_chunks = []
                    for c in provider.generate_stream(prompt, on_chunk=chunk_cb, timeout=effective_timeout):
                        stream_chunks.append(c)
                    result = "".join(stream_chunks).strip()
                    if not result:
                        raise ValueError("Provider returned empty stream")
                else:
                    result = provider.generate(prompt, timeout=effective_timeout)
                    if on_chunk and result:
                        on_chunk(result)

                if classification == "FAST_RESPONSE" and "json" in prompt.lower():
                    import json
                    json.loads(result)
                elapsed = time.perf_counter() - start

                print(f"[Router] Result: SUCCESS | Latency: {elapsed:.2f}s")
                self.health.record_success(name, classification, elapsed)
                self.last_used_provider = name
                self.last_used_status = self._used_route_label(name, provider)
                self.consecutive_failures = 0
                self._fallback_idx = 0
                self._notify(self.last_used_status)
                return result
            except Exception as e:
                if chunks_emitted > 0 and on_reset:
                    try:
                        on_reset()
                    except Exception:
                        pass
                err_str = _provider_error_summary(name, e)
                from config.settings import NVIDIA_API_KEY, GROK_API_KEY
                if NVIDIA_API_KEY:
                    err_str = err_str.replace(NVIDIA_API_KEY, "***")
                if GROK_API_KEY:
                    err_str = err_str.replace(GROK_API_KEY, "***")

                print(f"[Router] {name.upper()} failed: {err_str}")
                self.health.record_failure(name, classification, err_str)

                health_state = self.health.get_health(name).state.name
                cooldown = self.health.get_health(name).cooldown_until - time.time()
                print(f"[Router] Result: {health_state} | Cooldown: {cooldown:.1f}s")
                _log_timing(f"{name.upper()} failed ({err_str})")

                if len(chain) > 1 and name != chain[-1][0]:
                    print(f"[Router] Fallback -> next provider")
                    if name == "ollama" and not private_attachments:
                        print(f"[Router] LOCAL_ESCALATION: Escaping to cloud providers due to local failure/timeout.")

        self.consecutive_failures += 1
        if private_attachments:
            self._notify("Local-only privacy • Local model unavailable")
            return self._attachment_local_failure()
        if classification == "FAST_RESPONSE" or getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
            return self._local_model_failure()
        return self._get_failure_message(prompt)

    def generate_stream(
        self,
        task: str,
        prompt: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ):
        return self.generate(task, prompt, on_chunk=on_chunk, on_reset=on_reset)

    def generate_with_tools(
        self,
        prompt: str,
        tools: list,
        is_planning: bool = False,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ):
        private_attachments = _contains_private_attachments(prompt)
        if not private_attachments and requires_internet(prompt) and getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Internet required")
            return "This request needs an internet connection, but this device is offline. I haven't searched or opened any online service.", []
        selection_started = time.perf_counter()
        classification = self._classify("", prompt, has_tools=bool(tools))
        try:
            chain = self._get_provider_chain(classification, requires_tools=bool(tools), local_only=private_attachments)
        except TypeError:
            chain = self._get_provider_chain(classification, requires_tools=bool(tools))
        chain = self._enforce_local_chain(chain, private_attachments)
        selection_elapsed = time.perf_counter() - selection_started

        mode_str = "LOCAL_ONLY" if private_attachments or self.force_local_mode or classification == "OFFLINE" or getattr(self, "online_provider_available", None) is False else "NORMAL"
        print(f"[Router Profiling] Classification + model selection took: {selection_elapsed:.3f}s")
        print(f"[Router] Tool Task: {classification} | Mode: {mode_str}")
        if not chain:
            if private_attachments:
                self._notify("Local-only privacy • Local model unavailable")
                return self._attachment_local_failure(), []
            if self.force_local_mode or getattr(self, "online_provider_available", None) is False:
                self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
                return self._local_model_failure(), []
            return self._get_failure_message(prompt), []

        for name, provider in chain:
            health = self.health.get_health(name)

            p95 = 0.0
            if classification in health.stats:
                p95 = health.stats[classification].p95_latency

            if name in ("ollama", "local_qwen"):
                hard_cap = 30.0
            else:
                hard_cap = 20.0 if classification in ("CODING", "REASONING", "RESEARCH") else 15.0
            dynamic_timeout = max(10.0, min(hard_cap, p95 * 1.5 + 1.5))

            identity = getattr(provider, "model", None) or name
            effective_timeout = dynamic_timeout
            if name in ("ollama", "phi4_mini"):
                from config.settings import OLLAMA_TIMEOUT
                effective_timeout = max(dynamic_timeout, OLLAMA_TIMEOUT)
            elif name == "grok":
                effective_timeout = max(dynamic_timeout, 10.0)
            print(f"[Router] Selected: {identity} | Health: {health.state.name} | Timeout: {effective_timeout:.1f}s")
            start = time.perf_counter()
            chunks_emitted = 0

            def chunk_cb(c: str):
                nonlocal chunks_emitted
                chunks_emitted += 1
                if on_chunk:
                    on_chunk(c)

            try:
                if name in ("groq", "nvidia", "grok"):
                    # Only include schemas for tools that are present in the requested `tools` list
                    requested_names = {t.__name__ for t in tools}
                    current_tools = [s for s in CANONICAL_TOOL_SCHEMAS if s["function"]["name"] in requested_names]
                else:
                    current_tools = tools

                # If non-tool query and streaming requested and provider supports streaming
                if not current_tools and on_chunk is not None and hasattr(provider, "generate_stream"):
                    stream_chunks = []
                    for c in provider.generate_stream(prompt, on_chunk=chunk_cb, timeout=effective_timeout):
                        stream_chunks.append(c)
                    answer_text = "".join(stream_chunks).strip()
                    if not answer_text:
                        raise ValueError("Provider returned empty stream")
                    result = (answer_text, [])
                else:
                    result = provider.chat_with_tools(
                        prompt,
                        current_tools,
                        self.tool_executor,
                        timeout=effective_timeout
                    )
                    # For non-tool conversational replies without streaming support, deliver full answer via on_chunk if requested
                    if not current_tools and on_chunk and isinstance(result, tuple) and result[0]:
                        on_chunk(result[0])

                elapsed = time.perf_counter() - start
                print(f"[Router] Result: SUCCESS | Latency: {elapsed:.2f}s")
                self.health.record_success(name, classification, elapsed)
                self.last_used_provider = name
                self.last_used_status = self._used_route_label(name, provider)
                self.consecutive_failures = 0
                self._fallback_idx = 0
                _log_timing(f"{name.upper()} answered in {elapsed:.1f}s")
                self._notify(self.last_used_status)

                return result

            except Exception as e:
                if chunks_emitted > 0 and on_reset:
                    try:
                        on_reset()
                    except Exception:
                        pass
                err_str = _provider_error_summary(name, e)
                from config.settings import NVIDIA_API_KEY, GROK_API_KEY
                if NVIDIA_API_KEY:
                    err_str = err_str.replace(NVIDIA_API_KEY, "***")
                if GROK_API_KEY:
                    err_str = err_str.replace(GROK_API_KEY, "***")

                print(f"[Router] {name.upper()} failed: {err_str}")
                self.health.record_failure(name, classification, err_str)

                health_state = self.health.get_health(name).state.name
                cooldown = self.health.get_health(name).cooldown_until - time.time()
                print(f"[Router] Result: {health_state} | Cooldown: {cooldown:.1f}s")
                _log_timing(f"{name.upper()} failed after {time.perf_counter()-start:.1f}s ({err_str})")

                if len(chain) > 1 and name != chain[-1][0]:
                    print(f"[Router] Fallback -> next provider")
                    if name == "ollama" and not private_attachments:
                        print(f"[Router] LOCAL_ESCALATION: Escaping to cloud providers due to local failure/timeout.")

        self.consecutive_failures += 1
        if private_attachments:
            self._notify("Local-only privacy • Local model unavailable")
            return self._attachment_local_failure(), []
        if self.force_local_mode or getattr(self, "online_provider_available", None) is False:
            self._notify("Offline • Local model unavailable" if getattr(self, "online_provider_available", None) is False else "Local model unavailable")
        return (
            self._local_model_failure() if self.force_local_mode or getattr(self, "online_provider_available", None) is False else self._get_failure_message(prompt),
            [],
        )

    def generate_with_tools_stream(
        self,
        prompt: str,
        tools: list,
        is_planning: bool = False,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ):
        return self.generate_with_tools(prompt, tools, is_planning=is_planning, on_chunk=on_chunk, on_reset=on_reset)
