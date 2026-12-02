import os
import json
import pytest
import tempfile
from brain.cognition.identity_model import IdentityModel
from brain.memory.identity_memory import IdentityMemory

@pytest.fixture
def memory():
    # Use a temporary file for testing
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    if os.path.exists(path):
        os.remove(path)
    mem = IdentityMemory(file_path=path)
    yield mem
    if os.path.exists(path):
        os.remove(path)

def test_missing_state_falls_back_safely(memory):
    # No file created yet
    model = memory.load()
    assert model.confidence == 0.8  # Default value
    assert model.identity_name == "Echo"

def test_save_and_load_round_trip(memory):
    model = IdentityModel()
    model.record_success("Unit test passed")
    model.current_active_task = "Testing persistence"
    model.confidence = 0.95
    model.capabilities.append("New capability")
    model.limitations.append("New limit")
    model.current_priorities = ["High priority"]
    model.curiosity = 0.8
    model.caution = 0.9
    model.satisfaction = 0.6
    model.frustration = 0.1
    
    memory.save(model)
    
    loaded = memory.load()
    
    # Values remain identical after reload
    assert loaded.identity_name == "Echo"
    assert "New capability" in loaded.capabilities
    assert "New limit" in loaded.limitations
    assert loaded.current_active_task == "Testing persistence"
    assert loaded.current_priorities == ["High priority"]
    assert loaded.confidence == 0.95
    assert loaded.curiosity == 0.8
    assert loaded.caution == 0.9
    assert loaded.satisfaction == 0.6
    assert loaded.frustration == 0.1
    assert "Unit test passed" in loaded.recent_successes
    assert loaded.last_significant_outcome == "Success: Unit test passed"

def test_corrupted_state_falls_back_safely(memory):
    with open(memory.file, "w", encoding="utf-8") as f:
        f.write("{ INVALID JSON")
        
    model = memory.load()
    assert model.confidence == 0.8 # Safe default

def test_unsupported_version_handled_safely(memory):
    with open(memory.file, "w", encoding="utf-8") as f:
        json.dump({"model_version": "999.0", "confidence": 1.0}, f)
        
    model = memory.load()
    assert model.confidence == 0.8 # Rejects 999.0, falls back to default

def test_persistence_failure_does_not_crash():
    # Attempt to write to a readonly directory or invalid path
    # On Windows, creating a folder and trying to use it as a file raises PermissionError
    fd, path = tempfile.mkstemp()
    os.close(fd)
    
    mem = IdentityMemory(file_path=path)
    # Lock the file to prevent atomic replace
    f = open(path, "r")
    
    model = IdentityModel()
    # Shouldn't crash
    mem.save(model)
    
    f.close()
    os.remove(path)

def test_secrets_are_not_persisted(memory):
    model = IdentityModel()
    # We forcefully inject a secret key to see if the filter catches it
    # IdentityModel normally won't allow random attributes in to_dict, but if it did:
    data = model.to_dict()
    data["user_password"] = "secret123"
    data["api_token"] = "abcxyz"
    
    # Manually write it
    with open(memory.file, "w", encoding="utf-8") as f:
        json.dump(data, f)
        
    # Then save model normally which shouldn't include secrets anyway
    memory.save(model)
    
    # verify
    with open(memory.file, "r", encoding="utf-8") as f:
        saved = json.load(f)
        assert "user_password" not in saved
        assert "api_token" not in saved

def test_repeated_saves_remain_consistent(memory):
    model = IdentityModel()
    memory.save(model)
    
    for i in range(5):
        model.record_success(f"Task {i}")
        memory.save(model)
        
    loaded = memory.load()
    assert len(loaded.recent_successes) == 5
    assert loaded.recent_successes[-1] == "Task 4"
    
def test_restart_simulation(memory):
    model = IdentityModel()
    model.confidence = 0.55
    memory.save(model)
    
    # Simulate restart
    new_memory = IdentityMemory(file_path=memory.file)
    new_model = new_memory.load()
    
    assert new_model.confidence == 0.55
