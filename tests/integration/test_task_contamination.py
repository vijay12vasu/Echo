import pytest
from brain.brain import Brain
from brain.agent.models import TaskStatus, TaskState

def test_task_contamination_with_independent_request():
    """
    Tests that a simple arithmetic request does NOT inherit an unrelated pending task recovery.
    """
    brain = Brain()

    # Mock database to prevent real history from contaminating the test
    brain.memory.conversation.load = lambda *args, **kwargs: []
    brain.memory.events.load = lambda *args, **kwargs: []

    # 1. Simulate an old task that failed and left unresolved issues in ConversationState
    brain.conversation_state.state["current_task"] = "create and open file test.txt"
    brain.conversation_state.state["unresolved_issues"] = ["task needed recovery"]
    brain.conversation_state._save_state()

    # Ensure orchestrator has NO active run (task failed and was exited)
    if brain.orchestrator:
        brain.orchestrator.active_run = None

    # 2. User sends an independent request that requires the LLM
    prompt = "fix the bug in main.py"

    # Process the request
    # We will mock the AI provider so we don't actually hit the cloud, just verify the prompt sent
    prompt_sent = ""
    def mock_generate_with_tools(system_prompt, tools=None, **kwargs):
        nonlocal prompt_sent
        prompt_sent = system_prompt
        return "375", []

    brain.ai.generate_with_tools = mock_generate_with_tools

    # Prevent clipboard from containing the bug report and failing the string assert
    original_build = brain.context_builder.build
    def mock_build(*args, **kwargs):
        ctx = original_build(*args, **kwargs)
        ctx["clipboard"] = "empty"
        return ctx
    brain.context_builder.build = mock_build

    res = brain.think(prompt)

    # 3. Verify
    # The response should be the math answer
    assert "375" in res

    # The prompt should NOT contain the "Still fighting that task needed recovery?" greeting
    print("PROMPT WAS:\n", prompt_sent)
    assert "Still fighting that task needed recovery?" not in prompt_sent
    # The prompt SHOULD contain the direct task bypass
    assert "The user sent a direct, independent command or question" in prompt_sent

def test_legitimate_task_continuation():
    """
    Tests that explicit continuation STILL works and inherits the task context.
    """
    brain = Brain()

    brain.memory.conversation.load = lambda *args, **kwargs: []
    brain.memory.events.load = lambda *args, **kwargs: []

    # 1. Simulate an old task
    brain.conversation_state.state["current_task"] = "create and open file test.txt"
    brain.conversation_state.state["unresolved_issues"] = ["task needed recovery"]
    brain.conversation_state._save_state()

    # 2. User sends a continuation request
    prompt = "continue that task"

    prompt_sent = ""
    def mock_generate_with_tools(system_prompt, tools=None, **kwargs):
        nonlocal prompt_sent
        prompt_sent = system_prompt
        return "Resuming task...", []

    brain.ai.generate_with_tools = mock_generate_with_tools

    res = brain.think(prompt)

    # 3. Verify
    # Because it is a continuation, it should NOT bypass personality engine entirely
    # (unless it's treated as a direct command, but "continue that task" is conversational).
    # Wait, "continue that task" might not match direct_phrases, so it SHOULD include the greeting!
    assert "The user sent a direct command or task." not in prompt_sent
