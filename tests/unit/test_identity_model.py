import pytest
from brain.cognition.identity_model import IdentityModel

def test_default_state():
    model = IdentityModel()
    assert model.identity_name == "Echo"
    assert model.confidence == 0.8
    assert model.uncertainty == 0.2
    assert model.frustration == 0.0
    assert model.state_version == 1

def test_confidence_bounds():
    model = IdentityModel()
    model.confidence = 0.95
    model.record_success("Test")
    assert model.confidence == 1.0 # Clamped at 1.0
    
    model.confidence = 0.05
    model.record_failure("Test")
    assert model.confidence == 0.0 # Clamped at 0.0

def test_uncertainty_bounds():
    model = IdentityModel()
    model.uncertainty = 0.95
    model.record_failure("Test")
    assert model.uncertainty == 1.0
    
    model.uncertainty = 0.02
    model.record_success("Test")
    assert model.uncertainty == 0.0

def test_success_transition():
    model = IdentityModel()
    initial_conf = model.confidence
    initial_unc = model.uncertainty
    initial_sat = model.satisfaction
    initial_frust = 0.5
    model.frustration = initial_frust
    
    model.record_success("Finished task A")
    
    assert model.confidence > initial_conf
    assert model.uncertainty < initial_unc
    assert model.satisfaction > initial_sat
    assert model.frustration < initial_frust
    assert model.last_significant_outcome == "Success: Finished task A"
    assert "Finished task A" in model.recent_successes
    assert model.state_version == 2

def test_failure_transition():
    model = IdentityModel()
    initial_conf = model.confidence
    initial_unc = model.uncertainty
    initial_sat = model.satisfaction
    initial_frust = model.frustration
    initial_caution = model.caution
    
    model.record_failure("Failed task B")
    
    assert model.confidence < initial_conf
    assert model.uncertainty > initial_unc
    assert model.satisfaction < initial_sat
    assert model.frustration > initial_frust
    assert model.caution > initial_caution
    assert model.last_significant_outcome == "Failure: Failed task B"
    assert "Failed task B" in model.recent_failures
    assert model.state_version == 2

def test_repeated_failures_remain_bounded():
    model = IdentityModel()
    for i in range(10):
        model.record_failure(f"Fail {i}")
        
    assert model.confidence == 0.0
    assert model.uncertainty == 1.0
    assert model.frustration == 1.0
    assert model.satisfaction == 0.0
    assert model.caution == 1.0
    
    # History bounds to 5
    assert len(model.recent_failures) == 5
    assert "Fail 9" in model.recent_failures

def test_repeated_successes_remain_bounded():
    model = IdentityModel()
    for i in range(10):
        model.record_success(f"Success {i}")
        
    assert model.confidence == 1.0
    assert model.uncertainty == 0.0
    assert model.frustration == 0.0
    
    assert len(model.recent_successes) == 5
    assert "Success 9" in model.recent_successes

def test_transient_state_reset():
    model = IdentityModel()
    model.frustration = 1.0
    model.satisfaction = 1.0
    
    model.reset_transient_state()
    
    assert model.frustration == 0.7 # 1.0 - 0.3
    assert model.satisfaction < 1.0
    
def test_capability_representation():
    model = IdentityModel()
    assert "Execute approved tools" in model.what_can_i_do()

def test_limitation_representation():
    model = IdentityModel()
    assert "Cannot bypass ExecutiveGate authorization" in model.what_cant_i_do()

def test_active_task_representation():
    model = IdentityModel()
    model.current_active_task = "Writing tests"
    assert model.what_am_i_doing() == "Writing tests"

def test_priority_representation():
    model = IdentityModel()
    assert "Assist the user safely and efficiently" in model.what_are_my_priorities()

def test_recent_outcome_tracking():
    model = IdentityModel()
    model.record_success("S1")
    model.record_failure("F1")
    assert model.what_recently_succeeded() == ["S1"]
    assert model.what_recently_failed() == ["F1"]

def test_deterministic_transitions():
    model = IdentityModel()
    model.record_uncertainty("Networking")
    assert "Networking" in model.what_am_i_uncertain_about()
    assert model.state_version == 2
    
    model.record_clarification("Networking")
    assert "Networking" not in model.what_am_i_uncertain_about()
    assert model.state_version == 3

def test_serialization_deserialization():
    model = IdentityModel()
    model.record_success("Setup")
    model.current_active_task = "Testing"
    
    data = model.to_dict()
    assert data["state_version"] == 2
    assert data["current_active_task"] == "Testing"
    
    restored = IdentityModel.from_dict(data)
    assert restored.state_version == 2
    assert restored.current_active_task == "Testing"
    assert restored.confidence == model.confidence
    assert restored.recent_successes == ["Setup"]
