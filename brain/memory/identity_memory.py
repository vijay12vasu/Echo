import os
import json
import threading
from typing import Optional
from brain.cognition.identity_model import IdentityModel
from config.constants import IDENTITY_FILE

class IdentityMemory:
    """Persists IdentityModel state to disk."""
    
    def __init__(self, file_path: Optional[str] = None):
        self.file = file_path or IDENTITY_FILE
        self._lock = threading.Lock()
        
        # Ensure directory exists
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        
    def save(self, model: IdentityModel):
        """Save the IdentityModel state safely using atomic replacement."""
        with self._lock:
            data = model.to_dict()
            temp_file = self.file + ".tmp"
            try:
                # Remove secrets just in case (though IdentityModel shouldn't have them)
                for key in list(data.keys()):
                    if any(secret in key.lower() for secret in ["password", "token", "key", "secret", "credential"]):
                        del data[key]
                        
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=4)
                # Atomic replace
                os.replace(temp_file, self.file)
            except Exception as e:
                print(f"[IdentityMemory] Failed to persist identity state: {e}")
                
    def load(self) -> IdentityModel:
        """Load the IdentityModel state. Fall back safely on error or missing."""
        with self._lock:
            if not os.path.exists(self.file):
                return IdentityModel()
                
            try:
                with open(self.file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                
                # Check version compatibility
                if data.get("model_version") != IdentityModel.VERSION:
                    print(f"[IdentityMemory] Version mismatch (got {data.get('model_version')}, expected {IdentityModel.VERSION}). Using default.")
                    return IdentityModel()
                    
                return IdentityModel.from_dict(data)
            except Exception as e:
                print(f"[IdentityMemory] Failed to load identity state: {e}. Using default.")
                return IdentityModel()

    def core_identity_summary(self) -> str:
        """Return Echo's unified single-assistant identity description."""
        return self.load().describe_self()
