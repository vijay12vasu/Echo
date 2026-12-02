from brain.ai.router import AIRouter
from brain.ai.tool_executor import ToolExecutor
from unittest.mock import MagicMock


def _router():
    router = AIRouter.__new__(AIRouter)
    router.tool_executor = ToolExecutor()
    router.memory = None
    return router


def test_ip_configuration_routes_to_actual_local_cmd_result():
    response, tools = _router()._deterministic_route("Show my IP configuration.")
    assert tools == ["execute_command"]
    assert response.strip()


def test_hostname_routes_to_actual_local_cmd_result():
    response, tools = _router()._deterministic_route("What's my hostname?")
    assert tools == ["execute_command"]
    assert response.strip()


def test_logged_in_identity_routes_to_actual_local_cmd_result():
    response, tools = _router()._deterministic_route("Who am I logged in as?")
    assert tools == ["execute_command"]
    assert response.strip()


def test_local_port_lookup_uses_structured_tool_without_connectivity_probe():
    response, tools = _router()._deterministic_route("Check what is using port 8080.")
    assert tools == ["get_port_usage"]
    assert "port 8080" in response.lower()


def test_java_installation_query_uses_local_inspection():
    response, tools = _router()._deterministic_route("Check whether Java is installed.")
    assert tools == ["inspect_application_installation"]
    assert "java:" in response.lower()


def _router_with_saved_result(result):
    router = AIRouter.__new__(AIRouter)
    router.memory = MagicMock()
    router.memory.conversation.latest_tool_result.return_value = {"result": result}
    router.tool_executor = ToolExecutor()
    return router


def test_terminal_process_result_can_be_referenced_and_killed_with_confirmation():
    entity = {"id": "proc-1", "type": "process", "name": "java.exe", "path": "",
              "metadata": {"pid": 4321, "local_port": 8080}}
    router = _router_with_saved_result({
        "operation": "get_port_usage", "success": True, "port": 8080,
        "entities": [entity], "count": 1,
    })

    answer, tools = router._resolve_result_reference("What process was using it?")
    assert "java.exe (PID 4321)" in answer
    assert tools == []

    answer, tools = router._resolve_result_reference("Kill that process.")
    assert tools == ["terminate_process"]
    assert "confirmation" in answer.lower()
    assert router.tool_executor.pending_action["arguments"]["identifier"] == "4321"


def test_terminal_result_can_be_rerun_and_bounded_output_recalled():
    result = {
        "operation": "execute_command", "success": True, "entities": [],
        "result": {"command": "hostname", "shell": "cmd", "task_id": "task-1",
                   "stdout": "ECHO-PC", "stderr": "", "truncated": False},
    }
    router = _router_with_saved_result(result)
    router.tool_executor.execute = MagicMock(return_value="ECHO-PC")

    answer, tools = router._resolve_result_reference("Run that again")
    assert answer == "ECHO-PC"
    assert tools == ["execute_command"]
    router.tool_executor.execute.assert_called_once_with(
        "execute_command", {"command": "hostname", "shell": "cmd", "session_id": "task-1"}
    )

    answer, tools = router._resolve_result_reference("Show me the full output")
    assert answer == "ECHO-PC"
    assert tools == []
