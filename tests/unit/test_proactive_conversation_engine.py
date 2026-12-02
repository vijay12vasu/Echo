"""
tests/unit/test_proactive_conversation_engine.py

Focused unit tests for Phase 2, Milestone 2.1 — Proactive Conversation Engine:
1. Topic selection from pending intentions and conversation state.
2. Idle-return gating (opportunity vs premature interruption).
3. Cooldown enforcement (minimum 20 minutes) & hourly budget (max 2/hour).
4. Duplicate topic prevention (24-hour window).
5. Quiet hours gating (including overnight wraparound).
6. Fullscreen & user typing suppression.
7. Waiting-for-user-response guardrail (Anti-Chatter Loop).
8. Clearing waiting latch and parsing explicit pause requests on user reply.
9. Persistence and state reconstruction across simulated restarts.
"""

import json
import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime
from unittest.mock import MagicMock

from brain.cognition.proactive_engine import (
    ProactiveConversationEngine,
    is_quiet_hours,
)
from brain.presence.event_bus import PresenceEventBus
from brain.presence.proactive_policy import EventType


class MockIntentionMemory:
    def __init__(self, items=None):
        self.items = list(items or [])
        self.completed = []

    def pending(self, limit=10):
        return [dict(i) for i in self.items if i.get("id") not in self.completed][:limit]

    def complete(self, item_id):
        self.completed.append(item_id)
        return True


class MockConversationState:
    def __init__(self, state=None):
        self.state = dict(state or {
            "current_project": None,
            "current_topic": None,
            "current_task": None,
            "unresolved_issues": [],
            "blocked_tasks": [],
            "last_interaction_time": 0.0,
        })

    def get_context(self):
        return dict(self.state)


class MockConversationMemory:
    def __init__(self, exchanges=None):
        self.exchanges = list(exchanges or [])

    def load(self):
        return list(self.exchanges)

    def save(self, user, assistant, project=None, intent=None, tool_results=None):
        exchange = {
            "user": user,
            "assistant": assistant,
            "project": project,
            "intent": intent,
            "time": datetime.now().isoformat(),
        }
        self.exchanges.append(exchange)
        return "session_1", None


class TestProactiveConversationEngine(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.state_file = os.path.join(self.test_dir, "proactive_state.json")
        # 14:00 (2:00 PM) daytime, well outside quiet hours
        self.current_time = datetime(2026, 10, 14, 14, 0, 0).timestamp()
        PresenceEventBus.reset_instance()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)
        PresenceEventBus.reset_instance()

    def mock_clock(self):
        return self.current_time

    def _create_engine(
        self,
        intentions=None,
        conv_state=None,
        conv_memory=None,
        presence=None,
        idle_getter=None,
        fullscreen_getter=None,
        min_cooldown=1200,
        max_per_hour=2,
        idle_trigger=180,
        quiet_hours_start="22:00",
        quiet_hours_end="08:00",
    ):
        return ProactiveConversationEngine(
            intention_memory=intentions or MockIntentionMemory(),
            conversation_state=conv_state or MockConversationState(),
            conversation_memory=conv_memory or MockConversationMemory(),
            presence_engine=presence,
            idle_getter=idle_getter or (lambda: 0.0),
            fullscreen_getter=fullscreen_getter or (lambda: False),
            clock=self.mock_clock,
            state_file=self.state_file,
            min_cooldown_seconds=min_cooldown,
            max_per_hour=max_per_hour,
            idle_trigger_seconds=idle_trigger,
            quiet_hours_start=quiet_hours_start,
            quiet_hours_end=quiet_hours_end,
        )

    # ------------------------------------------------------------------
    # Test 1: Topic Selection Prioritization
    # ------------------------------------------------------------------
    def test_topic_selection_priority(self):
        intentions = MockIntentionMemory([
            {"id": "int_1", "text": "review the unit tests", "status": "pending"}
        ])
        conv_state = MockConversationState({
            "current_project": "echo",
            "current_topic": "memory continuity",
            "unresolved_issues": ["scrolling offset calculation"],
            "blocked_tasks": [],
            "last_interaction_time": self.current_time - 3000,
        })
        engine = self._create_engine(intentions=intentions, conv_state=conv_state)

        # 1. Intention takes top priority
        candidate = engine.select_opportunity()
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate["type"], "intention")
        self.assertEqual(candidate["topic_text"], "review the unit tests")

        # 2. When intention is consumed or deduped, unresolved issue is next
        engine.recent_topics[candidate["key"]] = self.current_time
        candidate2 = engine.select_opportunity()
        self.assertIsNotNone(candidate2)
        self.assertEqual(candidate2["type"], "unresolved_issue")
        self.assertEqual(candidate2["topic_text"], "scrolling offset calculation")

        # 3. When unresolved issue is deduped, project continuity is next
        engine.recent_topics[candidate2["key"]] = self.current_time
        candidate3 = engine.select_opportunity()
        self.assertIsNotNone(candidate3)
        self.assertEqual(candidate3["type"], "project_continuity")
        self.assertEqual(candidate3["data"]["project"], "echo")

    # ------------------------------------------------------------------
    # Test 2: Idle-Return Gating (Opportunity vs Premature Interruption)
    # ------------------------------------------------------------------
    def test_idle_return_gating(self):
        idle_seconds = [0.0]
        engine = self._create_engine(
            intentions=MockIntentionMemory([{"id": "1", "text": "test database backup"}]),
            idle_getter=lambda: idle_seconds[0],
            idle_trigger=180,
        )

        # Step A: User is active (idle=10s) -> Not an opportunity -> Should NOT trigger
        idle_seconds[0] = 10.0
        self.assertFalse(engine.check_and_trigger())
        self.assertFalse(engine.waiting_for_user_response)

        # Step B: User goes idle for 200s (>180s) -> Still idle, user not back -> Should NOT trigger
        idle_seconds[0] = 200.0
        self.assertFalse(engine.check_and_trigger())
        self.assertTrue(engine._was_idle)
        self.assertFalse(engine.waiting_for_user_response)

        # Step C: User returns (idle drops to 2.0s) -> Opportunity detected -> Should trigger!
        idle_seconds[0] = 2.0
        triggered = engine.check_and_trigger()
        self.assertTrue(triggered)
        self.assertTrue(engine.waiting_for_user_response)
        self.assertEqual(engine.last_proactive_topic_key, "intention:test database backup")

    # ------------------------------------------------------------------
    # Test 3: Cooldown & Hourly Budget Enforcement
    # ------------------------------------------------------------------
    def test_cooldown_and_hourly_budget(self):
        intentions = MockIntentionMemory([
            {"id": "1", "text": "task one"},
            {"id": "2", "text": "task two"},
            {"id": "3", "text": "task three"},
        ])
        engine = self._create_engine(
            intentions=intentions,
            min_cooldown=1200,  # 20 min
            max_per_hour=2,
        )

        # First trigger
        cand1 = engine.select_opportunity()
        self.assertTrue(engine.trigger_proactive_conversation(cand1))

        # Clear waiting flag to test cooldown specifically
        engine.waiting_for_user_response = False

        # 10 minutes later (< 20 min cooldown)
        self.current_time += 600
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertFalse(can_speak)
        self.assertEqual(reason, "cooldown_active")

        # 21 minutes later (> 20 min cooldown) -> Permitted
        self.current_time += 660
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertTrue(can_speak)

        # Second trigger
        cand2 = engine.select_opportunity()
        self.assertTrue(engine.trigger_proactive_conversation(cand2))
        engine.waiting_for_user_response = False

        # Another 25 minutes later (still within the same hour, 2 triggers already fired)
        self.current_time += 1500
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertFalse(can_speak)
        self.assertEqual(reason, "hourly_budget_exceeded")

        # After 1 full hour has passed from first trigger
        self.current_time += 2000
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertTrue(can_speak)

    # ------------------------------------------------------------------
    # Test 4: Waiting-for-User-Response Guardrail (Anti-Chatter Loop)
    # ------------------------------------------------------------------
    def test_anti_chatter_loop_guardrail(self):
        intentions = MockIntentionMemory([{"id": "1", "text": "check logs"}])
        engine = self._create_engine(intentions=intentions)

        cand = engine.select_opportunity()
        self.assertTrue(engine.trigger_proactive_conversation(cand))
        self.assertTrue(engine.waiting_for_user_response)

        # Advance time by 2 hours (past cooldown and hourly limits)
        self.current_time += 7200

        # Attempt to speak again without user having replied
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertFalse(can_speak)
        self.assertEqual(reason, "waiting_for_user_response")

        # User finally replies in chat
        engine.record_user_reply("I checked them, all clean.")
        self.assertFalse(engine.waiting_for_user_response)

        # Now can speak when opportunity arrives
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertTrue(can_speak)

    # ------------------------------------------------------------------
    # Test 5: Quiet Hours Evaluation (Wraparound and Daytime)
    # ------------------------------------------------------------------
    def test_quiet_hours(self):
        # 1. Overnight window: 22:00 to 08:00
        t_night = datetime(2026, 10, 14, 23, 30)  # 11:30 PM
        self.assertTrue(is_quiet_hours("22:00", "08:00", t_night))

        t_early = datetime(2026, 10, 14, 5, 0)   # 5:00 AM
        self.assertTrue(is_quiet_hours("22:00", "08:00", t_early))

        t_day = datetime(2026, 10, 14, 14, 0)    # 2:00 PM
        self.assertFalse(is_quiet_hours("22:00", "08:00", t_day))

        # 2. Daytime window: 09:00 to 17:00
        t_work = datetime(2026, 10, 14, 11, 0)
        self.assertTrue(is_quiet_hours("09:00", "17:00", t_work))

        t_evening = datetime(2026, 10, 14, 19, 0)
        self.assertFalse(is_quiet_hours("09:00", "17:00", t_evening))

    # ------------------------------------------------------------------
    # Test 6: Fullscreen & User Typing Suppression
    # ------------------------------------------------------------------
    def test_fullscreen_and_typing_suppression(self):
        is_fs = [False]
        engine = self._create_engine(
            intentions=MockIntentionMemory([{"id": "1", "text": "check logs"}]),
            fullscreen_getter=lambda: is_fs[0],
        )

        # Normal condition
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertTrue(can_speak)

        # User is typing in chatbox
        can_speak, reason = engine.can_initiate_conversation(
            user_interaction_state="typing", is_opportunity=True
        )
        self.assertFalse(can_speak)
        self.assertEqual(reason, "user_typing")

        # Fullscreen application active
        is_fs[0] = True
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertFalse(can_speak)
        self.assertEqual(reason, "foreground_fullscreen")

    # ------------------------------------------------------------------
    # Test 7: Explicit Pause Request via User Message
    # ------------------------------------------------------------------
    def test_explicit_pause_request(self):
        engine = self._create_engine()

        # User sends explicit pause message
        engine.record_user_reply("Please be quiet for 45 minutes")
        self.assertEqual(engine.paused_until, self.current_time + 45 * 60)

        # Check gating
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertFalse(can_speak)
        self.assertEqual(reason, "explicit_pause_active")

        # Advance clock past 45 minutes
        self.current_time += 46 * 60
        can_speak, reason = engine.can_initiate_conversation(is_opportunity=True)
        self.assertTrue(can_speak)

    # ------------------------------------------------------------------
    # Test 8: State Persistence & Restart Reconstruction
    # ------------------------------------------------------------------
    def test_persistence_and_restart_reconstruction(self):
        conv_memory = MockConversationMemory()
        intentions = MockIntentionMemory([{"id": "1", "text": "review pull request"}])
        engine1 = self._create_engine(
            intentions=intentions,
            conv_memory=conv_memory,
        )

        # Echo initiates a proactive conversation
        cand = engine1.select_opportunity()
        engine1.trigger_proactive_conversation(cand)
        self.assertTrue(engine1.waiting_for_user_response)

        # Verify state file was written to disk
        self.assertTrue(os.path.exists(self.state_file))
        with open(self.state_file, "r", encoding="utf-8") as f:
            saved_data = json.load(f)
        self.assertTrue(saved_data["waiting_for_user_response"])
        self.assertEqual(saved_data["last_proactive_topic_key"], "intention:review pull request")

        # Verify conversation memory recorded the prompt
        exchanges = conv_memory.load()
        self.assertEqual(len(exchanges), 1)
        self.assertEqual(exchanges[0]["user"], ProactiveConversationEngine.PROACTIVE_USER_MARKER)

        # Simulate Application Restart: Create fresh engine instance
        engine2 = ProactiveConversationEngine(
            intention_memory=intentions,
            conversation_state=MockConversationState(),
            conversation_memory=conv_memory,
            clock=self.mock_clock,
            state_file=self.state_file,
        )

        # Verify engine2 immediately knows it is still waiting for user response
        self.assertTrue(engine2.waiting_for_user_response)
        can_speak, reason = engine2.can_initiate_conversation(is_opportunity=True)
        self.assertFalse(can_speak)
        self.assertEqual(reason, "waiting_for_user_response")

        # Even if the state file was deleted, conversation memory reconstructs it
        os.remove(self.state_file)
        engine3 = ProactiveConversationEngine(
            intention_memory=intentions,
            conversation_state=MockConversationState(),
            conversation_memory=conv_memory,
            clock=self.mock_clock,
            state_file=self.state_file,
        )
        self.assertTrue(engine3.waiting_for_user_response)

        # Now simulate user replying in chat
        engine3.record_user_reply("Yes, let's look at the PR now.")
        self.assertFalse(engine3.waiting_for_user_response)


if __name__ == "__main__":
    unittest.main()
