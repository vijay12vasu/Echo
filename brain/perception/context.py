from dataclasses import dataclass, field
from typing import Optional, Dict, Any, Set
import time
from enum import Enum, auto

class ContextScope(Enum):
    ACTIVE_WINDOW = auto()
    ALL_WINDOWS = auto()
    CLIPBOARD = auto()
    BROWSER = auto()
    SYSTEM_HEALTH = auto()
    IDE_STATE = auto()

@dataclass
class SituationalSnapshot:
    """A lightweight, temporary snapshot of the computer environment."""
    timestamp: float = field(default_factory=time.time)
    
    # Scope tracking
    scopes_gathered: Set[ContextScope] = field(default_factory=set)
    
    # Active application details
    active_app: Optional[str] = None
    active_window_title: Optional[str] = None
    
    # Browser state
    browser_url: Optional[str] = None
    browser_page_title: Optional[str] = None
    
    # General OS state
    clipboard_preview: Optional[str] = None
    battery_percent: Optional[int] = None
    idle_seconds: float = 0.0
    
    # Complex state (populated selectively)
    all_windows: list = field(default_factory=list)
    ide_state: Dict[str, Any] = field(default_factory=dict)
    
    # Invalidation metadata
    _invalidation_hash: str = ""
    
    def calculate_invalidation_hash(self) -> str:
        """Hash representing the core active environment."""
        return f"{self.active_app}|{self.active_window_title}|{self.browser_url}"
        
    def is_stale(self, max_age: float = 15.0) -> bool:
        """Check if this snapshot is too old to be trusted blindly."""
        return (time.time() - self.timestamp) > max_age

    def update_hash(self):
        self._invalidation_hash = self.calculate_invalidation_hash()
        
    def to_dict(self) -> Dict[str, Any]:
        result = {}
        for k, v in self.__dict__.items():
            if isinstance(v, set):
                result[k] = [item.name if hasattr(item, "name") else str(item) for item in v]
            else:
                result[k] = v
        return result
