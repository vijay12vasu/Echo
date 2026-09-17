import json
from typing import Dict, Optional
from .models import Plan, PlanStep
from brain.ai.registry import CapabilityRegistry

class Planner:
    def __init__(self, ai_router, memory=None):
        self.ai = ai_router
        self.registry = CapabilityRegistry()
        self.memory = memory

    def create_plan(self, user_request: str, context: Optional[Dict] = None) -> Plan:
        plan = Plan(goal=user_request)
        
        capabilities = self.registry.select_capabilities_for_task(user_request, is_offline=self.ai.force_local_mode)
        schemas = self.registry.get_schemas_for_capabilities(capabilities)
        tools_json = json.dumps([t["function"] for t in schemas], indent=2)
        
        # Phase 4: Experience Retrieval
        experience_str = ""
        if self.memory and hasattr(self.memory.knowledge, 'search_experiences'):
            project = None
            if hasattr(self.memory, 'profile_data'):
                project = self.memory.profile_data().get("current_project")
                
            experiences = self.memory.knowledge.search_experiences(user_request, active_project=project, limit=2)
            if experiences:
                experience_str = "RELEVANT PAST EXPERIENCES (LEARNED LESSONS):\n"
                for ex in experiences:
                    experience_str += f"- Goal: {ex.get('goal', '')}\n"
                    if ex.get("reusable_lesson"):
                        experience_str += f"  Lesson: {ex.get('reusable_lesson')}\n"
        
        prompt = f"""
You are the Echo autonomous task planner.
Break the following goal into sequential, actionable steps.
For each step, specify which tool to use and its exact arguments.

Available Tools:
{tools_json}

Goal: {user_request}
Context: {context or {}}

{experience_str}

CRITICAL UI RULES:
- ALWAYS prefer semantic UI tools (`click_element`, `type_into_element`, `inspect_ui`) over physical ones for native apps.
- When the user explicitly asks to open an installed desktop application or browser (e.g., "Open Chrome and search for X"), use `open_application` and pass the URL or query in the `arguments` field. 
- Playwright tools (`open_url`, `inspect_webpage`, etc.) are ONLY for background autonomous web tasks, NOT for launching the user's personal browser.
- ONLY use `click_at` or `type_text` if you have exact coordinates or if semantic tools repeatedly fail.
- Do NOT guess coordinates.
- NEVER blindly click at hardcoded coordinates like (960, 600) unless explicitly given.

IDEMPOTENCY RULES (VERY IMPORTANT):
- If the Context or Goal indicates this is a RESUMED or REPLANNED task, DO NOT blindly repeat completed actions.
- Generate ONLY the REMAINING required actions.
- Avoid destructive duplicate actions (e.g. creating a folder that already exists, opening an application that is already open).
- Check the current state of the environment before acting.

FILESYSTEM SEMANTICS (CRITICAL):
- Filesystem operations (create, write, read) are completely separate from Window operations (focus, open).
- Do NOT generate a `focus_window`, `list_open_windows`, `open_application`, `type_text`, or `click_at` step after or instead of a filesystem action (like `write_file`) unless the user explicitly requested GUI automation.
- To create a file and write to it, ALWAYS use the `write_file` tool directly. Do not open Notepad and type.

Return a valid JSON object EXACTLY matching this schema:
{{
    "steps": [
        {{
            "description": "Human readable description of the step",
            "tool_name": "name_of_tool_to_use",
            "arguments": {{"key": "value"}}
        }}
    ]
}}
Do NOT output any markdown tags (like ```json). Just the raw JSON object.
"""
        response = self.ai.generate("planning", prompt)
        
        try:
            import re
            cleaned = response.strip()
            
            # Find the JSON block even if there is surrounding text
            json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', cleaned, re.DOTALL)
            if json_match:
                cleaned = json_match.group(1)
            else:
                # Fallback: just look for the first { and last }
                start_idx = cleaned.find('{')
                end_idx = cleaned.rfind('}')
                if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                    cleaned = cleaned[start_idx:end_idx+1]
                
            data = json.loads(cleaned.strip())
            for step_data in data.get("steps", []):
                step = PlanStep(
                    description=step_data.get("description", "Unnamed step"),
                    tool_name=step_data.get("tool_name"),
                    arguments=step_data.get("arguments", {})
                )
                plan.steps.append(step)
        except Exception as e:
            print(f"Planner JSON parsing failed: {e}")
            print(f"Raw response was: {response}")
            # Return empty plan so orchestrator handles the failure cleanly
            
        return plan
