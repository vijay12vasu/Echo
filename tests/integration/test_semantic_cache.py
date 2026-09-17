import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import os
import time
from brain.memory.semantic_cache import SemanticCache, compute_cosine_similarity

def test_semantic_cache():
    print("=== Testing Semantic Cache ===")

    # 1. Similarity Tests
    sim = compute_cosine_similarity("what is java?", "what is java?")
    assert sim > 0.99

    sim2 = compute_cosine_similarity("what is java?", "what is java")
    assert sim2 > 0.99

    sim3 = compute_cosine_similarity("what is java?", "explain java inheritance")
    assert sim3 < 0.6  # Should be low

    print("Similarity function OK.")

    # 2. Cache DB logic
    cache = SemanticCache()
    cache.clear()

    # 3. Store and exact hit
    cache.store("what is python?", "Python is a language.", "groq")

    hit = cache.lookup("what is python?")
    assert hit is not None
    assert hit.response == "Python is a language."
    assert hit.provider == "groq"

    print("Exact hit OK.")

    # 4. Semantic hit
    hit2 = cache.lookup("what is python")
    assert hit2 is not None

    print("Semantic hit OK.")

    # 5. Semantic miss (different intent)
    hit3 = cache.lookup("who made python?")
    assert hit3 is None

    print("Semantic miss OK.")

    # 6. Provider Override respect
    hit4 = cache.lookup("what is python?", required_provider="gemini")
    assert hit4 is None  # Cache was groq

    hit5 = cache.lookup("what is python?", required_provider="groq")
    assert hit5 is not None

    print("Provider override OK.")

    # 7. Unsafe requests
    assert not cache.is_cache_safe("open chrome")
    assert not cache.is_cache_safe("what time is it")
    assert not cache.is_cache_safe("delete that file")
    assert cache.is_cache_safe("how does quicksort work?")

    print("Safety rules OK.")

    # 8. TTL Expiration
    cache.ttl = -10  # expire immediately
    cache.store("ttl test", "expired", "groq")
    hit6 = cache.lookup("ttl test")
    assert hit6 is None

    print("TTL expiration OK.")

    # 9. Status
    cache.clear()
    cache.ttl = 86400
    cache.store("test1", "res", "groq")
    cache.lookup("test1")
    cache.lookup("test2") # miss

    status = cache.get_status()
    assert status['entries'] == 1
    assert status['hits'] >= 1
    assert status['misses'] >= 1

    print("Status metrics OK.")
    print("=== ALL SEMANTIC CACHE TESTS PASSED ===")

if __name__ == "__main__":
    test_semantic_cache()
