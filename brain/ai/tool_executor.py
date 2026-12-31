"""
Executes tool calls requested by the model - or, for tools flagged in
config/permissions.py, holds the request instead of running it, so
Brain can ask the user to confirm first.

One shared instance is used across every provider and lives for the
whole life of Brain, not just one message (created once in
Brain.__init__, handed to AIRouter). That's what lets "yes" on message
2 find the action proposed on message 1 - the state has to outlive a
single call for confirmation to work at all.
"""

from brain.ai.tools import TOOL_FUNCTIONS
from config.permissions import REQUIRES_CONFIRMATION
import time
import threading
import json
import re
import os
import ntpath
from contextlib import contextmanager
from datetime import datetime, timezone
from brain.agent.models import ActionResult
from config.permissions import FileWriteRisk, classify_file_write_risk


class ToolExecutor:

    def __init__(self):

        # Set whenever a tool needing confirmation gets requested.
        # take_pending() reads and clears it in one step so a stale
        # pending action can never accidentally run twice.
        self.pending_action = None
        self._turn_state = threading.local()

    def begin_turn(self):
        """Start isolated result capture for the current worker thread."""
        self._turn_state.records = []

    @contextmanager
    def user_request_context(self, user_request: str):
        """Attach trusted original-user wording while an orchestrated step runs."""
        previous = getattr(self._turn_state, "user_request", None)
        self._turn_state.user_request = str(user_request or "")
        try:
            yield
        finally:
            if previous is None:
                self._turn_state.__dict__.pop("user_request", None)
            else:
                self._turn_state.user_request = previous

    @staticmethod
    def _validate_write_file_arguments(arguments: dict) -> str:
        from execution.files import resolve_user_path

        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("A file path is required.")
        if not isinstance(arguments.get("content"), str):
            raise ValueError("File content must be text.")
        if type(arguments.get("overwrite", False)) is not bool:
            raise ValueError("overwrite must be a boolean.")
        resolved = resolve_user_path(path)
        if os.path.isdir(resolved):
            raise ValueError("The target path is a directory.")
        parent = os.path.dirname(resolved)
        if not parent or not os.path.isdir(parent):
            raise ValueError("The parent directory does not exist or is not accessible.")
        if not os.path.basename(resolved):
            raise ValueError("A file name is required.")
        return resolved

    @staticmethod
    def _is_explicit_new_file_request(arguments: dict, user_request: str) -> bool:
        """Require a direct create/write request naming both file and location."""
        if not isinstance(user_request, str) or not user_request.strip():
            return False
        request = user_request.casefold()
        if not re.search(r"\b(?:create|make|write|save)\b", request):
            return False
        if re.search(r"\b(?:do not|don't|never|avoid)\b.{0,40}\b(?:create|make|write|save)\b", request):
            return False

        raw_path = str(arguments.get("path", "")).strip().strip('"\'')
        filename = ntpath.basename(raw_path.replace("/", "\\"))
        if not filename or filename.casefold() not in request:
            return False

        directory = ntpath.dirname(raw_path.replace("/", "\\")).strip("\\")
        if not directory:
            # A filename alone does not establish the requested destination.
            return False
        normalized_request = request.replace("\\", "/")
        if ntpath.isabs(raw_path):
            normalized_path = raw_path.replace("\\", "/").casefold()
            return normalized_path in normalized_request

        # Logical folders such as Desktop are accepted when the user named
        # those folder components in the original request.
        components = [part.casefold() for part in re.split(r"[\\/]+", directory) if part]
        return bool(components) and all(
            re.search(rf"(?<![\w]){re.escape(component)}(?![\w])", request)
            for component in components
        )

    def get_turn_records(self, clear=False):
        records = list(getattr(self._turn_state, "records", []))
        if clear:
            self._turn_state.records = []
        return records

    def _record_tool_result(self, name, arguments, result, success):
        if not hasattr(self._turn_state, "records"):
            self._turn_state.records = []
        safe_arguments = {}
        for key, value in dict(arguments or {}).items():
            sensitive_tool_input = name in {"write_file", "append_file", "write_clipboard", "type_text", "paste_text"} and key.lower() in {"text", "content"}
            if sensitive_tool_input or any(secret in key.lower() for secret in ("password", "token", "secret", "api_key", "content", "clipboard")):
                safe_arguments[key] = "[omitted]"
            elif key.lower() == "command":
                try:
                    from execution.terminal import redact_secrets
                    safe_arguments[key] = redact_secrets(str(value))[:2000]
                except Exception:
                    safe_arguments[key] = "[command omitted]"
            else:
                safe_arguments[key] = value
        safe_result = result
        if name == "execute_command":
            try:
                data = json.loads(result) if isinstance(result, str) else {}
                stdout = str(data.get("stdout", ""))[:1800]
                stderr = str(data.get("stderr", ""))[:800]
                entities = []
                if re.search(r"(?i)netstat", str(data.get("command", ""))):
                    for match in re.finditer(r"(?im)^\s*(TCP|UDP)\s+(\S+):(\d+)\s+(\S+):(\d+)\s+(LISTENING|ESTABLISHED|CLOSE_WAIT)\s+(\d+)\s*$", stdout):
                        entities.append({
                            "type": "process", "name": "PID " + match.group(7), "path": "",
                            "index": len(entities) + 1,
                            "metadata": {"pid": int(match.group(7)), "local_port": int(match.group(3)),
                                         "protocol": match.group(1), "status": match.group(6)},
                        })
                safe_result = json.dumps({
                    "operation": "execute_command", "success": bool(data.get("success")),
                    "status": data.get("status"), "task_id": data.get("task_id"),
                    "command": str(data.get("command", ""))[:500],
                    "cwd": str(data.get("cwd", ""))[:500],
                    "exit_code": data.get("exit_code"), "stdout": stdout, "stderr": stderr,
                    "truncated": bool(data.get("truncated")), "entities": entities,
                }, ensure_ascii=False)
                terminal_snapshot = {
                    "tool": name, "operation": "execute_command", "arguments": safe_arguments,
                    "success": bool(data.get("success")), "result": json.loads(safe_result),
                    "structured_data": None, "path": str(data.get("cwd", ""))[:500], "entities": entities[:50],
                    "count": len(entities), "created_at": datetime.now(timezone.utc).isoformat(),
                }
                if not hasattr(self._turn_state, "records"):
                    self._turn_state.records = []
                self._turn_state.records.append(terminal_snapshot)
                self._turn_state.records = self._turn_state.records[-5:]
                return
            except (TypeError, ValueError, AttributeError):
                safe_result = "Terminal result could not be safely parsed; raw output omitted."
        elif name in {"read_file", "read_document_text", "read_clipboard", "read_webpage", "inspect_webpage", "chrome_get_active_page"}:
            safe_result = f"{name} completed; output omitted from conversational memory."
        try:
            from brain.memory.result_entities import build_tool_result_snapshot
            snapshot = build_tool_result_snapshot(name, safe_arguments, safe_result, success=success)
            self._turn_state.records.append(snapshot)
            self._turn_state.records = self._turn_state.records[-5:]
        except Exception as exc:
            print(f"[ToolExecutor] Could not store compact result context for {name}: {exc}")

    @staticmethod
    def _reported_result_status(result):
        if isinstance(result, str):
            try:
                payload = json.loads(result)
                if isinstance(payload, dict) and payload.get("success") is False:
                    message = payload.get("message") or payload.get("stderr") or "Tool operation failed."
                    error_type = payload.get("error_category") or str(payload.get("status", "execution_error")).lower()
                    return False, error_type, message
            except (TypeError, ValueError):
                lowered = result.lstrip().lower()
                if (lowered.startswith(("failed to ", "failed:", "error:", "directory does not exist", "folder does not exist"))
                        or "verification failed" in lowered):
                    return False, "execution_error", result
        return True, None, None

    def _is_deterministic_consequential(self, name: str, arguments: dict) -> bool:
        """Determines if the action is consequential by inspecting the tool name and arguments."""
        # 1. Known dangerous tools that might bypass config
        dangerous_tools = {"write_clipboard"}
        if name in dangerous_tools:
            return True

        if name == "execute_command":
            from execution.terminal import validate_command
            return validate_command(
                arguments.get("command"), arguments.get("shell", "powershell")
            ).requires_confirmation
            
        # 2. Check for money/transfer/payment keywords in text inputs or URLs
        consequential_keywords = [
            "buy", "pay", "purchase", "checkout", "transfer", "invest", 
            "submit payment", "send money", "confirm payment", "wire", "trade",
            "post", "publish", "send email", "password", "security setting"
        ]
        
        args_str = " ".join(str(v).lower() for v in arguments.values())
        if any(keyword in args_str for keyword in consequential_keywords):
            return True
            
        # 3. For click_web_element, we might just rely on the LLM flag or if the element is named similarly,
        # but since we only have echo_id here, we heavily rely on the args_str check (e.g. if text is passed) 
        # plus the explicit schema flag for clicks.
        if arguments.get("is_consequential_action") is True:
            return True
            
        return False

    def execute_action(self, name: str, arguments: dict) -> ActionResult:
        start_time = time.perf_counter()
        # Confirmation controls are never accepted from model/tool arguments.
        # Only run_pending_action may authorize a held action after the user
        # confirms it through Brain's normal confirmation flow.
        safe_arguments = dict(arguments or {})
        safe_arguments.pop("bypass_confirmation", None)
        file_write_risk = None
        resolved_write_path = None
        explicit_new_file = False
        if name == "write_file":
            try:
                resolved_write_path = self._validate_write_file_arguments(safe_arguments)
            except (TypeError, ValueError, OSError) as exc:
                return ActionResult(
                    success=False, action=name, error=str(exc), error_type="invalid_path",
                    result=f"Failed to create file: {exc}",
                    duration=time.perf_counter() - start_time,
                )
            overwrite = safe_arguments.get("overwrite", False)
            target_exists = os.path.lexists(resolved_write_path)
            # Some planners set overwrite=True as a write mode even for a
            # genuinely new target. That flag cannot turn a missing target
            # into an overwrite: explicit new-file requests still use the
            # exclusive creator below. Existing targets remain gated.
            file_write_risk = classify_file_write_risk(
                name, target_exists=target_exists,
                overwrite=overwrite and target_exists,
            )
            if target_exists and not overwrite:
                message = "File already exists; it was not changed. Ask to overwrite it if you intend to replace it."
                self._record_tool_result(name, safe_arguments, f"Failed: {message}", False)
                return ActionResult(
                    success=False, action=name, error=message, error_type="file_exists",
                    result=message, duration=time.perf_counter() - start_time,
                )
            explicit_new_file = (
                file_write_risk == FileWriteRisk.CREATE_NEW_FILE
                and len(safe_arguments["content"].encode("utf-8")) <= 1_048_576
                and self._is_explicit_new_file_request(
                    safe_arguments, getattr(self._turn_state, "user_request", "")
                )
            )
        function = TOOL_FUNCTIONS.get(name)
        if function is None:
            return ActionResult(
                success=False, action=name,
                error=f"Tool '{name}' is not available.", error_type="tool_not_found",
                duration=time.perf_counter() - start_time,
            )
        policy = None
        if name == "execute_command":
            try:
                from execution.terminal import validate_command
                policy = validate_command(
                    safe_arguments.get("command"), safe_arguments.get("shell", "powershell")
                )
            except Exception as exc:
                from execution.terminal import rejected_terminal_result
                result = rejected_terminal_result(
                    safe_arguments.get("command"), safe_arguments.get("shell", "powershell"), str(exc)
                )
                self._record_tool_result(name, safe_arguments, result, False)
                return ActionResult(
                    success=False, action=name, error=str(exc),
                    error_type="command_rejected", result=result,
                    duration=time.perf_counter() - start_time,
                )
            is_consequential = policy.requires_confirmation
        else:
            is_consequential = self._is_deterministic_consequential(name, safe_arguments)

        if (name in REQUIRES_CONFIRMATION or is_consequential) and not explicit_new_file:
            self.pending_action = {
                "name": name,
                "arguments": safe_arguments
            }
            if name in {"delete_file", "delete_folder"}:
                target = safe_arguments.get("path", "the requested path")
                confirmation_text = (
                    f"Confirmation required: delete {target}. Reply 'yes' to proceed or 'no' to cancel. Nothing has been deleted yet."
                )
            elif name == "clear_storage_category":
                cat = safe_arguments.get("category", "User Temp")
                drv = safe_arguments.get("drive", "C")
                confirmation_text = (
                    f"Confirm clearing {cat} on {drv}:? Reply 'yes' to proceed or 'no' to cancel. Nothing has been deleted yet."
                )
            elif name == "empty_recycle_bin":
                drv = safe_arguments.get("drive") or "all drives"
                confirmation_text = (
                    f"Confirm emptying Recycle Bin ({drv})? Reply 'yes' to proceed or 'no' to cancel. Nothing has been deleted yet."
                )
            elif name == "restart_pc":
                confirmation_text = (
                    "Confirm restarting your laptop? Reply 'yes' to proceed or 'no' to cancel. Nothing has been changed yet."
                )
            elif name == "shutdown_pc":
                confirmation_text = (
                    "Confirm shutting down your laptop? Reply 'yes' to proceed or 'no' to cancel. Nothing has been changed yet."
                )
            elif name == "execute_command":
                confirmation_text = (
                    f"Confirmation required before running this {policy.risk.value.lower()} terminal command. "
                    "Reply 'yes' to proceed or 'no' to cancel. It has not run yet."
                )
            else:
                confirmation_text = (
                    f"Confirm running {name.replace('_', ' ')}? Reply 'yes' to proceed or 'no' to cancel. Nothing has been changed yet."
                )
            return ActionResult(
                success=False,
                action=name,
                requires_confirmation=True,
                error="Requires user confirmation",
                error_type="confirmation_required",
                result=confirmation_text,
                duration=time.perf_counter() - start_time
            )

        try:
            invoke_arguments = dict(safe_arguments)
            if name == "execute_command":
                invoke_arguments["_tool_executor_authorized"] = True
            if explicit_new_file and name == "write_file":
                from execution.files import create_new_file
                result = create_new_file(
                    invoke_arguments["path"], invoke_arguments["content"]
                )
            else:
                result = function(**invoke_arguments)
            if name == "run_pilot_task" and isinstance(result, str):
                try:
                    p_data = json.loads(result)
                    if isinstance(p_data, dict) and p_data.get("requires_confirmation") and p_data.get("pending_pilot_step"):
                        self.pending_action = {
                            "name": "pilot_confirm",
                            "arguments": dict(p_data["pending_pilot_step"]),
                        }
                        summary_txt = str(p_data.get("summary") or "Confirmation required before executing Pilot step.")
                        self._record_tool_result(name, safe_arguments, summary_txt, False)
                        return ActionResult(
                            success=False,
                            action=name,
                            requires_confirmation=True,
                            error=summary_txt,
                            error_type="confirmation_required",
                            result=summary_txt,
                            duration=time.perf_counter() - start_time,
                        )
                except (TypeError, ValueError):
                    pass
            success, result_error_type, result_error = self._reported_result_status(result)
            self._record_tool_result(name, safe_arguments, result, success)
            return ActionResult(
                success=success,
                action=name,
                error=result_error,
                error_type=result_error_type,
                result=result,
                duration=time.perf_counter() - start_time
            )
        except Exception as e:
            try:
                from execution.terminal import RequiresConfirmationException
                if isinstance(e, RequiresConfirmationException):
                    self.pending_action = {
                        "name": name,
                        "arguments": safe_arguments
                    }
                    return ActionResult(
                        success=False,
                        action=name,
                        requires_confirmation=True,
                        error=str(e),
                        error_type="confirmation_required",
                        result="[This action requires the user to confirm before it actually runs. Tell the user what you're about to do and ask them to confirm - do NOT say it's done yet.]",
                        duration=time.perf_counter() - start_time
                    )
            except ImportError:
                pass

            error_type = getattr(e, "error_type", "execution_error")
            self._record_tool_result(name, safe_arguments, str(e), False)
            return ActionResult(
                success=False,
                action=name,
                error=str(e),
                error_type=error_type,
                retryable=True, # Heuristic
                result=f"Error running tool '{name}': {e}",
                duration=time.perf_counter() - start_time
            )

    def execute(self, name: str, arguments: dict) -> str:
        res = self.execute_action(name, arguments)
        return str(res.result)

    def take_pending(self):
        """Returns the pending action (or None) and clears it - can
        only ever be consumed once."""

        pending = self.pending_action
        self.pending_action = None
        return pending

    def run_pending_action(self, action) -> ActionResult:
        """Actually performs a previously-held action, once the user
        has confirmed it. Returns an ActionResult."""
        start_time = time.perf_counter()
        if action.get("name") == "pilot_confirm":
            try:
                from execution.pilot_mode import execute_confirmed_pilot_step
                result = execute_confirmed_pilot_step(dict(action.get("arguments") or {}))
                self._record_tool_result("pilot_confirm", {}, result, True)
                return ActionResult(
                    success=True,
                    action="pilot_confirm",
                    result=result,
                    duration=time.perf_counter() - start_time,
                )
            except Exception as e:
                return ActionResult(
                    success=False,
                    action="pilot_confirm",
                    error=str(e),
                    error_type="execution_error",
                    result=f"Failed to execute confirmed Pilot step: {e}",
                    duration=time.perf_counter() - start_time,
                )
        function = TOOL_FUNCTIONS.get(action["name"])

        if function is None:
            return ActionResult(
                success=False,
                action=action["name"],
                error=f"Tool '{action['name']}' is not available.",
                error_type="tool_not_found",
                duration=time.perf_counter() - start_time
            )

        try:
            arguments = dict(action.get("arguments") or {})
            arguments.pop("bypass_confirmation", None)
            arguments.pop("_tool_executor_authorized", None)
            if action.get("name") == "execute_command":
                from execution.terminal import validate_command
                policy = validate_command(
                    arguments.get("command"), arguments.get("shell", "powershell")
                )
                if not policy.requires_confirmation:
                    return ActionResult(
                        success=False, action=action["name"],
                        error="This terminal command did not require confirmation.",
                        error_type="invalid_confirmation",
                        duration=time.perf_counter() - start_time,
                    )
                arguments["_tool_executor_authorized"] = True
            # The confirmation has already been granted by Brain. Keep this
            # internal authorization out of model proposals and pending state.
            if action.get("name") != "execute_command" and "bypass_confirmation" in function.__code__.co_varnames:
                arguments["bypass_confirmation"] = True
                
            result = function(**arguments)
            success, result_error_type, result_error = self._reported_result_status(result)
            record_arguments = {key: value for key, value in arguments.items() if not key.startswith("_")}
            self._record_tool_result(action["name"], record_arguments, result, success)
            return ActionResult(
                success=success,
                action=action["name"],
                error=result_error,
                error_type=result_error_type,
                result=result,
                duration=time.perf_counter() - start_time
            )
        except Exception as e:
            error_type = getattr(e, "error_type", "execution_error")
            self._record_tool_result(action["name"], arguments, str(e), False)
            return ActionResult(
                success=False,
                action=action["name"],
                error=str(e),
                error_type=error_type,
                result=f"Error running tool '{action['name']}': {e}",
                duration=time.perf_counter() - start_time
            )

    def run_pending(self, action) -> str:
        """String wrapper for run_pending_action for backwards compatibility."""
        return str(self.run_pending_action(action).result)
