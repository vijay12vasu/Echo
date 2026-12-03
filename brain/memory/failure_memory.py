import os
import json
from datetime import datetime
from typing import List, Dict, Any

class FailureMemory:
    """Persistent storage for FailureForensics."""

    def __init__(self, db_path: str = "database/failures.json"):
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._ensure_exists()

    def _ensure_exists(self):
        if not os.path.exists(self.db_path):
            with open(self.db_path, "w") as f:
                json.dump([], f)

    def load(self) -> List[Dict[str, Any]]:
        if not os.path.exists(self.db_path):
            return []
        try:
            with open(self.db_path, "r") as f:
                return json.load(f)
        except Exception:
            return []

    def save(self, failures: List[Dict[str, Any]]):
        try:
            with open(self.db_path, "w") as f:
                json.dump(failures, f, indent=4)
        except Exception as e:
            print(f"[FailureMemory] Failed to save failures: {e}")

    def add(self, failure_dict: Dict[str, Any]):
        failures = self.load()
        failures.append(failure_dict)
        # Keep only the last 1000 records to prevent bloating
        if len(failures) > 1000:
            failures = failures[-1000:]
        self.save(failures)

    def clear(self):
        self.save([])
