import pytest
import json
import os
import tempfile
from unittest.mock import patch
from brain.memory.memory import Memory

@pytest.fixture
def temp_memory_files():
    # Create temporary files
    conv_fd, conv_path = tempfile.mkstemp(suffix=".json")
    prof_fd, prof_path = tempfile.mkstemp(suffix=".json")
    evt_fd, evt_path = tempfile.mkstemp(suffix=".json")
    proj_fd, proj_path = tempfile.mkstemp(suffix=".json")
    fail_fd, fail_path = tempfile.mkstemp(suffix=".json")
    task_fd, task_path = tempfile.mkstemp(suffix=".json")
    
    with open(conv_path, "w") as f: f.write("[]")
    with open(prof_path, "w") as f: f.write("{}")
    with open(evt_path, "w") as f: f.write("[]")
    with open(proj_path, "w") as f: f.write("{}")
    with open(fail_path, "w") as f: f.write("[]")
    with open(task_path, "w") as f: f.write('{"active_tasks": {}, "history": []}')
    
    # Close immediately so python can overwrite them
    os.close(conv_fd)
    os.close(prof_fd)
    os.close(evt_fd)
    os.close(proj_fd)
    os.close(fail_fd)
    os.close(task_fd)
    
    yield {
        "CONVERSATIONS_FILE": conv_path,
        "PROFILE_FILE": prof_path,
        "EVENTS_FILE": evt_path,
        "PROJECT_FILE": proj_path,
        "FAILURES_FILE": fail_path,
        "TASKS_FILE": task_path
    }
    
    # Cleanup
    for path in [conv_path, prof_path, evt_path, proj_path, fail_path, task_path]:
        try:
            os.remove(path)
        except:
            pass

@pytest.fixture
def memory(temp_memory_files):
    with patch("brain.memory.conversation_memory.CONVERSATIONS_FILE", temp_memory_files["CONVERSATIONS_FILE"]), \
         patch("brain.memory.profile_memory.PROFILE_FILE", temp_memory_files["PROFILE_FILE"]), \
         patch("brain.memory.event_memory.EVENTS_FILE", temp_memory_files["EVENTS_FILE"]), \
         patch("brain.memory.project_memory.PROJECTS_FILE", temp_memory_files["PROJECT_FILE"]), \
         patch("brain.memory.failure_memory.FailureMemory", autospec=True), \
         patch("brain.memory.task_memory.DATABASE_DIR", os.path.dirname(temp_memory_files["TASKS_FILE"])):
        
        # We also need to patch KnowledgeBase so we don't start background indexing during tests
        with patch("brain.memory.knowledge_base.KnowledgeBase"):
            return Memory()

class TestMemorySystem:
    
    def test_empty_memory_handling(self, memory):
        assert memory.recent_conversation() == []
        assert memory.recent_events() == []
        
    def test_store_and_retrieve_conversation(self, memory):
        memory.conversation.save("Hello", "Hi there")
        recent = memory.recent_conversation()
        assert len(recent) == 1
        assert recent[0]["user"] == "Hello"
        assert recent[0]["assistant"] == "Hi there"
        
    def test_context_limits(self, memory):
        # Insert 25 items, recent_conversation should only return 10,
        # but load() might return up to 20 depending on the save logic in conversation_memory.
        for i in range(25):
            memory.conversation.save(f"User {i}", f"Assistant {i}")
            
        recent = memory.recent_conversation()
        assert len(recent) == 20
        assert recent[-1]["user"] == "User 24"
        assert recent[0]["user"] == "User 5"
        
        # Underlying file should hold all saved entries bounded by MAX_CONVERSATION_HISTORY (50)
        all_data = memory.conversation.load()
        assert len(all_data) == 25

    def test_invalid_data_recovery(self, memory, temp_memory_files):
        # Corrupt the JSON file manually
        with open(temp_memory_files["CONVERSATIONS_FILE"], "w") as f:
            f.write("{ invalid json [ ")
            
        # It should recover and return empty list rather than crashing
        assert memory.recent_conversation() == []
        
        # Saving should overwrite the corrupted file with a fresh array
        memory.conversation.save("New", "Data")
        assert len(memory.recent_conversation()) == 1
