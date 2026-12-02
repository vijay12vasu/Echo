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


class Brain:

    PROACTIVE_COOLDOWN_SECONDS = 600

    def __init__(self, presence_engine=None):
        self.running = True

        # Start Chrome IPC Server
        from brain.chrome.ipc_server import ChromeIPCServer
        import threading
        self.chrome_ipc = ChromeIPCServer()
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

    def think(self, user_message, on_chunk=None, on_reset=None):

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
        if re.match(r"^(?:open|show)\s+(?:it|that|this|the file)\b", str(user_message).strip().lower()):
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

        learned = extractor.extract(user_message)
        if learned and learned[0] == "USER_PERSISTENT":
            self.memory.profile.remember_preference(learned[1], learned[2], source="explicit", confidence=1.0)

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
                self._pending_action = None
                if task_id and self.orchestrator:
                    return self.orchestrator.cancel(task_id)
                # A pending single action is rejected by dropping its staged
                # confirmation; ToolExecutor never receives an execution call.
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
            if assessment.reason == "no pending confirmation":
                return "What were you answering yes to? There isn't a pending confirmation."
            if assessment.reason == "no unambiguous recent file result":
                return "Which file would you like me to open?"
            if assessment.reason == "ambiguous recent file results":
                return "Which file do you mean? I found more than one recent file."
            # A correction to this turn stays ephemeral and forces a fresh,
            # conversational interpretation; it never becomes authorization.
            return self._think_fast_conversation(user_message, assessment=assessment, on_chunk=on_chunk, on_reset=on_reset)

        from brain.ai.router import requires_internet
        internet_request = requires_internet(user_message)
        if assessment.intent in {
            Intent.GREETING, Intent.CASUAL_CONVERSATION,
            Intent.EMOTIONAL_EXPRESSION, Intent.GENERAL_QUESTION,
            Intent.REQUEST_FOR_ADVICE,
        } and not internet_request:
            return self._think_fast_conversation(user_message, assessment=assessment, on_chunk=on_chunk, on_reset=on_reset)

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

        proactive_history = self._answer_proactive_history(user_message)
        if proactive_history is not None:
            return proactive_history

        # --------------------------------------------------
        # Upfront Smart Request Classification (Fast Path)
        # --------------------------------------------------
        from brain.ai.router import is_multi_step, requires_internet

        if requires_internet(user_message) and getattr(self.ai, "online_provider_available", None) is False:
            self.ai._notify("Offline • Internet required")
            return "This request needs an internet connection, but this device is offline. I haven't searched or opened any online service."
        
        # 1. Fast Path / Deterministic Routing
        # Bypasses all expensive screen observation and cognitive pipeline
        t_fast_start = time.perf_counter()
        fast_result = self.ai._deterministic_route(user_message)
        if fast_result:
            pending = self.tool_executor.take_pending()
            if pending:
                # Deterministic tool routes still use the same confirmation
                # handoff as model-requested tools.
                self._pending_action = pending
            response = fast_result[0] if isinstance(fast_result, tuple) else fast_result
            tools_used = fast_result[1] if isinstance(fast_result, tuple) and len(fast_result) > 1 else []
            
            t_fast_end = time.perf_counter()
            print(f"[Brain Profiling] Fast Path routed in {t_fast_end - t_fast_start:.3f}s")
            
            # We don't have full context, so pass None for project
            session_id, old_session_id = self.memory.conversation.save(
                user_message, response, project=None, intent="DETERMINISTIC",
                tool_results=self._get_turn_tool_results()
            )
            if old_session_id:
                self.summarizer.summarize_session_async(old_session_id, None)
            self.conversation_state.trigger_background_update(user_message, response, None)
            
            if tools_used:
                self.memory.events.add({"type": "tool_used", "tools": tools_used})
                
            return response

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
        # Dynamic Prompt Construction (Context Budgeting)
        # --------------------------------------------------
        intent = analysis.get("intent", "CONVERSATIONAL")
        
        prompt_parts = [
            "You are Echo, an intelligent desktop AI assistant.",
            f"\n=== USER MESSAGE ===\n{user_message}"
        ]

        if profile:
            prompt_parts.append(f"\n=== USER PROFILE ===\n{profile}")

        # Situational context built by analyzer is highly relevant
        prompt_parts.append(f"\n=== SITUATION ===\n{situational_context}")

        if intent != "INDEPENDENT_REQUEST":
            prompt_parts.append(f"\n=== CONVERSATION HISTORY ===\n{history_context}")
            if state_context:
                prompt_parts.append(f"\n=== CONVERSATION STATE ===\n{state_context}")
            if analysis.get("result_context"):
                prompt_parts.append(f"\n=== RELEVANT PREVIOUS RESULT ===\n{analysis['result_context']}")

        # Environmental/Internal context (Only inject if deeply relevant to prevent prompt pollution)
        env_queries = ["what am i doing", "what is on my screen", "system", "battery", "clipboard", "window"]
        if intent == "MEMORY_REFERENCE" or any(q in user_message.lower() for q in env_queries):
            prompt_parts.append(f"\n=== SYSTEM CONTEXT ===\n{context_summary}")
            prompt_parts.append(f"\n=== RECENT EVENTS ===\n{recent_events}")
            prompt_parts.append(f"\n=== INTERNAL SIGNALS ===\nAttention: {attention}\nGoal: {goal}")

        prompt_parts.append(f"\n{personality_guidance}")
        
        prompt_parts.append("\n- Use the profile and context only when actually useful; don't force them into every reply.")
        prompt_parts.append("- If a tool's result says it requires confirmation, ask the user to confirm - do NOT say it's already done.")
        prompt_parts.append("- Never invent information.")
        from config.settings import CONCISE_RESPONSES
        if CONCISE_RESPONSES and not is_detailed_request(user_message):
            prompt_parts.append("- Keep ordinary conversational answers direct, natural, and concise (typically 2-3 sentences unless more detail is required).")
        elif is_detailed_request(user_message):
            prompt_parts.append("- The user requested a detailed explanation. Provide a thorough, comprehensive, step-by-step answer.")

        prompt = "\n".join(prompt_parts)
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
            
        session_id, old_session_id = self.memory.conversation.save(
            user_message,
            response,
            project=active_project,
            intent=intent,
            tool_results=self._get_turn_tool_results()
        )
        
        if old_session_id:
            self.summarizer.summarize_session_async(old_session_id, active_project)
            
        self.conversation_state.trigger_background_update(user_message, response, active_project)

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

    def _think_fast_conversation(self, user_message: str, assessment=None, on_chunk=None, on_reset=None):
        """Answer chat/question intents without observing or injecting stale task context."""
        from brain.cognition.executive import ExecutiveGate
        from brain.cognition.intent_classifier import Intent, IntentAssessment

        if assessment is None:
            assessment = IntentAssessment(Intent.GREETING, 1.0)

        t0 = time.perf_counter()
        complexity = ExecutiveGate().estimate_complexity(user_message)
        t_executive = time.perf_counter()
        print(f"[Brain Profiling] ExecutiveGate took: {t_executive - t0:.3f}s ({complexity.value})")
        print("[Brain Profiling] Desktop and task context retrieval skipped for independent conversation.")

        from brain.cognition.personality_engine import PersonalityEngine
        personality = getattr(self, "personality", None) or PersonalityEngine(self.memory)

        preferences = []
        recent_chat = []
        try:
            preferences = self.memory.profile.preferences()
        except Exception:
            pass

        normalized_message = " ".join(str(user_message).lower().split())
        is_standalone_greeting = (
            assessment.intent == Intent.GREETING
            and normalized_message in {"hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo", "good morning", "good afternoon", "good evening"}
        )
        if not is_standalone_greeting:
            try:
                allowed = {"CASUAL_CONVERSATION", "EMOTIONAL_EXPRESSION", "REQUEST_FOR_ADVICE", "GREETING", "FAST_CONVERSATION", "GENERAL_QUESTION", "CLARIFICATION", "DETERMINISTIC"}
                exchanges = self.memory.conversation.load()
                if isinstance(exchanges, list) and exchanges:
                    current_session = exchanges[-1].get("session_id")
                    session_exchanges = []
                    for item in exchanges[-30:]:
                        if current_session and item.get("session_id") != current_session:
                            continue
                        if str(item.get("intent", "")) in allowed or not item.get("intent"):
                            session_exchanges.append(item)
                    recent_chat = session_exchanges[-6:]
            except Exception:
                recent_chat = []

        retrieved_history = []
        if not is_standalone_greeting:
            kb = getattr(self.memory, "knowledge", None)
            search_fn = getattr(kb, "search_conversations", None)
            if callable(search_fn):
                try:
                    kb_results = search_fn(user_message, limit=3)
                    if isinstance(kb_results, list):
                        recent_user_texts = {str(item.get("user", "")).strip().lower() for item in recent_chat}
                        for res in kb_results:
                            if not isinstance(res, dict):
                                continue
                            u_msg = str(res.get("user_msg", "")).strip()
                            if u_msg.lower() in recent_user_texts:
                                continue
                            conf = str(res.get("confidence", "low")).lower()
                            score = float(res.get("score", 0.0))
                            if conf in ("high", "medium") or score >= 0.35:
                                if res.get("type") == "summary":
                                    retrieved_history.append(f"Summary: {res.get('summary_text', '')}")
                                else:
                                    retrieved_history.append(f"User: {u_msg}\nEcho: {res.get('ai_reply', '')}")
                except Exception:
                    retrieved_history = []

        preference_text = "\n".join(
            f"- {item['key']}: {item['value']}" for item in preferences
            if isinstance(item, dict) and item.get("source") == "explicit"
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
        prompt = (
            f"=== ECHO PERSONALITY ===\n{guidance}\n"
            "=== USER MESSAGE ===\n"
            f"{user_message}\n"
            f"=== INTENT ===\n{assessment.intent.value}\n"
            "=== RESPONSE GUIDANCE ===\nFollow the active Echo personality above while answering the current message."
        )
        if preference_text:
            prompt += f"\n=== EXPLICIT USER PREFERENCES ===\n{preference_text}"
        if recent_chat:
            exchanges = "\n".join(
                f"User: {str(item.get('user', ''))[:300]}\nEcho: {str(item.get('assistant', ''))[:500]}"
                for item in recent_chat
            )
            prompt += f"\n=== RELEVANT RECENT CHAT ===\n{exchanges}"
        if retrieved_history:
            past_str = "\n".join(retrieved_history)
            prompt += f"\n=== RELEVANT PAST CONVERSATIONS (RETRIEVED) ===\n{past_str}"
        prompt += (
            "\n- Maintain natural conversational continuity using the supplied recent chat and retrieved memories."
            "\n- NEVER invent, fabricate, or assume facts about the user or past conversations that are not present in the provided context or chat history. If asked about something previously discussed and it is not in the context, honestly state that you don't recall or haven't discussed it yet."
            "\n- Do NOT announce or expose internal memory retrieval mechanisms (never say 'According to my database' or 'My memory retrieved')."
        )
        from config.settings import CONCISE_RESPONSES
        if CONCISE_RESPONSES and not is_detailed_request(user_message):
            prompt += (
                "\n- Keep ordinary conversational answers direct, natural, and concise (typically 2-3 sentences unless more detail is required)."
            )
        elif is_detailed_request(user_message):
            prompt += (
                "\n- The user requested a detailed explanation. Provide a thorough, comprehensive, step-by-step answer."
            )
        t_prompt_end = time.perf_counter()
        print(f"[Brain Profiling] Prompt construction took: {t_prompt_end - t_prompt_start:.3f}s")

        t_llm_start = time.perf_counter()
        response, tools_used = self.ai.generate_with_tools(prompt, tools=[], on_chunk=on_chunk, on_reset=on_reset)
        t_llm_end = time.perf_counter()
        print(f"[Brain Profiling] LLM routing and generation took: {t_llm_end - t_llm_start:.3f}s")

        t_persist_start = time.perf_counter()
        if tools_used:
            self.memory.events.add({"type": "tool_used", "tools": tools_used})
        self.memory.conversation.save(
            user_message, response, project=None,
            intent="FAST_CONVERSATION" if assessment.intent == Intent.GREETING else assessment.intent.value,
            tool_results=self._get_turn_tool_results()
        )
        self.conversation_state.trigger_background_update(user_message, response, None)
        print(f"[Brain Profiling] Response persistence and state enqueue took: {time.perf_counter() - t_persist_start:.3f}s")
        return response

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
