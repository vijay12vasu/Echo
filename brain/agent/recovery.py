"""
Recovery analysis for failed agent steps.

Classifies failures, determines whether recovery is possible, and
suggests a strategy.  Reuses the existing ProviderHealthManager
failure signals where applicable.
"""

from .models import FailureCategory


class RecoveryAnalyzer:
    """Lightweight failure classification and recovery strategy."""

    # Tools where blind retry could cause damage
    DESTRUCTIVE_TOOLS = frozenset({
        "execute_command", "delete_file", "delete_folder", "click_at",
        "drag_to", "press_key", "move_file", "rename_file", "write_file", "append_file"
    })

    # -----------------------------------------------------------------
    # Classification
    # -----------------------------------------------------------------

    def classify(self, tool_name: str, error_text: str) -> FailureCategory:
        """Determine the failure category from the error output."""
        err = error_text.lower()

        if "cancelled" in err or "cancellation" in err:
            return FailureCategory.CANCELLATION

        if "timed out" in err or "timeout" in err:
            return FailureCategory.TIMEOUT

        if "rate limit" in err or "429" in err or "quota" in err or "network" in err or "connection" in err:
            return FailureCategory.TRANSIENT
            
        if "requires user confirmation" in err or "confirmation required" in err:
            return FailureCategory.CONFIRMATION_REQUIRED

        if "permission" in err or "access denied" in err:
            return FailureCategory.PERMISSION_REQUIRED
            
        if "not found" in err or "does not exist" in err or "no longer visible" in err or "element changed" in err:
            return FailureCategory.STATE_CHANGED

        if "unavailable" in err or "not reachable" in err:
            return FailureCategory.UNAVAILABLE_RESOURCE

        if "not supported" in err or "unsupported" in err:
            return FailureCategory.UNSUPPORTED_ACTION
            
        if "missing parameter" in err or "ambiguous" in err or "need more info" in err:
            return FailureCategory.MISSING_INFORMATION
            
        if "verification failed" in err or "invalid usage" in err or "unrecognized arguments" in err or "tool error" in err or "validation" in err:
            return FailureCategory.WRONG_STRATEGY
            
        if "fatal" in err or "critical" in err or "unrecoverable" in err:
            return FailureCategory.HARD_FAILURE
            
        if tool_name:
            return FailureCategory.WRONG_STRATEGY
            
        return FailureCategory.UNKNOWN

    # -----------------------------------------------------------------
    # Recoverability
    # -----------------------------------------------------------------

    # Categories that are never recoverable by simple retry
    _UNRECOVERABLE = frozenset({
        FailureCategory.PERMISSION_REQUIRED,
        FailureCategory.HARD_FAILURE,
        FailureCategory.MISSING_INFORMATION,
        FailureCategory.CANCELLATION,
        FailureCategory.CONFIRMATION_REQUIRED,
        FailureCategory.UNSUPPORTED_ACTION
    })

    def can_recover(self, category: FailureCategory,
                    tool_name: str,
                    attempt: int,
                    max_attempts: int) -> bool:
        """Decide whether recovery should be attempted."""
        from config.settings import AUTO_RECOVERY_ENABLED
        if not AUTO_RECOVERY_ENABLED:
            return False
            
        if attempt >= max_attempts:
            return False
        if category in self._UNRECOVERABLE:
            return False
        if tool_name in self.DESTRUCTIVE_TOOLS and category != FailureCategory.TRANSIENT:
            # Destructive tools are never blindly retried unless it's a pure network/timeout issue
            return False
        return True

    # -----------------------------------------------------------------
    # Strategy
    # -----------------------------------------------------------------

    def suggest_strategy(self, category: FailureCategory) -> str:
        """Return a short string describing the recovery approach."""
        strategies = {
            FailureCategory.TRANSIENT: "wait_and_retry",
            FailureCategory.TIMEOUT: "wait_and_retry",
            FailureCategory.STATE_CHANGED: "replan",
            FailureCategory.UNAVAILABLE_RESOURCE: "replan",
            FailureCategory.WRONG_STRATEGY: "replan",
            FailureCategory.MISSING_INFORMATION: "ask_user",
            FailureCategory.PERMISSION_REQUIRED: "wait_for_permission",
            FailureCategory.CONFIRMATION_REQUIRED: "wait_for_permission",
            FailureCategory.HARD_FAILURE: "fail",
            FailureCategory.CANCELLATION: "fail",
            FailureCategory.UNSUPPORTED_ACTION: "fail",
            FailureCategory.UNKNOWN: "fail",
        }
        return strategies.get(category, "fail")
