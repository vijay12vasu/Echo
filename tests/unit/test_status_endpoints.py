import unittest
import json
import threading
import urllib.request
import urllib.error
import time
from unittest.mock import patch
from interfaces.status_manager import status_manager
from interfaces.status_server import StatusServer

class TestStatusEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Use a different port to avoid conflict with running Echo
        cls.port = 8766
        cls.server = StatusServer(port=cls.port)
        cls.server.start()
        time.sleep(0.5) # Wait for server to start

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        # Reset state before each test
        status_manager._init_state()
        status_manager.mark_initializing()
        status_manager.mark_loading_ai()
        status_manager.mark_ready(
            qt_event_loop_running=True,
            controller_initialized=True,
            core_components_ready=True,
            action_gateway_available=True,
            router_available=True,
            offline_supported=True,
            internet_available=False,
        )

    def test_status_endpoint_returns_json(self):
        status_manager.update_status(message="Ready Test", presence_state="idle")

        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/status")
        with urllib.request.urlopen(req) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get('Content-Type'), 'application/json; charset=utf-8')

            body = response.read().decode('utf-8')

            # Must be valid JSON
            data = json.loads(body)
            self.assertEqual(data["message"], "Ready Test")
            self.assertEqual(data["presence_state"], "idle")
            self.assertIn("protocol", data)
            self.assertEqual(data["lifecycle_state"], "READY")
            self.assertEqual(data["process_id"], status_manager.snapshot()["process_id"])
            self.assertGreater(data["status_version"], 0)

    def test_display_status_returns_plain_text(self):
        status_manager.update_status(message="Thinking...", presence_state="thinking")

        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/display-status")
        with urllib.request.urlopen(req) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get('Content-Type'), 'text/plain; charset=utf-8')

            body = response.read().decode('utf-8')

            # Must be exactly the message, no JSON formatting
            self.assertEqual(body, "Echo • Thinking...")

            # Verify no JSON artifacts
            self.assertNotIn("{", body)
            self.assertNotIn("}", body)
            self.assertNotIn('"', body)
            self.assertNotIn("protocol", body)

    def test_display_status_error_state(self):
        status_manager.update_status(message="Failed", presence_state="error", error="Network Timeout")

        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/display-status")
        with urllib.request.urlopen(req) as response:
            body = response.read().decode('utf-8')
            self.assertEqual(body, "Echo • Error: Network Timeout")

    def test_display_status_attention_state(self):
        status_manager.update_status(message="Failed", presence_state="attention", error="Missing File")

        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/display-status")
        with urllib.request.urlopen(req) as response:
            body = response.read().decode('utf-8')
            self.assertEqual(body, "Echo • Error: Missing File")

    def test_display_status_waiting_state(self):
        status_manager.update_status(message="Waiting for input", presence_state="waiting", requires_confirmation=True)

        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/display-status")
        with urllib.request.urlopen(req) as response:
            body = response.read().decode('utf-8')
            self.assertEqual(body, "Echo • Needs your input")

    def test_display_status_ready_state_has_echo_label(self):
        status_manager.update_status(message="Ready", presence_state="idle")
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
            body = response.read().decode("utf-8")
        self.assertEqual(body, "Echo • Ready")

    def test_display_status_offline_local_model_is_readable(self):
        status_manager.update_status(
            message="Offline • Local • Phi-4-mini", presence_state="working"
        )
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
            body = response.read().decode("utf-8")
        self.assertEqual(body, "Echo • Offline • Local • Phi-4-mini")

    def test_display_status_never_renders_protocol_json_or_tracebacks(self):
        status_manager.update_status(
            message='{"protocol":"1.0","app_name":"Echo","task_active":true}',
            presence_state="working",
        )
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
            body = response.read().decode("utf-8")
        self.assertEqual(body, "Echo • Working...")
        self.assertNotIn('"protocol"', body)

        status_manager.update_status(
            message="Failed", presence_state="error",
            error='Traceback (most recent call last): File "secret.py", line 1',
        )
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
            body = response.read().decode("utf-8")
        self.assertEqual(body, "Echo • Error: Status unavailable")

    def test_display_status_truncates_long_unicode_and_has_fallback(self):
        status_manager.update_status(message="🙂" * 200, presence_state="working")
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
            body = response.read().decode("utf-8")
        self.assertLessEqual(len(body), status_manager.DISPLAY_MAX_LENGTH)
        self.assertTrue(body.startswith("Echo • 🙂"))
        self.assertTrue(body.endswith("…"))

        status_manager.update_status(message="", presence_state="error", error="")
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
            self.assertEqual(response.read().decode("utf-8"), "Echo • Error: Status unavailable")

    def test_display_status_source_failure_returns_readable_fallback(self):
        with patch.object(status_manager, "get_display_message", side_effect=RuntimeError("secret details")):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/display-status") as response:
                self.assertEqual(response.headers.get("Content-Type"), "text/plain; charset=utf-8")
                body = response.read().decode("utf-8")
        self.assertEqual(body, "Echo • Status unavailable")
        self.assertNotIn("secret", body)

    def test_status_server_stop_closes_socket_immediately(self):
        port = 8767
        srv = StatusServer(port=port)
        assert srv.start() is True
        time.sleep(0.2)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/display-status") as resp:
            self.assertEqual(resp.status, 200)
        srv.stop()
        with self.assertRaises((urllib.error.URLError, ConnectionRefusedError, OSError)):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/display-status", timeout=1)

if __name__ == '__main__':
    unittest.main()
