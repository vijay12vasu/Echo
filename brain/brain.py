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
        # Memory & Cognition
        # ==========================
        self.memory = Memory()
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
        self.last_proactive_time = 0

        self._tracked_window = None
        self._window_since = time.time()

        # Holds an action awaiting the user's "yes" across one message
        # boundary - set after a tool needing confirmation gets
        # requested, cleared as soon as it's confirmed or cancelled.
        self._pending_action = None

    def _setup_event_listeners(self):
        try:
            from brain.presence.event_bus import PresenceEventBus
            bus = PresenceEventBus()
            bus.subscribe("task_completed", self._on_task_event)
            bus.subscribe("task_failed", self._on_task_event)
            bus.subscribe("task_blocked", self._on_task_event)
            bus.subscribe("task_input_required", self._on_task_event)
        except ImportError:
            pass

    def _on_task_event(self, event):
        self._proactive_queue.append(event)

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
        # Cancellation check - runs before anything else.
        # If an autonomous task is running in another thread,
        # we intercept the cancellation command here.
        # --------------------------------------------------
        if self.orchestrator and self.orchestrator.has_active_run():
            lower_msg = user_message.lower().strip()
            if lower_msg in ["stop", "cancel", "abort", "stop echo"]:
                return self.orchestrator.cancel()
            
            # Prevent accidental overlapping multi-step tasks while allowing chat
            from brain.ai.router import is_multi_step
            if is_multi_step(user_message):
                return "I am already executing a multi-step task. You can wait for it to finish, or say 'cancel' to stop it."

        # --------------------------------------------------
        # Confirmation check - runs before anything else. If a tool
        # was proposed last message and the user just said yes, run it
        # directly and skip the rest of the pipeline entirely - this
        # is a deterministic action, not something to ask the AI
        # about again. Anything other than a clear yes cancels the
        # pending action instead of leaving it hanging indefinitely.
        # --------------------------------------------------

        # Sync pending action from background threads if any exists before checking confirmation
        pending = self.tool_executor.take_pending()
        if pending:
            self._pending_action = pending

        if self._pending_action and self._is_confirmation(user_message):

            if getattr(self._pending_action, "get", lambda x: None)("type") == "resume_task":
                result = self._resume_task()
                self._pending_action = None
                return result

            task_id = self._pending_action.get("task_id")
            pending_copy = self._pending_action.copy()
            self._pending_action = None
            
            if task_id and self.orchestrator and task_id in self.orchestrator.active_runs:
                # Dispatch execution to the background thread
                result = self.orchestrator.resume_and_run_pending(task_id, pending_copy)
                from brain.presence.ui_spec import UISpec
                return UISpec.action_progress(title="Resumed", summary="Action confirmed. Background task resumed.").to_dict()
            else:
                # Single action fallback
                result = self.tool_executor.run_pending(pending_copy)

            from brain.perception.context import ContextScope
            try:
                perception = self.observer.get_snapshot({ContextScope.ACTIVE_WINDOW}).to_dict()
            except Exception:
                perception = self.observer.observe()
            context = self.context_builder.build(perception)
            vscode = context.get("vscode")
            active_project = vscode.get("project") if vscode else None

            session_id, old_session_id = self.memory.conversation.save(user_message, result, project=active_project)
            
            if old_session_id:
                self.summarizer.summarize_session_async(old_session_id, active_project)
                
            self.conversation_state.trigger_background_update(user_message, result, active_project)

            return result

        if self._pending_action:
            if getattr(self._pending_action, "get", lambda x: None)("type") == "resume_task":
                self.memory.tasks.clear_active_task()
            self._pending_action = None

        # --------------------------------------------------
        # Upfront Smart Request Classification (Fast Path)
        # --------------------------------------------------
        from brain.ai.router import is_multi_step
        
        # 1. Fast Path / Deterministic Routing
        # Bypasses all expensive screen observation and cognitive pipeline
        t_fast_start = time.perf_counter()
        fast_result = self.ai._deterministic_route(user_message)
        if fast_result:
            response = fast_result[0] if isinstance(fast_result, tuple) else fast_result
            tools_used = fast_result[1] if isinstance(fast_result, tuple) and len(fast_result) > 1 else []
            
            t_fast_end = time.perf_counter()
            print(f"[Brain Profiling] Fast Path routed in {t_fast_end - t_fast_start:.3f}s")
            
            # We don't have full context, so pass None for project
            session_id, old_session_id = self.memory.conversation.save(user_message, response, project=None)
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

        # --------------------------------------------------
        # Early Failure-State Conversational Fallback
        # --------------------------------------------------
        if self.ai.is_failing():
            # If providers are down, try to answer conversationally using local context immediately
            # bypasses screen capture and heavy processing
            fallback_msg = self.ai._get_failure_message(user_message)
            
            # The fallback always returns something, but if it returns the generic "brain's being stupid"
            # array elements, it means it didn't match a specific intent. We still return it early.
            return fallback_msg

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
            scope, key, value = learned
            if scope == "CURRENT_PROJECT" and active_project:
                # Store in project specific memory
                self.memory.projects.remember(active_project, key=key, value=value)
            else:
                self.memory.profile.remember(key, value)

        # --------------------------------------------------
        # Load Memory & Analyze Context
        # --------------------------------------------------

        profile = self.memory.profile_data()
        vscode = context.get("vscode")
        active_project = None

        if vscode:
            active_project = vscode.get("project")
            self.memory.projects.remember(active_project)

        recent_events = self.memory.recent_events()
        
        # Phase C/UX Fix: Track Latency
        t_start = time.perf_counter()
        
        # New Context Analyzer integration
        analysis = self.context_analyzer.analyze(user_message, current_project=active_project, context=context)
        history_context = analysis["history_context"]
        state_context = analysis.get("state_context", "")
        situational_context = analysis.get("situational_context", "")
        
        personality_guidance = self.personality.get_guidance(user_message, analysis)
        
        t_context = time.perf_counter()
        print(f"[Brain Profiling] Context Analyzer took: {t_context - t_start:.3f}s")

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

        prompt = "\n".join(prompt_parts)

        # --------------------------------------------------
        # AI & Autonomous Routing (Executive Gate)
        # --------------------------------------------------

        from brain.cognition.executive import ExecutiveGate, TaskComplexity
        executive = ExecutiveGate()
        complexity = executive.estimate_complexity(user_message)
        
        # Emit presence event: we are now processing
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            _bus = PresenceEventBus()
        except Exception:
            _bus = None
        
        if self.orchestrator and complexity in [TaskComplexity.SHORT_WORKFLOW, TaskComplexity.COMPLEX_TASK]:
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
            return UISpec.action_progress(title="Started", summary="I have started working on this task in the background.").to_dict()
        else:
            # Normal conversational/RAG path or SINGLE_ACTION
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
                tools=active_tools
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
            project=active_project
        )
        
        if old_session_id:
            self.summarizer.summarize_session_async(old_session_id, active_project)
            
        self.conversation_state.trigger_background_update(user_message, response, active_project)

        return response

    def think_with_ui(self, user_message: str):
        """
        Wraps think() response in a structured UISpec for the frontend.
        Returns a UISpec dict. Backward compatible — think() still returns str.
        """
        from brain.presence.presentation import select_presentation
        from brain.presence.ui_spec import UISpec
        from brain.agent.models import TaskStatus

        response = self.think(user_message)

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
            self._pending_action = None
            return "Cancelled."

        if action_id == "yes":
            # "Yes" on a suggestion — treat as confirmation
            if self._pending_action:
                task_id = self._pending_action.get("task_id")
                result = self.tool_executor.run_pending(self._pending_action)
                self._pending_action = None
                if task_id and self.orchestrator and task_id in self.orchestrator.active_runs:
                    self.orchestrator.resume_task_with_result(task_id, result)
                    return "Action confirmed. Resuming background task."
                return result
            return "Got it."

        if action_id == "no":
            self._pending_action = None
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