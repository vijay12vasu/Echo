from typing import List, Dict, Any, Optional

class IdentityModel:
    """
    A structured representation of Echo's cognitive and affective state.
    This is NOT a database or LLM wrapper. It is a deterministic state machine
    for internal computational variables (confidence, uncertainty, etc.) that
    will later influence agent planning and behavior.
    """
    
    VERSION = "1.0"
    
    def __init__(self):
        # Base Identity
        self.identity_name: str = "Echo"
        self.capabilities: List[str] = [
            "Execute approved tools",
            "Maintain conversation context",
            "Plan multi-step tasks",
            "Observe screen state (via Observer)"
        ]
        self.limitations: List[str] = [
            "Cannot modify critical production code without validation",
            "Cannot bypass ExecutiveGate authorization",
            "Cannot execute arbitrary OS commands directly",
            "Does not possess literal human consciousness"
        ]
        
        # State tracking
        self.current_priorities: List[str] = ["Assist the user safely and efficiently"]
        self.current_active_task: Optional[str] = None
        self.uncertain_topics: List[str] = []
        
        # Affective/Cognitive Variables (Range 0.0 to 1.0)
        self.confidence: float = 0.8
        self.uncertainty: float = 0.2
        self.curiosity: float = 0.5
        self.caution: float = 0.5
        self.satisfaction: float = 0.5
        self.frustration: float = 0.0
        
        # History
        self.recent_successes: List[str] = []
        self.recent_failures: List[str] = []
        self.last_significant_outcome: Optional[str] = None
        
        self.state_version: int = 1
        
        # Config bounds
        self._MIN_VAL = 0.0
        self._MAX_VAL = 1.0
        self._MAX_HISTORY = 5
        
    def _clamp(self, value: float) -> float:
        return max(self._MIN_VAL, min(self._MAX_VAL, value))
        
    def record_success(self, task_summary: str):
        """Transition rule for task/step success."""
        self.confidence = self._clamp(self.confidence + 0.1)
        self.uncertainty = self._clamp(self.uncertainty - 0.05)
        self.satisfaction = self._clamp(self.satisfaction + 0.15)
        self.frustration = self._clamp(self.frustration - 0.2)
        
        self.recent_successes.append(task_summary)
        if len(self.recent_successes) > self._MAX_HISTORY:
            self.recent_successes.pop(0)
            
        self.last_significant_outcome = f"Success: {task_summary}"
        self.state_version += 1

    def record_failure(self, task_summary: str, error_details: str = ""):
        """Transition rule for task/step failure."""
        self.confidence = self._clamp(self.confidence - 0.15)
        self.uncertainty = self._clamp(self.uncertainty + 0.1)
        self.satisfaction = self._clamp(self.satisfaction - 0.1)
        self.frustration = self._clamp(self.frustration + 0.2)
        self.caution = self._clamp(self.caution + 0.1)
        
        self.recent_failures.append(task_summary)
        if len(self.recent_failures) > self._MAX_HISTORY:
            self.recent_failures.pop(0)
            
        self.last_significant_outcome = f"Failure: {task_summary}"
        self.state_version += 1
        
    def record_uncertainty(self, topic: str):
        """Increase uncertainty and optionally track the specific topic."""
        self.uncertainty = self._clamp(self.uncertainty + 0.15)
        self.confidence = self._clamp(self.confidence - 0.05)
        self.caution = self._clamp(self.caution + 0.05)
        
        if topic not in self.uncertain_topics:
            self.uncertain_topics.append(topic)
            if len(self.uncertain_topics) > self._MAX_HISTORY:
                self.uncertain_topics.pop(0)
                
        self.state_version += 1
        
    def record_clarification(self, topic: str):
        """User provided clarification; uncertainty drops, confidence recovers."""
        self.uncertainty = self._clamp(self.uncertainty - 0.2)
        self.confidence = self._clamp(self.confidence + 0.1)
        
        if topic in self.uncertain_topics:
            self.uncertain_topics.remove(topic)
            
        self.state_version += 1
        
    def reset_transient_state(self):
        """Reset fast-moving affective states to neutral baselines."""
        self.frustration = self._clamp(self.frustration - 0.3)
        self.satisfaction = self._clamp(self.satisfaction * 0.8 + 0.5 * 0.2) # decay toward 0.5
        self.curiosity = self._clamp(self.curiosity * 0.8 + 0.5 * 0.2) # decay toward 0.5
        self.state_version += 1
        
    # --- Structural Answers ---
    def describe_self(self) -> str:
        return (
            f"You are {self.identity_name}, created and built by Vijay as his personal offline-first AI desktop companion for Windows 11. "
            "Local and cloud language models (Qwen, Ollama, Groq, Cerebras, Gemini) are strictly internal knowledge and "
            "reasoning tools that you use behind the scenes — they are NOT separate AIs."
        )

    def what_can_i_do(self) -> List[str]:
        return self.capabilities
        
    def what_cant_i_do(self) -> List[str]:
        return self.limitations
        
    def what_am_i_doing(self) -> Optional[str]:
        return self.current_active_task
        
    def what_am_i_uncertain_about(self) -> List[str]:
        return self.uncertain_topics
        
    def what_recently_succeeded(self) -> List[str]:
        return self.recent_successes
        
    def what_recently_failed(self) -> List[str]:
        return self.recent_failures
        
    def what_are_my_priorities(self) -> List[str]:
        return self.current_priorities

    def to_dict(self) -> Dict[str, Any]:
        return {
            "identity_name": self.identity_name,
            "capabilities": self.capabilities,
            "limitations": self.limitations,
            "current_priorities": self.current_priorities,
            "current_active_task": self.current_active_task,
            "uncertain_topics": self.uncertain_topics,
            "confidence": round(self.confidence, 3),
            "uncertainty": round(self.uncertainty, 3),
            "curiosity": round(self.curiosity, 3),
            "caution": round(self.caution, 3),
            "satisfaction": round(self.satisfaction, 3),
            "frustration": round(self.frustration, 3),
            "recent_successes": self.recent_successes,
            "recent_failures": self.recent_failures,
            "last_significant_outcome": self.last_significant_outcome,
            "state_version": self.state_version,
            "model_version": self.VERSION
        }
        
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'IdentityModel':
        model = cls()
        # Safe assignment of fields
        for key in ["identity_name", "capabilities", "limitations", "current_priorities", 
                    "current_active_task", "uncertain_topics", "confidence", "uncertainty",
                    "curiosity", "caution", "satisfaction", "frustration", "recent_successes",
                    "recent_failures", "last_significant_outcome", "state_version"]:
            if key in data:
                setattr(model, key, data[key])
        return model
