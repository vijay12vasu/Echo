import os
import sys
import unittest
import sqlite3
import tempfile
import shutil

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from brain.memory.knowledge_base import KnowledgeBase
from config import settings
from config.constants import DATABASE_DIR

class TestKnowledgeBase(unittest.TestCase):
    def setUp(self):
        # Create a temporary directory for test files
        self.test_dir = tempfile.mkdtemp()
        self.original_roots = settings.KNOWLEDGE_ROOTS
        self.original_enabled = settings.KNOWLEDGE_ENABLED
        self.original_db_dir = DATABASE_DIR

        # Override settings for tests
        settings.KNOWLEDGE_ROOTS = [self.test_dir]
        settings.KNOWLEDGE_ENABLED = True

        # We need to make the DB path isolated so we don't nuke the real one
        self.kb = KnowledgeBase(start_background=False)
        # Override the db_path to point to the temp dir for the test
        self.kb.db_path = os.path.join(self.test_dir, "test_knowledge.db")
        self.kb._init_db()

    def tearDown(self):
        # Restore settings and cleanup
        settings.KNOWLEDGE_ROOTS = self.original_roots
        settings.KNOWLEDGE_ENABLED = self.original_enabled
        import time
        # Small delay to ensure DB connections are closed before rmtree
        time.sleep(0.1)
        try:
            shutil.rmtree(self.test_dir)
        except Exception:
            pass

    def test_disabled_knowledge_base(self):
        self.kb.enabled = False
        res = self.kb.search("test")
        self.assertEqual(res[0]["error"], "Knowledge Base is disabled.")

    def test_indexing_and_search(self):
        # Create a dummy file
        test_file = os.path.join(self.test_dir, "doc1.txt")
        with open(test_file, "w") as f:
            f.write("The quick brown fox jumps over the lazy dog. This is a very specific architectural detail.")

        # Manually trigger index (since background thread is daemon and might race)
        self.kb.index_all()

        # Search for exact keyword
        results = self.kb.search("architectural")
        self.assertGreater(len(results), 0)
        self.assertIn("fox", results[0]["content"])
        self.assertEqual(results[0]["filepath"], test_file)

    def test_ignore_directories(self):
        # Create an ignored directory
        ignored_dir = os.path.join(self.test_dir, ".git")
        os.makedirs(ignored_dir)
        test_file = os.path.join(ignored_dir, "secret.txt")
        with open(test_file, "w") as f:
            f.write("Super secret password that should not be indexed.")

        self.kb.index_all()

        results = self.kb.search("secret")
        self.assertEqual(len(results), 0)

    def test_chunking(self):
        self.kb.chunk_size = 50

        text = "A" * 60
        chunks = self.kb._chunk_text(text)

        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(chunks[0]), 50)
        # Because of overlap (10), chunk 1 starts at index 40, so length is 20
        self.assertEqual(len(chunks[1]), 20)

    def test_duplicate_indexing_prevention(self):
        test_file = os.path.join(self.test_dir, "doc2.txt")
        with open(test_file, "w") as f:
            f.write("Unique string for testing duplicates.")

        self.kb.index_all()

        with sqlite3.connect(self.kb.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM chunks")
            count1 = cursor.fetchone()[0]

        # Index again without modifying the file
        self.kb.index_all()

        with sqlite3.connect(self.kb.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM chunks")
            count2 = cursor.fetchone()[0]

        self.assertEqual(count1, count2)

if __name__ == "__main__":
    unittest.main()
