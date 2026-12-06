import os
import sqlite3
import time
import math
import re
from collections import Counter
from config.constants import DATABASE_DIR
from config.settings import SEMANTIC_CACHE_ENABLED, SEMANTIC_CACHE_THRESHOLD, SEMANTIC_CACHE_TTL

def tokenize(text):
    text = text.lower()
    words = re.findall(r'\w+', text)
    return words

def compute_cosine_similarity(text1, text2):
    vec1 = Counter(tokenize(text1))
    vec2 = Counter(tokenize(text2))
    
    intersection = set(vec1.keys()) & set(vec2.keys())
    numerator = sum([vec1[x] * vec2[x] for x in intersection])
    
    sum1 = sum([vec1[x] ** 2 for x in vec1.keys()])
    sum2 = sum([vec2[x] ** 2 for x in vec2.keys()])
    denominator = math.sqrt(sum1) * math.sqrt(sum2)
    
    if not denominator:
        return 0.0
    else:
        return float(numerator) / denominator

class CacheHit:
    def __init__(self, response, provider, similarity, confidence):
        self.response = response
        self.provider = provider
        self.similarity = similarity
        self.confidence = confidence

class SemanticCache:
    def __init__(self):
        self.db_path = os.path.join(DATABASE_DIR, "semantic_cache.db")
        self.enabled = SEMANTIC_CACHE_ENABLED
        self.threshold = SEMANTIC_CACHE_THRESHOLD
        self.ttl = SEMANTIC_CACHE_TTL
        
        # Stats tracking
        self.hits = 0
        self.misses = 0
        
        self._init_db()
        
    def _init_db(self):
        os.makedirs(DATABASE_DIR, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS cache (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    normalized_query TEXT,
                    response TEXT NOT NULL,
                    provider TEXT,
                    model TEXT,
                    task_type TEXT,
                    created_at REAL,
                    last_used_at REAL,
                    expires_at REAL
                )
            ''')
            conn.commit()

    def is_cache_safe(self, query):
        """Determine if a query is safe to cache and lookup."""
        q = str(query or "").lower()

        # Arithmetic and numeric expressions must be computed freshly, never cached
        # via fuzzy token similarity (e.g. "What is 485 * 37?" vs "What is ...").
        if re.search(r"\d", q) and re.search(r"[+\-*/%^=]|\b(?:plus|minus|times|divided|multiplied|calculate|compute|math)\b", q):
            return False

        # Live hardware / OS / self-identity / personal queries must never serve stale cached answers.
        dynamic_phrases = (
            "who are you", "what are you", "who is echo", "who created", "who made",
            "who built", "your creator", "my name", "who am i", "what is my", "whats my",
            "my favorite", "laptop spec", "computer spec", "system spec",
            "right now", "battery left", "most ram", "most memory", "running right now",
        )
        if any(phrase in q for phrase in dynamic_phrases):
            return False

        # Pronoun/elliptical follow-ups and temporal recall depend on conversation thread context.
        if re.search(
            r"\b(?:it|that|this|they|them|those|these|earlier|yesterday|last\s+time|previously|talking\s+about|discussing|discussed)\b",
            q,
        ) or re.match(r"^(?:what\s+about|how\s+about|why|tell\s+me\s+more|continue)\b", q.strip()):
            return False

        # Unsafe keywords implying dynamic actions or fresh state
        unsafe_keywords = {
            "open", "close", "launch", "start", "stop", "kill",
            "current", "currently", "now", "today", "weather", "news", "price",
            "time", "date", "status", "screen", "window", "read",
            "type", "click", "delete", "remove", "update",
            "battery", "charging", "ram", "memory", "cpu", "gpu",
            "spec", "specs", "specification", "specifications",
            "storage", "disk", "drive", "process", "processes", "apps",
        }

        words = set(tokenize(q))
        if any(w in words for w in unsafe_keywords):
            return False

        return True

    @staticmethod
    def _numeric_signature(text: str) -> tuple:
        return tuple(re.findall(r"\d+(?:\.\d+)?", str(text or "")))

    @staticmethod
    def _entity_overlap_ok(query: str, candidate: str) -> bool:
        """Prevent short template collisions (e.g. two 'what is X' questions)."""
        stop = {
            "what", "whats", "is", "are", "was", "were", "who", "where", "when",
            "why", "how", "the", "a", "an", "of", "in", "on", "to", "for", "do",
            "does", "did", "can", "could", "tell", "me", "about", "explain",
        }
        q_content = {w for w in tokenize(query) if w not in stop}
        c_content = {w for w in tokenize(candidate) if w not in stop}
        if q_content and c_content and not (q_content & c_content):
            return False
        return True

    def lookup(self, query, required_provider=None):
        if not self.enabled or not self.is_cache_safe(query):
            self.misses += 1
            return None

        now = time.time()

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # Delete expired
            cursor.execute("DELETE FROM cache WHERE expires_at < ?", (now,))
            conn.commit()

            # Fetch candidates
            if required_provider:
                cursor.execute("SELECT * FROM cache WHERE provider = ?", (required_provider,))
            else:
                cursor.execute("SELECT * FROM cache")

            candidates = cursor.fetchall()
            q_nums = self._numeric_signature(query)

            best_match = None
            highest_sim = 0.0

            for row in candidates:
                cand_query = row["query"]
                if not self.is_cache_safe(cand_query):
                    continue
                if q_nums != self._numeric_signature(cand_query):
                    continue
                if not self._entity_overlap_ok(query, cand_query):
                    continue
                sim = compute_cosine_similarity(query, cand_query)
                if sim > highest_sim:
                    highest_sim = sim
                    best_match = row

            if best_match and highest_sim >= self.threshold:
                # Update last_used_at
                cursor.execute("UPDATE cache SET last_used_at = ? WHERE id = ?", (now, best_match["id"]))
                conn.commit()
                self.hits += 1
                return CacheHit(
                    response=best_match["response"],
                    provider=best_match["provider"],
                    similarity=highest_sim,
                    confidence="HIGH"
                )
                
        self.misses += 1
        return None

    def store(self, query, response, provider, model="unknown", task_type="general"):
        if not self.enabled or not self.is_cache_safe(query):
            return
            
        now = time.time()
        expires_at = now + self.ttl
        
        normalized = " ".join(tokenize(query))
        
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                INSERT INTO cache 
                (query, normalized_query, response, provider, model, task_type, created_at, last_used_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (query, normalized, response, provider, model, task_type, now, now, expires_at))
            conn.commit()

    def clear(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM cache")
            conn.commit()

    def get_status(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM cache")
            total = cursor.fetchone()[0]
            
            now = time.time()
            cursor.execute("SELECT COUNT(*) FROM cache WHERE expires_at < ?", (now,))
            expired = cursor.fetchone()[0]
            
            total_requests = self.hits + self.misses
            hit_rate = (self.hits / total_requests * 100) if total_requests > 0 else 0
            
            return {
                "enabled": self.enabled,
                "entries": total,
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate": hit_rate,
                "expired": expired,
                "threshold": self.threshold,
                "ttl": self.ttl
            }
