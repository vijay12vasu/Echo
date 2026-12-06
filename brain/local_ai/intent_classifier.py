import re
from typing import Optional
from .models import Intent, IntentMatch

class LocalIntentClassifier:
    def __init__(self):
        # We can eventually load a lightweight ML model here.
        # For now, we rely on deterministic regex matching.
        pass
        
    def classify(self, text: str) -> IntentMatch:
        text_lower = text.strip().lower()
        
        # 1. Deterministic rules
        match = self._apply_deterministic_rules(text_lower)
        if match:
            return match
            
        # 2. (Future) ML Classifier logic would go here
        # e.g., prob = self.ml_model.predict(text_lower)
        # if max(prob) > 0.8: return IntentMatch(...)
        
        # 3. Fallback
        return IntentMatch(intent=Intent.UNKNOWN, confidence=0.0, arguments={}, is_deterministic=False)
        
    def _apply_deterministic_rules(self, text: str) -> Optional[IntentMatch]:
        """
        Applies fast regex rules for common commands.
        """
        
        # WORKFLOW_LIST
        if text in ["list my workflows", "list workflows"]:
            return IntentMatch(Intent.WORKFLOW_EXECUTION, 1.0, {"action": "list"}, True)
            
        # WORKFLOW_EXECUTION
        match = re.match(r"^run my\s+(.+)$", text)
        if match:
            w_name = match.group(1).strip()
            if w_name.endswith("."): w_name = w_name[:-1]
            return IntentMatch(Intent.WORKFLOW_EXECUTION, 1.0, {"action": "run", "workflow_name": w_name}, True)
            
        # WORKFLOW_CREATION
        match = re.match(r"^(?:save this as my|create a workflow called)\s+(.+)$", text)
        if match:
            w_name = match.group(1).strip()
            return IntentMatch(Intent.WORKFLOW_CREATION, 1.0, {"workflow_name": w_name}, True)

        # OPEN_APPLICATION
        match = re.match(r"^(?:open|launch|start|run)\s+(.+)$", text)
        if match:
            app_name = match.group(1).strip()
            # Exclude some things that might be websites or files
            if not app_name.endswith((".com", ".org", ".net", ".txt", ".docx")):
                return IntentMatch(Intent.OPEN_APPLICATION, 1.0, {"app_name": app_name}, True)

        # CLOSE_APPLICATION
        match = re.match(r"^(?:close|quit|exit|kill)\s+(.+)$", text)
        if match:
            app_name = match.group(1).strip()
            return IntentMatch(Intent.CLOSE_APPLICATION, 1.0, {"app_name": app_name}, True)
            
        # CREATE_FOLDER
        match = re.match(r"^(?:create|make)\s+(?:a\s+)?(?:folder|directory)\s+(?:called|named)\s+(.+)$", text)
        if match:
            folder_name = match.group(1).strip()
            return IntentMatch(Intent.CREATE_FOLDER, 1.0, {"folder_path": folder_name}, True)
            
        # CHECK_WINDOWS
        if text in ["check open windows", "list open windows", "what windows are open?", "show open windows"]:
            return IntentMatch(Intent.CHECK_WINDOWS, 1.0, {}, True)
            
        # PROVIDER_SWITCH
        if text in ["go back to automatic", "go back to auto", "let echo choose", "choose the best ai"]:
            return IntentMatch(Intent.PROVIDER_SWITCH, 1.0, {"provider": "auto"}, True)
            
        match = re.match(r"^(?:use|switch to|try)\s+(groq|cerebras|gemini|ollama|auto|local model|local ai)$", text)
        if match:
            provider = match.group(1).strip()
            if provider in ["local model", "local ai"]:
                provider = "ollama"
            return IntentMatch(Intent.PROVIDER_SWITCH, 1.0, {"provider": provider}, True)
            
        # TEST_PROVIDER
        match = re.match(r"^(?:test|see if)\s+(groq|cerebras|gemini|ollama)(?:\s+is working)?$", text)
        if match:
            provider = match.group(1).strip()
            return IntentMatch(Intent.TEST_PROVIDER, 1.0, {"provider": provider}, True)
            
        # CURRENT_PROVIDER
        if text in ["which ai are you using?", "which ai are you using", "what model is this", "what model is this?", "what ai is this", "what ai is this?", "current ai"]:
            return IntentMatch(Intent.CURRENT_PROVIDER, 1.0, {}, True)
            
        # PROVIDER_STATUS
        if text in ["check all my ais", "are my ai providers working?", "provider status", "check my ais", "test all providers"]:
            return IntentMatch(Intent.PROVIDER_STATUS, 1.0, {}, True)
            
        # CACHE_STATUS
        if text in ["cache status", "show cache status", "semantic cache status", "cache info"]:
            return IntentMatch(Intent.CACHE_STATUS, 1.0, {}, True)
            
        # CLEAR_CACHE
        if text in ["clear cache", "clear semantic cache", "empty cache", "flush cache"]:
            return IntentMatch(Intent.CLEAR_CACHE, 1.0, {}, True)
            


        return None
