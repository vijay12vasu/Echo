import json
import time
import threading

class StatusManager:
    """Thread-safe centralized manager for Echo's global status contract."""
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        with cls._lock:
            if not cls._instance:
                cls._instance = super().__new__(cls)
                cls._instance._init_state()
        return cls._instance

    def _init_state(self):
        self._state = {
            "protocol": "1.0",
            "app_name": "EchoAI",
            "presence_state": "startup",
            "task_active": False,
            "requires_confirmation": False,
            "can_cancel": False,
            "error": None,
            "updated_at": time.time(),
            "message": "Starting up..."
        }

    def update_status(self, **kwargs):
        """Update fields and increment updated_at timestamp safely."""
        with self._lock:
            for key, value in kwargs.items():
                if key in self._state:
                    self._state[key] = value
            self._state["updated_at"] = time.time()
            
    def get_status_json(self) -> str:
        """Returns the serialized JSON contract."""
        with self._lock:
            # We copy to prevent any mutation during serialization
            current_state = self._state.copy()
            
            
        try:
            return json.dumps(current_state)
        except Exception as e:
            # Fallback in case of serialization error (should never happen with basic types)
            return json.dumps({
                "protocol": "1.0",
                "app_name": "EchoAI",
                "presence_state": "error",
                "error": f"Status serialization error: {e}",
                "updated_at": time.time()
            })

# Global singleton
status_manager = StatusManager()
