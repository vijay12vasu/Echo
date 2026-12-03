from unittest.mock import MagicMock

from brain.planner.planner import Planner


def test_planner_uses_logical_user_folder_paths_and_normalizes_guessed_profile(monkeypatch):
    guessed_path = r"C:\Users\arbitrary-profile\Desktop\EchoTest.txt"
    response = (
        '{"steps":[{"description":"Save the test file",'
        '"tool_name":"write_file","arguments":{"path":"'
        + guessed_path.replace("\\", "\\\\")
        + '","content":"test"}}]}'
    )
    ai = MagicMock()
    ai.generate.return_value = response
    planner = Planner(ai)
    monkeypatch.setattr(planner.registry, "select_capabilities_for_task", MagicMock(return_value=[]))
    monkeypatch.setattr(planner.registry, "get_schemas_for_capabilities", MagicMock(return_value=[]))

    plan = planner.create_plan("Create EchoTest.txt on my Desktop")

    assert plan.steps[0].arguments["path"] == r"Desktop\EchoTest.txt"
    prompt = ai.generate.call_args.args[1]
    assert "NEVER guess or invent a Windows profile name" in prompt
    assert "execution layer resolves logical folder paths" in prompt


def test_planner_preserves_user_supplied_absolute_path(monkeypatch):
    user_path = r"C:\Users\specific-profile\Desktop\EchoTest.txt"
    response = (
        '{"steps":[{"description":"Save the test file",'
        '"tool_name":"write_file","arguments":{"path":"'
        + user_path.replace("\\", "\\\\")
        + '","content":"test"}}]}'
    )
    ai = MagicMock()
    ai.generate.return_value = response
    planner = Planner(ai)
    monkeypatch.setattr(planner.registry, "select_capabilities_for_task", MagicMock(return_value=[]))
    monkeypatch.setattr(planner.registry, "get_schemas_for_capabilities", MagicMock(return_value=[]))

    plan = planner.create_plan(f"Create a file at {user_path}")

    assert plan.steps[0].arguments["path"] == user_path
