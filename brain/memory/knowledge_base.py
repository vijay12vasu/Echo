import os
import sqlite3
import hashlib
import time
import threading
from typing import List, Dict, Any

import config.settings
from config.constants import DATABASE_DIR
from brain.memory.semantic_cache import compute_cosine_similarity

IGNORED_DIRS = {".git", "__pycache__", "node_modules", "venv", ".venv", "database", "tests", ".pytest_cache"}
IGNORED_EXTS = {".pyc", ".db", ".sqlite", ".db3", ".sqlite3", ".pyd", ".dll", ".so", ".exe", ".png", ".jpg", ".jpeg", ".webp", ".gif"}

class KnowledgeBase:
    def __init__(self, start_background=True):
        self.db_path = os.path.join(DATABASE_DIR, "knowledge.db")
        self.enabled = config.settings.KNOWLEDGE_ENABLED
        self.roots = config.settings.KNOWLEDGE_ROOTS
        self.max_file_size = config.settings.KNOWLEDGE_MAX_FILE_SIZE
        self.chunk_size = config.settings.KNOWLEDGE_CHUNK_SIZE
        self.top_k = config.settings.KNOWLEDGE_TOP_K
        
        if self.enabled:
            self._init_db()
            if start_background:
                self._start_background_indexer()
            
    def _init_db(self):
        os.makedirs(DATABASE_DIR, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            # Metadata table to track files and prevent duplicate indexing
            conn.execute('''
                CREATE TABLE IF NOT EXISTS files (
                    filepath TEXT PRIMARY KEY,
                    modified_time REAL,
                    file_hash TEXT
                )
            ''')
            
            # FTS5 virtual table for fast full-text search
            conn.execute('''
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
                    filepath,
                    chunk_index,
                    content
                )
            ''')

            # --- Phase A: Memory Foundation additions ---
            # FTS5 table for long-term conversation storage
            conn.execute('''
                CREATE VIRTUAL TABLE IF NOT EXISTS conversation_history USING fts5(
                    session_id,
                    project,
                    user_msg,
                    ai_reply,
                    timestamp
                )
            ''')

            # FTS5 table for compressed conversation summaries
            conn.execute('''
                CREATE VIRTUAL TABLE IF NOT EXISTS conversation_summaries USING fts5(
                    session_id,
                    project,
                    summary_text,
                    timestamp
                )
            ''')
            
            # Phase 4: Experience Memory
            conn.execute('''
                CREATE TABLE IF NOT EXISTS experience_learning (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT,
                    project TEXT,
                    goal TEXT,
                    approach TEXT,
                    capabilities_used TEXT,
                    outcome TEXT,
                    important_finding TEXT,
                    recovery_used TEXT,
                    reusable_lesson TEXT,
                    confidence REAL,
                    created_at REAL,
                    last_used_at REAL,
                    use_count INTEGER
                )
            ''')
            
            conn.commit()

    def _start_background_indexer(self):
        thread = threading.Thread(target=self.index_all, daemon=True)
        thread.start()

    def _hash_file(self, filepath: str) -> str:
        hasher = hashlib.md5()
        with open(filepath, 'rb') as f:
            buf = f.read(65536)
            while len(buf) > 0:
                hasher.update(buf)
                buf = f.read(65536)
        return hasher.hexdigest()

    def _chunk_text(self, text: str) -> List[str]:
        chunks = []
        # Simple overlap chunking
        overlap = self.chunk_size // 5
        start = 0
        while start < len(text):
            end = start + self.chunk_size
            chunks.append(text[start:end])
            if end >= len(text):
                break
            start += (self.chunk_size - overlap)
        return chunks

    def _index_file(self, filepath: str, conn: sqlite3.Connection):
        try:
            mtime = os.path.getmtime(filepath)
            
            # Check if we already have this exact file
            cursor = conn.cursor()
            cursor.execute("SELECT modified_time, file_hash FROM files WHERE filepath = ?", (filepath,))
            row = cursor.fetchone()
            
            if row:
                last_mtime, last_hash = row
                if mtime == last_mtime:
                    return # Unchanged
                
                # Check hash in case mtime changed but content didn't
                current_hash = self._hash_file(filepath)
                if current_hash == last_hash:
                    cursor.execute("UPDATE files SET modified_time = ? WHERE filepath = ?", (mtime, filepath))
                    conn.commit()
                    return
                
                # Content changed, delete old chunks
                cursor.execute("DELETE FROM chunks WHERE filepath = ?", (filepath,))
            else:
                current_hash = self._hash_file(filepath)

            # Read and chunk
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
                
            chunks = self._chunk_text(content)
            
            for i, chunk in enumerate(chunks):
                cursor.execute(
                    "INSERT INTO chunks (filepath, chunk_index, content) VALUES (?, ?, ?)",
                    (filepath, i, chunk)
                )
                
            cursor.execute(
                "INSERT OR REPLACE INTO files (filepath, modified_time, file_hash) VALUES (?, ?, ?)",
                (filepath, mtime, current_hash)
            )
            
            conn.commit()
        except Exception as e:
            # Skip unreadable files
            pass

    def index_all(self):
        if not self.enabled:
            return
            
        with sqlite3.connect(self.db_path) as conn:
            for root_dir in self.roots:
                if not os.path.exists(root_dir):
                    continue
                    
                for root, dirs, files in os.walk(root_dir):
                    # Filter ignored directories
                    dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not d.startswith('.')]
                    
                    for file in files:
                        ext = os.path.splitext(file)[1].lower()
                        if ext in IGNORED_EXTS:
                            continue
                            
                        filepath = os.path.join(root, file)
                        try:
                            # Skip large files
                            if os.path.getsize(filepath) > self.max_file_size:
                                continue
                            self._index_file(filepath, conn)
                        except OSError:
                            continue

    def search(self, query: str) -> List[Dict[str, Any]]:
        """
        Hybrid retrieval: BM25/FTS first, then re-rank via cosine similarity.
        """
        if not self.enabled:
            return [{"error": "Knowledge Base is disabled."}]
            
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                
                # FTS5 uses MATCH
                # We do a basic OR search for the words to be forgiving
                words = [w for w in query.replace('"', '').split() if w.isalnum()]
                if not words:
                    return []
                    
                fts_query = " OR ".join(words)
                
                # Fetch top 20 candidates via BM25
                cursor.execute('''
                    SELECT filepath, chunk_index, content 
                    FROM chunks 
                    WHERE chunks MATCH ? 
                    ORDER BY rank 
                    LIMIT 20
                ''', (fts_query,))
                
                candidates = cursor.fetchall()
                
                if not candidates:
                    return []
                    
                # Re-rank using semantic cache's math
                scored_results = []
                for row in candidates:
                    sim = compute_cosine_similarity(query, row["content"])
                    scored_results.append({
                        "filepath": row["filepath"],
                        "chunk_index": row["chunk_index"],
                        "content": row["content"],
                        "score": sim
                    })
                    
                # Sort by similarity descending
                scored_results.sort(key=lambda x: x["score"], reverse=True)
                
                # Return top K
                return scored_results[:self.top_k]
                
        except Exception as e:
            return [{"error": f"Search failed: {str(e)}"}]

    # --- Phase A: Memory Foundation Methods ---
    
    def add_conversation_exchange(self, session_id: str, project: str, user_msg: str, ai_reply: str, timestamp: str):
        if not self.enabled:
            return
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute('''
                    INSERT INTO conversation_history (session_id, project, user_msg, ai_reply, timestamp)
                    VALUES (?, ?, ?, ?, ?)
                ''', (session_id, project, user_msg, ai_reply, timestamp))
                conn.commit()
        except Exception:
            pass

    def add_conversation_summary(self, session_id: str, project: str, summary_text: str, timestamp: str):
        if not self.enabled:
            return
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute('''
                    INSERT INTO conversation_summaries (session_id, project, summary_text, timestamp)
                    VALUES (?, ?, ?, ?)
                ''', (session_id, project, summary_text, timestamp))
                conn.commit()
        except Exception:
            pass
            
    def search_conversations(self, query: str, limit: int = 5, active_project: str = None) -> List[Dict[str, Any]]:
        """
        Retrieves relevant conversation exchanges and summaries using BM25 and cosine re-ranking.
        """
        if not self.enabled:
            return []
            
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                
                all_words = [w for w in query.replace('"', '').split() if w.isalnum()]
                if not all_words:
                    return []
                
                stop_words = {
                    "what", "is", "are", "was", "were", "a", "an", "the", "my", "your", "our", "i", "you",
                    "he", "she", "it", "they", "we", "me", "do", "did", "does", "have", "has", "had",
                    "to", "for", "in", "on", "at", "by", "from", "of", "and", "or", "so", "that", "this",
                    "there", "again", "tell", "say", "know", "think", "about"
                }
                content_words = [w for w in all_words if w.lower() not in stop_words and len(w) > 1]
                search_words = content_words if content_words else all_words
                fts_query = " OR ".join(search_words)
                candidate_limit = max(25, limit * 5)
                # Search history
                cursor.execute('''
                    SELECT session_id, project, user_msg, ai_reply, timestamp, 'history' as type, rank 
                    FROM conversation_history 
                    WHERE conversation_history MATCH ? 
                    ORDER BY rank 
                    LIMIT ?
                ''', (fts_query, candidate_limit))
                history_candidates = [dict(r) for r in cursor.fetchall()]
                
                # Search summaries
                cursor.execute('''
                    SELECT session_id, project, summary_text, timestamp, 'summary' as type, rank 
                    FROM conversation_summaries 
                    WHERE conversation_summaries MATCH ? 
                    ORDER BY rank 
                    LIMIT ?
                ''', (fts_query, candidate_limit))
                summary_candidates = [dict(r) for r in cursor.fetchall()]
                
                # Combine and re-rank via cosine similarity with recency & project boosting
                all_candidates = history_candidates + summary_candidates
                scored_results = []
                
                from datetime import datetime
                now = datetime.now()
                
                for row in all_candidates:
                    content_to_score = row.get("summary_text", "")
                    if row["type"] == "history":
                        content_to_score = f"{row.get('user_msg', '')} {row.get('ai_reply', '')}"
                        
                    sim = compute_cosine_similarity(query, content_to_score)
                    
                    # Content word overlap boost
                    if content_words:
                        lower_content = content_to_score.lower()
                        matched_words = sum(1 for w in content_words if w.lower() in lower_content)
                        if matched_words == len(content_words):
                            sim += 0.25
                        elif matched_words > 0:
                            sim += 0.10 * (matched_words / len(content_words))

                    # 1. Project match boost
                    if active_project and row.get("project") == active_project:
                        sim += 0.20
                    elif row.get("project") and row.get("project").lower() in query.lower():
                        sim += 0.15
                        
                    # 2. Recency decay
                    try:
                        mem_time = datetime.fromisoformat(row.get("timestamp", ""))
                        days_old = (now - mem_time).total_seconds() / 86400.0
                        if days_old < 0: days_old = 0
                        # Slight decay: -0.01 per day, max -0.1
                        decay = min(0.1, days_old * 0.01)
                        sim -= decay
                    except:
                        pass
                        
                    row["score"] = sim
                    
                    # Assign Confidence
                    if sim > 0.7:
                        row["confidence"] = "high"
                    elif sim >= 0.4:
                        row["confidence"] = "medium"
                    else:
                        row["confidence"] = "low"
                        
                    scored_results.append(row)
                    
                scored_results.sort(key=lambda x: x["score"], reverse=True)
                return scored_results[:limit]
                
        except Exception as e:
            print(f"[KnowledgeBase] Search failed: {e}")
            return []

    def delete_conversations_containing(self, keyword: str) -> int:
        if not self.enabled or not keyword:
            return 0
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM conversation_history WHERE user_msg LIKE ? OR ai_reply LIKE ?",
                    (f"%{keyword}%", f"%{keyword}%")
                )
                deleted = cursor.rowcount
                cursor.execute(
                    "DELETE FROM conversation_summaries WHERE summary_text LIKE ?",
                    (f"%{keyword}%",)
                )
                conn.commit()
                return deleted
        except Exception:
            return 0

    # ---------------------------------------------------------
    # Phase 4: Experience Memory
    # ---------------------------------------------------------
    
    def add_experience(self, scope: str, project: str, goal: str, approach: str, 
                       capabilities_used: str, outcome: str, important_finding: str, 
                       recovery_used: str, reusable_lesson: str, confidence: float = 0.5):
        if not self.enabled:
            return
        
        now = time.time()
        
        try:
            with sqlite3.connect(self.db_path) as conn:
                # 1. Deduplication / Consolidation logic
                # Search for an existing experience with the same project and similar goal/lesson
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT id, confidence, use_count FROM experience_learning 
                    WHERE project = ? AND outcome = ?
                ''', (project, outcome))
                
                rows = cursor.fetchall()
                best_match_id = None
                
                for row_id, conf, use_count in rows:
                    # Very simple deterministic match for consolidation
                    cursor.execute('SELECT goal, reusable_lesson FROM experience_learning WHERE id = ?', (row_id,))
                    ex_goal, ex_lesson = cursor.fetchone()
                    
                    if compute_cosine_similarity(goal, ex_goal) > 0.70 or compute_cosine_similarity(reusable_lesson, ex_lesson) > 0.85:
                        best_match_id = row_id
                        break
                        
                if best_match_id:
                    # Consolidate: Increase confidence and use_count, update recent fields
                    new_conf = min(1.0, conf + 0.1)
                    new_count = use_count + 1
                    conn.execute('''
                        UPDATE experience_learning 
                        SET confidence = ?, use_count = ?, last_used_at = ?,
                            important_finding = ?, recovery_used = ?, reusable_lesson = ?
                        WHERE id = ?
                    ''', (new_conf, new_count, now, important_finding, recovery_used, reusable_lesson, best_match_id))
                else:
                    # Insert new experience
                    conn.execute('''
                        INSERT INTO experience_learning (
                            scope, project, goal, approach, capabilities_used, 
                            outcome, important_finding, recovery_used, reusable_lesson, 
                            confidence, created_at, last_used_at, use_count
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        scope, project, goal, approach, capabilities_used, outcome,
                        important_finding, recovery_used, reusable_lesson, confidence,
                        now, now, 1
                    ))
                conn.commit()
        except Exception as e:
            print(f"[KnowledgeBase] Add experience failed: {e}")

    def search_experiences(self, query: str, active_project: str = None, limit: int = 3) -> List[Dict[str, Any]]:
        """
        Retrieves relevant experiences.
        Filters by scope/project, ranks by semantic similarity + confidence + freshness.
        """
        if not self.enabled:
            return []
            
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                
                # Fetch all potential experiences for the project (and general ones)
                # In a huge DB this would need vector search, but for Echo's local SQLite
                # fetching all active experiences for a project and scoring in Python is perfectly fast.
                if active_project:
                    cursor.execute('''
                        SELECT * FROM experience_learning 
                        WHERE project = ? OR scope = 'GENERAL_EXPERIENCE'
                    ''', (active_project,))
                else:
                    cursor.execute('SELECT * FROM experience_learning')
                    
                candidates = [dict(r) for r in cursor.fetchall()]
                
                scored_results = []
                now = time.time()
                
                for row in candidates:
                    # Compare query against the goal and the lesson
                    content = f"{row.get('goal', '')} {row.get('reusable_lesson', '')} {row.get('important_finding', '')}"
                    sim = compute_cosine_similarity(query, content)
                    
                    if sim < 0.2: # Very low relevance threshold
                        continue
                        
                    # Confidence multiplier (0.0 to 1.0)
                    conf = row.get("confidence", 0.5)
                    sim += (conf * 0.2)
                    
                    # Staleness decay
                    last_used = row.get("last_used_at", now)
                    days_old = (now - last_used) / 86400.0
                    decay = min(0.4, days_old * 0.05) # Max 0.4 penalty for old memories
                    
                    final_score = sim - decay
                    
                    if final_score > 0.4:
                        row["score"] = final_score
                        scored_results.append(row)
                        
                scored_results.sort(key=lambda x: x["score"], reverse=True)
                
                # Update last_used_at for retrieved experiences
                for res in scored_results[:limit]:
                    conn.execute('UPDATE experience_learning SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?', (now, res["id"]))
                conn.commit()
                
                return scored_results[:limit]
                
        except Exception as e:
            print(f"[KnowledgeBase] Search experiences failed: {e}")
            return []
