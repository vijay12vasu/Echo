from .models import Plan, StepStatus, ExecutionState
import time
from brain.perception.observer import Observer

class TaskExecutor:
    def __init__(self, tool_executor, ai_router):
        self.tool_executor = tool_executor
        self.ai = ai_router
        self.MAX_RETRIES = 2
        self.observer = Observer()

    def run(self, plan: Plan) -> str:
        """
        Executes the plan with STRICT OBSERVE -> THINK -> PLAN -> ACT -> VERIFY loop.
        """
        if plan.cancelled:
            plan.state = ExecutionState.CANCELLED
            return "Autonomous task was cancelled."
            
        destructive_tools = {"execute_command", "delete_file", "click_at", "drag_to", "press_key"}
            
        while True:
            # Check for cancellation before every step
            if plan.cancelled:
                plan.state = ExecutionState.CANCELLED
                return "Autonomous task was cancelled."

            pending_step = next((s for s in plan.steps if s.status == StepStatus.PENDING), None)
            
            if not pending_step:
                plan.state = ExecutionState.COMPLETED
                return self.summarize(plan)
                
            pending_step.status = StepStatus.RUNNING
            
            total = len(plan.steps)
            current_idx = plan.steps.index(pending_step) + 1
            self.ai._notify(f"Step {current_idx}/{total}: {pending_step.description}")
            
            if not pending_step.tool_name:
                # No tool, use AI to answer
                plan.state = ExecutionState.ACTING
                prompt = f"Goal: {plan.goal}\\nStep: {pending_step.description}\\nExecute this step."
                res = self.ai.generate("reasoning", prompt)
                pending_step.status = StepStatus.COMPLETED
                pending_step.result = res
                continue

            # 1. OBSERVE
            plan.state = ExecutionState.OBSERVING
            pre_context = self.observer.observe()

            # 2. THINK
            plan.state = ExecutionState.THINKING
            is_already_done = False
            
            if pending_step.tool_name == "open_application":
                app_name = pending_step.arguments.get("app_name", "").lower()
                if any(app_name in w.lower() for w in pre_context.get("all_windows", [])):
                    is_already_done = True
                    result = "Application was already open."
                    
            if is_already_done:
                pending_step.status = StepStatus.COMPLETED
                pending_step.result = result
                continue
            
            # 4. ACT
            plan.state = ExecutionState.ACTING
            result = self.tool_executor.execute(pending_step.tool_name, pending_step.arguments)
            
            if "[This action requires the user to confirm" in result:
                plan.state = ExecutionState.WAITING_FOR_PERMISSION
                pending_step.status = StepStatus.PENDING
                return (
                    f"Step {current_idx}/{total} requires confirmation: {pending_step.description}\\n\\n"
                    f"Action: `{pending_step.tool_name}`\\n"
                    f"Please say 'yes' to proceed, or anything else to cancel."
                )
                
            if "Error" in result:
                # 6. RECOVERING (Error during execution)
                plan.state = ExecutionState.RECOVERING
                
                if pending_step.tool_name in destructive_tools:
                    plan.state = ExecutionState.FAILED
                    pending_step.status = StepStatus.FAILED
                    pending_step.result = result
                    return f"Autonomous task failed at step '{pending_step.description}'.\\nError: {result}\\n(Destructive actions are not blindly retried.)"
                
                pending_step.retry_count += 1
                if pending_step.retry_count >= self.MAX_RETRIES:
                    plan.state = ExecutionState.FAILED
                    pending_step.status = StepStatus.FAILED
                    pending_step.result = result
                    return f"Autonomous task failed at step '{pending_step.description}' after {self.MAX_RETRIES} retries.\\nError: {result}"
                else:
                    pending_step.status = StepStatus.PENDING
                    time.sleep(1) # Brief pause before retry
                    continue # Retry loop
                    
            # 5. OBSERVE AGAIN
            plan.state = ExecutionState.OBSERVING
            post_context = self.observer.observe()
            
            # 6. VERIFY
            plan.state = ExecutionState.VERIFYING
            is_verified, reason = self.verify_action(pending_step.tool_name, pending_step.arguments, result, pre_context, post_context, pending_step.description)
            
            if not is_verified:
                plan.state = ExecutionState.RECOVERING
                
                if pending_step.tool_name in destructive_tools:
                    plan.state = ExecutionState.FAILED
                    pending_step.status = StepStatus.FAILED
                    pending_step.result = f"Verification failed: {reason}"
                    return f"Autonomous task failed at step '{pending_step.description}' (Verification failed: {reason}).\\n(Destructive actions are not blindly retried.)"
                
                pending_step.retry_count += 1
                if pending_step.retry_count >= self.MAX_RETRIES:
                    plan.state = ExecutionState.FAILED
                    pending_step.status = StepStatus.FAILED
                    pending_step.result = f"Verification failed: {reason}"
                    return f"Autonomous task failed at step '{pending_step.description}' (Verification failed: {reason})"
                else:
                    pending_step.status = StepStatus.PENDING
                    time.sleep(1) # Brief pause before retry
                    continue
                    
            # Success
            pending_step.status = StepStatus.COMPLETED
            pending_step.result = result

    def verify_action(self, tool_name, args, result, pre_context, post_context, step_description="") -> tuple[bool, str]:
        import os
        from config.settings import STRICT_VERIFICATION_ENABLED
        
        # Fast deterministic local state checks
        if tool_name in ["create_word_document", "write_file", "append_file", "create_folder"]:
            path = args.get("path") or args.get("folder_path") or args.get("filename")
            if path:
                from execution.files import resolve_user_path
                path = resolve_user_path(path)
            if path and os.path.exists(path):
                return True, "Path exists."
            return False, "Path not found after creation/modification."
            
        elif tool_name in ["delete_file", "delete_folder"]:
            path = args.get("path")
            if path:
                from execution.files import resolve_user_path
                path = resolve_user_path(path)
            if path and not os.path.exists(path):
                return True, "Path successfully removed."
            return False, "Path still exists after deletion."
            
        elif tool_name in ["move_file", "rename_file"]:
            src = args.get("old_path") or args.get("source")
            dst = args.get("new_path") or args.get("destination")
            if src and dst:
                from execution.files import resolve_user_path
                src, dst = resolve_user_path(src), resolve_user_path(dst)
                if not os.path.exists(src) and os.path.exists(dst):
                    return True, "Source removed and destination exists."
                return False, f"Move/rename verification failed. src_exists={os.path.exists(src)}, dst_exists={os.path.exists(dst)}"
            return False, "Missing path arguments."
            
        elif tool_name == "copy_file":
            dst = args.get("destination")
            if dst:
                from execution.files import resolve_user_path
                dst = resolve_user_path(dst)
            if dst and os.path.exists(dst):
                return True, "Destination path exists."
            return False, "Destination path not found."
            
        elif tool_name == "open_application":
            app_name = args.get("app_name", "").lower()
            if any(app_name in w.lower() for w in post_context.get("all_windows", [])):
                return True, "Application window found."
            return False, "Application window not found."
            
        elif tool_name == "focus_window":
            if "I couldn't find a window matching" in result:
                return False, result
            if "Error" in result:
                return False, result
            return True, "Window focused successfully."
            
        elif tool_name in ["close_application", "close_window"]:
            app_name = args.get("app_name", "").lower() if tool_name == "close_application" else args.get("window_name", "").lower()
            if not any(app_name in w.lower() for w in post_context.get("all_windows", [])):
                return True, "Window closed successfully."
            return False, "Window is still open."
            
        elif tool_name == "execute_command":
            try:
                import json
                res_dict = json.loads(result)
                if not res_dict.get("success", False):
                    return False, res_dict.get("stderr", "Command returned non-zero exit code.")
                from execution.terminal import validate_command
                policy = validate_command(args.get("command", ""), args.get("shell", "powershell"))
                if policy.requires_confirmation:
                    import re
                    command = str(args.get("command", ""))
                    pid_match = (re.search(r"(?i)\btaskkill\s+/PID\s+(\d+)", command)
                                 or re.search(r"(?i)\bStop-Process\s+-Id\s+(\d+)", command))
                    if pid_match:
                        import psutil
                        pid = int(pid_match.group(1))
                        if psutil.pid_exists(pid):
                            return False, f"Process {pid} is still running after the terminal command."
                        return True, f"Verified process {pid} is no longer running."
                return True, "Command executed successfully."
            except Exception:
                if "Error" in str(result):
                    return False, "Command output indicates error."
                return True, "Command executed without error output."
            
        elif tool_name in ["click_at", "type_text", "press_key", "click_ui_element", "type_into_ui_element", "safe_click_ui", "safe_type_ui"]:
            if "Error" in result:
                return False, result
            
            # Local deterministic verification
            if "UIAutomation" in result:
                return True, f"Verified locally via UIAutomation success: {result}"
                
            try:
                # 1. Try local OCR check first to see if screen changed in a way that suggests success
                from PIL import ImageGrab
                from brain.vision.ocr import find_text_on_screen
                screen_img = ImageGrab.grab()
                ocr_results = find_text_on_screen(screen_img)
                if ocr_results:
                    # If it's a typing action, we can check if the typed text is now on screen
                    if tool_name in ["type_text", "type_into_element"]:
                        typed_text = args.get("text", "").lower()
                        if typed_text and len(typed_text) > 3:
                            for res in ocr_results:
                                if typed_text in res["text"].lower() and res["confidence"] > 70:
                                    return True, f"Verified locally: Found typed text '{typed_text}' on screen via OCR."
            except Exception:
                pass
                
            # 2. Final fallback: Cloud Vision
            try:
                from brain.vision.analyzer import analyze_screen
                analysis = analyze_screen(f"Did the action '{step_description}' succeed? Look at the current screen state. Answer YES or NO, followed by a brief reason.")
                if "YES" in analysis.upper():
                    return True, f"Visually verified via Gemini: {analysis}"
                elif "NO" in analysis.upper():
                    return False, f"Visual verification failed via Gemini: {analysis}"
            except Exception as e:
                pass # Fallback to generic if vision isn't set up

        elif tool_name in ["open_url", "click_web_element", "type_into_web_element", "scroll_webpage", "go_back"]:
            if "Error" in result:
                return False, result
            # Try to verify via browser state
            try:
                from execution.browser import BrowserManager
                bm = BrowserManager.get_instance()
                if bm._is_active and bm.page:
                    current_url = bm.page.url
                    if tool_name == "open_url" and args.get("url", "") in current_url:
                        return True, f"Verified browser navigated to target URL: {current_url}"
                    return True, f"Browser action verified. Current URL: {current_url}"
            except Exception:
                pass
            return True, "Browser automation tool executed without error."

        elif tool_name in ["interact_with_application", "perform_cross_application_transfer"]:
            if "Failed" in result or "Safety Abort" in result:
                return False, result
            return True, "Context successfully setup."
            
        # Fallback handling
        if "Error" in str(result) or "Safety Abort" in str(result) or "Failed" in str(result):
            return False, f"Tool returned an error: {result}"
            
        INFORMATIONAL_TOOLS = {
            "read_clipboard", "write_clipboard", "read_file", "list_directory", 
            "search_files", "describe_screen", "list_open_windows", 
            "is_application_running", "get_active_window", "get_hardware_profile",
            "get_live_system_state", "search_knowledge", "read_webpage",
            "inspect_webpage", "search_local_files", "inspect_ui", "get_recent_failures"
        }

        if tool_name in INFORMATIONAL_TOOLS:
            return True, f"Informational tool '{tool_name}' executed without error."
            
        return False, f"Verification failed: No explicit verification rules exist for state-mutating tool '{tool_name}', and 'assume success' is disabled."
                
    def summarize(self, plan: Plan) -> str:
        self.ai._notify("Task completed. Summarizing...")
        prompt = f"Summarize the completion of this plan for the user concisely.\\nGoal: {plan.goal}\\n\\nSteps taken:\\n"
        for s in plan.steps:
            prompt += f"- {s.description}: {s.status.value}\\n"
        
        return self.ai.generate("chat", prompt)
