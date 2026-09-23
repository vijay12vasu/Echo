import os
import sys
import struct
import json
import time
import subprocess
import threading
import pytest

if sys.platform != "win32":
    pytest.skip("Chrome IPC requires Windows Named Pipes", allow_module_level=True)

from brain.chrome.ipc_server import ChromeIPCServer

HOST_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "chrome_host", "host.py")
TEST_PIPE_NAME = r"\\.\pipe\EchoAI_Chrome_IPC_Test"

@pytest.fixture
def ipc_server():
    server = ChromeIPCServer(pipe_name=TEST_PIPE_NAME)
    server.start()
    time.sleep(0.2) # Wait for server to bind
    yield server
    server.stop()

def get_pipe_client(pipe_name=TEST_PIPE_NAME):
    import win32file
    import win32pipe
    import pywintypes
    try:
        win32pipe.WaitNamedPipe(pipe_name, 2000)
        handle = win32file.CreateFile(
            pipe_name,
            win32file.GENERIC_READ | win32file.GENERIC_WRITE,
            0, None, win32file.OPEN_EXISTING, 0, None
        )
        return handle
    except pywintypes.error:
        return None

def read_exactly_test(handle, size):
    import win32file
    import pywintypes
    buf = b''
    while len(buf) < size:
        try:
            hr, data = win32file.ReadFile(handle, size - len(buf))
            if not data:
                break
            buf += data
        except pywintypes.error:
            break
    return buf

class TestChromeIPCServer:
    # A. Named Pipe server starts
    # B. Client connects
    def test_server_starts_and_client_connects(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        assert handle is not None
        win32file.CloseHandle(handle)
        
    # C. PING request succeeds
    # D. request_id is preserved
    # E. response framing is valid
    def test_ping_request_response(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        
        msg = {"type": "PING", "request_id": "test-123"}
        payload = json.dumps(msg).encode('utf-8')
        win32file.WriteFile(handle, struct.pack('<I', len(payload)) + payload)
        
        header = read_exactly_test(handle, 4)
        assert len(header) == 4
        msg_len = struct.unpack('<I', header)[0]
        
        resp_payload = read_exactly_test(handle, msg_len)
        win32file.CloseHandle(handle)
        
        resp = json.loads(resp_payload.decode('utf-8'))
        assert resp["status"] == "ok"
        assert resp["request_id"] == "test-123"
        assert resp["protocol"] == "1.0"
        
    # F. malformed frame rejected (header)
    def test_truncated_header(self, ipc_server):
        import win32file
        import pywintypes
        import threading
        handle = get_pipe_client()
        win32file.WriteFile(handle, b'\x00\x00\x00') # 3 bytes
        
        error_raised = False
        def wait_for_disconnect():
            nonlocal error_raised
            try:
                win32file.ReadFile(handle, 4)
            except pywintypes.error:
                error_raised = True
                
        t = threading.Thread(target=wait_for_disconnect)
        t.start()
        t.join(timeout=4.0)
        
        assert not t.is_alive(), "Test timed out waiting for server to disconnect"
        assert error_raised, "Server did not disconnect as expected"
        win32file.CloseHandle(handle)
        
    # G. oversized frame rejected
    def test_oversized_frame(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        win32file.WriteFile(handle, struct.pack('<I', 2 * 1024 * 1024))
        time.sleep(0.1)
        with pytest.raises(Exception):
            win32file.ReadFile(handle, 4)
        win32file.CloseHandle(handle)
        
    # H. truncated frame handled (payload short)
    # M. client disconnect handled
    def test_truncated_payload(self, ipc_server):
        import win32file
        import pywintypes
        import threading
        handle = get_pipe_client()
        # Declare 100 bytes, send 5 bytes
        win32file.WriteFile(handle, struct.pack('<I', 100) + b'{"a":1}') 
        
        error_raised = False
        def wait_for_disconnect():
            nonlocal error_raised
            try:
                win32file.ReadFile(handle, 4)
            except pywintypes.error:
                error_raised = True
                
        t = threading.Thread(target=wait_for_disconnect)
        t.start()
        t.join(timeout=4.0)
        
        assert not t.is_alive(), "Test timed out waiting for server to disconnect"
        assert error_raised, "Server did not disconnect as expected"
        win32file.CloseHandle(handle)
        
        # Wait a moment, ensure server doesn't crash and can accept another client
        time.sleep(0.2)
        handle2 = get_pipe_client()
        assert handle2 is not None
        win32file.CloseHandle(handle2)
        
    # I. invalid JSON rejected
    def test_invalid_json(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        payload = b'{"bad_json": '
        win32file.WriteFile(handle, struct.pack('<I', len(payload)) + payload)
        time.sleep(0.1)
        with pytest.raises(Exception):
            win32file.ReadFile(handle, 4)
        win32file.CloseHandle(handle)

    # J. unknown message type rejected
    def test_unknown_message_type(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        
        msg = {"type": "HACK", "request_id": "test-bad"}
        payload = json.dumps(msg).encode('utf-8')
        win32file.WriteFile(handle, struct.pack('<I', len(payload)) + payload)
        
        header = read_exactly_test(handle, 4)
        msg_len = struct.unpack('<I', header)[0]
        resp_payload = read_exactly_test(handle, msg_len)
        win32file.CloseHandle(handle)
        
        resp = json.loads(resp_payload.decode('utf-8'))
        assert resp["status"] == "error"
        assert resp["error"] == "unknown transport message"
        
    # L. server shutdown handled
    def test_server_shutdown_handled(self):
        server = ChromeIPCServer(pipe_name=r"\\.\pipe\EchoAI_Chrome_IPC_Shutdown")
        server.start()
        time.sleep(0.1)
        server.stop()
        assert not server.server_thread.is_alive()


class TestChromeHostEndToEnd:
    # K. connection timeout handled (when server is not running)
    def test_host_connection_timeout(self):
        msg = {"request_id": "req-timeout", "type": "PING"}
        payload = json.dumps(msg).encode('utf-8')
        input_data = struct.pack('<I', len(payload)) + payload
        
        # Default pipe name is used by host.py. Since no server is running, it timeouts.
        result = subprocess.run([sys.executable, HOST_SCRIPT], input=input_data, capture_output=True, timeout=2.0)
        assert result.returncode == 0
        
        header = result.stdout[:4]
        msg_len = struct.unpack('<I', header)[0]
        resp_payload = result.stdout[4:4+msg_len]
        resp = json.loads(resp_payload.decode('utf-8'))
        
        assert resp["status"] == "error"
        assert "server unavailable" in resp["error"]
        
    def test_host_end_to_end_ping(self):
        # We need the real IPC_PIPE_NAME for host.py
        server = ChromeIPCServer(pipe_name=r"\\.\pipe\EchoAI_Chrome_IPC")
        server.start()
        time.sleep(0.5)
        
        msg = {"request_id": "req-e2e", "type": "PING"}
        payload = json.dumps(msg).encode('utf-8')
        input_data = struct.pack('<I', len(payload)) + payload
        
        try:
            result = subprocess.run([sys.executable, HOST_SCRIPT], input=input_data, capture_output=True, timeout=2.0)
            assert result.returncode == 0
            
            header = result.stdout[:4]
            msg_len = struct.unpack('<I', header)[0]
            resp_payload = result.stdout[4:4+msg_len]
            resp = json.loads(resp_payload.decode('utf-8'))
            
            assert resp["status"] == "ok"
            assert resp["request_id"] == "req-e2e"
        finally:
            server.stop()
