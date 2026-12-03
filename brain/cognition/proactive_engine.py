"""
brain/cognition/proactive_engine.py

Proactive Conversation Engine for Echo (Phase 2, Milestone 2.1).

Coordinates background evaluation of conversational opportunities:
- Evaluates opportunities upon return from idle (opportunity, not command)
- Prioritizes pending user intentions and unresolved conversation topics
- Produces natural, contextual openings using PersonalityEngine guidance
- Delivers directly to the desktop chatbox window (restores, shows, foregrounds)
- Strictly enforces anti-chatter loop (waiting_for_user_response)
- Enforces 20-minute cooldown, max 2 openings/hour, quiet hours, and DND
- Persists and reconstructs unanswered proactive state across application restarts
"""

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, time as dtime
from typing import Any, Callable, Dict, List, Optional, Tuple

from config.constants import PROACTIVE_STATE_FILE
from config.settings import (
    PROACTIVE_CONVERSATION_ENABLED,
    PROACTIVE_IDLE_TRIGGER_SECONDS,
    PROACTIVE_MAX_PER_HOUR,
    PROACTIVE_MIN_COOLDOWN_SECONDS,
    PROACTIVE_QUIET_HOURS_END,
    PROACTIVE_QUIET_HOURS_START,
)
from brain.presence.event_bus import PresenceEventBus, PresenceEvent
from brain.presence.proactive_policy import EventType


def is_quiet_hours(start_str: str, end_str: str, now_dt: Optional[datetime] = None) -> bool:
    """Evaluate whether current time falls within configured quiet hours.
    
    Handles both standard daytime windows and overnight windows wrapping past midnight.
    """
    if now_dt is None:
        now_dt = datetime.now()
    now_time = now_dt.time()
    try:
        sh, sm = map(int, str(start_str).strip().split(":"))
        eh, em = map(int, str(end_str).strip().split(":"))
        start_t = dtime(sh, sm)
        end_t = dtime(eh, em)
    except Exception:
        return False

    if start_t <= end_t:
        return start_t <= now_time <= end_t
    else:  # Wraps past midnight (e.g. 22:00 to 08:00)
        return now_time >= start_t or now_time <= end_t


_PAUSE_PATTERNS = re.compile(
    r"\b(?:pause|be quiet|leave me alone|do not disturb|dnd|stop talking)\b",
    re.IGNORECASE,
)
_PAUSE_DURATION_PATTERN = re.compile(
    r"\b(?:for\s+)?(?P<amount>\d+)\s*(?P<unit>minute|min|m|hour|hr|h)s?\b",
    re.IGNORECASE,
)


class ProactiveConversationEngine:
    """Decides when to initiate a meaningful conversation, what topic to raise,
    and when to remain strictly silent.
    """

    PROACTIVE_USER_MARKER = "[Echo initiated conversation]"

    def __init__(
        self,
        intention_memory=None,
        conversation_state=None,
        conversation_memory=None,
        presence_engine=None,
        personality_engine=None,
        ai_router=None,
        orchestrator=None,
        idle_getter: Optional[Callable[[], float]] = None,
        fullscreen_getter: Optional[Callable[[], bool]] = None,
        clock: Callable[[], float] = time.time,
        state_file: Optional[str] = None,
        min_cooldown_seconds: Optional[int] = None,
        max_per_hour: Optional[int] = None,
        idle_trigger_seconds: Optional[int] = None,
        quiet_hours_start: Optional[str] = None,
        quiet_hours_end: Optional[str] = None,
    ):
        self.clock = clock
        self.state_file = state_file or PROACTIVE_STATE_FILE
        self._lock = threading.RLock()

        # Dependencies
        self.intention_memory = intention_memory
        self.conversation_state = conversation_state
        self.conversation_memory = conversation_memory
        self.presence_engine = presence_engine
        self.personality_engine = personality_engine
        self.ai_router = ai_router
        self.orchestrator = orchestrator

        # Environmental sensors
        if idle_getter is not None:
            self.idle_getter = idle_getter
        else:
            from brain.perception.input_activity import get_idle_seconds
            self.idle_getter = get_idle_seconds

        if fullscreen_getter is not None:
            self.fullscreen_getter = fullscreen_getter
        else:
            from brain.perception.input_activity import is_foreground_fullscreen
            self.fullscreen_getter = is_foreground_fullscreen

        # Configurable thresholds
        self.min_cooldown_seconds = (
            min_cooldown_seconds
            if min_cooldown_seconds is not None
            else PROACTIVE_MIN_COOLDOWN_SECONDS
        )
        self.max_per_hour = (
            max_per_hour
            if max_per_hour is not None
            else PROACTIVE_MAX_PER_HOUR
        )
        self.idle_trigger_seconds = (
            idle_trigger_seconds
            if idle_trigger_seconds is not None
            else PROACTIVE_IDLE_TRIGGER_SECONDS
        )
        self.quiet_hours_start = (
            str(quiet_hours_start).strip()
            if quiet_hours_start is not None
            else PROACTIVE_QUIET_HOURS_START
        )
        self.quiet_hours_end = (
            str(quiet_hours_end).strip()
            if quiet_hours_end is not None
            else PROACTIVE_QUIET_HOURS_END
        )

        # State tracking
        self.waiting_for_user_response: bool = False
        self.last_proactive_time: float = 0.0
        self.last_proactive_topic_key: str = ""
        self.paused_until: float = 0.0
        self.recent_openings: List[float] = []
        self.recent_topics: Dict[str, float] = {}
        self._was_idle: bool = False

        # Load persisted state and reconcile with conversation history
        self._load_state()

    # ------------------------------------------------------------------
    # Persistence & State Reconstruction
    # ------------------------------------------------------------------

    def _load_state(self):
        """Load persisted state and verify against actual conversation history."""
        with self._lock:
            loaded_from_disk = False
            if os.path.exists(self.state_file):
                try:
                    with open(self.state_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    self.waiting_for_user_response = bool(data.get("waiting_for_user_response", False))
                    self.last_proactive_time = float(data.get("last_proactive_time", 0.0))
                    self.last_proactive_topic_key = str(data.get("last_proactive_topic_key", ""))
                    self.paused_until = float(data.get("paused_until", 0.0))
                    self.recent_openings = [
                        float(t) for t in data.get("recent_openings", [])
                        if self.clock() - float(t) < 3600
                    ]
                    self.recent_topics = {
                        str(k): float(v) for k, v in data.get("recent_topics", {}).items()
                        if self.clock() - float(v) < 86400  # 24h retention
                    }
                    loaded_from_disk = True
                except Exception as e:
                    print(f"[ProactiveEngine] Warning loading state: {e}")

            # Reconcile with conversation memory to ensure restart safety
            self._reconcile_with_conversation_memory()

    def _reconcile_with_conversation_memory(self):
        """Safely reconstruct waiting_for_user_response from conversation memory."""
        if not self.conversation_memory:
            return
        load_func = getattr(self.conversation_memory, "load", None)
        if not callable(load_func):
            return
        try:
            exchanges = load_func()
            if exchanges and isinstance(exchanges, list):
                last_exchange = exchanges[-1]
                user_text = str(last_exchange.get("user", "")).strip()
                intent = str(last_exchange.get("intent", ""))

                # If the last recorded turn was initiated by Echo and user has not replied
                if user_text == self.PROACTIVE_USER_MARKER or intent == "PROACTIVE_CONVERSATION":
                    self.waiting_for_user_response = True
                else:
                    # User has spoken since the last proactive event
                    self.waiting_for_user_response = False
        except Exception as e:
            print(f"[ProactiveEngine] Warning reconciling conversation memory: {e}")

    def _save_state(self):
        """Persist runtime state to disk atomically."""
        with self._lock:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.state_file)), exist_ok=True)
                data = {
                    "waiting_for_user_response": self.waiting_for_user_response,
                    "last_proactive_time": self.last_proactive_time,
                    "last_proactive_topic_key": self.last_proactive_topic_key,
                    "paused_until": self.paused_until,
                    "recent_openings": self.recent_openings[-10:],
                    "recent_topics": self.recent_topics,
                }
                temp_file = self.state_file + ".tmp"
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                os.replace(temp_file, self.state_file)
            except Exception as e:
                print(f"[ProactiveEngine] Error saving state: {e}")

    # ------------------------------------------------------------------
    # Gating Rules & Safety Checks
    # ------------------------------------------------------------------

    def can_initiate_conversation(
        self,
        user_interaction_state=None,
        is_opportunity: bool = True,
    ) -> Tuple[bool, str]:
        """Evaluate whether Echo is permitted to initiate a conversation right now."""
        with self._lock:
            now = self.clock()

            if not PROACTIVE_CONVERSATION_ENABLED:
                return False, "proactive_disabled"

            # 1. Waiting for user response (Anti-Chatter Loop)
            if self.waiting_for_user_response:
                return False, "waiting_for_user_response"

            # 2. Opportunity gating: don't interrupt out of nowhere
            if not is_opportunity:
                return False, "not_an_opportunity"

            # 3. Explicit Pause / Do Not Disturb
            if now < self.paused_until:
                return False, "explicit_pause_active"

            # 4. Quiet Hours
            now_dt = datetime.fromtimestamp(now)
            if is_quiet_hours(self.quiet_hours_start, self.quiet_hours_end, now_dt=now_dt):
                return False, "quiet_hours"

            # 5. Global Cooldown (minimum 20 minutes)
            if now - self.last_proactive_time < self.min_cooldown_seconds:
                return False, "cooldown_active"

            # 6. Hourly budget limit (max 2 unprompted openings per hour)
            self.recent_openings = [t for t in self.recent_openings if now - t < 3600]
            if len(self.recent_openings) >= self.max_per_hour:
                return False, "hourly_budget_exceeded"

            # 7. Fullscreen / Presentation protection
            try:
                if self.fullscreen_getter and self.fullscreen_getter():
                    return False, "foreground_fullscreen"
            except Exception:
                pass

            # 8. User actively typing
            state_str = str(user_interaction_state).lower() if user_interaction_state else ""
            if "typing" in state_str:
                return False, "user_typing"

            # 9. Active background orchestrator task running
            if self.orchestrator:
                has_active = getattr(self.orchestrator, "has_active_run", None)
                if callable(has_active) and has_active():
                    return False, "active_task_running"

            # 10. Presence state is working / busy
            if self.presence_engine:
                state_val = str(getattr(self.presence_engine, "state", "")).lower()
                if any(k in state_val for k in ("working", "thinking", "waiting")):
                    return False, "presence_busy"

            return True, "ok"

    # ------------------------------------------------------------------
    # Topic Selection (Intentions, Unresolved Issues, Project Continuity)
    # ------------------------------------------------------------------

    def select_opportunity(self) -> Optional[Dict[str, Any]]:
        """Select the highest-priority worthwhile conversational topic."""
        with self._lock:
            now = self.clock()

            # Clean expired 24h topics
            self.recent_topics = {
                k: ts for k, ts in self.recent_topics.items()
                if now - ts < 86400
            }

            # 1. Explicit User Intentions (Highest Priority)
            if self.intention_memory:
                pending_func = getattr(self.intention_memory, "pending", None)
                if callable(pending_func):
                    try:
                        pending_items = pending_func(limit=10)
                        for item in pending_items:
                            text = str(item.get("text", "")).strip()
                            if not text or len(text) < 4:
                                continue
                            topic_key = f"intention:{text.lower()}"
                            if topic_key in self.recent_topics:
                                continue
                            return {
                                "type": "intention",
                                "key": topic_key,
                                "data": item,
                                "topic_text": text,
                            }
                    except Exception as e:
                        print(f"[ProactiveEngine] Intention lookup failed: {e}")

            # 2. Unresolved Conversation Issues / Blocked Tasks
            if self.conversation_state:
                get_context = getattr(self.conversation_state, "get_context", None)
                if callable(get_context):
                    try:
                        c_state = get_context()
                        issues = c_state.get("unresolved_issues", [])
                        project = c_state.get("current_project")
                        for issue in issues:
                            issue_text = str(issue).strip()
                            if not issue_text or len(issue_text) < 4:
                                continue
                            topic_key = f"issue:{issue_text.lower()}"
                            if topic_key in self.recent_topics:
                                continue
                            return {
                                "type": "unresolved_issue",
                                "key": topic_key,
                                "data": {"issue": issue_text, "project": project},
                                "topic_text": issue_text,
                            }

                        # Blocked tasks
                        blocked = c_state.get("blocked_tasks", [])
                        for task in blocked:
                            task_text = str(task).strip()
                            if not task_text or len(task_text) < 4:
                                continue
                            topic_key = f"blocked_task:{task_text.lower()}"
                            if topic_key in self.recent_topics:
                                continue
                            return {
                                "type": "blocked_task",
                                "key": topic_key,
                                "data": {"task": task_text, "project": project},
                                "topic_text": task_text,
                            }
                    except Exception as e:
                        print(f"[ProactiveEngine] Conversation state lookup failed: {e}")

            # 3. Active Project & Topic Continuity
            if self.conversation_state:
                try:
                    c_state = self.conversation_state.get_context()
                    project = c_state.get("current_project")
                    topic = c_state.get("current_topic") or c_state.get("current_task")
                    last_time = float(c_state.get("last_interaction_time", 0.0) or 0.0)

                    # Only check in on project continuity if some time has passed (> 20 min)
                    if project and topic and (now - last_time > 1200):
                        topic_key = f"project:{str(project).lower()}:{str(topic).lower()}"
                        if topic_key not in self.recent_topics:
                            return {
                                "type": "project_continuity",
                                "key": topic_key,
                                "data": {"project": project, "topic": topic},
                                "topic_text": f"{topic} in {project}",
                            }
                except Exception as e:
                    print(f"[ProactiveEngine] Project continuity lookup failed: {e}")

            # If no substantive contextual topic exists, do not speak
            return None

    # ------------------------------------------------------------------
    # Phrasing & Natural Opening Generation
    # ------------------------------------------------------------------

    def generate_opening(self, candidate: Dict[str, Any]) -> str:
        """Produce a natural, contextual opening using personality guidance."""
        cand_type = candidate.get("type", "")
        topic_text = candidate.get("topic_text", "")
        data = candidate.get("data", {})

        # Deterministic, conversational templates aligned with PersonalityEngine rules:
        # Straightforward, familiar, thoughtful, no robotic customer service phrasing
        if cand_type == "intention":
            phrasings = [
                f"You mentioned earlier wanting to {topic_text}. Did you want to look at that now?",
                f"Earlier you planned to {topic_text}—want to jump into that, or keep going with what you're doing?",
                f"Just following up on what you mentioned earlier about {topic_text}. Ready to tackle that?",
            ]
        elif cand_type == "unresolved_issue":
            project = data.get("project")
            proj_clause = f" on {project}" if project else ""
            phrasings = [
                f"Earlier we ran into {topic_text}{proj_clause}. Did that end up getting sorted, or should we take another look?",
                f"Checking in on {topic_text} from earlier—did that resolve, or do you want to dig deeper?",
                f"We left {topic_text} open earlier. Want to revisit it now?",
            ]
        elif cand_type == "blocked_task":
            phrasings = [
                f"Earlier {topic_text} was blocked. Has anything changed on that, or should we try a different angle?",
                f"Following up on {topic_text}—do you want to look into unblocking that now?",
            ]
        elif cand_type == "project_continuity":
            project = data.get("project", "your project")
            topic = data.get("topic", "our previous task")
            phrasings = [
                f"Last time we were working on {topic} in {project}. Ready to continue where we left off?",
                f"Checking back in on {project}—still focused on {topic}, or shifting gears?",
            ]
        else:
            phrasings = [
                f"Checking in on {topic_text}. Would you like to pick that up now?"
            ]

        # Deterministic rotation based on current hour to maintain variety
        hour = datetime.now().hour
        selected_template = phrasings[hour % len(phrasings)]
        return selected_template

    # ------------------------------------------------------------------
    # Execution & Event Dispatch
    # ------------------------------------------------------------------

    def trigger_proactive_conversation(
        self,
        candidate: Dict[str, Any],
        custom_message: Optional[str] = None,
    ) -> bool:
        """Dispatch the proactive conversational message directly to chat."""
        with self._lock:
            message = custom_message or self.generate_opening(candidate)
            topic_key = candidate.get("key", "")
            now = self.clock()

            # 1. Update state
            self.waiting_for_user_response = True
            self.last_proactive_time = now
            self.last_proactive_topic_key = topic_key
            self.recent_openings.append(now)
            if topic_key:
                self.recent_topics[topic_key] = now

            # 2. Persist state immediately
            self._save_state()

            # 3. Record in conversation memory so next user turn has continuous context
            if self.conversation_memory:
                try:
                    save_func = getattr(self.conversation_memory, "save", None)
                    if callable(save_func):
                        save_func(
                            user=self.PROACTIVE_USER_MARKER,
                            assistant=message,
                            project=candidate.get("data", {}).get("project"),
                            intent="PROACTIVE_CONVERSATION",
                        )
                except Exception as e:
                    print(f"[ProactiveEngine] Error recording proactive exchange: {e}")

            # 4. Emit event to PresenceEngine / Qt Chat
            event = PresenceEvent(
                type=EventType.PROACTIVE_CONVERSATION.value,
                source="proactive_conversation_engine",
                data={
                    "message": message,
                    "topic_key": topic_key,
                    "candidate_type": candidate.get("type"),
                },
                requires_user_input=True,
                deduplication_key=f"proactive:{topic_key}",
            )

            if self.presence_engine:
                try:
                    self.presence_engine.emit(event)
                except Exception as e:
                    print(f"[ProactiveEngine] Event emission failed: {e}")
            else:
                PresenceEventBus().emit(event)

            print(f"[ProactiveEngine] Initiated proactive conversation on topic '{topic_key}': {message}")
            return True

    def check_and_trigger(self, user_interaction_state=None) -> bool:
        """Periodic background evaluation triggered by idle timer or worker pool."""
        with self._lock:
            # 1. Idle-return evaluation
            idle = 0.0
            if self.idle_getter:
                try:
                    idle = self.idle_getter()
                except Exception:
                    idle = 0.0

            # Detect return from idle: was idle >= trigger seconds, now active (< 15s)
            is_idle_return = False
            if idle >= self.idle_trigger_seconds:
                self._was_idle = True
            elif self._was_idle and idle < 15.0:
                is_idle_return = True
                self._was_idle = False

            # Opportunity exists when returning from idle
            can_speak, reason = self.can_initiate_conversation(
                user_interaction_state=user_interaction_state,
                is_opportunity=is_idle_return,
            )

            if not can_speak:
                return False

            candidate = self.select_opportunity()
            if not candidate:
                return False

            return self.trigger_proactive_conversation(candidate)

    # ------------------------------------------------------------------
    # User Response & Feedback Handling
    # ------------------------------------------------------------------

    def record_user_reply(self, user_message: str):
        """Called whenever the user submits a message in the chatbox."""
        with self._lock:
            # User replied: clear the waiting latch immediately
            self.waiting_for_user_response = False
            text_lower = str(user_message or "").strip().lower()

            # Check if user explicitly requested pause / DND
            if _PAUSE_PATTERNS.search(text_lower):
                duration = 3600.0  # Default 1 hour
                match = _PAUSE_DURATION_PATTERN.search(text_lower)
                if match:
                    amount = int(match.group("amount"))
                    unit = match.group("unit").lower()
                    if "min" in unit or unit == "m":
                        duration = amount * 60.0
                    elif "hour" in unit or "hr" in unit or unit == "h":
                        duration = amount * 3600.0
                self.paused_until = self.clock() + duration
                print(f"[ProactiveEngine] Proactive messages paused for {duration/60:.1f} minutes")

            # Check if the reply resolves an intention
            if self.intention_memory and self.last_proactive_topic_key.startswith("intention:"):
                # Mark intention completed if user gives confirmation or addresses it
                resolution_cues = ["done", "completed", "did that", "finished", "fixed", "never mind", "skip", "no need"]
                if any(cue in text_lower for cue in resolution_cues):
                    raw_text = self.last_proactive_topic_key[len("intention:"):]
                    pending = getattr(self.intention_memory, "pending", lambda: [])()
                    for item in pending:
                        if item.get("text", "").lower().strip() == raw_text:
                            complete_func = getattr(self.intention_memory, "complete", None)
                            if callable(complete_func):
                                complete_func(item.get("id"))
                                break

            # Save state
            self._save_state()

    def pause(self, duration_seconds: float = 3600.0):
        """Programmatically pause proactive conversation initiation."""
        with self._lock:
            self.paused_until = self.clock() + max(1.0, float(duration_seconds))
            self._save_state()

    def resume(self):
        """Resume proactive conversation initiation immediately."""
        with self._lock:
            self.paused_until = 0.0
            self._save_state()
