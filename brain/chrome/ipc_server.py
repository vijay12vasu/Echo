import struct
import json
import logging
import win32pipe
import win32file
import win32security
import win32api
import win32con
import pywintypes
import threading

PIPE_NAME = r"\\.\pipe\Echo_Chrome_IPC"
MAX_MESSAGE_SIZE = 1024 * 1024

import time
import secrets

def read_exactly(handle, size, deadline):
    buf = b''
    while len(buf) < size:
        if time.time() > deadline:
            raise TimeoutError("IPC read timed out")

        try:
            avail = win32pipe.PeekNamedPipe(handle, 0)[1]
            if avail > 0:
                bytes_to_read = min(size - len(buf), avail)
                hr, data = win32file.ReadFile(handle, bytes_to_read)
                if not data:
                    break
                buf += data
            else:
                time.sleep(0.01)
        except pywintypes.error:
            break
    return buf

class ChromeIPCServer:
    def __init__(self, pipe_name=PIPE_NAME):
        self.pipe_name = pipe_name
        self.running = False
        self.server_thread = None
        self.expected_token = None
        self.token_expiry = 0
        self.auth_ttl = 5.0 # seconds
        self.active_session_id = None
        self.active_pipe = None
        self.pending_requests = {}
        self.ALLOWED_ACTIONS = {
            "get_state", "navigate", "new_tab", "close_tab", "list_tabs",
            "activate_tab", "switch_tab", "get_active_tab_content",
            "inspect_webpage", "click", "type", "read_webpage",
            "scroll_webpage", "go_back"
        }

    def generate_auth_token(self):
        self.expected_token = secrets.token_hex(32)
        self.token_expiry = time.time() + self.auth_ttl
        return self.expected_token

    def _create_secure_sd(self):
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
        user_sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)

        sd = win32security.SECURITY_DESCRIPTOR()
        dacl = win32security.ACL()
        dacl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.GENERIC_READ | win32con.GENERIC_WRITE, user_sid)
        sd.SetSecurityDescriptorDacl(1, dacl, 0)

        sa = win32security.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR = sd
        return sa

    def start(self):
        self.running = True
        self.server_thread = threading.Thread(target=self._run_server, daemon=True)
        self.server_thread.start()

    def stop(self):
        self.running = False
        try:
            win32file.CreateFile(self.pipe_name, win32file.GENERIC_WRITE, 0, None, win32file.OPEN_EXISTING, 0, None)
        except Exception:
            pass
        if self.server_thread:
            self.server_thread.join(timeout=2.0)

    def _send_error(self, pipe, req_id, msg):
        resp = {
            "protocol": "1.0",
            "request_id": req_id,
            "status": "error",
            "error": msg
        }
        self._write_msg(pipe, resp)

    def _send_ok(self, pipe, req_id, payload):
        resp = {
            "protocol": "1.0",
            "request_id": req_id,
            "status": "ok",
            "payload": payload
        }
        self._write_msg(pipe, resp)

    def _write_msg(self, pipe, msg_dict):
        try:
            resp_bytes = json.dumps(msg_dict).encode('utf-8')
            resp_header = struct.pack('<I', len(resp_bytes))
            win32file.WriteFile(pipe, resp_header + resp_bytes)
            win32file.FlushFileBuffers(pipe)
        except Exception:
            pass

    def _run_server(self):
        sa = self._create_secure_sd()

        while self.running:
            try:
                pipe = win32pipe.CreateNamedPipe(
                    self.pipe_name,
                    win32pipe.PIPE_ACCESS_DUPLEX,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT,
                    win32pipe.PIPE_UNLIMITED_INSTANCES,
                    65536,
                    65536,
                    0,
                    sa
                )

                win32pipe.ConnectNamedPipe(pipe, None)

                if not self.running:
                    win32file.CloseHandle(pipe)
                    break

                self.handle_client(pipe)

            except Exception as e:
                logging.error(f"IPC Server error: {e}")
            finally:
                if 'pipe' in locals():
                    try:
                        win32file.CloseHandle(pipe)
                    except Exception:
                        pass

    def handle_client(self, pipe):
        state = "UNAUTHENTICATED"
        last_seen_seq_id = 0
        auth_deadline = time.time() + 2.0

        try:
            while self.running:
                # Wait for data
                while self.running:
                    try:
                        avail = win32pipe.PeekNamedPipe(pipe, 0)[1]
                        if avail > 0:
                            break
                    except pywintypes.error:
                        return # disconnected

                    time.sleep(0.01)
                    if state == "UNAUTHENTICATED" and time.time() > auth_deadline:
                        return # drops connection

                if not self.running:
                    return

                frame_deadline = time.time() + 2.0
                header = read_exactly(pipe, 4, frame_deadline)
                if len(header) < 4:
                    return

                msg_len = struct.unpack('<I', header)[0]
                if msg_len > MAX_MESSAGE_SIZE:
                    return

                payload = read_exactly(pipe, msg_len, frame_deadline)
                if len(payload) < msg_len:
                    return

                try:
                    msg_dict = json.loads(payload.decode('utf-8'))
                except json.JSONDecodeError:
                    return

                req_id = msg_dict.get("request_id")
                msg_type = msg_dict.get("type")

                if state == "UNAUTHENTICATED":
                    if msg_type != "AUTH":
                        self._send_error(pipe, req_id, "unauthenticated")
                        return

                    token = msg_dict.get("token")
                    session_id = msg_dict.get("session_id")

                    token_valid = (
                        isinstance(token, str)
                        and bool(self.expected_token)
                        and secrets.compare_digest(token, self.expected_token)
                    )
                    if not token_valid:
                        import logging
                        logging.error("AUTH Failed: invalid token")
                        self._send_error(pipe, req_id, "invalid token")
                        return

                    if time.time() > self.token_expiry:
                        import logging
                        logging.error(f"AUTH Failed: expired token")
                        self._send_error(pipe, req_id, "expired token")
                        return

                    # Valid token: consume and authenticate
                    self.expected_token = None
                    state = "AUTHENTICATED"
                    self.active_session_id = session_id
                    self.active_pipe = pipe
                    self._send_ok(pipe, req_id, {"status": "authenticated"})

                elif state == "AUTHENTICATED":
                    if msg_type == "AUTH":
                        self._send_error(pipe, req_id, "already authenticated")
                        return

                    seq_id = msg_dict.get("seq_id")
                    if not isinstance(seq_id, int) or seq_id != last_seen_seq_id + 1 or seq_id <= 0:
                        self._send_error(pipe, req_id, "invalid sequence number")
                        return

                    last_seen_seq_id = seq_id

                    if msg_type == "PING":
                        self._send_ok(pipe, req_id, {})
                    elif msg_type == "browser.response":
                        if req_id in self.pending_requests:
                            # Validate response structure
                            if not isinstance(msg_dict.get("ok"), bool):
                                logging.error(f"Malformed response {req_id}: 'ok' must be boolean")
                            elif "result" not in msg_dict and "error" not in msg_dict:
                                logging.error(f"Malformed response {req_id}: missing result/error")
                            else:
                                self.pending_requests[req_id] = msg_dict
                    else:
                        self._send_error(pipe, req_id, "unknown transport message")
                        return

        except pywintypes.error:
            pass # Disconnected
        except TimeoutError:
            pass
        except Exception as e:
            logging.error(f"IPC client handler error: {e}")
        finally:
            self.active_session_id = None
            self.active_pipe = None
            state = "CLOSED"

    def send_request(self, action, payload=None, timeout=3.0):
        if not self.active_pipe or self.active_session_id is None:
            raise RuntimeError("Chrome IPC not connected or authenticated")

        if not isinstance(action, str):
            raise ValueError("Action must be a string")

        if action not in self.ALLOWED_ACTIONS:
            raise ValueError(f"Action '{action}' is not in the browser capability allowlist")

        if payload is not None and not isinstance(payload, dict):
            raise ValueError("Payload must be a dictionary")

        req_id = secrets.token_hex(8)
        req_dict = {
            "protocol": "1.0",
            "type": "browser.request",
            "request_id": req_id,
            "action": action,
            "payload": payload or {}
        }

        self.pending_requests[req_id] = None
        self._write_msg(self.active_pipe, req_dict)

        deadline = time.time() + timeout
        while time.time() < deadline:
            resp = self.pending_requests.get(req_id)
            if resp is not None:
                del self.pending_requests[req_id]
                return resp
            time.sleep(0.05)

        if req_id in self.pending_requests:
            del self.pending_requests[req_id]
        raise TimeoutError("Browser request timed out")
