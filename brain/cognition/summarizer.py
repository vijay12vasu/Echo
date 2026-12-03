import threading
import sqlite3
from typing import List, Dict
from config.constants import DATABASE_DIR
import os

class MemorySummarizer:
    def __init__(self, ai_router, memory=None):
        self.ai = ai_router
        self.memory = memory
        self.db_path = os.path.join(DATABASE_DIR, "knowledge.db")

    def summarize_session_async(self, session_id: str, project: str):
        """Spawns a background thread to summarize a session."""
        thread = threading.Thread(
            target=self._summarize_session_worker,
            args=(session_id, project),
            daemon=True
        )
        thread.start()

    def _summarize_session_worker(self, session_id: str, project: str):
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                
                # Fetch all messages for this session
                cursor.execute('''
                    SELECT user_msg, ai_reply, timestamp 
                    FROM conversation_history 
                    WHERE session_id = ? 
                    ORDER BY timestamp ASC
                ''', (session_id,))
                
                rows = cursor.fetchall()
                
            if not rows or len(rows) < 3:
                # Don't summarize very short sessions
                return
                
            # Build conversation transcript
            transcript = ""
            for row in rows:
                transcript += f"User: {row['user_msg']}\nEcho: {row['ai_reply']}\n\n"
                
            prompt = f"""
Summarize the following conversation session into a compact technical JSON structure.
Do NOT include pleasantries or conversational filler. Keep it strictly factual.

Focus on extracting:
- topic: The main topic or focus of the session
- decisions: A list of important decisions made
- problems: A list of technical problems, errors, or bugs encountered
- summary_text: A concise text summary of what happened
- next_steps: Any unfinished tasks or next steps

You MUST return ONLY valid JSON matching this structure:
{{
  "topic": "...",
  "decisions": ["..."],
  "problems": ["..."],
  "summary_text": "...",
  "next_steps": ["..."]
}}

Conversation Transcript:
{transcript}
"""
            # Ensure JSON mode if supported, or just prompt for it
            summary_json_str = self.ai.generate("reason", prompt)
            
            # Clean markdown code blocks if present
            if "```json" in summary_json_str:
                summary_json_str = summary_json_str.split("```json")[1].split("```")[0].strip()
            elif "```" in summary_json_str:
                summary_json_str = summary_json_str.split("```")[1].strip()
                
            import json
            try:
                parsed = json.loads(summary_json_str)
                summary_text = parsed.get("summary_text", "")
                topic = parsed.get("topic", "")
                decisions = parsed.get("decisions", [])
                problems = parsed.get("problems", [])
                next_steps = parsed.get("next_steps", [])
                
                # Update ProjectMemory if memory is available and project is set
                if self.memory and hasattr(self.memory, 'projects') and project:
                    # Merge with existing
                    current = self.memory.projects.get_project(project)
                    if current:
                        self.memory.projects.update_state(
                            project,
                            current_focus=topic or current.get("current_focus"),
                            recent_problems=problems,
                            decisions=decisions
                        )
                
            except json.JSONDecodeError:
                # Fallback if AI didn't return JSON
                summary_text = summary_json_str
                
            if not summary_text.strip():
                return
                
            # Save the summary back to the knowledge base
            from brain.memory.knowledge_base import KnowledgeBase
            kb = KnowledgeBase(start_background=False)
            kb.add_conversation_summary(session_id, project, summary_text.strip(), rows[-1]['timestamp'])
            
        except Exception as e:
            print(f"[MemorySummarizer] Failed to summarize session {session_id}: {e}")
