"""
Agent Orchestrator — coordination layer above existing Planner + Executor.

This module does NOT duplicate the Planner, Executor, ToolExecutor,
AIRouter, Permissions, or Vision systems.  It *wraps* them with:

  * an explicit AgentRun state machine
  * hard limits (max steps, timeout, max recoveries)
  * action history recording
  * recovery / re-planning logic
  * cancellation support

Simple requests bypass the orchestrator entirely.
"""

import time
import threading
from typing import Optional

from .models import TaskState, TaskStatus, ActionRecord, FailureCategory
from .recovery import RecoveryAnalyzer

from brain.planner.models import Plan, PlanStep, StepStatus, ExecutionState
from config.settings import (
    AGENT_MAX_STEPS,
    AGENT_TIMEOUT_SECONDS,
    AGENT_MAX_RECOVERY_ATTEMPTS,
)


class AgentOrchestrator:
    """
    Coordinates existing Planner → Executor with bounded autonomy.

    Usage (inside Brain):
        orchestrator = AgentOrchestrator(planner, executor, ai_router, observer)
        result = orchestrator.execute(user_message, context)
    """

    def __init__(self, planner, executor, ai_router, observer, memory=None):
        # Reuse existing systems — never create duplicates
        self.planner = planner
        self.executor = executor
        self.ai = ai_router
        self.observer = observer
        self.memory = memory
        self.recovery = RecoveryAnalyzer()
        
        from brain.agent.forensics import FailureForensics
        self.forensics = FailureForensics(self.memory)

        # Active runs dictionary mapped by task_id
        self.active_runs: dict[str, TaskState] = {}
        self._run_state_lock = threading.RLock()
        self._terminal_event_lock = threading.RLock()
        self._terminal_events_emitted: set[str] = set()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def execute(self, task: str, context: dict = None, resume_task: Optional[TaskState] = None, complexity = None) -> str:
        """
        Run a multi-step task through the full orchestrated loop.
        If resume_task is provided, resumes from that state instead of creating a new one.

        Returns a user-facing result string.
        """
        from brain.cognition.executive import TaskComplexity
        is_short = (complexity == TaskComplexity.SHORT_WORKFLOW)
        if resume_task:
            run = resume_task
            with self._run_state_lock:
                if run.cancellation_requested or run.status == TaskStatus.CANCELLED:
                    return run.final_result or "Task cancelled by user."
                self.active_runs[run.task_id] = run
                run.status = TaskStatus.ANALYZING
            self.ai._notify("Resuming interrupted task...")
            
            # Restore plan if it exists
            if run.current_plan_dict:
                from brain.planner.models import Plan, PlanStep, StepStatus, ExecutionState
                try:
                    plan = Plan(goal=run.current_plan_dict.get('goal', run.original_task))
                    plan.state = ExecutionState(run.current_plan_dict.get('state', 'observing'))
                    plan.cancelled = run.current_plan_dict.get('cancelled', False)
                    for step_dict in run.current_plan_dict.get('steps', []):
                        step = PlanStep(**{k:v for k,v in step_dict.items() if k != '_ui_status'})
                        if type(step.status) is str:
                            step.status = StepStatus(step.status)
                        plan.steps.append(step)
                except Exception:
                    # Inject task history into context before replanning
                    if context is None: context = {}
                    context['failed_attempts'] = run.failures
                    plan = self.planner.create_plan(run.original_task, context)
            else:
                if context is None: context = {}
                context['failed_attempts'] = run.failures
                plan = self.planner.create_plan(run.original_task, context)
        else:
            max_steps = 3 if is_short else AGENT_MAX_STEPS
            
            run = TaskState(
                original_task=task,
                max_steps=max_steps,
                timeout_seconds=AGENT_TIMEOUT_SECONDS,
                max_recovery_attempts=1 if is_short else AGENT_MAX_RECOVERY_ATTEMPTS,
            )
            self.active_runs[run.task_id] = run
            run.status = TaskStatus.ANALYZING
            self.ai._notify("Analyzing task...", run_id=run.run_id)
            self._emit_progress(run, None, "task_started")

            # ---- PLAN ----
            run.status = TaskStatus.PLANNING
            self.ai._notify("Planning steps...", run_id=run.run_id)
            try:
                plan = self.planner.create_plan(task, context)
            except Exception as e:
                run.status = TaskStatus.FAILED
                run.final_result = f"Error during planning: {e}"
                self._emit_terminal_progress(run, None)
                self._checkpoint(run, None, context)
                if run.task_id in self.active_runs:
                    del self.active_runs[run.task_id]
                return run.final_result
                
            if run.cancellation_requested: return run.final_result

            if not plan.steps:
                run.status = TaskStatus.FAILED
                run.final_result = "Could not generate a plan for this task."
                self._emit_terminal_progress(run, None)
                
                self._checkpoint(run, plan, context)
                if run.task_id in self.active_runs:
                    del self.active_runs[run.task_id]
                return run.final_result

            run.total_steps = len(plan.steps)

            # Record planning action
            run.record_action(ActionRecord(
                step_index=0,
                action="plan_created",
                args_summary=f"{len(plan.steps)} steps",
                start_time=time.monotonic(),
                duration=0,
                result=f"Plan: {', '.join(s.description for s in plan.steps)}",
            ))
            
        self._checkpoint(run, plan, context)

        # ---- STEP LOOP ----
        result = self._execute_plan(run, plan, context)

        if run.is_terminal():
            self._emit_terminal_progress(run, plan)

        if run.task_id in self.active_runs and run.is_terminal():
            del self.active_runs[run.task_id]
        return result

    def pause(self, task_id: Optional[str] = None) -> str:
        """Attempt to pause active tasks."""
        if not self.active_runs:
            return "No active tasks."
        runs = [self.active_runs[task_id]] if task_id and task_id in self.active_runs else list(self.active_runs.values())
        for run in runs:
            if run.status in (TaskStatus.EXECUTING, TaskStatus.WORKING):
                run.status = TaskStatus.PAUSED
                self._emit_progress(run, None, "task_paused")
        return "Task paused."

    def resume(self, task_id: Optional[str] = None) -> str:
        """Attempt to resume paused tasks."""
        if not self.active_runs:
            return "No active tasks."
        runs = [self.active_runs[task_id]] if task_id and task_id in self.active_runs else list(self.active_runs.values())
        for run in runs:
            if run.status == TaskStatus.PAUSED:
                run.status = TaskStatus.EXECUTING
                self._emit_progress(run, None, "task_resumed")
                
                # Resubmit to the background scheduler to spin up a new execution thread
                from execution.scheduler import scheduler, Priority
                # We do not have direct access to 'self.ai' or 'execute' without parameters,
                # but we can call execute with the resume_task parameter.
                scheduler.submit(Priority.NORMAL, self.execute, run.original_task, run.current_task_context, run)
                
        return "Task resumed."
        
    def resume_and_run_pending(self, task_id: str, pending_action: dict) -> str:
        """Claim the waiting task, execute its held action once, then continue that run."""
        with self._run_state_lock:
            run = self.active_runs.get(task_id)
            if run is None:
                return "Task not found."
            if run.status != TaskStatus.WAITING_CONFIRMATION:
                return f"Task is not waiting for confirmation (status: {run.status.value})."
            if pending_action.get("task_id") != task_id:
                return "The confirmation does not match this task."

            try:
                plan = self._restore_confirmation_plan(run)
            except Exception as exc:
                return self._fail_confirmation_resume(run, None, f"Could not restore the waiting step: {exc}")

            action_name = pending_action.get("name")
            action_args = dict(pending_action.get("arguments") or {})
            action_args.pop("bypass_confirmation", None)
            def _same_arguments(step):
                step_args = dict(step.arguments or {})
                step_args.pop("bypass_confirmation", None)
                return step_args == action_args
            blocked_step = next((
                step for step in plan.steps
                if step.status == StepStatus.PENDING
                and step.tool_name == action_name
                and _same_arguments(step)
            ), None)
            if blocked_step is None:
                return self._fail_confirmation_resume(
                    run, plan, "The confirmed action no longer matches a pending task step."
                )

            step_index = plan.steps.index(blocked_step) + 1
            run.status = TaskStatus.EXECUTING
            blocked_step.status = StepStatus.RUNNING
            blocked_step._ui_status = "active"
            plan.state = ExecutionState.OBSERVING
            self._checkpoint(run, plan, run.current_task_context)
            self._emit_progress(run, plan, "task_confirmation_received")
            self._emit_progress(run, plan, "action_started")

        def background_resume():
            try:
                with self._run_state_lock:
                    if run.cancellation_requested or run.status == TaskStatus.CANCELLED:
                        return
                    # Serialize the safe-boundary check with cancel(): once
                    # the held action starts, cancellation waits for it to
                    # finish and prevents every subsequent plan step.
                    action_result = self.executor.tool_executor.run_pending_action(pending_action)
                result = str(action_result.result or "")

                with self._run_state_lock:
                    if run.cancellation_requested or run.status == TaskStatus.CANCELLED:
                        self._checkpoint(run, plan, run.current_task_context)
                        return
                    if action_result.success:
                        blocked_step.status = StepStatus.SUCCESS
                        blocked_step._ui_status = "completed"
                        blocked_step.result = result
                        run.record_action(ActionRecord(
                            step_index=step_index,
                            action=blocked_step.tool_name or "none",
                            args_summary=self._safe_args(blocked_step.arguments),
                            start_time=time.monotonic(),
                            result=result[:200],
                            verification_result="Confirmed tool operation completed successfully.",
                        ))
                        self._checkpoint(run, plan, run.current_task_context)
                        self._emit_progress(run, plan, "action_completed")
                    else:
                        self._fail_confirmation_resume(
                            run, plan, action_result.error or result or "The confirmed action failed.",
                            step=blocked_step, step_index=step_index,
                        )
                        return

                # Continue the same TaskState and restored plan after the blocked step.
                self.execute(run.original_task, run.current_task_context, run)
            except Exception as exc:
                with self._run_state_lock:
                    if run.status != TaskStatus.CANCELLED:
                        self._fail_confirmation_resume(
                            run, plan, f"Resumed execution failed: {exc}",
                            step=blocked_step, step_index=step_index,
                        )

        try:
            from execution.scheduler import scheduler, Priority
            scheduler.submit(Priority.NORMAL, background_resume)
        except Exception as exc:
            with self._run_state_lock:
                return self._fail_confirmation_resume(
                    run, plan, f"Could not schedule the confirmed task: {exc}",
                    step=blocked_step, step_index=step_index,
                )
        return f"✅ Confirmation received. Resuming task {task_id} at Step {step_index}/{run.total_steps}."

    def _restore_confirmation_plan(self, run: TaskState) -> Plan:
        if not run.current_plan_dict:
            raise ValueError("the saved task has no plan")
        plan_data = run.current_plan_dict
        plan = Plan(goal=plan_data.get("goal", run.original_task))
        state = plan_data.get("state", ExecutionState.OBSERVING.value)
        try:
            plan.state = ExecutionState(state)
        except ValueError:
            plan.state = ExecutionState.OBSERVING
        plan.cancelled = bool(plan_data.get("cancelled", False))
        for step_data in plan_data.get("steps", []):
            clean = {key: value for key, value in step_data.items() if key != "_ui_status"}
            if isinstance(clean.get("status"), str):
                clean["status"] = StepStatus(clean["status"])
            step = PlanStep(**clean)
            step._ui_status = step_data.get("_ui_status") or (
                "completed" if step.status in (StepStatus.SUCCESS, StepStatus.COMPLETED, StepStatus.SKIPPED)
                else "pending"
            )
            plan.steps.append(step)
        return plan

    def _fail_confirmation_resume(self, run, plan, reason, step=None, step_index=None):
        run.status = TaskStatus.FAILED
        step = step or next((item for item in (plan.steps if plan else []) if item.status == StepStatus.RUNNING), None)
        step_index = step_index or (plan.steps.index(step) + 1 if step and plan else run.current_step or 1)
        if step:
            step.status = StepStatus.FAILED
            step._ui_status = "failed"
            step.result = str(reason)
        run.final_result = f"Task failed at Step {step_index}/{run.total_steps}: {reason}"
        run.record_action(ActionRecord(
            step_index=step_index,
            action=(step.tool_name if step else "confirmed_action") or "confirmed_action",
            result=str(reason)[:200],
            failure=str(reason),
        ))
        self._checkpoint(run, plan, run.current_task_context)
        self._emit_terminal_progress(run, plan)
        self.active_runs.pop(run.task_id, None)
        return run.final_result

    def cancel(self, task_id: Optional[str] = None) -> str:
        """Safely cancel the active runs. If task_id is None, cancels all active runs."""
        with self._run_state_lock:
            if not self.active_runs:
                return "No active agent task to cancel."

            if task_id and task_id in self.active_runs:
                runs_to_cancel = [self.active_runs[task_id]]
            else:
                runs_to_cancel = list(self.active_runs.values())

            results = []
            for run in runs_to_cancel:
                if run.is_terminal():
                    continue
                run.cancellation_requested = True
                run.status = TaskStatus.CANCELLED
                run.final_result = "Task cancelled by user."
                results.append(f"Agent task '{run.original_task}' cancelled.\n{run.summary()}")
                self._emit_terminal_progress(run, None)
                self._checkpoint(run, None, None)
                self.active_runs.pop(run.task_id, None)
                
        try:
            from execution.terminal import cancel_all_processes
            for run in runs_to_cancel:
                cancel_all_processes(run.task_id)
        except Exception as e:
            print(f"Failed to cancel active subprocesses: {e}")
                
        return "\n\n".join(results)

    def has_active_run(self) -> bool:
        # cleanup terminals first just in case
        for tid in list(self.active_runs.keys()):
            if self.active_runs[tid].is_terminal():
                del self.active_runs[tid]
        return len(self.active_runs) > 0

    # ------------------------------------------------------------------
    # Internal: Checkpointing
    # ------------------------------------------------------------------
    
    def _checkpoint(self, run: TaskState, plan: Optional[Plan], context: Optional[dict]):
        if plan:
            from dataclasses import asdict
            # Serialize plan carefully
            try:
                steps_dict = []
                for s in plan.steps:
                    d = asdict(s)
                    d['status'] = s.status.value if hasattr(s.status, 'value') else str(s.status)
                    steps_dict.append(d)
                
                run.current_plan_dict = {
                    'goal': plan.goal,
                    'cancelled': plan.cancelled,
                    'state': plan.state.value if hasattr(plan.state, 'value') else str(plan.state),
                    'steps': steps_dict
                }
            except Exception as e:
                pass # Safe fallback
        if context:
            safe_context = {k: v for k, v in context.items() if k != 'screenshot'}
            run.current_task_context = safe_context
            
        if hasattr(self.memory, 'tasks'):
            self.memory.tasks.save_task(run)

    # ------------------------------------------------------------------
    # Internal: plan execution loop
    # ------------------------------------------------------------------

    def _execute_plan(self, run: TaskState, plan: Plan, context: dict) -> str:
        """Walk through plan steps with observe/verify/recover."""

        while True:
            # ---- guard rails ----
            if run.interrupted or run.status == TaskStatus.PAUSED:
                run.status = TaskStatus.PAUSED
                self._checkpoint(run, plan, context)
                return "Task paused."
                
            if run.cancellation_requested:
                run.status = TaskStatus.CANCELLED
                run.final_result = "Task cancelled by user."
                self._checkpoint(run, plan, context)
                return run.final_result

            if run.is_timed_out():
                run.status = TaskStatus.TIMED_OUT
                run.final_result = (
                    f"Task timed out after {run.elapsed():.0f}s "
                    f"(limit: {run.timeout_seconds:.0f}s)."
                )
                self._checkpoint(run, plan, context)
                return run.final_result

            if run.is_step_limit_reached():
                run.status = TaskStatus.FAILED
                run.final_result = (
                    f"Maximum step limit reached ({run.max_steps}). "
                    "Task stopped for safety."
                )
                self._checkpoint(run, plan, context)
                return run.final_result

            # ---- find next pending step ----
            # First, update steps whose dependencies have failed
            for s in plan.steps:
                if s.status == StepStatus.PENDING and getattr(s, 'dependencies', None):
                    for dep_id in s.dependencies:
                        dep_step = next((x for x in plan.steps if getattr(x, 'step_id', None) == dep_id), None)
                        if dep_step and dep_step.status in [StepStatus.FAILED, StepStatus.VERIFICATION_FAILED, StepStatus.CANCELLED]:
                            s.status = StepStatus.CANCELLED
                            s.result = f"Cancelled due to failed dependency: {dep_id}"
                            s._ui_status = "failed"

            pending = None
            for s in plan.steps:
                if s.status == StepStatus.PENDING:
                    all_deps_satisfied = True
                    if getattr(s, 'dependencies', None):
                        for dep_id in s.dependencies:
                            dep_step = next((x for x in plan.steps if getattr(x, 'step_id', None) == dep_id), None)
                            if dep_step and dep_step.status not in [StepStatus.SUCCESS, StepStatus.SKIPPED, StepStatus.COMPLETED]:
                                all_deps_satisfied = False
                                break
                    if all_deps_satisfied:
                        pending = s
                        break

            if not pending:
                # Check if there are still pending steps (deadlock)
                if any(s.status == StepStatus.PENDING for s in plan.steps):
                    run.status = TaskStatus.FAILED
                    run.final_result = "Plan execution deadlocked due to circular or unsatisfied dependencies."
                    self._checkpoint(run, plan, context)
                    return run.final_result

                # All steps completed or cancelled
                run.status = TaskStatus.COMPLETED
                run.final_result = self._summarize(run, plan)
                self._emit_terminal_progress(run, plan)
                self._checkpoint(run, plan, context)
                return run.final_result

            step_idx = plan.steps.index(pending) + 1
            run.current_step += 1
            run.status = TaskStatus.EXECUTING
            
            # Dynamic Island Contextual Status
            tool = pending.tool_name or ""
            status_text = f"Working on step {step_idx}..."
            if tool in ["open_url", "click_web_element", "type_into_web_element", "read_webpage"]:
                status_text = "Inspecting browser"
            elif tool in ["click_ui_element", "type_into_ui_element", "inspect_active_window_ui"]:
                status_text = "Checking active window"
            elif tool in ["execute_command", "run_script"]:
                status_text = "Running command"
            elif tool in ["read_file", "write_file", "move_file"]:
                status_text = "Managing files"
                
            self.ai._notify(status_text, run_id=run.run_id)
            
            # Convert internal enum to a simplified string for UI
            for s in plan.steps:
                if getattr(s, '_ui_status', None) is None:
                    s._ui_status = "pending"
            pending._ui_status = "active"
            self._emit_progress(run, plan, "action_started")

            # ---- execute single step via EXISTING executor ----
            step_result = self._execute_single_step(run, plan, pending, step_idx)
            
            # Checkpoint after every single step attempt
            self._checkpoint(run, plan, context)

            if step_result is not None:
                # step_result is non-None when we need to pause (permission)
                # or when an unrecoverable failure occurred
                return step_result

            # Loop continues to next step

    # ------------------------------------------------------------------
    # Single-step execution with observation + verification
    # ------------------------------------------------------------------

    def _execute_single_step(self, run: TaskState, plan: Plan,
                             step: PlanStep, step_idx: int) -> Optional[str]:
        """
        Execute one plan step.  Returns None on success (continue loop),
        or a string when the run must pause/stop.
        """
        action_start = time.monotonic()

        # ---- 1. OBSERVE before acting (Selective) ----
        from brain.perception.context import ContextScope
        scopes = {ContextScope.ACTIVE_WINDOW}  # Minimal required for almost everything
        
        browser_tools = {"open_url", "click_web_element", "type_into_web_element", "scroll_webpage", "read_webpage"}
        if getattr(step, "tool_name", "") in browser_tools:
            scopes.add(ContextScope.BROWSER)
            
        run.status = TaskStatus.OBSERVING
        try:
            pre_context = self.observer.get_snapshot(scopes).to_dict()
        except Exception:
            pre_context = self.observer.observe()

        # ---- 1.5. VALIDATE TOOL NAME ----
        if not step.tool_name or not str(step.tool_name).strip() or str(step.tool_name).strip().lower() == "none":
            return self._handle_failure(
                run, plan, step, step_idx,
                "Plan Validation Failed: The AI proposed an action without specifying a valid tool. This is a malformed step.",
                action_start, pre_context, None
            )

        from brain.ai.tools import TOOL_FUNCTIONS
        if step.tool_name not in TOOL_FUNCTIONS:
            return self._handle_failure(
                run, plan, step, step_idx,
                f"Plan Validation Failed: The tool '{step.tool_name}' is not recognized or is invalid.",
                action_start, pre_context, None
            )

        # ---- 2. Quick local think: is step already done? ----
        if step.tool_name == "open_application":
            app_name = step.arguments.get("app_name", "").lower()
            if any(app_name in w.lower()
                   for w in pre_context.get("all_windows", [])):
                step.status = StepStatus.SKIPPED
                step.result = "Application was already open."
                run.record_action(ActionRecord(
                    step_index=step_idx,
                    action=step.tool_name or "none",
                    args_summary=self._safe_args(step.arguments),
                    start_time=action_start,
                    duration=time.monotonic() - action_start,
                    result="Already done",
                    verification_result="Skipped — already satisfied",
                ))
                return None

        # ---- 3. ACT via existing ToolExecutor ----
        run.status = TaskStatus.EXECUTING
        step.status = StepStatus.RUNNING
        if step.tool_name == "execute_command":
            step.arguments.setdefault("session_id", run.task_id)
        tool_executor = self.executor.tool_executor
        request_context = getattr(tool_executor, "user_request_context", None)
        if callable(request_context):
            with request_context(run.original_task):
                action_result = tool_executor.execute_action(
                    step.tool_name, step.arguments
                )
        else:
            action_result = tool_executor.execute_action(
                step.tool_name, step.arguments
            )
        result = str(action_result.result)

        # ---- 4. Handle permission pause ----
        if action_result.requires_confirmation:
            if getattr(self.executor.tool_executor, "pending_action", None) is not None:
                self.executor.tool_executor.pending_action["task_id"] = run.task_id
                
            step.status = StepStatus.PENDING
            plan.state = ExecutionState.WAITING_FOR_PERMISSION
            run.status = TaskStatus.WAITING_CONFIRMATION  # executing -> waiting
            run.record_action(ActionRecord(
                step_index=step_idx,
                action=step.tool_name or "none",
                args_summary=self._safe_args(step.arguments),
                start_time=action_start,
                duration=time.monotonic() - action_start,
                result="Awaiting user confirmation",
            ))
            self._emit_progress(run, plan, "task_waiting_confirmation")
            return (
                f"Step {step_idx}/{run.total_steps} requires confirmation: "
                f"{step.description}\n\n"
                f"Action: `{step.tool_name}`\n"
                f"Please say 'yes' to proceed, or anything else to cancel."
            )

        # ---- 5. Handle Action Error ----
        if not action_result.success:
            return self._handle_failure(
                run, plan, step, step_idx,
                action_result.error or result, action_start, pre_context, None
            )

        # ---- 6. OBSERVE & VERIFY (Selectively) ----
        # Do not add expensive UI analysis after every single trivial action
        consequential_tools = {"click_at", "type_text", "click_element", "type_into_element", "open_application"}
        terminal_requires_verification = False
        if step.tool_name == "execute_command":
            try:
                from execution.terminal import validate_command
                terminal_requires_verification = validate_command(
                    step.arguments.get("command", ""), step.arguments.get("shell", "powershell")
                ).requires_confirmation
            except Exception:
                terminal_requires_verification = True
        needs_verification = (
            step.retry_count > 0 or 
            step.tool_name in consequential_tools or 
            terminal_requires_verification or
            not step.tool_name
        )
        
        post_context = None
        is_verified = True
        reason = "Assumed successful based on lack of errors."
        
        if needs_verification:
            if step.tool_name != "execute_command":
                run.status = TaskStatus.OBSERVING
                try:
                    post_context = self.observer.get_snapshot(scopes, force_refresh=True).to_dict()
                except Exception:
                    post_context = self.observer.observe()
            else:
                post_context = {}
    
            if run.cancellation_requested: return None
            run.status = TaskStatus.VERIFYING
            self.ai._notify("Verifying...", run_id=run.run_id)
            is_verified, reason = self.executor.verify_action(
                step.tool_name, step.arguments, result,
                pre_context, post_context, step.description,
            )
        else:
            # We skip explicit observation for simple operations to save overhead
            pass
            
        if run.cancellation_requested: return None

        # ---- 7. Handle failures ----
        if not is_verified:
            return self._handle_failure(
                run, plan, step, step_idx,
                f"Verification failed: {reason} (Tool output: {result})", action_start, pre_context, post_context
            )

        # ---- 8. SUCCESS ----
        step.status = StepStatus.SUCCESS
        step.result = result
        run.record_action(ActionRecord(
            step_index=step_idx,
            action=step.tool_name or "none",
            args_summary=self._safe_args(step.arguments),
            start_time=action_start,
            duration=time.monotonic() - action_start,
            result=result[:200] if result else "",
            verification_result=reason,
            provider=getattr(self.ai, "last_used_provider", None),
        ))
        
        step._ui_status = "completed"
        self._emit_progress(run, plan, "action_completed")
        
        return None  # continue to next step

    # ------------------------------------------------------------------
    # Failure / recovery
    # ------------------------------------------------------------------

    def _handle_failure(self, run: TaskState, plan: Plan,
                        step: PlanStep, step_idx: int,
                        error_text: str, action_start: float,
                        pre_context: dict, post_context: dict) -> Optional[str]:
        """
        Classify the failure and attempt recovery if possible.
        Returns None if recovery succeeded (continue), or a result string
        if the run must stop.
        """
        from brain.agent.models import FailureRecord
        import json
        from config.settings import MAX_COMMAND_OUTPUT
        
        category = self.recovery.classify(step.tool_name or "", error_text)
        run.failures.append(f"Step {step_idx}: [{category.value}] {error_text[:150]}")

        can_recover = self.recovery.can_recover(
            category, step.tool_name or "",
            run.recovery_attempts, run.max_recovery_attempts,
        )

        strategy = self.recovery.suggest_strategy(category) if can_recover else "fail"
        
        duration = time.monotonic() - action_start
        stdout = None
        stderr = None
        exit_code = None
        command = step.arguments.get("command") if step.tool_name == "execute_command" else None
        
        if step.tool_name == "execute_command" and error_text:
            try:
                res_dict = json.loads(error_text)
                stdout = res_dict.get("stdout")
                stderr = res_dict.get("stderr")
                exit_code = res_dict.get("exit_code", 1)
            except Exception:
                stderr = error_text
                
        # Truncate large outputs
        if stdout and len(stdout) > MAX_COMMAND_OUTPUT: stdout = stdout[-MAX_COMMAND_OUTPUT:]
        if stderr and len(stderr) > MAX_COMMAND_OUTPUT: stderr = stderr[-MAX_COMMAND_OUTPUT:]

        failure_record = FailureRecord(
            task=run.original_task,
            step=step.description,
            action=step.tool_name or "none",
            tool=step.tool_name or "none",
            provider=getattr(self.ai, "last_used_provider", "unknown"),
            model=getattr(self.ai, "last_used_model", "unknown"),
            error_type=category.value,
            error_message=self._safe_args({"err": error_text}), # redact secrets from error
            timestamp=time.time(),
            attempt_number=step.retry_count + 1,
            pre_context=pre_context or {},
            post_context=post_context or {},
            recovery_strategy=strategy,
            recovery_result="attempting" if can_recover else "failed",
            final_outcome="failed_safely" if not can_recover else "pending",
            duration=duration,
            command=command,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            verification_result="Failed" if category.value == "verification_failure" else None
        )

        run.record_action(ActionRecord(
            step_index=step_idx,
            action=step.tool_name or "none",
            args_summary=self._safe_args(step.arguments),
            start_time=action_start,
            duration=duration,
            result="",
            failure=error_text[:200],
            recovery_attempted=can_recover,
            structured_failure=failure_record
        ))
        
        # Integrate with Provider Health Manager if it's a provider failure
        if "provider" in category.value or "network" in category.value or "rate_limit" in category.value:
            if hasattr(self.ai, "health_manager") and hasattr(self.ai, "last_used_provider"):
                self.ai.health_manager.record_failure(
                    self.ai.last_used_provider, 
                    "orchestrator_execution", 
                    Exception(error_text)
                )

        if not can_recover:
            run.status = TaskStatus.FAILED
            step.status = StepStatus.VERIFICATION_FAILED if category.value == "verification_failure" else StepStatus.FAILED
            step.result = error_text

            # Cancel any steps that depend on this one
            for s in plan.steps:
                if s.status == StepStatus.PENDING and getattr(s, 'dependencies', None):
                    if getattr(step, 'step_id', None) in s.dependencies:
                        s.status = StepStatus.CANCELLED
                        s.result = f"Cancelled due to failed dependency: {getattr(step, 'step_id', None)}"
                        s._ui_status = "failed"

            run.final_result = (
                f"Task failed at step {step_idx}: {step.description}\n"
                f"Error: {error_text}\n"
                f"Category: {category.value}\n"
                f"(Recovery not possible)"
            )
            # Finalize and record forensics immediately since we are stopping
            failure_record.final_outcome = "failed_safely"
            self.forensics.record_failure(failure_record)
            step._ui_status = "failed"
            self._emit_progress(run, plan, "task_failed")
            return run.final_result

        # ---- Attempt recovery ----
        # Since we are attempting recovery, we can record the failure now.
        # We don't know final outcome yet, but we log the initial failure occurrence.
        self.forensics.record_failure(failure_record)
        
        run.recovery_attempts += 1
        run.status = TaskStatus.RECOVERING
        self.ai._notify(f"Recovering from {category.value}...")

        strategy = self.recovery.suggest_strategy(category)

        if strategy == "replan":
            return self._attempt_replan(run, plan, step, step_idx)

        if strategy == "wait_and_retry":
            time.sleep(2)
            # Reset step to pending so the loop retries
            step.status = StepStatus.PENDING
            step.retry_count += 1
            return None  # continue loop — will re-execute this step
            
        if strategy == "wait_for_permission":
            plan.state = ExecutionState.WAITING_FOR_PERMISSION
            run.status = TaskStatus.WAITING_CONFIRMATION
            self._emit_progress(run, plan, "task_waiting_confirmation")
            return (
                f"Step {step_idx}/{run.total_steps} requires your confirmation to proceed.\n"
                f"Action: `{step.tool_name}`\n"
                f"Error: {error_text}\n"
                f"Please say 'yes' to proceed, or anything else to cancel."
            )
            
        if strategy == "ask_user":
            plan.state = ExecutionState.WAITING_FOR_PERMISSION
            run.status = TaskStatus.WAITING_CONFIRMATION
            self._emit_progress(run, plan, "task_waiting_confirmation")
            return (
                f"Step {step_idx}/{run.total_steps} requires clarification.\n"
                f"Action: `{step.tool_name}`\n"
                f"Issue: {error_text}\n"
                f"Please provide the missing information to continue."
            )

        # Fallback: fail
        run.status = TaskStatus.FAILED
        step.status = StepStatus.FAILED
        step._ui_status = "failed"
        run.final_result = f"Task failed: {error_text}"
        self._emit_progress(run, plan, "task_failed")
        return run.final_result

    def resume_task_with_result(self, task_id: str, result: str, context: dict = None) -> str:
        """Resumes a task that was waiting for user confirmation with the tool result."""
        if task_id not in self.active_runs:
            return "Task not found."
            
        run = self.active_runs[task_id]
        if run.status != TaskStatus.WAITING_CONFIRMATION:
            return f"Task is not waiting for confirmation (status: {run.status})."
            
        # Reconstruct plan, find the pending step, mark it success
        if run.current_plan_dict:
            from brain.planner.models import Plan, PlanStep, StepStatus, ExecutionState
            try:
                steps = []
                for s_dict in run.current_plan_dict.get('steps', []):
                    # Filter UI only keys
                    clean_dict = {k: v for k, v in s_dict.items() if k != '_ui_status'}
                    step = PlanStep(**clean_dict)
                    if type(step.status) is str:
                        step.status = StepStatus(step.status)
                    steps.append(step)
                
                # Find the pending step
                for step in steps:
                    if step.status == StepStatus.PENDING:
                        step.status = StepStatus.SUCCESS
                        step.result = result
                        run.current_step += 1
                        
                        # Record the action
                        from brain.agent.models import ActionRecord
                        run.record_action(ActionRecord(
                            step_index=run.current_step,
                            action=step.tool_name or "none",
                            start_time=time.monotonic(),
                            duration=0,
                            result=result[:200] if result else "",
                            verification_result="User manually confirmed",
                        ))
                        break
                
                # Save back to dict
                steps_dict = []
                for s in steps:
                    d = s.__dict__.copy()
                    if '_ui_status' in d: del d['_ui_status']
                    d['status'] = s.status.value
                    steps_dict.append(d)
                run.current_plan_dict['steps'] = steps_dict
                run.status = TaskStatus.EXECUTING
                
                from execution.scheduler import scheduler, Priority
                scheduler.submit(Priority.NORMAL, self.execute, run.original_task, context, run)
                return "Resumed task with user confirmation."
            except Exception as e:
                return f"Failed to resume task: {e}"
                
        return "No plan found to resume."

    # ------------------------------------------------------------------
    # Checkpointing
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Re-planning
    # ------------------------------------------------------------------

    def _attempt_replan(self, run: TaskState, plan: Plan,
                        failed_step: PlanStep, step_idx: int) -> Optional[str]:
        """Re-plan from current state using the existing Planner."""
        run.status = TaskStatus.REPLANNING
        run.replan_count += 1
        self.ai._notify("Re-planning from current state...")

        # Build context about what succeeded so far
        completed = [s for s in plan.steps if s.status in (StepStatus.SUCCESS, StepStatus.SKIPPED, StepStatus.COMPLETED)]
        completed_desc = "; ".join(s.description for s in completed) if completed else "none"
        
        pending = [s for s in plan.steps if s.status == StepStatus.PENDING and s != failed_step]
        pending_desc = "; ".join(s.description for s in pending) if pending else "none"

        replan_request = (
            f"Original goal: {plan.goal}\n"
            f"Completed steps: {completed_desc}\n"
            f"Failed step: {failed_step.description}\n"
            f"Planned but unexecuted steps: {pending_desc}\n"
            f"Remaining goal: repair the plan. Generate the remaining steps needed from the current state. "
            f"You may reuse the unexecuted steps if they are still valid."
        )
        
        try:
            from brain.perception.context import ContextScope
            current_context = self.observer.get_snapshot({ContextScope.ACTIVE_WINDOW}, force_refresh=True).to_dict()
        except Exception:
            current_context = {}

        new_plan = self.planner.create_plan(replan_request, context=current_context)

        if not new_plan.steps:
            run.status = TaskStatus.FAILED
            run.final_result = "Re-planning failed — could not generate new steps."
            return run.final_result

        # Mark old failed step as failed
        failed_step.status = StepStatus.FAILED

        # Replace remaining pending steps with new plan
        # Keep completed steps, drop remaining pending ones
        kept = [s for s in plan.steps if s.status in (StepStatus.SUCCESS, StepStatus.SKIPPED, StepStatus.COMPLETED)]
        plan.steps = kept + new_plan.steps
        run.total_steps = len(plan.steps)

        run.record_action(ActionRecord(
            step_index=step_idx,
            action="replan",
            args_summary=f"replan #{run.replan_count}",
            start_time=time.monotonic(),
            duration=0,
            result=f"New plan: {len(new_plan.steps)} steps",
        ))

        return None  # continue the loop with new plan

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _summarize(self, run: TaskState, plan: Plan) -> str:
        """Build a user-facing completion summary."""
        self.ai._notify("Task completed. Summarizing...")

        completed = [s for s in plan.steps if s.status in (StepStatus.SUCCESS, StepStatus.SKIPPED, StepStatus.COMPLETED)]
        parts = [f"Task completed successfully ({len(completed)} steps):"]
        for i, s in enumerate(completed, 1):
            parts.append(f"  {i}. {s.description}")

        if run.recovery_attempts > 0:
            parts.append(f"\n({run.recovery_attempts} recovery attempt(s) were needed)")

        return "\n".join(parts)

    def _emit_terminal_progress(self, run: TaskState, plan: Optional[Plan]):
        """Publish at most one authoritative terminal event for each task."""
        event = {
            TaskStatus.COMPLETED: "task_completed",
            TaskStatus.FAILED: "task_failed",
            TaskStatus.CANCELLED: "task_cancelled",
            TaskStatus.TIMED_OUT: "task_failed",
        }.get(run.status)
        if event:
            self._emit_progress(run, plan, event)

    def _emit_progress(self, run: TaskState, plan: Optional[Plan], event: str):
        if event in ("task_completed", "task_failed", "task_cancelled"):
            with self._terminal_event_lock:
                if run.task_id in self._terminal_events_emitted:
                    return
                self._terminal_events_emitted.add(run.task_id)
            if self.memory and hasattr(self.memory, "events"):
                try:
                    self.memory.events.add({
                        "type": "autonomous_task_terminal",
                        "task_id": run.task_id,
                        "task": run.original_task,
                        "status": run.status.value,
                        "result": run.final_result,
                        "completed_at": time.time(),
                    })
                except Exception:
                    pass
            if event == "task_completed" and plan and self.memory and hasattr(self.memory, "conversation"):
                try:
                    from brain.memory.result_entities import build_tool_result_snapshot
                    snapshots = []
                    for step in plan.steps:
                        if step.status not in (StepStatus.SUCCESS, StepStatus.COMPLETED, StepStatus.SKIPPED):
                            continue
                        if not step.tool_name:
                            continue
                        snapshots.append(build_tool_result_snapshot(
                            step.tool_name,
                            step.arguments,
                            step.result or "",
                            success=True,
                        ))
                    # Keep the final entity-producing operation newest so
                    # "Open it" resolves the actual final output.
                    snapshots.sort(key=lambda item: bool(item.get("entities")))
                    self.memory.conversation.save(
                        run.original_task,
                        run.final_result or "Task completed successfully.",
                        intent="BACKGROUND_TASK",
                        tool_results=snapshots,
                    )
                except Exception:
                    pass
        if not hasattr(self.ai, "_notify_event"):
            return
            
        payload = {
            "task_id": run.task_id,
            "run_id": run.run_id,
            "event": event,
            "task": run.original_task,
            "created_at": run.created_at,
            "status": run.status.name,
            "steps": []
        }
        
        if run.status in (TaskStatus.FAILED, TaskStatus.TIMED_OUT) and run.final_result:
            payload["error"] = run.final_result
        if run.is_terminal() and run.final_result:
            payload["result_summary"] = run.final_result
        
        if plan and plan.steps:
            for s in plan.steps:
                st = getattr(s, "_ui_status", "pending")
                text = self._get_human_readable_desc(s)
                if st == "failed" and s.result:
                    text += f" (Failed: {s.result[:100]}...)"
                payload["steps"].append({
                    "description": s.description,
                    "text": text,
                    "status": st
                })
        else:
            if run.status in (TaskStatus.CREATED, TaskStatus.ANALYZING, TaskStatus.PLANNING):
                payload["steps"].append({
                    "description": "Planning your task...",
                    "text": "Analyzing request",
                    "status": "active"
                })
        
        self.ai._notify_event(payload)
        
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            
            allowed_events = {
                "task_started", "task_waiting_confirmation", "task_completed",
                "task_failed", "task_cancelled", "task_blocked", "task_input_required",
            }
            if event in allowed_events:
                bus = PresenceEventBus()
                bus.emit(PresenceEvent(
                    type=event,
                    source="orchestrator",
                    data=payload,
                    deduplication_key=f"{run.task_id}:{event}",
                    deduplication_seconds=60,
                    expires_at=time.time() + 24 * 60 * 60,
                ))
        except ImportError:
            pass
        
    def _get_human_readable_desc(self, step: PlanStep) -> str:
        # Provide human readable action descriptions based on tool names
        t = step.tool_name
        if t == "open_application": return f"Opening {step.arguments.get('app_name', 'application')}"
        if t in ["click_element", "click_ui_element", "safe_click_ui"]: return f"Clicking {step.arguments.get('target_desc', 'element')}"
        if t in ["type_into_element", "type_into_ui_element", "safe_type_ui"]: return f"Typing into {step.arguments.get('target_desc', 'element')}"
        if t == "interact_with_application": return f"Switching to {step.arguments.get('app_name', 'application')}"
        if t == "perform_cross_application_transfer": return f"Transferring context"
        if t == "click_at": return f"Clicking"
        if t == "type_text": return f"Typing text"
        if t == "execute_command": return f"Executing command"
        if t in ["describe_screen", "analyze_screen"]: return f"Looking at screen"
        if t == "read_file": return f"Reading {step.arguments.get('path', 'file')}"
        if t == "write_file": return f"Saving {step.arguments.get('path', 'file')}"
        return step.description

    @staticmethod
    def _safe_args(args: dict) -> str:
        """Produce a short summary of arguments with secrets redacted."""
        if not args:
            return ""
        import re
        summary = str(args)[:200]
        summary = re.sub(
            r'(?:key|token|secret|password|api_key)[\'\"]?\s*[:=]\s*[\'\"]?\S+[\'\"]?',
            '[REDACTED]', summary, flags=re.IGNORECASE
        )
        return summary
