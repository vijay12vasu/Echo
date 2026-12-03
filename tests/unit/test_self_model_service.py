import pytest
from unittest.mock import MagicMock
from brain.cognition.self_model_service import SelfModelService
from brain.cognition.identity_model import IdentityModel
from brain.presence.event_bus import PresenceEventBus, PresenceEvent
from brain.agent.models import TaskStatus

@pytest.fixture
def mock_memory_service():
    mock_service = MagicMock()
    mock_identity_memory = MagicMock()
    
    # Setup initial mock load
    model = IdentityModel()
    mock_identity_memory.load.return_value = model
    mock_service.identity = mock_identity_memory
    
    return mock_service

@pytest.fixture
def service(mock_memory_service):
    # Ensure fresh event bus instance for each test
    PresenceEventBus._instance = None
    return SelfModelService(mock_memory_service)

def test_initialization(service, mock_memory_service):
    assert service.model is not None
    mock_memory_service.identity.load.assert_called_once()
    assert service.model.identity_name == "Echo"

def test_snapshot(service):
    snapshot = service.get_snapshot()
    assert isinstance(snapshot, dict)
    assert snapshot["identity_name"] == "Echo"
    assert snapshot["confidence"] == 0.8

def test_start_task(service):
    callback_mock = MagicMock()
    service.on_state_changed = callback_mock
    
    service.start_task("Test task")
    assert service.model.current_active_task == "Test task"
    callback_mock.assert_called_once()

def test_record_success(service):
    service.record_success("Task accomplished")
    assert "Task accomplished" in service.model.recent_successes
    assert service.model.confidence > 0.8  # Confidence should increase

def test_record_failure(service):
    service.record_failure("Task failed")
    assert "Task failed" in service.model.recent_failures
    assert service.model.confidence < 0.8  # Confidence should decrease

def test_record_cancellation(service):
    service.record_cancellation()
    assert "Task cancelled by user." in service.model.recent_failures
    assert service.model.current_active_task == "Waiting for a task"

def test_record_uncertainty(service):
    service.record_uncertainty("New topic")
    assert "New topic" in service.model.uncertain_topics
    assert service.model.uncertainty > 0.2

def test_persistence_interaction(service, mock_memory_service):
    service.persist()
    mock_memory_service.identity.save.assert_called_once_with(service.model)

def test_event_bus_task_started(service, mock_memory_service):
    bus = PresenceEventBus()
    bus.emit(PresenceEvent(type="task_started", source="test", data={"task": "Event Task"}))
    
    assert service.model.current_active_task == "Event Task"
    mock_memory_service.identity.save.assert_called()

def test_event_bus_task_completed(service):
    bus = PresenceEventBus()
    bus.emit(PresenceEvent(type="task_completed", source="test", data={"task": "Event Task"}))
    
    assert service.model.current_active_task == "Waiting for a task"
    assert "Completed: Event Task" in service.model.recent_successes

def test_event_bus_task_failed(service):
    bus = PresenceEventBus()
    bus.emit(PresenceEvent(type="task_failed", source="test", data={"task": "Event Task", "status": TaskStatus.FAILED}))
    
    assert service.model.current_active_task == "Waiting for a task"
    assert "Failed: Event Task" in service.model.recent_failures

def test_event_bus_task_cancelled(service):
    bus = PresenceEventBus()
    bus.emit(PresenceEvent(type="task_failed", source="test", data={"task": "Event Task", "status": TaskStatus.CANCELLED}))
    
    assert service.model.current_active_task == "Waiting for a task"
    assert "Cancelled: Event Task" in service.model.recent_failures
