import time
from typing import Dict, Any, List
from brain.memory.memory import Memory

class ContextAnalyzer:
    def __init__(self, memory: Memory):
        self.memory = memory
        from brain.memory.knowledge_base import KnowledgeBase
        self.kb = KnowledgeBase(start_background=False)
        
    def _needs_deep_retrieval(self, message: str) -> bool:
        """Heuristics to determine if long-term retrieval is necessary."""
        msg_lower = message.lower().strip()
        
        # Temporal references
        temporal_markers = [
            "yesterday", "last week", "earlier", "before", "previously",
            "last time", "last night", "what we did", "what we were doing",
            "what did we", "what happened", "what we changed", "where we left off",
            "where did we"
        ]
        if any(marker in msg_lower for marker in temporal_markers):
            return True
            
        import re
        # Ambiguous entity references
        reference_markers = [
            r"\bthat\b", r"\bthis\b", r"\bit\b", r"\bthose\b", r"\bthese\b", r"\bthem\b", 
            r"\bagain\b", r"\bstill\b", r"\byet\b", r"\bnow\b", r"same issue", 
            r"the problem", r"the thing", r"fix it", r"go back to that", r"try again",
            r"the previous one", r"this one", r"that problem", r"the bug",
            r"the login", r"the app", r"the project", r"did it work",
            r"try it again", r"what about"
        ]
        for marker in reference_markers:
            if re.search(marker, msg_lower):
                return True
            
        # Continuations
        continuation_words = ["continue", "resume", "what now", "how's it going", "what's next", "what should we", "what was i"]
        if any(w in msg_lower for w in continuation_words):
            return True
            
        # Project specific references
        project_words = ["bug", "issue", "error", "problem", "app", "project", "task", "thing"]
        if any(w in msg_lower.split() for w in project_words):
            return True
            
        return False

    def build_history_context(self, message: str, project: str) -> str:
        """
        Combines immediate short-term memory with relevant long-term memories.
        Maintains a strict context budget.
        """
        retrieval_started = time.perf_counter()
        context_parts = []
        
        # 1. Retrieve Relevant Memories (Long-term)
        if self._needs_deep_retrieval(message):
            query = message
            
            # Phase C: Query Expansion
            if project:
                # Boost project relevance
                query += f" {project}"
                
                # Automatically append active topic/focus to the query for coreference resolution
                proj_data = self.memory.project_data().get(project, {})
                if proj_data:
                    focus = proj_data.get('current_focus', '')
                    if focus and focus.lower() not in ["none", ""]:
                        query += f" {focus}"
                    problems = proj_data.get('recent_problems', [])
                    if problems:
                        query += f" {' '.join(problems[:2])}"

            # Phase F/v1.2: Expand using multi-topic stack and active state
            if hasattr(self, 'conversation_state'):
                expand_fn = getattr(self.conversation_state, "expand_query", None)
                if callable(expand_fn):
                    query = expand_fn(query)
                else:
                    state = self.conversation_state.get_context()
                    if state.get("current_task"):
                        query += f" {state['current_task']}"
                    if state.get("current_topic"):
                        query += f" {state['current_topic']}"
                        
            results = self.kb.search_conversations(query, limit=4, active_project=project)
            
            if results:
                context_parts.append("--- RELEVANT PAST CONVERSATIONS (RETRIEVED) ---")
                for res in results:
                    time_str = res.get('timestamp', 'unknown time')
                    conf = res.get('confidence', 'low')
                    if res.get('type') == 'summary':
                        context_parts.append(f"[{time_str}] Summary ({res.get('project', 'unknown')}) [Conf: {conf}]: {res.get('summary_text', '')}")
                    else:
                        context_parts.append(f"[{time_str}] ({res.get('project', 'unknown')}) [Conf: {conf}] User: {res.get('user_msg', '')} -> Echo: {res.get('ai_reply', '')}")
                context_parts.append("") # spacer
                
            # Phase 4: Experience Retrieval
            if hasattr(self.memory.knowledge, 'search_experiences'):
                exp_results = self.memory.knowledge.search_experiences(query, active_project=project, limit=2)
                if exp_results:
                    context_parts.append("--- RELEVANT PAST EXPERIENCES (LEARNED LESSONS) ---")
                    for ex in exp_results:
                        conf = ex.get('confidence', 0.5)
                        context_parts.append(f"Goal: {ex.get('goal', '')}")
                        if ex.get('important_finding'):
                            context_parts.append(f"Finding: {ex.get('important_finding')}")
                        if ex.get('reusable_lesson'):
                            context_parts.append(f"Lesson: {ex.get('reusable_lesson')} [Confidence: {conf:.2f}]")
                        context_parts.append("") # spacer
                
        # 2. Recent Conversation (Short-term)
        recent_raw = self.memory.recent_conversation()
        # Only a few recent exchanges are needed for a follow-up. Tool items
        # are stored separately as structured result context.
        budget_limit = 6
        recent_to_show = recent_raw[-budget_limit:]
        
        if recent_to_show:
            context_parts.append("--- IMMEDIATE RECENT CONVERSATION ---")
            for item in recent_to_show:
                context_parts.append(f"User: {item['user']}\nEcho: {item['assistant']}")
                
        if not context_parts:
            print(
                f"[ContextAnalyzer Profiling] memory retrieval took: "
                f"{time.perf_counter() - retrieval_started:.3f}s"
            )
            return "No previous conversation history."
            
        full_context = "\n".join(context_parts)
        # Cap to approximately 4000 characters to ensure we fit in Groq's small context window
        # while leaving room for the rest of the prompt and tools.
        if len(full_context) > 4000:
            print(
                f"[ContextAnalyzer Profiling] memory retrieval took: "
                f"{time.perf_counter() - retrieval_started:.3f}s"
            )
            return full_context[-4000:]
        print(
            f"[ContextAnalyzer Profiling] memory retrieval took: "
            f"{time.perf_counter() - retrieval_started:.3f}s"
        )
        return full_context

    def analyze(self, user_message: str, current_project: str = None, context: Dict[str, Any] = None,
                intent_assessment=None) -> Dict[str, Any]:
        """
        Analyzes the message and returns the structured historical and situational context.
        Uses intent classification to selectively include task/memory context.
        """
        analysis_started = time.perf_counter()
        if context is None:
            context = {}

        from brain.cognition.intent_classifier import Intent, IntentClassifier
        msg_lower = user_message.lower().strip()
        import re
        assessment = intent_assessment or IntentClassifier().classify(user_message)
        intent_map = {
            Intent.GREETING: "FAST_CONVERSATION",
            Intent.CASUAL_CONVERSATION: "CASUAL_CONVERSATION",
            Intent.EMOTIONAL_EXPRESSION: "EMOTIONAL_EXPRESSION",
            Intent.REQUEST_FOR_ADVICE: "REQUEST_FOR_ADVICE",
            Intent.GENERAL_QUESTION: "INDEPENDENT_REQUEST",
            Intent.REQUEST_FOR_ACTION: "INDEPENDENT_REQUEST",
            Intent.TASK_CONTINUATION: "TASK_CONTINUATION",
            Intent.CLARIFICATION: "INDEPENDENT_REQUEST",
            Intent.CONFIRMATION_RESPONSE: "CONFIRMATION_RESPONSE",
            Intent.CANCELLATION: "CANCELLATION",
            Intent.UNKNOWN: "CASUAL_CONVERSATION",
        }
        intent = intent_map.get(assessment.intent, "CASUAL_CONVERSATION")
        if re.fullmatch(r"[\d\s+\-*/().]+", msg_lower):
            intent = "INDEPENDENT_REQUEST"
            
        # 2. Build History based on intent
        if (
            intent in ["FAST_CONVERSATION", "CONFIRMATION_RESPONSE", "CANCELLATION", "EMOTIONAL_EXPRESSION"]
            or (intent == "INDEPENDENT_REQUEST" and not self._needs_deep_retrieval(user_message))
            or re.fullmatch(r"[\d\s+\-*/().]+", msg_lower)
        ):
            history_context = "No prior messages needed for this standalone conversation." # Bypass history
        else:
            history_context = self.build_history_context(user_message, current_project)

        result_context = ""
        uses_recent_result = bool(
            getattr(assessment, "referent_available", False)
            or re.search(r"\b(?:file|folder|document)\b", msg_lower)
        )
        if intent == "TASK_CONTINUATION" and uses_recent_result and hasattr(self.memory, "conversation"):
            try:
                saved = self.memory.conversation.latest_tool_result(list_result=None)
                if saved:
                    result = saved["result"]
                    items = result.get("entities", [])[:10]
                    lines = [f"Operation: {result.get('operation', result.get('tool', 'unknown'))}"]
                    if result.get("path"):
                        lines.append(f"Path: {result['path']}")
                    lines.append(f"Count: {result.get('count', len(items))}")
                    for item in items:
                        lines.append(
                            f"{item.get('index')}. {item.get('type')}: {item.get('name')} — {item.get('path')}"
                        )
                    result_context = "\n".join(lines)
            except Exception:
                result_context = ""
        
        # 3. Build Situational Context based on intent
        situation_parts = []

        # Short follow-ups can refer to an event surfaced by PresenceEngine.
        # Keep that context explicit instead of fabricating a chat exchange.
        if re.fullmatch(r"(?:why|why\?|what happened|what happened\?|tell me more|details|details\?)", msg_lower):
            try:
                latest_event = self.memory.events.latest_proactive()
                if latest_event:
                    situation_parts.append(
                        "Most recent SYSTEM EVENT: " + str(latest_event.get("message", ""))[:500]
                    )
            except Exception:
                pass
        
        if current_project and intent not in ["FAST_CONVERSATION", "CONFIRMATION_RESPONSE", "CANCELLATION"]:
            situation_parts.append(f"Active Project: {current_project}")
            proj_data = self.memory.project_data().get(current_project, {})
            if proj_data:
                focus = proj_data.get('current_focus')
                if focus and focus.lower() not in ["none", ""]:
                    situation_parts.append(f"Project Focus: {focus}")
                problems = proj_data.get('recent_problems', [])
                if problems:
                    situation_parts.append(f"Recent Problems: {', '.join(problems)}")
                decisions = proj_data.get('decisions', [])
                if decisions:
                    situation_parts.append(f"Key Decisions: {', '.join(decisions)}")
        
        # Build Task Context
        if hasattr(self.memory, 'tasks') and intent in ["TASK_CONTINUATION", "MEMORY_REFERENCE"]:
            active_task = self.memory.tasks.get_summary()
            if active_task:
                situation_parts.append(f"Active Autonomous Task: {active_task['original_task']} ({active_task['status']}) - Step {active_task['step']}/{active_task['total_steps']}")
            recent_summary_fn = getattr(self.memory.tasks, "get_recent_completed_summary", None)
            if callable(recent_summary_fn):
                completed_task = recent_summary_fn()
                if completed_task:
                    details = [
                        f"Most Recent Completed Task (ID {completed_task['task_id']}): {completed_task['original_task']}",
                        f"Result: {completed_task['result']}",
                    ]
                    details.extend(completed_task.get("actions", []))
                    situation_parts.append("\n".join(details))

        # Build Conversation State Context
        raw_state = {}
        if hasattr(self, 'conversation_state') and intent in ["TASK_CONTINUATION", "MEMORY_REFERENCE"]:
            raw_state = self.conversation_state.get_context()
            
            if intent in ["TASK_CONTINUATION", "MEMORY_REFERENCE"]:
                if raw_state.get('current_topic'):
                    situation_parts.append(f"Current Topic: {raw_state['current_topic']}")
                if raw_state.get('current_task'):
                    situation_parts.append(f"Current Task: {raw_state['current_task']}")
                if raw_state.get('last_action'):
                    situation_parts.append(f"Last Action: {raw_state['last_action']}")
                if raw_state.get('last_result'):
                    situation_parts.append(f"Last Result: {raw_state['last_result']}")
                
                issues = raw_state.get('unresolved_issues', [])
                if issues:
                    situation_parts.append(f"Unresolved Issues: {', '.join(issues)}")
                    
                solved = raw_state.get('recently_solved', [])
                if solved:
                    situation_parts.append(f"Recently Solved: {', '.join(solved)}")
                    
                completed = raw_state.get('completed_tasks', [])
                if completed:
                    situation_parts.append(f"Completed Tasks: {', '.join(completed)}")
                    
                blocked = raw_state.get('blocked_tasks', [])
                if blocked:
                    situation_parts.append(f"Blocked Tasks: {', '.join(blocked)}")
                    
                decisions = raw_state.get('recent_decisions', [])
                if decisions:
                    situation_parts.append(f"Recent Decisions: {', '.join(decisions)}")
                    
            last_interaction = raw_state.get('last_interaction_time', 0)
            if last_interaction > 0:
                mins_ago = int((time.time() - last_interaction) / 60)
                if mins_ago > 0:
                    situation_parts.append(f"Last activity: {mins_ago} minutes ago")
                else:
                    situation_parts.append("Last activity: just now")
                    
        # Active Window context (Phase G)
        active_window = context.get("current_window")
        if active_window and intent in ["TASK_CONTINUATION", "MEMORY_REFERENCE"]:
            situation_parts.append(f"Observed context:\n  active_app: {active_window}\n  confidence: medium")
                
        situational_context = "\n".join(situation_parts) if situation_parts else "No active situation."
        
        # Ensure state_context is passed to satisfy Phase E architecture tests
        state_context = f"{situational_context}\n\nRAW_STATE: {str(raw_state)}"
        
        result = {
            "intent": intent,
            "history_context": history_context,
            "result_context": result_context,
            "state_context": state_context,
            "situational_context": situational_context,
            "raw_state": raw_state
        }
        print(
            f"[ContextAnalyzer Profiling] context and memory assembly took: "
            f"{time.perf_counter() - analysis_started:.3f}s"
        )
        return result
