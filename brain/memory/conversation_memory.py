import json
import os
import threading
from datetime import datetime

from config.constants import CONVERSATIONS_FILE

class ConversationMemory:

    def __init__(self):

        self.file = CONVERSATIONS_FILE
        self._lock = threading.Lock()
        
        # Local state for deterministic selection
        self.pending_selection = None

        print(f"[ConversationMemory] Using file: {self.file}")

        if not os.path.exists(self.file):
            with open(self.file, "w") as f:
                json.dump([], f)

    def save(self, user, assistant, project=None):
        with self._lock:
            with open(self.file, "r") as f:
                try:
                    data = json.load(f)
                except:
                    data = []

            now_iso = datetime.now().isoformat()
            
            # --- Phase A: Session Tracking ---
            session_id = None
            old_session_id = None
            if data:
                last_time_str = data[-1].get("time")
                if last_time_str:
                    try:
                        last_time = datetime.fromisoformat(last_time_str)
                        if (datetime.now() - last_time).total_seconds() > 4 * 3600:
                            session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                            old_session_id = data[-1].get("session_id")
                        else:
                            session_id = data[-1].get("session_id")
                    except:
                        pass
                        
            if not session_id:
                session_id = datetime.now().strftime("%Y%m%d_%H%M%S")

            exchange = {
                "user": user,
                "assistant": assistant,
                "time": now_iso,
                "session_id": session_id
            }
            data.append(exchange)

            # --- Phase A: Archive to Long-Term Memory ---
            try:
                from brain.memory.knowledge_base import KnowledgeBase
                kb = KnowledgeBase(start_background=False)
                kb.add_conversation_exchange(session_id, project or "unknown", user, assistant, now_iso)
            except Exception as e:
                print(f"[ConversationMemory] Error archiving to long-term memory: {e}")

            data = data[-20:]

            with open(self.file, "w") as f:
                json.dump(data, f, indent=4)
                
            return session_id, old_session_id

    def load(self):
        with self._lock:
            try:
                with open(self.file, "r") as f:
                    return json.load(f)
            except:
                return []
