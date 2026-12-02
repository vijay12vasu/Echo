from enum import Enum
import re

class TaskComplexity(Enum):
    DIRECT_RESPONSE = "direct_response"    # No multi-step planning, simple questions
    SINGLE_ACTION = "single_action"        # One capability/tool is sufficient
    SHORT_WORKFLOW = "short_workflow"      # A small ordered sequence
    COMPLEX_TASK = "complex_task"          # Requires explicit planning, state tracking and possible replanning

class ExecutiveGate:
    """
    Lightweight decision layer before expensive planning.
    Estimates task complexity based on deterministic heuristics.
    """
    
    ACTION_VERBS = {
        "open", "launch", "start", "close", "kill", "create", "make", 
        "write", "run", "search", "find", "read", "delete", "remove", 
        "send", "click", "type", "move", "copy", "paste", "rename", "execute",
        "save", "list", "fetch", "get", "check", "research", "investigate",
        "debug", "troubleshoot", "analyze", "compile", "build",
        "change", "modify", "update", "edit", "add", "go", "navigate", 
        "inspect", "tell", "summarize", "describe", "explain"
    }

    SEQUENTIAL_MARKERS = [
        " and then ", " next ", " finally ", " after that ", " step 1 ", " first ", " second ", " then "
    ]
    
    COMPLEXITY_MARKERS = [
        "research", "investigate", "figure out", "debug", "troubleshoot", "fix the bug", 
        "analyze", "compare", "compile", "build"
    ]

    def estimate_complexity(self, prompt: str) -> TaskComplexity:
        """
        Estimates the complexity of a user request to avoid unnecessary LLM planning.
        """
        prompt_lower = prompt.lower().strip()
        
        # 1. Determine if it's an action at all
        has_action = self._has_action_intent(prompt_lower)
        
        if not has_action:
            return TaskComplexity.DIRECT_RESPONSE
            
        # 2. Check for explicit complex keywords (e.g. "research")
        if any(marker in prompt_lower for marker in self.COMPLEXITY_MARKERS):
            return TaskComplexity.COMPLEX_TASK
            
        # 3. Count objectives/steps
        num_sequences = 0
        temp_prompt = prompt_lower
        for marker in self.SEQUENTIAL_MARKERS:
            if marker in temp_prompt:
                num_sequences += 1
                temp_prompt = temp_prompt.replace(marker, " ")
        
        # Determine number of distinct action verbs
        words = set(re.findall(r'\b\w+\b', prompt_lower))
        action_count = len(words.intersection(self.ACTION_VERBS))
        
        if num_sequences >= 2 or action_count >= 3:
            return TaskComplexity.COMPLEX_TASK
            
        if num_sequences == 1 or action_count == 2:
            return TaskComplexity.SHORT_WORKFLOW
            
        return TaskComplexity.SINGLE_ACTION

    def _has_action_intent(self, prompt_lower: str) -> bool:
        """Detects if the user is explicitly requesting a computer action."""
        first_word = prompt_lower.split()[0] if prompt_lower.split() else ""
        if first_word in self.ACTION_VERBS:
            return True
            
        if prompt_lower.startswith("can you ") or prompt_lower.startswith("could you ") or prompt_lower.startswith("please ") or prompt_lower.startswith("could we "):
            for verb in self.ACTION_VERBS:
                if f" {verb} " in f" {prompt_lower} ":
                    return True
                    
        task_phrases = ["set up", "configure", "install", "download", "remind me"]
        if any(phrase in prompt_lower for phrase in task_phrases):
            return True
            
        if prompt_lower.startswith("i'm using ") or prompt_lower.startswith("we're using "):
            return False
            
        return False
