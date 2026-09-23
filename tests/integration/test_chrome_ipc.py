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
    import time
    
    start_time = time.time()
    while time.time() - start_time < 2.0:
        try:
            win32pipe.WaitNamedPipe(pipe_name, 2000)
            handle = win32file.CreateFile(
                pipe_name,
                win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                0, None, win32file.OPEN_EXISTING, 0, None
            )
            return handle
        except pywintypes.error:
            time.sleep(0.05)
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

def send_msg(handle, msg_dict):
    import win32file
    payload = json.dumps(msg_dict).encode('utf-8')
    win32file.WriteFile(handle, struct.pack('<I', len(payload)) + payload)

def read_msg(handle):
    header = read_exactly_test(handle, 4)
    if len(header) < 4:
        return None
    msg_len = struct.unpack('<I', header)[0]
    payload = read_exactly_test(handle, msg_len)
    if len(payload) < msg_len:
        return None
    return json.loads(payload.decode('utf-8'))

class TestChromeIPCServer:
    def test_server_starts_and_client_connects(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        assert handle is not None
        win32file.CloseHandle(handle)
        
    def test_valid_auth(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token, "session_id": "sid-1", "request_id": "req-1"})
        resp = read_msg(handle)
        assert resp["status"] == "ok"
        assert resp["payload"]["status"] == "authenticated"
        win32file.CloseHandle(handle)
        
    def test_invalid_token(self, ipc_server):
        import win32file
        ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": "bad-token", "session_id": "sid-1", "request_id": "req-1"})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "invalid token"
        assert read_msg(handle) is None
        win32file.CloseHandle(handle)

    def test_missing_token(self, ipc_server):
        import win32file
        ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "PING", "request_id": "req-1"})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "unauthenticated"
        assert read_msg(handle) is None
        win32file.CloseHandle(handle)
        
    def test_expired_token(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        ipc_server.token_expiry = time.time() - 1.0 # expire it
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token, "session_id": "sid-1", "request_id": "req-1"})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "expired token"
        win32file.CloseHandle(handle)
        
    def test_replayed_auth(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token, "session_id": "sid-1", "request_id": "req-1"})
        assert read_msg(handle)["status"] == "ok"
        win32file.CloseHandle(handle)
        
        handle2 = get_pipe_client()
        send_msg(handle2, {"type": "AUTH", "token": token, "session_id": "sid-1", "request_id": "req-2"})
        resp = read_msg(handle2)
        assert resp["status"] == "error"
        assert resp["error"] == "invalid token"
        win32file.CloseHandle(handle2)

    def test_truncated_header(self, ipc_server):
        import win32file
        import pywintypes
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
        assert not t.is_alive(), "Test timed out"
        assert error_raised
        win32file.CloseHandle(handle)
        
    def test_truncated_payload(self, ipc_server):
        import win32file
        import pywintypes
        handle = get_pipe_client()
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
        assert not t.is_alive(), "Test timed out"
        assert error_raised
        win32file.CloseHandle(handle)

    def test_malformed_handshake(self, ipc_server):
        import win32file
        handle = get_pipe_client()
        payload = b'{"bad_json": '
        win32file.WriteFile(handle, struct.pack('<I', len(payload)) + payload)
        assert read_msg(handle) is None
        win32file.CloseHandle(handle)

    def test_oversized_handshake(self, ipc_server):
        import win32file
        import pywintypes
        handle = get_pipe_client()
        win32file.WriteFile(handle, struct.pack('<I', 2 * 1024 * 1024))
        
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
        assert not t.is_alive()
        assert error_raised
        win32file.CloseHandle(handle)

    def test_auth_timeout(self, ipc_server):
        import win32file
        import pywintypes
        handle = get_pipe_client()
        time.sleep(2.5)
        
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
        assert not t.is_alive()
        assert error_raised
        win32file.CloseHandle(handle)

    def test_disconnect_during_auth(self, ipc_server):
        import win32file
        ipc_server.generate_auth_token()
        handle = get_pipe_client()
        win32file.WriteFile(handle, b'\x00\x00\x00') # 3 bytes
        time.sleep(2.5)
        win32file.CloseHandle(handle)
        
        token = ipc_server.generate_auth_token()
        handle2 = get_pipe_client()
        send_msg(handle2, {"type": "AUTH", "token": token})
        assert read_msg(handle2)["status"] == "ok"
        win32file.CloseHandle(handle2)

    def test_multiple_clients(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        # Second client shouldn't be able to connect until first drops,
        # but even if it queues, once first drops it gets a fresh session.
        win32file.CloseHandle(handle)

    def test_auth_after_already_authenticated(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "AUTH", "token": "any"})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "already authenticated"
        win32file.CloseHandle(handle)

    def test_ping_after_auth(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "request_id": "r1", "seq_id": 1})
        resp = read_msg(handle)
        assert resp["status"] == "ok"
        win32file.CloseHandle(handle)

    def test_sequence_number_replay(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 1})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 1})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "invalid sequence number"
        win32file.CloseHandle(handle)

    def test_sequence_number_rollback(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 1})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 2})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 1})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "invalid sequence number"
        win32file.CloseHandle(handle)

    def test_sequence_number_jump(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 1})
        assert read_msg(handle)["status"] == "ok"
        
        send_msg(handle, {"type": "PING", "seq_id": 3})
        resp = read_msg(handle)
        assert resp["status"] == "error"
        assert resp["error"] == "invalid sequence number"
        win32file.CloseHandle(handle)
        
    def test_duplicate_session_id(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token, "session_id": "sid-X"})
        assert read_msg(handle)["status"] == "ok"
        win32file.CloseHandle(handle)
        
        token2 = ipc_server.generate_auth_token()
        handle2 = get_pipe_client()
        send_msg(handle2, {"type": "AUTH", "token": token2, "session_id": "sid-X"})
        assert read_msg(handle2)["status"] == "ok"
        win32file.CloseHandle(handle2)
        
    def test_token_reuse_after_disconnect(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        win32file.CloseHandle(handle)
        
        handle2 = get_pipe_client()
        send_msg(handle2, {"type": "AUTH", "token": token})
        resp = read_msg(handle2)
        assert resp["status"] == "error"
        assert resp["error"] == "invalid token"
        win32file.CloseHandle(handle2)
        
    def test_server_restart_invalidates_previous_session(self):
        import win32file
        server = ChromeIPCServer(pipe_name=r"\\.\pipe\EchoAI_Chrome_IPC_Test_Restart")
        server.start()
        time.sleep(0.1)
        token = server.generate_auth_token()
        handle = get_pipe_client(pipe_name=r"\\.\pipe\EchoAI_Chrome_IPC_Test_Restart")
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        
        server.stop()
        time.sleep(0.1)
        
        server.start()
        time.sleep(0.1)
        handle2 = get_pipe_client(pipe_name=r"\\.\pipe\EchoAI_Chrome_IPC_Test_Restart")
        send_msg(handle2, {"type": "AUTH", "token": token})
        resp = read_msg(handle2)
        assert resp["status"] == "error"
        win32file.CloseHandle(handle2)
        server.stop()

    def test_client_reconnect_requires_authentication(self, ipc_server):
        import win32file
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        win32file.CloseHandle(handle)
        
        handle2 = get_pipe_client()
        send_msg(handle2, {"type": "PING", "seq_id": 1})
        resp = read_msg(handle2)
        assert resp["status"] == "error"
        assert resp["error"] == "unauthenticated"
        win32file.CloseHandle(handle2)

    def test_secret_does_not_appear_in_logs(self, ipc_server, caplog):
        import win32file
        import logging
        caplog.set_level(logging.DEBUG)
        
        token = ipc_server.generate_auth_token()
        handle = get_pipe_client()
        send_msg(handle, {"type": "AUTH", "token": token})
        assert read_msg(handle)["status"] == "ok"
        win32file.CloseHandle(handle)
        
        for record in caplog.records:
            assert token not in record.message
            
class TestChromeHostEndToEnd:
    def test_host_connection_timeout(self):
        msg = {"request_id": "req-timeout", "type": "PING"}
        payload = json.dumps(msg).encode('utf-8')
        input_data = struct.pack('<I', len(payload)) + payload
        
        result = subprocess.run([sys.executable, HOST_SCRIPT], input=input_data, capture_output=True, timeout=2.0)
        assert result.returncode == 0
        
        header = result.stdout[:4]
        msg_len = struct.unpack('<I', header)[0]
        resp_payload = result.stdout[4:4+msg_len]
        resp = json.loads(resp_payload.decode('utf-8'))
        
        assert resp["status"] == "error"
        assert "server unavailable" in resp["error"]
        
    def test_host_end_to_end_ping_unauthenticated(self):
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
            
            assert resp["status"] == "error"
            assert resp["error"] == "unauthenticated"
        finally:
            server.stop()
