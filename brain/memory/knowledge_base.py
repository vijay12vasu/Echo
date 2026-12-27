import os
import re
import math
import sqlite3
import hashlib
import time
import threading
from collections import Counter
from datetime import datetime
from typing import List, Dict, Any

import config.settings
from config.constants import DATABASE_DIR
from brain.memory.semantic_cache import compute_cosine_similarity

_KB_STOPWORDS = frozenset({
    "what", "is", "are", "was", "were", "a", "an", "the", "my", "your", "our", "i", "you",
    "he", "she", "it", "they", "we", "me", "do", "did", "does", "have", "has", "had",
    "to", "for", "in", "on", "at", "by", "from", "of", "and", "or", "so", "that", "this",
    "there", "again", "tell", "say", "know", "think", "about", "earlier", "before", "discussed",
})

_SYNONYM_CONCEPTS = {
    concept: words
    for concept, words in {
        "__concept_container": {"docker", "container", "containers", "containerization", "dockerfile", "podman"},
        "__concept_venv": {"venv", "virtualenv", "virtual", "environment", "environments", "conda", "pipenv", "isolated", "dependencies"},
        "__concept_python": {"python", "py", "python3"},
        "__concept_database": {"database", "db", "sqlite", "sql", "fts5"},
        "__concept_directory": {"folder", "directory", "dir", "path"},
        "__concept_issue": {"bug", "error", "issue", "crash", "failure", "broken"},
        "__concept_setup": {"install", "installation", "setup", "configure", "deploy"},
        "__concept_preference": {"preference", "favorite", "prefer", "like"},
        "__concept_goal": {"goal", "aim", "objective", "plan", "target"},
        "__concept_app": {"app", "application", "tool", "program", "software", "assistant"},
    }.items()
}
_WORD_TO_CONCEPT = {
    word: concept
    for concept, words in _SYNONYM_CONCEPTS.items()
    for word in words
}


def _stem_token(tok: str) -> str:
    w = tok.lower()
    if len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ing") and len(w) > 5:
        return w[:-3]
    if w.endswith("ed") and len(w) > 4:
        return w[:-2]
    if w.endswith("es") and len(w) > 4:
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _hybrid_tokens(text: str) -> List[str]:
    raw_words = re.findall(r"[a-z0-9+#._-]{2,}", str(text or "").lower())
    out: List[str] = []
    for raw in raw_words:
        clean = raw.strip(".,_-")
        if len(clean) < 2 or clean in _KB_STOPWORDS:
            continue
        stem = _stem_token(clean)
        out.append(stem)
        concept = _WORD_TO_CONCEPT.get(clean) or _WORD_TO_CONCEPT.get(stem)
        if concept:
            out.append(concept)
    return out


def _char_ngrams(text: str, n: int = 3) -> Counter:
    norm = " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))
    if len(norm) < n:
        return Counter({norm: 1}) if norm else Counter()
    return Counter(norm[i : i + n] for i in range(len(norm) - n + 1))


def _counter_cosine(c1: Counter, c2: Counter) -> float:
    if not c1 or not c2:
        return 0.0
    common = set(c1.keys()) & set(c2.keys())
    if not common:
        return 0.0
    num = sum(c1[k] * c2[k] for k in common)
    den = math.sqrt(sum(v * v for v in c1.values())) * math.sqrt(sum(v * v for v in c2.values()))
    return float(num) / den if den else 0.0


def compute_hybrid_similarity(query: str, text: str, idf_map: Dict[str, float] | None = None) -> float:
    """Offline hybrid semantic similarity using TF-IDF normalized stems/synonyms + char 3-grams."""
    q_tokens = Counter(_hybrid_tokens(query))
    t_tokens = Counter(_hybrid_tokens(text))
    if q_tokens and t_tokens:
        if idf_map:
            q_vec = {k: v * idf_map.get(k, 1.0) for k, v in q_tokens.items()}
            t_vec = {k: v * idf_map.get(k, 1.0) for k, v in t_tokens.items()}
        else:
            q_vec = {k: float(v) for k, v in q_tokens.items()}
            t_vec = {k: float(v) for k, v in t_tokens.items()}
        common = set(q_vec.keys()) & set(t_vec.keys())
        num = sum(q_vec[k] * t_vec[k] for k in common)
        den = math.sqrt(sum(v * v for v in q_vec.values())) * math.sqrt(sum(v * v for v in t_vec.values()))
        token_sim = float(num) / den if den else 0.0
    else:
        token_sim = 0.0

    char_sim = _counter_cosine(_char_ngrams(query), _char_ngrams(text))
    return max(0.0, min(1.0, 0.65 * token_sim + 0.35 * char_sim))

IGNORED_DIRS = {".git", "__pycache__", "node_modules", "venv", ".venv", "database", "tests", ".pytest_cache"}
IGNORED_EXTS = {".pyc", ".db", ".sqlite", ".db3", ".sqlite3", ".pyd", ".dll", ".so", ".exe", ".png", ".jpg", ".jpeg", ".webp", ".gif"}

_HIGH_IMPORTANCE_RE = re.compile(
    r"\b(?:remember\s+that|my\s+name\s+is|call\s+me|my\s+favorite|i\s+prefer|"
    r"i\s+always|never\s+forget|don'?t\s+forget|actually,\s+|correction:?|important:?)\b",
    re.IGNORECASE,
)
_MEDIUM_IMPORTANCE_RE = re.compile(
    r"\b(?:decided|decision|plan(?:ning)?\s+to|working\s+on|building|fixing|"
    r"debugging|bug|error|install(?:ing)?|configured?|issue|problem|because)\b",
    re.IGNORECASE,
)
_TRIVIAL_MSG_RE = re.compile(
    r"^(?:hi|hello|hey|yo|sup|thanks|thank\s+you|thx|ok|okay|k|cool|nice|great|bye|goodbye)[!.? ]*$",
    re.IGNORECASE,
)


def _to_naive_local_dt(value) -> datetime | None:
    """Convert an ISO string, epoch timestamp, or datetime to naive local datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value))
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def compute_memory_importance(
    user_msg: str = "",
    ai_reply: str = "",
    *,
    intent: str | None = None,
    memory_type: str = "history",
    explicit_importance: float | None = None,
) -> float:
    """Score memory importance in [0.15, 1.0] from intent, content, and type."""
    if explicit_importance is not None:
        return round(max(0.15, min(1.0, float(explicit_importance))), 4)
    if memory_type == "summary":
        return 0.72

    user_text = str(user_msg or "").strip()
    intent_upper = str(intent or "").strip().upper()

    if intent_upper in {"PREFERENCE", "REMEMBER", "CORRECTION"}:
        score = 0.85
    elif intent_upper in {"TASK", "EXECUTION", "GOAL", "DEBUG"}:
        score = 0.65
    elif intent_upper in {"GREETING"}:
        score = 0.20
    elif intent_upper in {"DETERMINISTIC"}:
        score = 0.22
    else:
        score = 0.45

    if _HIGH_IMPORTANCE_RE.search(user_text):
        score = max(score, 0.85)
    elif _MEDIUM_IMPORTANCE_RE.search(user_text):
        score = max(score, 0.65)
    elif _TRIVIAL_MSG_RE.match(user_text) and len(user_text) <= 25:
        score = min(score, 0.20)

    return round(max(0.15, min(1.0, score)), 4)


def compute_memory_strength(
    importance: float,
    reinforcement_count: int,
    days_since_access: float,
    *,
    pinned: bool = False,
) -> float:
    """Compute Ebbinghaus retention strength in [0.0, 1.0] with reinforcement."""
    if pinned:
        return 1.0
    imp = max(0.15, min(1.0, float(importance if importance is not None else 0.45)))
    reinf = max(0, int(reinforcement_count or 0))
    days = max(0.0, float(days_since_access or 0.0))
    stability_days = max(1.0, (2.0 + 10.0 * imp) * (1.0 + 0.65 * math.log1p(reinf)))
    retention = math.exp(-days / stability_days)
    return round(max(0.0, min(1.0, retention)), 6)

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

            # v1.1: Additive human-brain memory decay & reinforcement metadata
            conn.execute('''
                CREATE TABLE IF NOT EXISTS memory_metadata (
                    ref_key TEXT PRIMARY KEY,
                    memory_type TEXT NOT NULL,
                    importance REAL NOT NULL DEFAULT 0.45,
                    reinforcement_count INTEGER NOT NULL DEFAULT 0,
                    last_accessed_at TEXT,
                    created_at TEXT,
                    pinned INTEGER NOT NULL DEFAULT 0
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
    
    def _upsert_memory_metadata(
        self,
        cursor: sqlite3.Cursor,
        ref_key: str,
        memory_type: str,
        importance: float,
        timestamp: str,
        pinned: bool = False,
    ) -> None:
        """Insert additive metadata row without disturbing existing records."""
        cursor.execute(
            '''
            INSERT OR IGNORE INTO memory_metadata
                (ref_key, memory_type, importance, reinforcement_count, last_accessed_at, created_at, pinned)
            VALUES (?, ?, ?, 0, ?, ?, ?)
            ''',
            (ref_key, memory_type, float(importance), timestamp, timestamp, 1 if pinned else 0),
        )

    def add_conversation_exchange(
        self,
        session_id: str,
        project: str,
        user_msg: str,
        ai_reply: str,
        timestamp: str,
        intent: str = None,
        importance: float = None,
        pinned: bool = None,
    ):
        if not self.enabled:
            return
        imp = compute_memory_importance(
            user_msg,
            ai_reply,
            intent=intent,
            memory_type="history",
            explicit_importance=importance,
        )
        is_pinned = bool(pinned)
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO conversation_history (session_id, project, user_msg, ai_reply, timestamp)
                    VALUES (?, ?, ?, ?, ?)
                ''', (session_id, project, user_msg, ai_reply, timestamp))
                if cursor.lastrowid:
                    self._upsert_memory_metadata(
                        cursor,
                        f"history:{cursor.lastrowid}",
                        "history",
                        imp,
                        timestamp,
                        pinned=is_pinned,
                    )
                conn.commit()
        except Exception:
            pass

    def add_conversation_summary(
        self,
        session_id: str,
        project: str,
        summary_text: str,
        timestamp: str,
        importance: float = None,
        pinned: bool = None,
    ):
        if not self.enabled:
            return
        imp = compute_memory_importance(
            "",
            summary_text,
            memory_type="summary",
            explicit_importance=importance,
        )
        is_pinned = bool(pinned)
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO conversation_summaries (session_id, project, summary_text, timestamp)
                    VALUES (?, ?, ?, ?)
                ''', (session_id, project, summary_text, timestamp))
                if cursor.lastrowid:
                    self._upsert_memory_metadata(
                        cursor,
                        f"summary:{cursor.lastrowid}",
                        "summary",
                        imp,
                        timestamp,
                        pinned=is_pinned,
                    )
                conn.commit()
        except Exception:
            pass

    def recent_summaries(self, limit: int = 3) -> List[Dict[str, Any]]:
        """Return recent compressed session summaries for temporal recall."""
        if not self.enabled or limit <= 0:
            return []
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    '''
                    SELECT rowid, session_id, project, summary_text, timestamp
                    FROM conversation_summaries
                    ORDER BY timestamp DESC, rowid DESC
                    LIMIT ?
                    ''',
                    (int(limit),),
                )
                return [dict(r) for r in cursor.fetchall()]
        except Exception:
            return []

    def recent_substantive_exchanges(
        self,
        limit: int = 3,
        min_importance: float = 0.45,
    ) -> List[Dict[str, Any]]:
        """Return newest substantive conversation exchanges above min_importance."""
        if not self.enabled or limit <= 0:
            return []
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                candidate_limit = max(20, int(limit) * 8)
                cursor.execute(
                    '''
                    SELECT rowid, session_id, project, user_msg, ai_reply, timestamp
                    FROM conversation_history
                    ORDER BY timestamp DESC, rowid DESC
                    LIMIT ?
                    ''',
                    (candidate_limit,),
                )
                candidates = [dict(r) for r in cursor.fetchall()]
                if not candidates:
                    return []
                ref_keys = [f"history:{r['rowid']}" for r in candidates]
                placeholders = ",".join("?" for _ in ref_keys)
                cursor.execute(
                    f"SELECT ref_key, importance FROM memory_metadata WHERE ref_key IN ({placeholders})",
                    ref_keys,
                )
                imp_map = {row["ref_key"]: float(row["importance"]) for row in cursor.fetchall()}

                results = []
                for row in candidates:
                    ref_key = f"history:{row['rowid']}"
                    imp = imp_map.get(ref_key)
                    if imp is None:
                        imp = compute_memory_importance(row.get("user_msg", ""), row.get("ai_reply", ""), memory_type="history")
                    if imp >= float(min_importance):
                        row["importance"] = imp
                        results.append(row)
                        if len(results) >= limit:
                            break
                return results
        except Exception:
            return []

    def search_conversations(
        self,
        query: str,
        limit: int = 5,
        active_project: str = None,
        reinforce: bool = True,
        min_strength: float = 0.12,
        now_ts: Any = None,
    ) -> List[Dict[str, Any]]:
        """
        Retrieves relevant conversation exchanges and summaries using BM25, cosine,
        and Ebbinghaus human-brain retention decay with retrieval reinforcement.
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

                content_words = [w for w in all_words if w.lower() not in _KB_STOPWORDS and len(w) > 1]
                search_words = content_words if content_words else all_words
                fts_query = " OR ".join(search_words)
                candidate_limit = max(25, limit * 5)

                cursor.execute('''
                    SELECT rowid, session_id, project, user_msg, ai_reply, timestamp, 'history' as type, rank
                    FROM conversation_history
                    WHERE conversation_history MATCH ?
                    ORDER BY rank
                    LIMIT ?
                ''', (fts_query, candidate_limit))
                history_candidates = [dict(r, _from_fts=True) for r in cursor.fetchall()]

                cursor.execute('''
                    SELECT rowid, session_id, project, summary_text, timestamp, 'summary' as type, rank
                    FROM conversation_summaries
                    WHERE conversation_summaries MATCH ?
                    ORDER BY rank
                    LIMIT ?
                ''', (fts_query, candidate_limit))
                summary_candidates = [dict(r, _from_fts=True) for r in cursor.fetchall()]

                all_candidates = history_candidates + summary_candidates
                seen_keys = {(r["type"], r["rowid"]) for r in all_candidates}

                # Offline semantic fallback scan when FTS5 returns < 2 exact-keyword hits
                if len(all_candidates) < 2:
                    cursor.execute('''
                        SELECT rowid, session_id, project, user_msg, ai_reply, timestamp, 'history' as type
                        FROM conversation_history
                        ORDER BY timestamp DESC, rowid DESC
                        LIMIT 150
                    ''')
                    for r in cursor.fetchall():
                        d = dict(r, _from_fts=False)
                        k = ("history", d["rowid"])
                        if k not in seen_keys:
                            all_candidates.append(d)
                            seen_keys.add(k)

                    cursor.execute('''
                        SELECT rowid, session_id, project, summary_text, timestamp, 'summary' as type
                        FROM conversation_summaries
                        ORDER BY timestamp DESC, rowid DESC
                        LIMIT 30
                    ''')
                    for r in cursor.fetchall():
                        d = dict(r, _from_fts=False)
                        k = ("summary", d["rowid"])
                        if k not in seen_keys:
                            all_candidates.append(d)
                            seen_keys.add(k)

                if not all_candidates:
                    return []

                # Compute corpus IDF over normalized hybrid tokens
                doc_freq: Dict[str, int] = {}
                for row in all_candidates:
                    row_content = (
                        row.get("summary_text", "")
                        if row["type"] == "summary"
                        else f"{row.get('user_msg', '')} {row.get('ai_reply', '')}"
                    )
                    for tok in set(_hybrid_tokens(row_content)):
                        doc_freq[tok] = doc_freq.get(tok, 0) + 1
                num_docs = len(all_candidates)
                idf_map = {
                    tok: math.log((num_docs + 1.0) / (df + 1.0)) + 1.0
                    for tok, df in doc_freq.items()
                }

                ref_keys = [f"{r['type']}:{r['rowid']}" for r in all_candidates]
                placeholders = ",".join("?" for _ in ref_keys)
                cursor.execute(
                    f"SELECT * FROM memory_metadata WHERE ref_key IN ({placeholders})",
                    ref_keys,
                )
                meta_map = {dict(m)["ref_key"]: dict(m) for m in cursor.fetchall()}

                now_dt = _to_naive_local_dt(now_ts) or datetime.now()
                now_iso = now_dt.isoformat()
                scored_results = []

                for row in all_candidates:
                    from_fts = bool(row.pop("_from_fts", False))
                    ref_key = f"{row['type']}:{row['rowid']}"
                    meta = meta_map.get(ref_key)
                    if meta:
                        imp = float(meta.get("importance", 0.45))
                        reinf = int(meta.get("reinforcement_count", 0))
                        last_acc = meta.get("last_accessed_at") or row.get("timestamp", "")
                        pinned = bool(meta.get("pinned", 0))
                    else:
                        imp = compute_memory_importance(
                            row.get("user_msg", ""),
                            row.get("ai_reply", "") or row.get("summary_text", ""),
                            memory_type=row["type"],
                        )
                        reinf = 0
                        last_acc = row.get("timestamp", "")
                        pinned = False

                    ref_dt = _to_naive_local_dt(last_acc) or _to_naive_local_dt(row.get("timestamp", ""))
                    if ref_dt is not None:
                        days_since = max(0.0, (now_dt - ref_dt).total_seconds() / 86400.0)
                    else:
                        days_since = 0.0

                    strength = compute_memory_strength(imp, reinf, days_since, pinned=pinned)
                    if (not pinned) and (imp <= 0.25) and days_since >= 1.0 and strength < min_strength:
                        continue

                    content_to_score = row.get("summary_text", "")
                    if row["type"] == "history":
                        content_to_score = f"{row.get('user_msg', '')} {row.get('ai_reply', '')}"

                    lexical_sim = compute_cosine_similarity(query, content_to_score)
                    hybrid_sim = compute_hybrid_similarity(query, content_to_score, idf_map=idf_map)
                    if not from_fts:
                        if imp <= 0.22 and hybrid_sim < 0.30:
                            continue
                        if hybrid_sim < 0.14:
                            continue

                    sim = max(lexical_sim, hybrid_sim)
                    if from_fts:
                        sim += 0.10

                    if content_words:
                        lower_content = content_to_score.lower()
                        matched_words = sum(1 for w in content_words if w.lower() in lower_content)
                        if matched_words == len(content_words):
                            sim += 0.25
                        elif matched_words > 0:
                            sim += 0.10 * (matched_words / len(content_words))

                    if active_project and row.get("project") == active_project:
                        sim += 0.20
                    elif row.get("project") and row.get("project").lower() in query.lower():
                        sim += 0.15

                    sim += 0.08 * (imp - 0.45) - 0.25 * (1.0 - strength)

                    row["ref_key"] = ref_key
                    row["importance"] = imp
                    row["reinforcement_count"] = reinf
                    row["last_accessed_at"] = last_acc
                    row["pinned"] = pinned
                    row["memory_strength"] = strength
                    row["score"] = sim

                    if sim > 0.7:
                        row["confidence"] = "high"
                    elif sim >= 0.4:
                        row["confidence"] = "medium"
                    else:
                        row["confidence"] = "low"

                    scored_results.append(row)

                scored_results.sort(key=lambda x: x["score"], reverse=True)
                top_results = scored_results[:limit]

                if reinforce and top_results:
                    for item in top_results:
                        self._upsert_memory_metadata(
                            cursor,
                            item["ref_key"],
                            item["type"],
                            item["importance"],
                            item.get("timestamp", "") or now_iso,
                            pinned=item["pinned"],
                        )
                        cursor.execute(
                            '''
                            UPDATE memory_metadata
                            SET reinforcement_count = reinforcement_count + 1,
                                last_accessed_at = ?
                            WHERE ref_key = ?
                            ''',
                            (now_iso, item["ref_key"]),
                        )
                        item["reinforcement_count"] += 1
                        item["last_accessed_at"] = now_iso
                    conn.commit()

                return top_results

        except Exception as e:
            print(f"[KnowledgeBase] Search failed: {e}")
            return []

    def prune_faded_memories(
        self,
        min_age_days: float = 30.0,
        strength_threshold: float = 0.08,
        now_ts: Any = None,
    ) -> int:
        """Remove old unpinned, low-importance, unreinforced memories whose retention decayed."""
        if not self.enabled:
            return 0
        try:
            now_dt = _to_naive_local_dt(now_ts) or datetime.now()
            to_prune: list[tuple[str, int]] = []
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    '''
                    SELECT ref_key, importance, reinforcement_count, last_accessed_at, created_at
                    FROM memory_metadata
                    WHERE memory_type = 'history'
                      AND pinned = 0
                      AND importance < 0.5
                      AND reinforcement_count = 0
                    '''
                )
                for row in cursor.fetchall():
                    ref_key = row["ref_key"]
                    ref_dt = _to_naive_local_dt(row["last_accessed_at"] or row["created_at"])
                    if ref_dt is None:
                        continue
                    days_since = (now_dt - ref_dt).total_seconds() / 86400.0
                    if days_since < min_age_days:
                        continue
                    strength = compute_memory_strength(
                        float(row["importance"]),
                        int(row["reinforcement_count"]),
                        days_since,
                        pinned=False,
                    )
                    if strength < strength_threshold:
                        try:
                            rowid = int(ref_key.split(":", 1)[1])
                        except (IndexError, ValueError):
                            continue
                        to_prune.append((ref_key, rowid))

                if to_prune:
                    for ref_key, rowid in to_prune:
                        cursor.execute("DELETE FROM conversation_history WHERE rowid = ?", (rowid,))
                        cursor.execute("DELETE FROM memory_metadata WHERE ref_key = ?", (ref_key,))
                    conn.commit()
            return len(to_prune)
        except Exception:
            return 0

    def delete_conversations_containing(self, keyword: str) -> int:
        if not self.enabled or not keyword:
            return 0
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT rowid FROM conversation_history WHERE user_msg LIKE ? OR ai_reply LIKE ?",
                    (f"%{keyword}%", f"%{keyword}%")
                )
                hist_ids = [f"history:{r[0]}" for r in cursor.fetchall()]
                cursor.execute(
                    "SELECT rowid FROM conversation_summaries WHERE summary_text LIKE ?",
                    (f"%{keyword}%",)
                )
                sum_ids = [f"summary:{r[0]}" for r in cursor.fetchall()]
                cursor.execute(
                    "DELETE FROM conversation_history WHERE user_msg LIKE ? OR ai_reply LIKE ?",
                    (f"%{keyword}%", f"%{keyword}%")
                )
                deleted = cursor.rowcount
                cursor.execute(
                    "DELETE FROM conversation_summaries WHERE summary_text LIKE ?",
                    (f"%{keyword}%",)
                )
                for ref_key in hist_ids + sum_ids:
                    cursor.execute("DELETE FROM memory_metadata WHERE ref_key = ?", (ref_key,))
                conn.commit()
                return deleted
        except Exception:
            return 0

    def list_recent_memories(self, query: str = "", limit: int = 50) -> List[Dict[str, Any]]:
        """List or filter conversation history and session summary entries with pin metadata."""
        if not self.enabled:
            return []
        cap = max(1, min(int(limit or 50), 200))
        q = " ".join(str(query or "").strip().lower().split())
        q_tokens = [tok for tok in re.findall(r"[a-z0-9_+#.-]{2,}", q)] if q else []
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                entries: List[Dict[str, Any]] = []
                # Fetch up to 200 latest history & 60 latest summary rows to filter & sort accurately
                cursor.execute(
                    """
                    SELECT rowid, session_id, project, user_msg, ai_reply, timestamp
                    FROM conversation_history
                    ORDER BY rowid DESC
                    LIMIT 250
                    """
                )
                for row in cursor.fetchall():
                    user_msg = str(row["user_msg"] or "").strip()
                    ai_reply = str(row["ai_reply"] or "").strip()
                    full_text = f"You: {user_msg}\nEcho: {ai_reply}".strip()
                    project = str(row["project"] or "")
                    if q:
                        hay = f"{full_text} {project}".lower()
                        if q not in hay and not (q_tokens and all(tok in hay for tok in q_tokens)):
                            continue
                    preview = f"{user_msg[:90]} -> {ai_reply[:110]}" if ai_reply else user_msg[:180]
                    entries.append({
                        "ref_id": int(row["rowid"]),
                        "ref_key": f"history:{int(row['rowid'])}",
                        "source_type": "history",
                        "session_id": str(row["session_id"] or ""),
                        "project": project,
                        "timestamp": str(row["timestamp"] or ""),
                        "title": user_msg[:80] or "Conversation turn",
                        "text": full_text,
                        "preview": preview,
                        "pinned": False,
                        "importance": 0.45,
                    })

                cursor.execute(
                    """
                    SELECT rowid, session_id, project, summary_text, timestamp
                    FROM conversation_summaries
                    ORDER BY rowid DESC
                    LIMIT 100
                    """
                )
                for row in cursor.fetchall():
                    summary_text = str(row["summary_text"] or "").strip()
                    project = str(row["project"] or "")
                    if q:
                        hay = f"{summary_text} {project}".lower()
                        if q not in hay and not (q_tokens and all(tok in hay for tok in q_tokens)):
                            continue
                    entries.append({
                        "ref_id": int(row["rowid"]),
                        "ref_key": f"summary:{int(row['rowid'])}",
                        "source_type": "summary",
                        "session_id": str(row["session_id"] or ""),
                        "project": project,
                        "timestamp": str(row["timestamp"] or ""),
                        "title": "Session summary",
                        "text": summary_text,
                        "preview": summary_text[:200],
                        "pinned": False,
                        "importance": 0.65,
                    })

                if not entries:
                    return []

                ref_keys = [e["ref_key"] for e in entries]
                placeholders = ",".join("?" for _ in ref_keys)
                cursor.execute(
                    f"SELECT ref_key, importance, pinned FROM memory_metadata WHERE ref_key IN ({placeholders})",
                    ref_keys,
                )
                meta_map = {
                    str(r["ref_key"]): (bool(r["pinned"]), float(r["importance"] or 0.45))
                    for r in cursor.fetchall()
                }
                for e in entries:
                    if e["ref_key"] in meta_map:
                        e["pinned"], e["importance"] = meta_map[e["ref_key"]]

                entries.sort(key=lambda item: (item["timestamp"] or "", item["ref_id"]), reverse=True)
                return entries[:cap]
        except Exception:
            return []

    def set_memory_pinned(self, source_type: str, ref_id: int, pinned: bool) -> bool:
        """Toggle or set memory_metadata.pinned for a specific history or summary row."""
        if not self.enabled or source_type not in {"history", "summary"}:
            return False
        table = "conversation_history" if source_type == "history" else "conversation_summaries"
        ref_key = f"{source_type}:{int(ref_id)}"
        pin_val = 1 if bool(pinned) else 0
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(f"SELECT timestamp FROM {table} WHERE rowid = ?", (int(ref_id),))
                row = cursor.fetchone()
                if row is None:
                    return False
                ts = str(row[0] or datetime.now().isoformat())
                cursor.execute("SELECT ref_key FROM memory_metadata WHERE ref_key = ?", (ref_key,))
                if cursor.fetchone() is not None:
                    cursor.execute(
                        "UPDATE memory_metadata SET pinned = ? WHERE ref_key = ?",
                        (pin_val, ref_key),
                    )
                else:
                    default_imp = 0.65 if source_type == "summary" else 0.45
                    cursor.execute(
                        """
                        INSERT INTO memory_metadata
                            (ref_key, memory_type, importance, reinforcement_count, last_accessed_at, created_at, pinned)
                        VALUES (?, ?, ?, 0, ?, ?, ?)
                        """,
                        (ref_key, source_type, default_imp, ts, ts, pin_val),
                    )
                conn.commit()
                return True
        except Exception:
            return False

    def delete_memory_entry(self, source_type: str, ref_id: int) -> bool:
        """Delete one conversation_history or conversation_summaries entry and its metadata."""
        if not self.enabled or source_type not in {"history", "summary"}:
            return False
        table = "conversation_history" if source_type == "history" else "conversation_summaries"
        ref_key = f"{source_type}:{int(ref_id)}"
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(f"DELETE FROM {table} WHERE rowid = ?", (int(ref_id),))
                deleted = cursor.rowcount > 0
                cursor.execute("DELETE FROM memory_metadata WHERE ref_key = ?", (ref_key,))
                conn.commit()
                return deleted
        except Exception:
            return False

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
