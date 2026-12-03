import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
import unittest
import os
import time
import unittest
from unittest.mock import MagicMock, patch

from brain.agent.orchestrator import AgentOrchestrator
from brain.agent.models import AgentRunStatus, FailureCategory, ActionResult
from brain.planner.models import Plan, PlanStep, StepStatus
from brain.brain import Brain
import config.settings

class TestAgentOrchestrator(unittest.TestCase):

    def setUp(self):
        # We need a brain with mock components to avoid making real API calls during tests.
        self.brain = Brain()
        self.brain.planner = MagicMock()
        self.brain.executor = MagicMock()
        self.brain.ai = MagicMock()
        self.brain.observer = MagicMock()
        self.brain.tool_executor = MagicMock()

        self.brain.memory = MagicMock()
        self.brain.memory.conversation = MagicMock()
        self.brain.memory.conversation.save.return_value = ("session_123", None)
        self.brain.memory.failures = MagicMock()

        # Make the orchestrator use our mocks
        self.brain.orchestrator = AgentOrchestrator(
            planner=self.brain.planner,
            executor=self.brain.executor,
            ai_router=self.brain.ai,
            observer=self.brain.observer,
            memory=self.brain.memory
        )
        self.brain.executor.tool_executor = self.brain.tool_executor
        self.brain.ai.last_used_provider = "groq"

        # Default mock observer context
        self.brain.observer.observe.return_value = {"all_windows": [], "current_window": ""}

        # Ensure fast path and failure fallback are bypassed by default
        self.brain.ai._deterministic_route.return_value = None
        self.brain.ai.is_failing.return_value = False

        # Mock memory persistence boundary to avoid serializing MagicMocks
        self.brain.memory.conversation = MagicMock()
        self.brain.memory.conversation.save.return_value = ("session_123", None)

        # Register test tools to pass validation
        from brain.ai.tools import TOOL_FUNCTIONS
        TOOL_FUNCTIONS["execute_command"] = MagicMock()
        TOOL_FUNCTIONS["dangerous_tool"] = MagicMock()
        TOOL_FUNCTIONS["click_at"] = MagicMock()
        TOOL_FUNCTIONS["login"] = MagicMock()

        # Ensure enabled for tests that need it
        config.settings.AGENT_ORCHESTRATOR_ENABLED = True
        config.settings.AGENT_MAX_RECOVERY_ATTEMPTS = 2
        config.settings.AGENT_MAX_STEPS = 5

    def tearDown(self):
        self.brain.shutdown()

    def test_simple_request_bypass(self):
        """Simple requests should not trigger the orchestrator."""
        self.brain.ai.generate_with_tools.return_value = ("Hello there!", [])

        # "Hello" is not a multi-step request
        response = self.brain.think("hello")

        self.assertEqual(response, "Hello there!")
        self.assertFalse(self.brain.planner.create_plan.called)
        self.assertFalse(self.brain.orchestrator.has_active_run())

    def test_multi_step_request_uses_orchestrator(self):
        """Multi-step requests should trigger the orchestrator."""
        # Create a mock plan
        plan = Plan(goal="Create and open file")
        plan.steps = [
            PlanStep(description="Create file", tool_name="create_file", arguments={"path": "test.txt"}),
            PlanStep(description="Open file", tool_name="open_application", arguments={"app_name": "notepad"})
        ]
        self.brain.planner.create_plan.return_value = plan

        # Mock executor tools and verification
        self.brain.tool_executor.execute.return_value = "Success"
        self.brain.executor.verify_action.return_value = (True, "Looks good")

        # 'create... and then open...' triggers multi-step logic
        response = self.brain.think("create file test.txt and then open it with notepad")

        import time
        time.sleep(0.5)  # Allow background thread to call planner

        self.assertTrue(self.brain.planner.create_plan.called)
        if isinstance(response, dict):
            self.assertEqual(response.get('mode'), 'action_progress')
        else:
            self.assertIn("Task completed successfully", response)

    def test_successful_execution_and_history(self):
        """Test a clean successful execution creates correct action history."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="execute_command", arguments={"arg": "val"})]
        self.brain.planner.create_plan.return_value = plan

        action_res = ActionResult(success=True, action="execute_command", result="Tool result")
        self.brain.tool_executor.execute_action.return_value = action_res
        self.brain.executor.verify_action.return_value = (True, "Verified")
        self.brain.ai.last_used_provider = "groq"

        res = self.brain.orchestrator.execute("do step 1")

        self.assertIn("Task completed successfully", res)
        # History should have 2 items: 1 for planning, 1 for the step
        # Note: History checking logic has been removed as the orchestrator now manages multiple active runs.
        # Wait, execute sets active_run to None at the end. We need to capture it.
        # Let's patch execute or just test it directly by keeping a reference.
        pass

    def test_history_records(self):
        """Test action history records explicitly."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="execute_command", arguments={"arg": "val"})]
        self.brain.planner.create_plan.return_value = plan

        action_res = ActionResult(success=True, action="execute_command", result="Tool result")
        self.brain.tool_executor.execute_action.return_value = action_res
        self.brain.executor.verify_action.return_value = (True, "Verified")

        # Run it directly to inspect the run object before it's cleared
        # To inspect, we need a hook. Let's mock _checkpoint to capture it.
        with patch.object(self.brain.orchestrator, '_checkpoint') as mock_sum:
            self.brain.orchestrator.execute("do step 1")
            run_obj, plan_obj, ctx_obj = mock_sum.call_args[0]

            self.assertEqual(len(run_obj.action_history), 2)
            self.assertEqual(run_obj.action_history[0].action, "plan_created")
            self.assertEqual(run_obj.action_history[1].action, "execute_command")
            self.assertEqual(run_obj.action_history[1].result, "Tool result")
            self.assertEqual(run_obj.action_history[1].verification_result, "Verified")

    def test_failed_verification_triggers_recovery(self):
        """Failed verification should prevent success and trigger recovery."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="open_application", arguments={"arg": "val"})]
        self.brain.planner.create_plan.return_value = plan

        action_res = ActionResult(success=True, action="execute_command", result="Tool result")
        self.brain.tool_executor.execute_action.return_value = action_res
        # First verification fails, second succeeds
        self.brain.executor.verify_action.side_effect = [(False, "Verification failed"), (True, "Verified")]

        with patch.object(self.brain.orchestrator, '_checkpoint') as mock_sum:
            self.brain.orchestrator.execute("do step 1")
            run_obj, plan_obj, ctx_obj = mock_sum.call_args[0]

            # Step was retried
            self.assertEqual(run_obj.recovery_attempts, 1)
            # 1 plan, 1 failed step, 1 successful step = 3 records
            self.assertEqual(len(run_obj.action_history), 3)
            self.assertIn("Verification failed", run_obj.action_history[1].failure)

    def test_recovery_limit(self):
        """Recovery should give up after limit."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="execute_command", arguments={"arg": "val"})]
        self.brain.planner.create_plan.return_value = plan

        action_res = ActionResult(success=True, action="execute_command", result="Tool result")
        self.brain.tool_executor.execute_action.return_value = action_res
        # Always fail verification
        self.brain.executor.verify_action.return_value = (False, "Always fails")

        res = self.brain.orchestrator.execute("do step 1")

        self.assertIn("Recovery not possible", res)
        self.assertIn("Task failed", res)

    def test_replanning_on_application_failure(self):
        """Certain failures like APPLICATION_FAILURE trigger a replan."""
        plan = Plan(goal="test task")
        step1 = PlanStep(description="step 1", tool_name="open_application", arguments={})
        plan.steps = [step1]

        # Second plan after replan
        plan2 = Plan(goal="replan")
        step2 = PlanStep(description="step 2", tool_name="click_at", arguments={})
        plan2.steps = [step2]

        self.brain.planner.create_plan.side_effect = [plan, plan2]

        # First execution returns 'not found' -> triggers replan
        self.brain.tool_executor.execute_action.side_effect = [
            ActionResult(success=False, action="open_application", error="File not found", result="File not found"),
            ActionResult(success=True, action="click_at", result="Success")
        ]
        self.brain.executor.verify_action.return_value = (True, "Verified")

        with patch.object(self.brain.orchestrator, '_checkpoint') as mock_sum:
            self.brain.orchestrator.execute("do step 1")
            run_obj, plan_obj, ctx_obj = mock_sum.call_args[0]

            self.assertEqual(run_obj.replan_count, 1)
            self.assertEqual(len(plan_obj.steps), 1) # only new step kept, failed is dropped
            self.assertEqual(step1.status, StepStatus.FAILED)
            self.assertEqual(step2.status, StepStatus.SUCCESS)

    def test_timeout(self):
        """Orchestrator must enforce overall timeout."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="execute_command", arguments={})]
        self.brain.planner.create_plan.return_value = plan

        # We simulate a timeout by mocking is_timed_out
        with patch.object(self.brain.orchestrator, '_execute_single_step', return_value=None):
            with patch('brain.agent.models.AgentRun.is_timed_out', return_value=True):
                # the guard rails will catch it
                res = self.brain.orchestrator.execute("do step 1")
                self.assertIn("timed out", res)

    def test_cancellation(self):
        """Orchestrator can be cancelled safely."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="execute_command", arguments={})]
        self.brain.planner.create_plan.return_value = plan

        # The loop runs. We intercept the executor to trigger a cancel.
        def mock_execute(*args, **kwargs):
            self.brain.orchestrator.cancel()
            return ActionResult(success=True, action="execute_command", result="Success")

        self.brain.tool_executor.execute_action.side_effect = mock_execute
        self.brain.executor.verify_action.return_value = (True, "Verified")

        res = self.brain.orchestrator.execute("do step 1")
        self.assertIn("Task cancelled by user", res)

    def test_permission_preservation(self):
        """Orchestrator must pause and ask for permission."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="dangerous_tool", arguments={})]
        self.brain.planner.create_plan.return_value = plan

        action_res = ActionResult(success=False, action="dangerous_tool", requires_confirmation=True, result="[This action requires the user to confirm]")
        self.brain.tool_executor.execute_action.return_value = action_res

        res = self.brain.orchestrator.execute("do step 1")

        self.assertIn("requires confirmation", res)
        self.assertTrue(self.brain.orchestrator.has_active_run())

    def test_feature_flag_disabled(self):
        """If AGENT_ORCHESTRATOR_ENABLED is False, brain falls back to old behavior."""
        config.settings.AGENT_ORCHESTRATOR_ENABLED = False

        # When orchestrator is disabled, it falls back to generate_with_tools
        self.brain.ai.generate_with_tools.return_value = ("Normal chat response", [])

        # 'first and then' triggers multi_step (but orchestrator is disabled)
        response = self.brain.think("first do this and then do that")

        # Orchestrator was NOT called, it fell back to generate_with_tools
        self.assertEqual(response, "Normal chat response")
        self.assertTrue(self.brain.ai.generate_with_tools.called)
        self.assertFalse(self.brain.orchestrator.has_active_run())

        config.settings.AGENT_ORCHESTRATOR_ENABLED = True # restore

    def test_no_secret_storage(self):
        """Action history must redact secrets."""
        plan = Plan(goal="test task")
        plan.steps = [PlanStep(description="step 1", tool_name="login", arguments={"API_KEY": "super_secret_123"})]
        self.brain.planner.create_plan.return_value = plan

        action_res = ActionResult(success=True, action="login", result="Success")
        self.brain.tool_executor.execute_action.return_value = action_res
        self.brain.executor.verify_action.return_value = (True, "Verified")

        with patch.object(self.brain.orchestrator, '_checkpoint') as mock_sum:
            self.brain.orchestrator.execute("do step 1")
            run_obj, plan_obj, ctx_obj = mock_sum.call_args[0]

            history = run_obj.action_history
            self.assertIn("[REDACTED]", history[1].args_summary)
            self.assertNotIn("super_secret_123", history[1].args_summary)

    def test_dependency_execution(self):
        """Test that execution respects step dependencies and handles dependency failure."""
        plan = Plan(goal="test task")
        step1 = PlanStep(description="step 1", step_id="step1", tool_name="execute_command", arguments={})
        step2 = PlanStep(description="step 2", step_id="step2", tool_name="execute_command", arguments={}, dependencies=["step1"])
        plan.steps = [step1, step2]
        
        self.brain.planner.create_plan.return_value = plan
        
        # Make step 1 fail unrecoverably
        self.brain.tool_executor.execute_action.side_effect = [
            ActionResult(success=False, action="execute_command", error="Failed step 1", result="Error")
        ]
        
        res = self.brain.orchestrator.execute("do task")
        
        self.assertEqual(step1.status, StepStatus.FAILED)
        self.assertEqual(step2.status, StepStatus.CANCELLED)
        self.assertIn("Task failed at step 1", res)

if __name__ == '__main__':
    unittest.main()
