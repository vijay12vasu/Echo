import pytest
import time
import threading
from brain.cognition.guardian import Guardian
from execution.scheduler import scheduler, Priority

class TestGuardian:
    def setup_method(self):
        self.guardian = Guardian()

    def test_distracted_state(self):
        result = self.guardian.evaluate(
            context={},
            attention={},
            goal={"goal_state": "distracted"},
            window_minutes=5,
            idle_minutes=0
        )
        assert result["interrupt"] is True
        assert "distracted" in result["reason"].lower()

    def test_long_streak_working(self):
        result = self.guardian.evaluate(
            context={},
            attention={},
            goal={"goal_state": "working"},
            window_minutes=31,  # Over the 30 min threshold
            idle_minutes=0
        )
        assert result["interrupt"] is True
        assert "working the same thing" in result["reason"].lower()

    def test_idle_timeout(self):
        result = self.guardian.evaluate(
            context={},
            attention={},
            goal={"goal_state": "working"},
            window_minutes=2,
            idle_minutes=10  # Over the 8 min threshold
        )
        assert result["interrupt"] is True
        assert "hasn't touched" in result["reason"].lower()

    def test_normal_working(self):
        result = self.guardian.evaluate(
            context={},
            attention={},
            goal={"goal_state": "working"},
            window_minutes=15,
            idle_minutes=2
        )
        assert result["interrupt"] is False
        assert result["reason"] == "User is working."

class TestScheduler:
    def test_basic_submission(self):
        result = []
        def task():
            result.append(True)
            
        event, holder = scheduler.submit(Priority.NORMAL, task)
        event.wait(timeout=2.0)
        assert result == [True]

    def test_exception_recovery(self):
        def crashing_task():
            raise ValueError("Intentional crash")
            
        event, holder = scheduler.submit(Priority.NORMAL, crashing_task)
        event.wait(timeout=2.0)
        assert "error" in holder
        assert isinstance(holder["error"], ValueError)
        assert str(holder["error"]) == "Intentional crash"
        
        # Scheduler should still be alive for new tasks
        result = []
        def good_task():
            result.append("alive")
        event2, holder2 = scheduler.submit(Priority.NORMAL, good_task)
        event2.wait(timeout=2.0)
        assert result == ["alive"]
