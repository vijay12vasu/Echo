import re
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

from brain.planner import Planner, TaskExecutor
from brain.agent.orchestrator import AgentOrchestrator
from brain.memory.semantic_cache import SemanticCache

def is_detailed_request(text: str) -> bool:
    """Detect if the user is asking for an extensive, comprehensive, or detailed explanation."""
    t = str(text).lower()
    detailed_keywords = [
        "in detail", "detailed", "step by step", "elaborate",
        "explain thoroughly", "comprehensive", "deep dive", "in-depth",
        "full explanation", "walk me through", "long answer", "thoroughly"
    ]
    return any(kw in t for kw in detailed_keywords)


_GENERIC_FOLLOWUP_TAIL_RE = re.compile(
    r"(?:\s+"
    r"(?:"
    r"how\s+(?:have|are|do)\s+you\s+(?:been\s+)?(?:using|liking|finding|enjoying|working\s+with)\s+[^.!?]*\?|"
    r"how(?:'s|\s+is)\s+(?:your\s+day|everything)\s*(?:going)?\s*(?:so\s+far)?\?|"
    r"(?:is\s+there\s+)?anything\s+else[^.!?]*\?|"
    r"(?:how|what)\s+(?:else\s+)?(?:can|may)\s+i\s+(?:help|assist)[^.!?]*\?|"
    r"would\s+you\s+like\s+(?:me\s+to|to\s+(?:know|learn|explore|hear|try|go\s+into))[^.!?]*\?|"
    r"want\s+(?:to|me\s+to)\s+(?:learn|know|explore|hear|talk|discuss)[^.!?]*\?|"
    r"do\s+you\s+(?:have\s+any\s+(?:other\s+)?questions|want\s+to\s+(?:know|explore)\s+more)[^.!?]*\?|"
    r"let\s+me\s+know\s+if\s+you\s+need\s+anything(?:\s+else)?[.!]?"
    r")"
    r"(?:\s*[😊🙂😄👍✨]+)*"
    r")+$",
    re.IGNORECASE,
)


def clean_conversational_reply(text: str) -> str:
    """Remove ChatGPT-style trailing follow-up questions/offers after a real answer.

    Never trims standalone single questions, clarifications, or confirmation prompts.
    """
    reply = str(text or "").strip()
    if not reply:
        return reply
    lowered = reply.lower()
    if "confirmation required" in lowered or "nothing has been deleted" in lowered:
        return reply
    if re.search(r"\b(?:deep(?:er)?\s+scan|scan\s+all\s+drives|search\s+all\s+drives)\b", lowered):
        return reply

    cleaned = _GENERIC_FOLLOWUP_TAIL_RE.sub("", reply).strip()
    # Keep original if stripping would erase the entire message (standalone question).
    if not cleaned:
        return reply
    # Also drop a bare trailing smiley emoji left right after punctuation if a tail was trimmed.
    if cleaned != reply:
        cleaned = re.sub(r"([.!?])\s*[😊🙂😄👍✨]+$", r"\1", cleaned).strip()
    return cleaned or reply


class Brain:

    PROACTIVE_COOLDOWN_SECONDS = 600

    def __init__(self, presence_engine=None):
        self.running = True
        self._last_offered_action = None

        # Start Chrome IPC Server
        from brain.chrome.ipc_server import ChromeIPCServer
        from execution.chrome_native import set_active_chrome_ipc
        import threading
        self.chrome_ipc = ChromeIPCServer()
        set_active_chrome_ipc(self.chrome_ipc)
        self.chrome_ipc.start()
        self._chrome_token_thread = threading.Thread(target=self._rotate_chrome_token, daemon=True)
        self._chrome_token_thread.start()

        # ==========================
        # Perception
        # ==========================
        self.observer = Observer()
        self.context_builder = ContextBuilder()
        self.event_detector = EventDetector()

        # ==========================
        # Memory & Cognition
        # ==========================
        self.memory = Memory()

        from brain.cognition.self_model_service import SelfModelService
        self.self_model = SelfModelService(self.memory)

        self.cache = SemanticCache()
        
        from brain.cognition.context_analyzer import ContextAnalyzer
        self.context_analyzer = ContextAnalyzer(self.memory)
        
        from brain.cognition.conversation_state import ConversationState
        # Note: We will inject AI and project memory later when they are initialized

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
        self.tool_executor = ToolExecutor()
        self.ai = AIRouter(self.tool_executor)
        
        from brain.cognition.summarizer import MemorySummarizer
        self.summarizer = MemorySummarizer(self.ai, self.memory)
        
        from brain.cognition.personality_engine import PersonalityEngine
        from brain.cognition.experience_learner import ExperienceLearner
        self.personality = PersonalityEngine(self.memory)
        self.experience_learner = ExperienceLearner(self.ai, self.memory)
        
        self.conversation_state = ConversationState(self.ai, self.memory.projects if hasattr(self.memory, 'projects') else None)
        self.context_analyzer.conversation_state = self.conversation_state
        self.personality.conversation_state = self.conversation_state

        from brain.memory.memory_synthesizer import MemorySynthesizer
        from brain.memory.unified_context import UnifiedMemoryContextBuilder
        self.memory_synthesizer = MemorySynthesizer(self.memory.profile, self.memory.knowledge)
        self.unified_context = UnifiedMemoryContextBuilder(
            memory=self.memory,
            conversation_state=self.conversation_state,
            personality=self.personality,
            ai_router=self.ai,
        )

        # ==========================
        # Planning & Autonomous Execution
        # ==========================
        self.planner = Planner(self.ai, self.memory)
        self.executor = TaskExecutor(self.tool_executor, self.ai)
        from config.settings import AGENT_ORCHESTRATOR_ENABLED
        if AGENT_ORCHESTRATOR_ENABLED:
        
            self.orchestrator = AgentOrchestrator(
                planner=self.planner,
                executor=self.executor,
                ai_router=self.ai,
                observer=self.observer,
                memory=self.memory
            )
        else:
            self.orchestrator = None
        
        self._pending_action = None
        self._proactive_queue = []
        self._setup_event_listeners()

        # Inject back-references into Router for deterministic operations
        self.ai.orchestrator = self.orchestrator
        self.ai.memory = self.memory
        self.ai.conversation_state = self.conversation_state

        # ==========================
        # Proactive state
        # ==========================
        from brain.presence.engine import PresenceEngine
        from brain.cognition.proactive_engine import ProactiveConversationEngine
        self.proactive_engine = ProactiveConversationEngine(
            intention_memory=getattr(self.memory, "intentions", None),
            conversation_state=self.conversation_state,
            conversation_memory=getattr(self.memory, "conversation", None),
            presence_engine=presence_engine if presence_engine is not None else PresenceEngine(),
            personality_engine=self.personality,
            ai_router=self.ai,
            orchestrator=self.orchestrator,
        )
        self.last_proactive_time = 0

        self._tracked_window = None
        self._window_since = time.time()

        # Holds an action awaiting the user's "yes" across one message
        # boundary - set after a tool needing confirmation gets
        # requested, cleared as soon as it's confirmed or cancelled.
        self._pending_action = None

    def _rotate_chrome_token(self):
        import time
        import os
        token_path = os.path.join(os.path.dirname(__file__), "..", "data", "chrome_token.txt")
        os.makedirs(os.path.dirname(token_path), exist_ok=True)
        while self.running:
            try:
                # Only generate new token if not currently authenticated
                if self.chrome_ipc.active_session_id is None:
                    token = self.chrome_ipc.generate_auth_token()
                    with open(token_path, "w") as f:
                        f.write(token)
            except Exception as e:
                print(f"[Brain] Error rotating Chrome token: {e}")
            time.sleep(2.0)

    def shutdown(self):
        """Called by UI layer during application exit."""
        print("[Brain] Shutting down. Persisting identity state...")
        self.running = False
        try:
            local_qwen = getattr(getattr(self, "ai", None), "local_qwen", None)
            manager = getattr(local_qwen, "manager", None)
            if manager is not None:
                manager.stop()
        except Exception:
            pass
        try:
            from execution.chrome_native import set_active_chrome_ipc
            set_active_chrome_ipc(None)
            self.chrome_ipc.stop()
        except Exception:
            pass
        try:
            self.self_model.persist()
        except Exception as e:
            print(f"[Brain] Error persisting identity state: {e}")

    def _setup_event_listeners(self):
        # PresenceEngine owns deterministic lifecycle announcements. Do not
        # also queue these events for Brain.check_in() to send to an LLM.
        return None

    def _on_task_event(self, event):
        # Backward-compatible no-op for legacy callers.
        return None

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

    def _get_turn_tool_results(self):
        getter = getattr(getattr(self, "tool_executor", None), "get_turn_records", None)
        if not callable(getter):
            return []
        try:
            return getter()
        except Exception:
            return []

    def think(
        self,
        user_message,
        on_chunk=None,
        on_reset=None,
        *,
        extra_context: str = "",
        ephemeral: bool = False,
    ):

        # Isolate tool result capture to this worker turn. The executor uses
        # thread-local storage so background workflows cannot mix results.
        begin_turn = getattr(self.tool_executor, "begin_turn", None)
        if callable(begin_turn):
            begin_turn()

        # Classify before consuming confirmation/recovery state or retrieving
        # task context. This is deterministic and does not make a model call.
        pending = self.tool_executor.take_pending()
        if pending:
            self._pending_action = pending
        from brain.cognition.intent_classifier import Intent, IntentClassifier
        active_runs = getattr(self.orchestrator, "active_runs", {}) if self.orchestrator else {}
        active_task_count = len(active_runs)
        has_recent_file_result = False
        recent_file_count = 0
        msg_lower_check = str(user_message).strip().lower()
        if re.match(r"^(?:open|show)\s+(?:it|that|this|the file)\b", msg_lower_check) and not re.search(
            r"\b(?:path|folder|directory|explorer|list|names)\b",
            msg_lower_check,
        ):
            try:
                latest = self.memory.conversation.latest_tool_result(list_result=None)
                result = (latest or {}).get("result", {})
                entities = result.get("entities", [])
                recent_file_count = sum(
                    1 for item in entities if str(item.get("type", "")).lower() in {"file", "document"}
                )
                operation = str(result.get("operation", result.get("tool", ""))).lower()
                if recent_file_count == 0 and result.get("path") and result.get("success", True):
                    recent_file_count = 1 if any(token in operation for token in ("file", "document", "write", "create", "open", "read")) else 0
                has_recent_file_result = recent_file_count == 1
            except Exception:
                has_recent_file_result = False
        assessment = IntentClassifier().classify(
            user_message,
            has_pending_confirmation=self._pending_action is not None,
            has_recent_file_result=has_recent_file_result,
            recent_file_count=recent_file_count,
            active_task_count=active_task_count,
        )

        extractor = getattr(self, "extractor", None) or ProfileExtractor()
        forget_key = extractor.preference_to_forget(user_message)
        if forget_key:
            removed = self.memory.profile.forget_preference(forget_key)
            return "I forgot that preference." if removed else "I don't have that preference saved."
        if re.search(r"\bforget (?:my |that )?preference\b", str(user_message).lower()):
            return "Which preference would you like me to forget?"

        learned = self._learn_user_preference(user_message)

        style_ack = None
        if not ephemeral:
            style_mem = getattr(getattr(self, "memory", None), "style", None)
            observe_fn = getattr(style_mem, "observe_turn", None)
            if callable(observe_fn):
                try:
                    style_ack = observe_fn(user_message)
                except Exception:
                    style_ack = None
        if style_ack and self._pending_action is None and assessment.intent != Intent.CANCELLATION:
            return style_ack

        if assessment.intent == Intent.CONFIRMATION_RESPONSE and self._pending_action:
            if getattr(self._pending_action, "get", lambda x: None)("type") == "resume_task":
                result = self._resume_task()
                self._pending_action = None
                return result

            task_id = self._pending_action.get("task_id")
            pending_copy = self._pending_action.copy()
            self._pending_action = None
            if task_id and self.orchestrator and task_id in self.orchestrator.active_runs:
                result = self.orchestrator.resume_and_run_pending(task_id, pending_copy)
                if not result.startswith("✅ Confirmation received."):
                    return result
                from brain.presence.ui_spec import UISpec
                return UISpec.action_progress(title="Confirmed", summary=result).to_dict()
            result = self.tool_executor.run_pending(pending_copy)
            from brain.perception.context import ContextScope
            try:
                perception = self.observer.get_snapshot({ContextScope.ACTIVE_WINDOW}).to_dict()
            except Exception:
                perception = self.observer.observe()
            context = self.context_builder.build(perception)
            vscode = context.get("vscode")
            active_project = vscode.get("project") if vscode else None
            session_id, old_session_id = self.memory.conversation.save(
                user_message, result, project=active_project,
                intent=assessment.intent.value, tool_results=self._get_turn_tool_results()
            )
            if old_session_id:
                self.summarizer.summarize_session_async(old_session_id, active_project)
            self.conversation_state.trigger_background_update(user_message, result, active_project)
            return result

        if assessment.intent == Intent.CANCELLATION:
            target = assessment.cancellation_target
            if target and self.orchestrator:
                matches = [
                    task for task in active_runs.values()
                    if target in str(getattr(task, "original_task", "")).lower()
                ]
                if len(matches) > 1:
                    return f"Which task matching '{target}' should I cancel?"
                if len(matches) == 1:
                    if self._pending_action and self._pending_action.get("task_id") == matches[0].task_id:
                        self._pending_action = None
                    return self.orchestrator.cancel(matches[0].task_id)
                if active_task_count:
                    return f"I couldn't match '{target}' to one active task, so I left the tasks unchanged."
            if self._pending_action:
                task_id = self._pending_action.get("task_id")
                if target and not (task_id and task_id in active_runs):
                    return f"I couldn't match '{target}' to the pending action, so it remains pending."
                if target and task_id and task_id in active_runs:
                    pending_task = str(getattr(active_runs[task_id], "original_task", "")).lower()
                    if target not in pending_task:
                        return f"I couldn't match '{target}' to the pending task, so it remains pending."
                cancelled_pending = self._pending_action
                self._pending_action = None
                if task_id and self.orchestrator:
                    return self.orchestrator.cancel(task_id)
                # A pending single action is rejected by dropping its staged
                # confirmation; ToolExecutor never receives an execution call.
                action_name = str((cancelled_pending or {}).get("name") or "")
                action_args = (cancelled_pending or {}).get("arguments") or {}
                if action_name == "restart_pc":
                    return "Cancelled restarting your laptop. Nothing was changed."
                if action_name == "shutdown_pc":
                    return "Cancelled shutting down your laptop. Nothing was changed."
                if action_name == "clear_storage_category":
                    cat = action_args.get("category") or "the folder"
                    return f"Cancelled clearing {cat}. Nothing was deleted."
                if action_name == "empty_recycle_bin":
                    return "Cancelled emptying Recycle Bin. Nothing was deleted."
                if action_name in {"delete_file", "delete_folder"}:
                    target_p = action_args.get("path") or "the target"
                    return f"Cancelled deleting {target_p}. Nothing was deleted."
                return "Cancelled. The pending action was not executed."
            if active_task_count > 1:
                return "Which task should I cancel? There is more than one active task."
            if self.orchestrator and self.orchestrator.has_active_run():
                if active_task_count > 1:
                    return "Which task should I cancel? There is more than one active task."
                if active_task_count == 1:
                    task_id = next(iter(active_runs))
                    return self.orchestrator.cancel(task_id)
                return self.orchestrator.cancel()
            return "There is no pending action or active task to cancel."

        if assessment.intent == Intent.CLARIFICATION:
            if assessment.reason == "no unambiguous recent file result":
                deterministic_response = self._try_deterministic_route(user_message, ephemeral=ephemeral)
                if deterministic_response is not None:
                    return deterministic_response
                return self._think_unified_turn(
                    user_message,
                    assessment=assessment,
                    on_chunk=on_chunk,
                    on_reset=on_reset,
                    extra_context=extra_context,
                    ephemeral=ephemeral,
                    allow_tools=True,
                )
            if assessment.reason == "ambiguous recent file results":
                return "Which file do you mean? I found more than one recent file."
            # A correction to this turn stays ephemeral and forces a fresh,
            # conversational interpretation; it never becomes authorization.
            return self._think_unified_turn(
                user_message,
                assessment=assessment,
                on_chunk=on_chunk,
                on_reset=on_reset,
                extra_context=extra_context,
                ephemeral=True,
                allow_tools=False,
            )

        proactive_history = self._answer_proactive_history(user_message)
        if proactive_history is not None:
            return proactive_history

        if "=== ATTACHMENTS ===" in str(user_message or ""):
            image_qa = self._try_image_attachment_qa(user_message, ephemeral=ephemeral)
            if image_qa is not None:
                return image_qa

        if assessment.intent not in {Intent.GREETING, Intent.EMOTIONAL_EXPRESSION}:
            deterministic_response = self._try_deterministic_route(user_message, ephemeral=ephemeral)
            if deterministic_response is not None:
                return deterministic_response

        if self._pending_action is None and assessment.reason == "conversational_affirmation":
            offered_response = self._try_affirmative_offer_route(user_message, ephemeral=ephemeral)
            if offered_response is not None:
                return offered_response

        from brain.ai.router import parse_chrome_page_qa_intent
        if parse_chrome_page_qa_intent(user_message):
            chrome_qa_response = self._try_chrome_page_qa(
                user_message,
                assessment=assessment,
                on_chunk=on_chunk,
                on_reset=on_reset,
                extra_context=extra_context,
                ephemeral=ephemeral,
            )
            if chrome_qa_response is not None:
                return chrome_qa_response

        from brain.ai.router import (
            is_personal_or_private_query,
            is_pure_question_not_action,
            needs_active_screen_context,
            requires_internet,
        )
        profile_mem = getattr(getattr(self, "memory", None), "profile", None)
        personal_query = is_personal_or_private_query(user_message, profile_mem)
        internet_request = False if personal_query else requires_internet(user_message)
        screen_deictic = needs_active_screen_context(user_message)
        pure_question = is_pure_question_not_action(user_message)
        is_explicit_continuation = (
            assessment.intent == Intent.TASK_CONTINUATION
            and assessment.reason not in {"conversational_affirmation", "conversational_negation"}
            and bool(getattr(assessment, "referent_available", False))
        )
        if (
            personal_query
            or screen_deictic
            or pure_question
            or assessment.intent in {
                Intent.GREETING, Intent.CASUAL_CONVERSATION,
                Intent.EMOTIONAL_EXPRESSION, Intent.GENERAL_QUESTION,
                Intent.REQUEST_FOR_ADVICE,
            }
            or (assessment.intent == Intent.TASK_CONTINUATION and not is_explicit_continuation)
        ) and not internet_request:
            return self._think_unified_turn(
                user_message,
                assessment=assessment,
                on_chunk=on_chunk,
                on_reset=on_reset,
                extra_context=extra_context,
                ephemeral=ephemeral,
                allow_tools=(not personal_query) and (not pure_question) and (not screen_deictic),
            )

        # --------------------------------------------------
        # Cancellation check - runs before anything else.
        # If an autonomous task is running in another thread,
        # we intercept the cancellation command here.
        # --------------------------------------------------
        if self.orchestrator and self.orchestrator.has_active_run():
            # Prevent accidental overlapping multi-step tasks while allowing chat
            from brain.ai.router import is_multi_step
            if is_multi_step(user_message):
                return "I am already executing a multi-step task. You can wait for it to finish, or say 'cancel' to stop it."

        # --------------------------------------------------
        # Upfront Smart Request Classification (Fast Path)
        # --------------------------------------------------
        from brain.ai.router import requires_internet

        if requires_internet(user_message) and getattr(self.ai, "online_provider_available", None) is False:
            self.ai._notify("Offline • Internet required")
            return "This request needs an internet connection, but this device is offline. I haven't searched or opened any online service."

        # 2. Check if we are resuming a task (which shouldn't require observing first)
        lower_msg = user_message.lower().strip()
        if "resume" in lower_msg and "task" in lower_msg:
            if hasattr(self.memory, 'tasks'):
                active = self.memory.tasks.load_active_task()
                if active and active.interrupted:
                    return self._resume_task()
                    
        # 3. Check simple status checks
        status_checks = [
            "what are you doing", "what are you doing?", "status", "current task",
            "how is it going", "how is it going?", "is it done", "is it done?",
            "how's it going", "did it work", "did it work?", "are you done", "are you done?",
            "what is my current task", "what is my current task?"
        ]
        if lower_msg in status_checks:
            active_tasks = []
            if self.orchestrator and self.orchestrator.active_runs:
                active_tasks.extend(self.orchestrator.active_runs.values())
            
            if hasattr(self.memory, 'tasks'):
                saved_active = self.memory.tasks.load_all_active_tasks()
                if saved_active:
                    # Filter out ones already in active_runs
                    existing_ids = {t.task_id for t in active_tasks}
                    for t in saved_active:
                        if t.task_id not in existing_ids:
                            active_tasks.append(t)
            
            if active_tasks:
                summaries = []
                for t in active_tasks:
                    summaries.append({
                        "task": t.original_task,
                        "status": str(t.status.value) if hasattr(t.status, "value") else str(t.status),
                        "task_id": t.task_id
                    })
                from brain.presence.ui_spec import UISpec
                return UISpec.task_overview(summaries).to_dict()

            return "I am currently idle."

        # Standalone greetings and acknowledgments still use the normal AI
        # router/provider path, but do not need desktop perception or stale
        # task/conversation context. Keep this before the general failure check:
        # that check probes public internet connectivity and used to return a
        # canned reply before the local Ollama route could run while offline.
        from brain.ai.router import is_fast_conversation
        if is_fast_conversation(user_message):
            return self._think_fast_conversation(user_message, on_chunk=on_chunk, on_reset=on_reset)

        # --------------------------------------------------
        # Observe Environment
        # --------------------------------------------------

        t_observe_start = time.perf_counter()
        perception = self.observer.observe()
        print(f"[Brain Profiling] Environment observation took: {time.perf_counter() - t_observe_start:.3f}s")

        t_context_build_start = time.perf_counter()
        context = self.context_builder.build(perception)
        print(f"[Brain Profiling] ContextBuilder took: {time.perf_counter() - t_context_build_start:.3f}s")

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
        if learned and learned[0] == "USER_PERSISTENT":
            self.memory.profile.remember_preference(learned[1], learned[2], source="explicit", confidence=1.0)

        # --------------------------------------------------
        # Load Memory & Analyze Context
        # --------------------------------------------------

        t_memory_start = time.perf_counter()
        profile = self.memory.profile_data()
        vscode = context.get("vscode")
        active_project = None

        if vscode:
            active_project = vscode.get("project")
            self.memory.projects.remember(active_project)

        recent_events = self.memory.recent_events()
        print(f"[Brain Profiling] Profile and recent-event retrieval took: {time.perf_counter() - t_memory_start:.3f}s")
        
        # Phase C/UX Fix: Track Latency
        t_start = time.perf_counter()
        
        # New Context Analyzer integration
        analysis = self.context_analyzer.analyze(
            user_message, current_project=active_project, context=context,
            intent_assessment=assessment,
        )
        history_context = analysis["history_context"]
        state_context = analysis.get("state_context", "")
        situational_context = analysis.get("situational_context", "")
        
        personality_guidance = self.personality.get_guidance(user_message, analysis)
        
        t_context = time.perf_counter()
        print(f"[Brain Profiling] Context Analyzer took: {t_context - t_start:.3f}s")

        # --------------------------------------------------
        # Summarize Context
        # --------------------------------------------------

        t_prompt_start = time.perf_counter()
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
        # Unified Prompt Construction ("One Brain, Many Voices")
        # --------------------------------------------------
        intent = analysis.get("intent", "CONVERSATIONAL")
        system_ctx_str = ""
        events_str = ""
        signals_str = ""
        env_queries = ["what am i doing", "what is on my screen", "system", "battery", "clipboard", "window"]
        if intent == "MEMORY_REFERENCE" or any(q in user_message.lower() for q in env_queries):
            system_ctx_str = context_summary
            events_str = str(recent_events)
            signals_str = f"Attention: {attention}\nGoal: {goal}"

        builder = self._get_unified_context_builder()
        prompt = builder.build_prompt(
            user_message,
            intent_label=intent,
            guidance=personality_guidance,
            is_standalone_greeting=False,
            personal_query=is_personal_or_private_query(
                user_message, getattr(getattr(self, "memory", None), "profile", None)
            ),
            active_project=active_project,
            situational_context=situational_context,
            result_context=analysis.get("result_context", "") if intent != "INDEPENDENT_REQUEST" else "",
            system_context=system_ctx_str,
            recent_events=events_str,
            internal_signals=signals_str,
            extra_context=extra_context,
            include_tool_rules=True,
        )
        print(f"[Brain Profiling] Prompt construction took: {time.perf_counter() - t_prompt_start:.3f}s")

        # --------------------------------------------------
        # AI & Autonomous Routing (Executive Gate)
        # --------------------------------------------------

        from brain.cognition.executive import ExecutiveGate, TaskComplexity
        executive = ExecutiveGate()
        t_executive_start = time.perf_counter()
        complexity = executive.estimate_complexity(user_message)
        print(f"[Brain Profiling] ExecutiveGate took: {time.perf_counter() - t_executive_start:.3f}s ({complexity.value})")
        
        # Emit presence event: we are now processing
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            _bus = PresenceEventBus()
        except Exception:
            _bus = None
        
        from brain.ai.router import has_action_intent
        is_executable_action = complexity == TaskComplexity.SINGLE_ACTION and has_action_intent(user_message)
        if self.orchestrator and (
            is_executable_action
            or complexity in [TaskComplexity.SHORT_WORKFLOW, TaskComplexity.COMPLEX_TASK]
        ):
            # Multi-task / Interruption Management
            active_tasks = [t for t in self.orchestrator.active_runs.values() if not t.is_terminal()]
            
            if active_tasks:
                # If there are active tasks, determine if this is an interruption or concurrent
                from brain.ai.router import has_action_intent
                if not has_action_intent(user_message):
                    # It's just a conversational interruption, let it be handled directly below
                    pass
                else:
                    # It's a complex task interrupting another complex task. Pause the others.
                    for t in active_tasks:
                        from brain.agent.models import TaskStatus
                        t.status = TaskStatus.PAUSED
                        t.interrupted = True
                        if _bus:
                            _bus.emit(PresenceEvent(type="task_paused", source="brain", priority=3, data={"task": t.original_task}))

            self.memory.events.add({
                "type": "autonomous_task_started",
                "task": user_message
            })
            
            from execution.scheduler import scheduler, Priority
            scheduler.submit(Priority.NORMAL, self.orchestrator.execute, user_message, context, None, complexity)
            
            from brain.presence.ui_spec import UISpec
            return UISpec.action_progress(title="Started", summary="🔄 Echo is working on your task...").to_dict()
        else:
            # Normal conversational/RAG path. Explicit executable actions
            # are dispatched to the orchestrator above even when they need
            # only one tool, so they receive task IDs and lifecycle updates.
            t_llm_start = time.perf_counter()
            
            if _bus:
                _bus.emit(PresenceEvent(type="status_thinking", source="brain", priority=3, data={"text": "Thinking..."}))
            
            if complexity == TaskComplexity.SINGLE_ACTION:
                from brain.ai.registry import CapabilityRegistry
                registry = CapabilityRegistry()
                caps = registry.select_capabilities_for_task(user_message, is_offline=self.ai.force_local_mode)
                active_tools = registry.get_tools_for_capabilities(caps)
            else:
                # DIRECT_RESPONSE - No tools, fast reasoning
                active_tools = []
                
            response, tools_used = self.ai.generate_with_tools(
                prompt,
                tools=active_tools,
                on_chunk=on_chunk,
                on_reset=on_reset,
            )
            if not tools_used and isinstance(response, str):
                response = clean_conversational_reply(response)
            t_llm_end = time.perf_counter()
            print(f"[Brain Profiling] LLM Routing & Generation took: {t_llm_end - t_llm_start:.3f}s")
        
        # Emit presence: back to idle
        if _bus:
            _bus.emit(PresenceEvent(type="status_idle", source="brain", priority=3))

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

        # Extract active project for long-term memory archiving
        active_project = None
        if vscode:
            active_project = vscode.get("project")

        if not ephemeral:
            self._record_completed_turn(
                user_message,
                response,
                active_project=active_project,
                intent=intent,
                tools_used=tools_used,
                update_state=True,
                consolidate=True,
            )

        return response

    def _answer_proactive_history(self, user_message):
        """Answer event-history questions from bounded local event memory."""
        import re
        normalized = " ".join(str(user_message).lower().split())
        if not re.search(r"\b(?:what did echo warn|what warnings? did echo|what did echo notify|what did echo alert)\b", normalized):
            return None
        try:
            events = self.memory.events.recent_proactive(limit=5, warning_only=True)
        except Exception:
            events = []
        if not events:
            return "I don't have any recent important Echo warnings in my event history."
        lines = ["Recent important Echo events:"]
        for event in events:
            timestamp = str(event.get("timestamp", ""))[:16].replace("T", " ")
            prefix = f"[{timestamp}] " if timestamp else ""
            lines.append(f"• {prefix}{event.get('message', 'System event')}")
        return "\n".join(lines)

    @staticmethod
    def _is_echo_activity_question(user_message: str) -> bool:
        normalized = " ".join(str(user_message or "").lower().strip().rstrip(".!?").split())
        return normalized in {
            "what are you doing", "what are you doing right now",
            "what are you doing at the moment", "what are you up to",
            "what are you up to right now",
        }

    def _fast_echo_activity_state(self, user_message: str) -> str:
        """Return live in-memory work state only for a direct activity question."""
        if not self._is_echo_activity_question(user_message):
            return ""
        orchestrator = getattr(self, "orchestrator", None)
        active_runs = getattr(orchestrator, "active_runs", {}) if orchestrator else {}
        active = []
        try:
            for run in active_runs.values():
                is_terminal = getattr(run, "is_terminal", None)
                if callable(is_terminal) and is_terminal():
                    continue
                task = " ".join(str(getattr(run, "original_task", "")).split())
                if task:
                    active.append(task[:180])
        except Exception:
            active = []
        if not active:
            return "No autonomous task is currently running; Echo is idle and ready to chat."
        if len(active) == 1:
            return f"One active task is running: {active[0]}"
        return f"{len(active)} active tasks are running: " + "; ".join(active[:3])

    @staticmethod
    def _is_identity_question(user_message: str) -> bool:
        """Detect direct self-identity, model-tool, and creator questions cleanly."""
        from brain.memory.unified_context import UnifiedMemoryContextBuilder
        return UnifiedMemoryContextBuilder.is_identity_question(user_message)

    @staticmethod
    def _is_live_system_or_math_question(user_message: str) -> bool:
        """Avoid injecting stale cached chat values for math or live OS queries."""
        q = str(user_message or "").lower()
        if re.search(r"\d", q) and re.search(r"[+\-*/%^=]", q):
            return True
        return bool(
            re.search(
                r"\b(?:battery|ram|memory|cpu|gpu|specs?|specifications?|storage|disk|drive|"
                r"process(?:es)?|apps?|running right now)\b",
                q,
            )
        )

    def _record_deterministic_topic(self, user_message: str, response: str, tools_used):
        """Record substantive deterministic storage inspection topics without LLM calls."""
        if not tools_used or not (set(tools_used) & {"analyze_drive_storage", "inspect_storage_category"}):
            return
        conv_state = getattr(self, "conversation_state", None)
        if not conv_state or not callable(getattr(conv_state, "_upsert_topic_stack", None)):
            return
        try:
            drive_match = re.search(r"\b([A-Z]):", str(response or ""))
            drive_label = f"{drive_match.group(1)}:" if drive_match else "C:"
            topic_name = f"{drive_label} Drive Storage"
            conv_state._upsert_topic_stack(topic_name, user_message, response, time.time())
            conv_state.state["last_action"] = str((tools_used or ["analyze_drive_storage"])[0])
            conv_state.state["last_result"] = str(response or "")[:240]
            conv_state.state["last_interaction_time"] = time.time()
            save_fn = getattr(conv_state, "_save_state", None)
            if callable(save_fn):
                save_fn()
        except Exception:
            pass

    def _try_deterministic_route(self, user_message: str, *, ephemeral: bool = False):
        """Execute deterministic local routing, persisting tool/confirmation state."""
        t_fast_start = time.perf_counter()
        fast_result = self.ai._deterministic_route(user_message)
        if not fast_result:
            return None

        pending = self.tool_executor.take_pending()
        if pending:
            # Deterministic tool routes still use the same confirmation
            # handoff as model-requested tools.
            self._pending_action = pending
        response = fast_result[0] if isinstance(fast_result, tuple) else fast_result
        tools_used = fast_result[1] if isinstance(fast_result, tuple) and len(fast_result) > 1 else []

        if (
            tools_used
            or getattr(self.ai, "online_provider_available", None) is False
            or getattr(self.ai, "force_local_mode", False)
        ):
            prefix = "Offline • " if getattr(self.ai, "online_provider_available", None) is False else ""
            if "describe_screen_locally" in set(tools_used or []):
                route_label = f"{prefix}Local • Vision"
            else:
                route_label = f"{prefix}Local • Tools" if tools_used else f"{prefix}Local • Deterministic"
            notify = getattr(self.ai, "_notify", None)
            if callable(notify):
                notify(route_label)

        t_fast_end = time.perf_counter()
        print(f"[Brain Profiling] Fast Path routed in {t_fast_end - t_fast_start:.3f}s")

        turn_records = self._get_turn_tool_results() if not ephemeral else None
        if not ephemeral:
            if tools_used and self.memory and getattr(self.memory, "events", None):
                try:
                    self.memory.events.add({"type": "tool_used", "tools": tools_used})
                except Exception:
                    pass
            save_kwargs = {
                "project": None,
                "intent": "DETERMINISTIC",
                "tool_results": turn_records,
            }
            raw_provider = getattr(getattr(self, "ai", None), "last_used_provider", None)
            if isinstance(raw_provider, str) and raw_provider.strip():
                save_kwargs["provider"] = raw_provider
            if self.memory and getattr(self.memory, "conversation", None):
                try:
                    save_res = self.memory.conversation.save(user_message, response, **save_kwargs)
                except TypeError:
                    save_kwargs.pop("provider", None)
                    save_res = self.memory.conversation.save(user_message, response, **save_kwargs)
                if isinstance(save_res, tuple) and len(save_res) == 2 and save_res[1] and getattr(self, "summarizer", None):
                    self.summarizer.summarize_session_async(save_res[1], None)
            self._record_deterministic_topic(user_message, response, tools_used)

        self._update_offered_action_from_turn(user_message, response, tools_used, turn_records)
        return response

    def _try_image_attachment_qa(self, user_message: str, *, ephemeral: bool = False):
        """Analyze attached local images/screenshots strictly on-device via Ollama Vision or local OCR fallback."""
        text = str(user_message or "")
        if "=== ATTACHMENTS ===" not in text:
            return None
        image_exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
        paths = re.findall(r"\[Attachment:[^\]]*?-\s*Path:\s*([^\]]+?)\]", text)
        image_paths = [p.strip() for p in paths if p.strip().lower().endswith(image_exts)]
        if not image_paths:
            return None

        question = text.split("=== ATTACHMENTS ===", 1)[0].strip() or "Describe this image concisely."
        from execution.screen_vision import analyze_image_locally

        replies = []
        for img_path in image_paths[:3]:
            res = analyze_image_locally(img_path, question=question)
            summary = str((res or {}).get("summary") or "").strip()
            if summary:
                replies.append(summary)
        if not replies:
            return None

        answer = "\n\n".join(replies)
        prefix = "Offline • " if getattr(self.ai, "online_provider_available", None) is False else ""
        notify = getattr(self.ai, "_notify", None)
        if callable(notify):
            notify(f"{prefix}Local • Vision")

        if not ephemeral:
            self._record_completed_turn(
                user_message,
                answer,
                active_project=None,
                intent="LOCAL_VISION",
                tools_used=["analyze_image_locally"],
                update_state=False,
                consolidate=False,
            )
        return answer

    def _try_chrome_page_qa(
        self,
        user_message: str,
        *,
        assessment,
        on_chunk=None,
        on_reset=None,
        extra_context: str = "",
        ephemeral: bool = False,
    ):
        """Fetch active Chrome page content via ToolExecutor and answer concisely or report disconnect."""
        import json

        raw_page = self.tool_executor.execute("chrome_get_active_page", {"include_content": True})
        page_data = None
        if isinstance(raw_page, str):
            try:
                parsed = json.loads(raw_page)
                if isinstance(parsed, dict) and parsed.get("success") is True:
                    page_data = parsed
            except (TypeError, ValueError):
                page_data = None

        if not page_data or not str(page_data.get("text") or "").strip():
            # Fallback to bounded local non-Echo WinRT OCR if Chrome bridge/UIA had no body text
            try:
                from execution.screen_vision import capture_active_screen_context_local
                ocr_ctx = capture_active_screen_context_local()
            except Exception:
                ocr_ctx = ""
            if ocr_ctx:
                combined_extra = f"{extra_context}\n\n{ocr_ctx}".strip() if extra_context else ocr_ctx
                return self._think_fast_conversation(
                    user_message,
                    assessment=assessment,
                    on_chunk=on_chunk,
                    on_reset=on_reset,
                    extra_context=combined_extra,
                    ephemeral=ephemeral,
                )

        if not page_data:
            prefix = "Offline • " if getattr(self.ai, "online_provider_available", None) is False else ""
            notify = getattr(self.ai, "_notify", None)
            if callable(notify):
                notify(f"{prefix}Local • Tools")
            msg = str(raw_page or "Chrome bridge isn't connected right now. Open Chrome (or reload the Echo extension in chrome://extensions) and try again.")
            if not ephemeral:
                self._record_completed_turn(
                    user_message,
                    msg,
                    active_project=None,
                    intent="DETERMINISTIC",
                    tools_used=["chrome_get_active_page"],
                    update_state=False,
                    consolidate=False,
                )
            return msg

        is_online = (
            getattr(self.ai, "online_provider_available", None) is True
            and not getattr(self.ai, "force_local_mode", False)
        )
        max_chars = 12000 if is_online else 3200
        page_text = str(page_data.get("text") or "").strip()[:max_chars]
        if not page_text:
            page_text = "(No readable body text was found on this page.)"
        chrome_ctx = (
            "=== ACTIVE CHROME PAGE ===\n"
            f"Title: {page_data.get('title') or 'Untitled'}\n"
            f"URL: {page_data.get('url') or ''}\n\n"
            f"{page_text}\n\n"
            "Use the active Chrome page content above to answer the user's request directly and concisely."
        )
        combined_extra = f"{extra_context}\n\n{chrome_ctx}".strip() if extra_context else chrome_ctx
        return self._think_fast_conversation(
            user_message,
            assessment=assessment,
            on_chunk=on_chunk,
            on_reset=on_reset,
            extra_context=combined_extra,
            ephemeral=ephemeral,
        )

    def _get_unified_context_builder(self):
        from brain.memory.unified_context import UnifiedMemoryContextBuilder
        builder = getattr(self, "unified_context", None)
        if builder is None:
            builder = UnifiedMemoryContextBuilder()
            self.unified_context = builder
        builder.memory = getattr(self, "memory", None)
        builder.conversation_state = getattr(self, "conversation_state", None)
        builder.personality = getattr(self, "personality", None)
        builder.ai = getattr(self, "ai", None)
        return builder

    def _get_memory_synthesizer(self):
        from brain.memory.memory_synthesizer import MemorySynthesizer
        synth = getattr(self, "memory_synthesizer", None)
        if synth is None:
            synth = MemorySynthesizer()
            self.memory_synthesizer = synth
        mem = getattr(self, "memory", None)
        synth.profile = getattr(mem, "profile", None) if mem else None
        synth.knowledge = getattr(mem, "knowledge", None) if mem else None
        return synth

    def _record_completed_turn(
        self,
        user_message: str,
        response: str,
        *,
        active_project: str = None,
        intent: str = None,
        tools_used=None,
        update_state: bool = True,
        consolidate: bool = True,
    ):
        """Model-agnostic persistence across ConversationMemory, KnowledgeBase, Summarizer, ConversationState, and MemorySynthesizer."""
        mem = getattr(self, "memory", None)
        if tools_used and mem and getattr(mem, "events", None):
            try:
                mem.events.add({"type": "tool_used", "tools": tools_used})
            except Exception:
                pass

        raw_provider = getattr(getattr(self, "ai", None), "last_used_provider", None)
        provider_name = raw_provider if isinstance(raw_provider, str) and raw_provider.strip() else None

        save_kwargs = {
            "project": active_project,
            "intent": intent,
            "tool_results": self._get_turn_tool_results(),
        }
        if provider_name:
            save_kwargs["provider"] = provider_name

        save_result = None
        if mem and getattr(mem, "conversation", None):
            try:
                save_result = mem.conversation.save(user_message, response, **save_kwargs)
            except TypeError:
                save_kwargs.pop("provider", None)
                save_result = mem.conversation.save(user_message, response, **save_kwargs)

        if isinstance(save_result, tuple) and len(save_result) == 2:
            _, old_session_id = save_result
            if old_session_id and getattr(self, "summarizer", None):
                try:
                    self.summarizer.summarize_session_async(old_session_id, active_project)
                except Exception:
                    pass

        if update_state and getattr(self, "conversation_state", None):
            self.conversation_state.trigger_background_update(user_message, response, active_project)

        if consolidate and mem and getattr(mem, "profile", None):
            profile_mem = mem.profile
            # Only run synthesis against real/concrete ProfileMemory implementations (skip unit-test MagicMocks)
            if isinstance(getattr(profile_mem, "file", None), str) or (
                callable(getattr(profile_mem, "get_memory_summary", None))
                and isinstance(profile_mem.get_memory_summary(), str)
            ):
                try:
                    self._get_memory_synthesizer().consolidate_turn(
                        user_message, response, project=active_project, async_mode=False
                    )
                except Exception:
                    pass

    def _learn_user_preference(self, user_message: str):
        """Extract and persist explicit user preferences/facts into ProfileMemory."""
        extractor = getattr(self, "extractor", None) or ProfileExtractor()
        learned = extractor.extract(user_message)
        if (
            isinstance(learned, tuple)
            and len(learned) >= 3
            and learned[0] == "USER_PERSISTENT"
            and learned[1]
            and learned[2]
        ):
            try:
                self.memory.profile.remember_preference(
                    learned[1], learned[2], source="explicit", confidence=1.0
                )
            except Exception:
                pass
        return learned

    _TEMPORAL_RECALL_RE = re.compile(
        r"\b(?:yesterday|earlier(?:\s+today)?|last\s+time|previously|"
        r"what\s+were\s+we\s+talking\s+about|what\s+did\s+we\s+(?:discuss|talk\s+about)|"
        r"where\s+did\s+we\s+leave\s+off|remind\s+me\s+what\s+we)\b",
        re.IGNORECASE,
    )
    _FOLLOWUP_EXPANSION_RE = re.compile(
        r"\b(?:it|that|this|they|them|those|these|more|why|continue|what\s+about|how\s+about)\b",
        re.IGNORECASE,
    )

    def _is_confirmed_online(self) -> bool:
        ai = getattr(self, "ai", None)
        if (
            getattr(ai, "force_local_mode", False) is False
            and getattr(ai, "online_provider_available", "UNSET") is None
        ):
            ensure_fn = getattr(ai, "_ensure_network_sampled", None)
            if callable(ensure_fn):
                ensure_fn()
        return (
            getattr(ai, "force_local_mode", False) is False
            and getattr(ai, "online_provider_available", None) is True
        )

    @classmethod
    def _is_temporal_recall_query(cls, user_message: str) -> bool:
        return bool(cls._TEMPORAL_RECALL_RE.search(str(user_message or "")))

    def _expand_memory_search_query(self, user_message: str, recent_chat: list) -> str:
        """Expand short/pronoun follow-ups with active topic or previous exchange context."""
        return self._get_unified_context_builder().expand_search_query(user_message, recent_chat)

    def _format_active_conversation_state(self) -> str:
        """Compact active topic/thread anchor for continuity across elliptical follow-ups."""
        return self._get_unified_context_builder().format_active_topics()["thread"]

    def _format_profile_preferences(self, query: str = "") -> str:
        """Collect saved preferences and durable profile facts for prompt injection."""
        return self._get_unified_context_builder().format_profile_and_summary(
            query, include_sensitive_personal=True
        )["preferences"]

    def _update_offered_action_from_turn(self, user_message: str, response: str, tools_used, turn_records=None):
        """Track explicit executable offers (such as deep category scans) cleanly across turns."""
        import json as _json
        tools = set(tools_used or [])

        # Check live tool result from this turn first
        if "scan_user_files_by_category" in tools and isinstance(turn_records, list):
            for rec in reversed(turn_records):
                if isinstance(rec, dict) and rec.get("operation") == "scan_user_files_by_category":
                    sdata = rec.get("structured_data") or {}
                    if isinstance(sdata, dict) and sdata.get("truncated") and not sdata.get("deep"):
                        cat = str(sdata.get("category") or "movies")
                        scope_raw = str((rec.get("arguments") or {}).get("scope") or "all")
                        self._last_offered_action = {
                            "tool": "scan_user_files_by_category",
                            "arguments": {"category": cat, "scope": scope_raw, "deep": True},
                        }
                        return

        # Check if Echo just verbally offered a deeper scan (e.g. during follow-up "what only 2?")
        low_resp = str(response or "").lower()
        if re.search(r"\b(?:deep(?:er)?\s+scan|scan\s+all\s+drives|search\s+all\s+drives|scan\s+more\s+thoroughly)\b", low_resp):
            existing = getattr(self, "_last_offered_action", None)
            if isinstance(existing, dict) and existing.get("tool") == "scan_user_files_by_category":
                return
            conv = getattr(getattr(self, "memory", None), "conversation", None)
            latest = conv.latest_tool_result(list_result=None) if conv and hasattr(conv, "latest_tool_result") else None
            if isinstance(latest, dict) and isinstance(latest.get("result"), dict):
                snap = latest["result"]
                if snap.get("operation") == "scan_user_files_by_category":
                    sdata = snap.get("structured_data") or {}
                    args = snap.get("arguments") or {}
                    cat = str(sdata.get("category") or args.get("category") or "movies")
                    scope = str(args.get("scope") or "all")
                    self._last_offered_action = {
                        "tool": "scan_user_files_by_category",
                        "arguments": {"category": cat, "scope": scope, "deep": True},
                    }
                    return
            for cat in ("movies", "videos", "music", "photos", "pdfs", "documents", "installers"):
                if cat in low_resp or cat in str(user_message or "").lower():
                    self._last_offered_action = {
                        "tool": "scan_user_files_by_category",
                        "arguments": {"category": cat, "scope": "all", "deep": True},
                    }
                    return

        self._last_offered_action = None

    def _try_affirmative_offer_route(self, user_message: str, *, ephemeral: bool = False):
        """When Echo explicitly offered a follow-up tool action (e.g., deeper scan), execute it on 'yes'/'ok'."""
        import json as _json
        offer = getattr(self, "_last_offered_action", None)

        if not offer:
            conv = getattr(getattr(self, "memory", None), "conversation", None)
            if conv and hasattr(conv, "load"):
                try:
                    history = conv.load() or []
                    last_asst = str(history[-1].get("assistant") or "").lower() if history and isinstance(history[-1], dict) else ""
                    if re.search(r"\b(?:deep(?:er)?\s+scan|scan\s+all\s+drives|search\s+all\s+drives)\b", last_asst):
                        latest = conv.latest_tool_result(list_result=None) if hasattr(conv, "latest_tool_result") else None
                        if isinstance(latest, dict) and isinstance(latest.get("result"), dict):
                            snap = latest["result"]
                            if snap.get("operation") == "scan_user_files_by_category":
                                sdata = snap.get("structured_data") or {}
                                args = snap.get("arguments") or {}
                                offer = {
                                    "tool": "scan_user_files_by_category",
                                    "arguments": {
                                        "category": str(sdata.get("category") or args.get("category") or "movies"),
                                        "scope": str(args.get("scope") or "all"),
                                        "deep": True,
                                    },
                                }
                except Exception:
                    offer = None

        if not isinstance(offer, dict) or not offer.get("tool"):
            return None

        tool_name = str(offer["tool"])
        args = dict(offer.get("arguments") or {})
        self._last_offered_action = None

        raw = self.tool_executor.execute(tool_name, args)
        pending = self.tool_executor.take_pending()
        if pending:
            self._pending_action = pending
        reply = str(raw or "")
        try:
            parsed = _json.loads(raw)
            if isinstance(parsed, dict):
                reply = parsed.get("summary") or parsed.get("message") or raw
        except (TypeError, ValueError):
            pass

        prefix = "Offline • " if getattr(self.ai, "online_provider_available", None) is False else ""
        notify = getattr(self.ai, "_notify", None)
        if callable(notify):
            notify(f"{prefix}Local • Tools")

        if not ephemeral:
            self._record_completed_turn(
                user_message,
                reply,
                active_project=None,
                intent="DETERMINISTIC",
                tools_used=[tool_name],
                update_state=False,
                consolidate=False,
            )
        return reply

    @staticmethod
    def _should_expose_pilot_tool(user_message: str) -> bool:
        """Expose run_pilot_task to the unified LLM loop ONLY for casual on-screen interaction requests."""
        raw = " ".join(str(user_message or "").strip().split())
        low = raw.lower()
        if not low or "=== attachments ===" in low:
            return False

        from brain.ai.router import (
            _is_conceptual_explanation_query,
            _is_existing_result_filter_followup,
            parse_casual_box_request,
            parse_temp_box_leader_command,
        )
        if (
            parse_casual_box_request(raw) > 0
            or parse_temp_box_leader_command(raw) is not None
            or _is_existing_result_filter_followup(raw)
        ):
            return False

        low_clean = re.sub(r"[^\w\s]", "", low).strip()
        if _is_conceptual_explanation_query(low_clean):
            return False
        if re.search(
            r"\b(?:box|boxes|boox|chatbox|echochat|echochats|brightness|volume|battery|wi-?fi|bluetooth|"
            r"movies?|pdfs?|drives?|storage|startup\s+apps|feeling\s+down|mood\s+is\s+down|server\s+go\s+down|"
            r"what\s+do\s+you\s+know|remember\s+that|favorite)\b",
            low_clean,
        ):
            return False
        if re.match(r"^(?:who|what|why|when|where|how\s+many|how\s+much|how\s+do\s+i|how\s+does|tell\s+me\s+about)\b", low_clean):
            return False

        return bool(
            re.search(
                r"\b(?:click|tap|press|type|scroll|page\s+down|page\s+up|go\s+(?:down|up|back|forward)|"
                r"move\s+(?:down|up)|new\s+tab|address\s+bar|search\s+bar|hit\s+(?:that|the|enter)|"
                r"refresh|reload|select|choose|checkbox|dropdown|button|link|menu|field|webpage|"
                r"on\s+screen|on\s+my\s+screen|on\s+this\s+page|in\s+chrome|in\s+edge|in\s+notepad|in\s+browser|pilot)\b",
                low_clean,
            )
        )

    def _select_unified_tools(self, user_message: str, assessment, *, is_standalone_greeting: bool = False, personal_query: bool = False) -> list:
        """Select a compact, safe tool subset for conversational follow-ups without bloating pure greetings."""
        from brain.cognition.intent_classifier import Intent
        if is_standalone_greeting or personal_query:
            return []
        if assessment is not None and assessment.intent == Intent.EMOTIONAL_EXPRESSION:
            return []

        from brain.memory.unified_context import UnifiedMemoryContextBuilder
        if UnifiedMemoryContextBuilder.is_identity_question(user_message):
            return []

        from brain.ai.tools import TOOL_FUNCTIONS
        from brain.ai.router import (
            _is_existing_result_filter_followup,
            is_pure_question_not_action,
            needs_active_screen_context,
        )

        if is_pure_question_not_action(user_message) or needs_active_screen_context(user_message):
            # Question-vs-Work Guard: pure questions and screen Q&A stay answer-only with zero mutating tools.
            return []

        is_filter_followup = _is_existing_result_filter_followup(user_message)
        unified_names = [
            "look_at_screen",
            "list_taskbar_apps",
            "open_taskbar_app",
            "scan_user_files_by_category",
            "search_files_anywhere",
            "browse_folder",
            "open_file",
            "open_folder",
            "open_in_explorer",
            "analyze_drive_storage",
            "inspect_storage_category",
            "chrome_list_tabs",
            "chrome_get_active_page",
            "chrome_open_tab",
            "chrome_switch_tab",
            "chrome_close_tab",
            "get_power_and_battery_settings",
            "get_display_settings",
            "get_startup_apps",
            "set_power_mode",
            "set_screen_timeout",
            "open_windows_settings",
        ]
        if self._should_expose_pilot_tool(user_message) and "run_pilot_task" in TOOL_FUNCTIONS:
            unified_names.append("run_pilot_task")
            try:
                from execution.pilot_mode import set_pilot_ai_router
                if getattr(self, "ai", None) is not None:
                    set_pilot_ai_router(self.ai)
            except Exception:
                pass
        rescan_tools = {
            "scan_user_files_by_category",
            "get_startup_apps",
            "browse_folder",
            "search_files_anywhere",
            "analyze_drive_storage",
        }
        return [
            TOOL_FUNCTIONS[n]
            for n in unified_names
            if n in TOOL_FUNCTIONS and not (is_filter_followup and n in rescan_tools)
        ]

    def _think_unified_turn(
        self,
        user_message: str,
        assessment=None,
        on_chunk=None,
        on_reset=None,
        *,
        extra_context: str = "",
        ephemeral: bool = False,
        allow_tools: bool = True,
    ):
        """Unified multi-turn ChatGPT/Gemini-style loop with chronological messages + bounded tool capability."""
        from brain.cognition.executive import ExecutiveGate
        from brain.cognition.intent_classifier import Intent, IntentAssessment
        from brain.ai.router import is_personal_or_private_query

        if assessment is None:
            assessment = IntentAssessment(Intent.GREETING, 1.0)

        t0 = time.perf_counter()
        complexity = ExecutiveGate().estimate_complexity(user_message)
        print(f"[Brain Profiling] ExecutiveGate took: {time.perf_counter() - t0:.3f}s ({complexity.value})")
        print("[Brain Profiling] Desktop and task context retrieval skipped for independent conversation.")

        self._learn_user_preference(user_message)

        from brain.cognition.personality_engine import PersonalityEngine
        personality = getattr(self, "personality", None) or PersonalityEngine(self.memory)

        normalized_message = " ".join(str(user_message).lower().split())
        is_standalone_greeting = (
            assessment.intent == Intent.GREETING
            and normalized_message in {"hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo", "good morning", "good afternoon", "good evening"}
        )

        recent_greeting_styles = []
        if assessment.intent == Intent.GREETING:
            recent_greeting_styles = personality.recent_greeting_styles()
        runtime_state = self._fast_echo_activity_state(user_message)
        guidance = personality.get_fast_guidance(
            assessment.intent,
            emotion=getattr(assessment, "emotion", "neutral"),
            recent_greeting_styles=recent_greeting_styles,
            runtime_state=runtime_state,
        )

        t_prompt_start = time.perf_counter()
        from brain.ai.router import is_personal_or_private_query, needs_active_screen_context
        personal_query = is_personal_or_private_query(
            user_message, getattr(getattr(self, "memory", None), "profile", None)
        )
        screen_ctx = ""
        if needs_active_screen_context(user_message) and "=== ACTIVE SCREEN CONTEXT" not in str(extra_context or ""):
            try:
                from execution.screen_vision import capture_active_screen_context_local
                screen_ctx = capture_active_screen_context_local()
            except Exception:
                screen_ctx = ""
        combined_extra = (
            f"{extra_context}\n\n{screen_ctx}".strip()
            if (extra_context and screen_ctx)
            else (screen_ctx or str(extra_context or "").strip())
        )
        active_tools = (
            self._select_unified_tools(
                user_message,
                assessment,
                is_standalone_greeting=is_standalone_greeting,
                personal_query=personal_query,
            )
            if allow_tools
            else []
        )

        builder = self._get_unified_context_builder()
        builder.personality = personality
        build_kwargs = dict(
            intent_label=assessment.intent.value,
            guidance=guidance,
            is_standalone_greeting=is_standalone_greeting,
            personal_query=personal_query,
            active_project=None,
            extra_context=combined_extra,
            include_tool_rules=bool(active_tools),
        )
        prompt = builder.build_prompt(user_message, **build_kwargs)
        messages = builder.build_messages(user_message, **build_kwargs)
        print(f"[Brain Profiling] Prompt construction took: {time.perf_counter() - t_prompt_start:.3f}s")

        t_llm_start = time.perf_counter()
        try:
            response, tools_used = self.ai.generate_with_tools(
                prompt,
                tools=active_tools,
                on_chunk=on_chunk,
                on_reset=on_reset,
                messages=messages,
            )
        except TypeError:
            response, tools_used = self.ai.generate_with_tools(
                prompt,
                tools=active_tools,
                on_chunk=on_chunk,
                on_reset=on_reset,
            )

        tool_ex = getattr(self, "tool_executor", None)
        pending = tool_ex.take_pending() if tool_ex and hasattr(tool_ex, "take_pending") else None
        if pending:
            self._pending_action = pending
        elif assessment.intent != Intent.GREETING and not tools_used and isinstance(response, str):
            response = clean_conversational_reply(response)

        print(f"[Brain Profiling] LLM routing and generation took: {time.perf_counter() - t_llm_start:.3f}s")

        t_persist_start = time.perf_counter()
        peek_records = None
        if tool_ex and hasattr(tool_ex, "get_turn_records"):
            try:
                peek_records = tool_ex.get_turn_records(clear=False)
            except Exception:
                peek_records = None

        if not ephemeral:
            self._record_completed_turn(
                user_message,
                response,
                active_project=None,
                intent="FAST_CONVERSATION" if assessment.intent == Intent.GREETING else assessment.intent.value,
                tools_used=tools_used,
                update_state=True,
                consolidate=not is_standalone_greeting,
            )

        self._update_offered_action_from_turn(user_message, response, tools_used, peek_records)
        print(f"[Brain Profiling] Response persistence and state enqueue took: {time.perf_counter() - t_persist_start:.3f}s")
        return response

    def _think_fast_conversation(
        self,
        user_message: str,
        assessment=None,
        on_chunk=None,
        on_reset=None,
        *,
        extra_context: str = "",
        ephemeral: bool = False,
    ):
        """Answer chat/question intents via unified multi-turn context without changing existing callers."""
        return self._think_unified_turn(
            user_message,
            assessment=assessment,
            on_chunk=on_chunk,
            on_reset=on_reset,
            extra_context=extra_context,
            ephemeral=ephemeral,
            allow_tools=False,
        )

    def think_with_ui(self, user_message: str, on_chunk=None, on_reset=None):
        """
        Wraps think() response in a structured UISpec for the frontend.
        Returns a UISpec dict. Backward compatible — think() still returns str.
        """
        from brain.presence.presentation import select_presentation
        from brain.presence.ui_spec import UISpec
        from brain.agent.models import TaskStatus

        response = self.think(user_message, on_chunk=on_chunk, on_reset=on_reset)

        # Gather orchestrator context
        orch_state = None
        active_task_count = 0
        task_summaries = []

        if self.orchestrator:
            if self.orchestrator.has_active_run():
                orch_state = self.orchestrator.active_run.status.name
            active_task_count = len([
                t for t in self.orchestrator.active_runs.values()
                if not t.is_terminal()
            ])
            task_summaries = [
                {"task": t.original_task, "status": t.status.name}
                for t in self.orchestrator.active_runs.values()
                if not t.is_terminal()
            ]

        spec = select_presentation(
            response_text=response,
            orchestrator_state=orch_state,
            pending_confirmation=self._pending_action is not None,
            active_task_count=active_task_count,
            task_summaries=task_summaries,
            is_proactive=False,
            source="brain",
        )

        return spec.to_dict()

    def handle_ui_action(self, action_id: str) -> str:
        """
        Handle a user clicking an action button in a UISpec proposal/choice.
        Routes through the existing confirmation pipeline.
        """
        if action_id == "confirm" and self._pending_action:
            task_id = self._pending_action.get("task_id")
            pending_copy = self._pending_action.copy()
            self._pending_action = None
            
            if task_id and self.orchestrator and task_id in self.orchestrator.active_runs:
                # Dispatch execution to the background thread
                return self.orchestrator.resume_and_run_pending(task_id, pending_copy)
            else:
                # Single-action fallback (execute inline, but this is less common now)
                result = self.tool_executor.run_pending(pending_copy)
                from brain.presence.ui_spec import UISpec
                return UISpec.status("Action confirmed.").to_dict()

        if action_id == "cancel":
            task_id = self._pending_action.get("task_id") if self._pending_action else None
            self._pending_action = None
            if task_id and self.orchestrator:
                return self.orchestrator.cancel(task_id)
            return "Cancelled."

        if action_id == "yes":
            # "Yes" on a suggestion — treat as confirmation
            if self._pending_action:
                task_id = self._pending_action.get("task_id")
                pending_copy = self._pending_action.copy()
                self._pending_action = None
                if task_id and self.orchestrator:
                    return self.orchestrator.resume_and_run_pending(task_id, pending_copy)
                result = self.tool_executor.run_pending(pending_copy)
                return result
            return "Got it."

        if action_id == "no":
            task_id = self._pending_action.get("task_id") if self._pending_action else None
            self._pending_action = None
            if task_id and self.orchestrator:
                return self.orchestrator.cancel(task_id)
            return "Alright, not now."

        if action_id == "retry":
            # Re-run the last failed task step if possible
            if self.orchestrator and self.orchestrator.has_active_run():
                return self.orchestrator.retry_current_step()
            return "Nothing to retry."

        return f"Unknown action: {action_id}"

    def _resume_task(self) -> str:
        if not self.orchestrator or not hasattr(self.memory, 'tasks'):
            return "Task resumption is not available."
            
        active_tasks = self.memory.tasks.load_all_active_tasks()
        interrupted_tasks = [t for t in active_tasks if getattr(t, 'interrupted', False)]
        
        if not interrupted_tasks:
            return "There are no tasks to resume."
        # Only capture basic window metadata for idle checks
        from brain.perception.context import ContextScope
        try:
            perception = self.observer.get_snapshot({ContextScope.ACTIVE_WINDOW}).to_dict()
        except Exception:
            perception = self.observer.observe()
        context = self.context_builder.build(perception)
        
        from execution.scheduler import scheduler, Priority
        
        for active_task in interrupted_tasks:
            # Mark as not interrupted anymore
            active_task.interrupted = False
            self.memory.tasks.save_task(active_task)
            
            self.memory.events.add({
                "type": "autonomous_task_resumed",
                "task": active_task.original_task
            })
            
            try:
                from brain.presence.event_bus import PresenceEventBus, PresenceEvent
                PresenceEventBus().emit(PresenceEvent(type="task_resumed", source="brain", priority=2, data={"task": active_task.original_task}))
            except Exception:
                pass
            
            # Submit to background scheduler for concurrent execution
            scheduler.submit(Priority.NORMAL, self.orchestrator.execute, active_task.original_task, context, active_task)
            
        return f"Resumed {len(interrupted_tasks)} tasks in the background."

    def check_for_unfinished_tasks(self) -> Optional[str]:
        if not hasattr(self.memory, 'tasks'):
            return None
            
        active_tasks = self.memory.tasks.load_all_active_tasks()
        if not active_tasks:
            return None
            
        from brain.agent.resumption import TaskResumptionEvaluator
        from brain.agent.models import TaskStatus
        
        evaluator = TaskResumptionEvaluator(self.ai, self.observer)
        try:
            from brain.perception.context import ContextScope
            current_context = self.observer.get_snapshot({ContextScope.ACTIVE_WINDOW}).to_dict() if self.observer else {}
        except Exception:
            current_context = self.observer.observe() if self.observer else {}
        
        resumed_tasks = []
        messages = []
        
        for active_task in active_tasks:
            if active_task.is_terminal():
                continue
                
            # Ensure it's marked interrupted
            if not active_task.interrupted:
                active_task.interrupted = True
                active_task.status = TaskStatus.INTERRUPTED
                self.memory.tasks.save_task(active_task)
                
            decision, reason = evaluator.evaluate(active_task, current_context)
            
            if decision == "abandon":
                # Clear this specific task
                active_task.status = TaskStatus.FAILED
                active_task.final_result = f"Abandoned on restart: {reason}"
                self.memory.tasks.save_task(active_task)
                continue
                
            if decision == "pause":
                active_task.status = TaskStatus.PAUSED
                self.memory.tasks.save_task(active_task)
                messages.append(f"Paused task: '{active_task.original_task}' (Reason: {reason})")
                continue
                
            steps_summary = []
            if active_task.current_plan_dict and "steps" in active_task.current_plan_dict:
                for i, step in enumerate(active_task.current_plan_dict["steps"], 1):
                    status = step.get("status", "")
                    mark = "[X]" if status == "completed" or status == "success" else "[ ]"
                    steps_summary.append(f"{mark} {step.get('description', '')}")
                    
            steps_str = "\n".join(steps_summary) if steps_summary else "No specific steps recorded."
            
            if decision == "auto_resume":
                messages.append(f"Resuming background task automatically... (Wait, Echo is prompting instead)\n\n{active_task.original_task}\n\n{steps_str}")
                self._pending_action = {"type": "resume_task"}
            else:
                messages.append(f"{reason}\n\nTask: {active_task.original_task}\n\n{steps_str}\n\nWould you like me to resume?")
                self._pending_action = {"type": "resume_task"}
                
        if not messages:
            return None
            
        return "\n\n---\n\n".join(messages)

    def check_in(self):

        now = time.time()
        
        # Process background events (task completion, etc.)
        if self._proactive_queue:
            events_to_process = self._proactive_queue.copy()
            self._proactive_queue.clear()
            
            reasons = []
            priority = "NORMAL"
            for ev in events_to_process:
                if ev.type == "task_completed":
                    reasons.append(f"Task finished successfully: {ev.data.get('task')}")
                elif ev.type == "task_failed":
                    reasons.append(f"Task failed: {ev.data.get('task')}")
                    priority = "HIGH"
                elif ev.type in ("task_blocked", "task_input_required"):
                    reasons.append(f"Task blocked waiting for user: {ev.data.get('task')}")
                    priority = "HIGH"
            
            if reasons:
                combined_reason = "; ".join(reasons)
                prompt = f"You are Echo, a desktop AI companion.\n\nThe following background events just occurred:\n{combined_reason}\n\nSay something short and natural - one or two sentences - to inform the user. Don't sound robotic."
                
                try:
                    message = self.ai.generate("chat", prompt)
                    self.last_proactive_time = now
                    
                    vscode = self.context_builder.build(self.observer.observe()).get("vscode")
                    active_project = vscode.get("project") if vscode else None
                    session_id, old_session_id = self.memory.conversation.save(
                        "[Echo spoke first, unprompted about task events]",
                        message,
                        project=active_project
                    )
                    if old_session_id:
                        self.summarizer.summarize_session_async(old_session_id, active_project)
                    return message, priority
                except Exception as e:
                    print(f"Failed to generate proactive task message: {e}")

        if now - self.last_proactive_time < self.PROACTIVE_COOLDOWN_SECONDS:
            return None
        
        # Proactive interruption budget: max 3 per hour
        if not hasattr(self, '_proactive_count_hour'):
            self._proactive_count_hour = 0
            self._proactive_hour_start = now
        if now - self._proactive_hour_start > 3600:
            self._proactive_count_hour = 0
            self._proactive_hour_start = now
        if self._proactive_count_hour >= 3:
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
        self._proactive_count_hour = getattr(self, '_proactive_count_hour', 0) + 1
        
        vscode = context.get("vscode")
        active_project = vscode.get("project") if vscode else None

        session_id, old_session_id = self.memory.conversation.save(
            "[Echo spoke first, unprompted]",
            message,
            project=active_project
        )
        
        if old_session_id:
            self.summarizer.summarize_session_async(old_session_id, active_project)

        return message, "NORMAL"
