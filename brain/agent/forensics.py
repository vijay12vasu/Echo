import re
from typing import Dict, Any, List
from brain.agent.models import FailureRecord
from config import settings

class FailureForensics:
    """Centralized subsystem for analyzing and recording failures."""

    def __init__(self, memory):
        self.memory = memory

    def _redact_secrets(self, text: str) -> str:
        if not text:
            return ""
        # Redact keys, tokens, passwords
        pattern = re.compile(
            r'(api_key|apikey|token|secret|password|bearer|auth)([\s:=]+)[\'"]?([a-zA-Z0-9\-_]+)[\'"]?',
            re.IGNORECASE
        )
        return pattern.sub(r'\g<1>\g<2>[REDACTED]', text)

    def analyze_failure(self, record: FailureRecord) -> Dict[str, Any]:
        """Analyzes the failure and returns a diagnostic summary."""
        analysis = {
            "probable_cause": "Unknown",
            "evidence": "",
            "confidence": "LOW"
        }

        err = (record.error_message or "").lower()
        stderr = (record.stderr or "").lower()
        stdout = (record.stdout or "").lower()

        if record.error_type == "rate_limit" or "429" in err:
            analysis["probable_cause"] = "API Rate Limit Exceeded"
            analysis["evidence"] = "Provider returned 429 or rate limit error."
            analysis["confidence"] = "HIGH"
        elif record.error_type == "auth_error" or "401" in err or "403" in err:
            analysis["probable_cause"] = "Authentication or Permission Denied"
            analysis["evidence"] = "Provider returned 401/403 or auth error."
            analysis["confidence"] = "HIGH"
        elif record.error_type == "timeout":
            analysis["probable_cause"] = "Network Timeout"
            analysis["evidence"] = "Request exceeded timeout limits."
            analysis["confidence"] = "HIGH"
        elif record.tool == "execute_command":
            if "modulenotfounderror" in stderr:
                analysis["probable_cause"] = "Missing Python dependency"
                analysis["evidence"] = "ModuleNotFoundError detected in stderr."
                analysis["confidence"] = "HIGH"
            elif "not recognized as an internal or external command" in stderr or "command not found" in stderr:
                analysis["probable_cause"] = "Executable not found in PATH"
                analysis["evidence"] = "Command not found error in stderr."
                analysis["confidence"] = "HIGH"
            elif record.exit_code is not None and record.exit_code != 0:
                analysis["probable_cause"] = f"Command failed with exit code {record.exit_code}"
                analysis["evidence"] = "Non-zero exit code."
                analysis["confidence"] = "MEDIUM"
        elif record.error_type == "verification_failure":
            analysis["probable_cause"] = "Action completed but deterministic verification failed"
            analysis["evidence"] = record.verification_result or "Verification returned False."
            analysis["confidence"] = "HIGH"
            
        return analysis

    def record_failure(self, record: FailureRecord):
        """Redacts secrets and persists the failure to the database."""
        if not settings.FAILURE_FORENSICS_ENABLED:
            return

        try:
            # Redact secrets
            record.error_message = self._redact_secrets(record.error_message)
            if record.stdout:
                record.stdout = self._redact_secrets(record.stdout)
            if record.stderr:
                record.stderr = self._redact_secrets(record.stderr)
            if record.command:
                record.command = self._redact_secrets(record.command)

            # Analyze
            analysis = self.analyze_failure(record)
            
            # Convert to dict
            data = record.to_dict()
            data["forensics_analysis"] = analysis
            
            # Persist
            self.memory.failures.add(data)
            
        except Exception as e:
            # Forensics must never crash the main application
            print(f"[FailureForensics] Internal error: {e}")

    def get_recent_failures(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Retrieve recent failures for contextual injection or tool queries."""
        if not settings.FAILURE_FORENSICS_ENABLED:
            return []
        try:
            failures = self.memory.failures.load()
            return failures[-limit:]
        except Exception:
            return []

    def get_failures_by_category(self, category: str) -> List[Dict[str, Any]]:
        if not settings.FAILURE_FORENSICS_ENABLED:
            return []
        failures = self.memory.failures.load()
        return [f for f in failures if f.get("error_type") == category]
