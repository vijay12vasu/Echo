import time
import threading
from typing import Dict, Any, Optional

from brain.presence.event_bus import PresenceEventBus, PresenceEvent
from brain.ai.router import AIRouter

class ExperienceLearner:
    """
    Listens to task events and extracts reusable procedural knowledge.
    Follows Memory V2 principles: does not store every task, only extracts
    meaningful lessons, and uses a deterministic confidence model.
    """
    def __init__(self, ai_router: AIRouter, memory):
        self.ai = ai_router
        self.memory = memory
        self.bus = PresenceEventBus()
        
        # Subscribe to task completion and failure events
        self.bus.subscribe("task_completed", self._on_task_completed)
        self.bus.subscribe("task_failed", self._on_task_completed)

    def _on_task_completed(self, event: PresenceEvent):
        # Run asynchronously so we don't block the event bus
        outcome = "SUCCESS" if event.type == "task_completed" else "FAILURE"
        threading.Thread(target=self._process_experience, args=(event, outcome), daemon=True).start()

    def _process_experience(self, event: PresenceEvent, outcome: str):
        data = event.data
        task_str = data.get("task", "")
        run_id = data.get("run_id", "")
        
        if not task_str or len(task_str) < 10:
            return # Too trivial to learn from
            
        # Let the dust settle
        time.sleep(1.0)
        
        # Find the most recent task
        task_state = None
        try:
            data = self.memory.tasks._load_all()
            history = data.get("history", [])
            for t in history:
                if t.get("run_id") == run_id:
                    task_state = t
                    break
        except Exception as e:
            print(f"[ExperienceLearner] Failed to load task for learning: {e}")
            return
                    
        # If we can't find it or it has very few steps, ignore it
        if not task_state:
            return
            
        steps = task_state.get("actions", [])
        if not steps and outcome == "SUCCESS":
            return # Trivial success with no actions
            
        # Prepare context for extraction
        context_dump = f"Task: {task_str}\nOutcome: {outcome}\n\nActions Taken:\n"
        for s in steps:
            context_dump += f"- Tool: {s.get('action')} | Args: {s.get('args_summary')}\n  Result: {s.get('result', '')[:100]}\n"
            
        failures = task_state.get("failures", [])
        if failures:
            context_dump += f"\nFailures Encountered:\n"
            for f in failures:
                context_dump += f"- {f}\n"

        prompt = f"""
You are Echo's Experience Learning Module.
Review the following task execution log.

{context_dump}

Determine if this task contains a reusable, meaningful lesson for the future (e.g., a specific tool combination that works well, a workaround for a failure, or a proven workflow).

If there is NO meaningful reusable lesson (e.g. just a simple search, a normal command execution, or a trivial failure), respond exactly with: NO_LESSON

If there IS a meaningful lesson, extract it into this EXACT format:

Goal: <brief description of what was attempted>
Approach: <brief description of the strategy used>
Capabilities: <list of tools used>
Outcome: {outcome}
Finding: <what was discovered>
Recovery: <what recovery was used, if any, else None>
Lesson: <concise, actionable advice for the future>
"""
        
        # Use a fast local model for extraction to avoid cloud costs and preserve privacy
        try:
            # We want to force it to use local if possible, but router handles it
            result = self.ai.generate(prompt, prompt)
            
            if "NO_LESSON" in result or len(result) < 20:
                return
                
            # Parse the structured response
            parsed = self._parse_experience(result)
            if parsed and parsed.get("lesson") and len(parsed["lesson"]) > 10:
                
                project = self.memory.profile_data().get("current_project", "default")
                
                # Store in KnowledgeBase
                self.memory.knowledge.add_experience(
                    scope="CURRENT_PROJECT", # Default to project scope
                    project=project,
                    goal=parsed.get("goal", task_str),
                    approach=parsed.get("approach", ""),
                    capabilities_used=parsed.get("capabilities", ""),
                    outcome=outcome,
                    important_finding=parsed.get("finding", ""),
                    recovery_used=parsed.get("recovery", ""),
                    reusable_lesson=parsed.get("lesson", ""),
                    confidence=0.5 # Default starting confidence
                )
                print(f"[ExperienceLearner] Learned new experience for project: {project}")
                
        except Exception as e:
            print(f"[ExperienceLearner] Failed to process experience: {e}")

    def _parse_experience(self, text: str) -> Dict[str, str]:
        parsed = {}
        current_key = None
        current_value = []
        
        for line in text.split('\n'):
            line = line.strip()
            if not line:
                continue
                
            if ":" in line and line.split(":", 1)[0].lower() in ["goal", "approach", "capabilities", "outcome", "finding", "recovery", "lesson"]:
                if current_key:
                    parsed[current_key] = " ".join(current_value).strip()
                
                parts = line.split(":", 1)
                current_key = parts[0].lower()
                current_value = [parts[1].strip()]
            elif current_key:
                current_value.append(line)
                
        if current_key:
            parsed[current_key] = " ".join(current_value).strip()
            
        return parsed
