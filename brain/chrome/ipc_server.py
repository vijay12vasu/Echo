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

PIPE_NAME = r"\\.\pipe\EchoAI_Chrome_IPC"
MAX_MESSAGE_SIZE = 1024 * 1024

import time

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
        
    def _create_secure_sd(self):
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
        user_sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
        
        sd = win32security.SECURITY_DESCRIPTOR()
        dacl = win32security.ACL()
        # Allow read/write access ONLY to the current user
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
        # To break out of ConnectNamedPipe, we can briefly connect a dummy client
        try:
            win32file.CreateFile(self.pipe_name, win32file.GENERIC_WRITE, 0, None, win32file.OPEN_EXISTING, 0, None)
        except Exception:
            pass
        if self.server_thread:
            self.server_thread.join(timeout=2.0)
            
    def _run_server(self):
        sa = self._create_secure_sd()
        
        while self.running:
            try:
                # Use byte mode to allow exact replica of the Native Messaging `<I` framing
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
                
                logging.info(f"IPC Server waiting for client on {self.pipe_name}...")
                win32pipe.ConnectNamedPipe(pipe, None)
                
                if not self.running:
                    win32file.CloseHandle(pipe)
                    break
                    
                logging.info("Client connected to IPC.")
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
        try:
            # 2.0 seconds total deadline for a single complete message
            deadline = time.time() + 2.0
            
            # Explicit message framing exactly like Stage 1 Native Messaging
            try:
                header = read_exactly(pipe, 4, deadline)
            except TimeoutError:
                logging.error("IPC header read timeout.")
                return
                
            if len(header) < 4:
                return # Truncated header
                
            msg_len = struct.unpack('<I', header)[0]
            if msg_len > MAX_MESSAGE_SIZE:
                logging.error("IPC oversized payload rejected.")
                return
                
            try:
                payload = read_exactly(pipe, msg_len, deadline)
            except TimeoutError:
                logging.error("IPC payload read timeout.")
                return
                
            if len(payload) < msg_len:
                return # Truncated payload
                
            try:
                msg_dict = json.loads(payload.decode('utf-8'))
            except json.JSONDecodeError:
                logging.error("IPC invalid JSON received.")
                return
                
            response = self.process_message(msg_dict)
            
            resp_bytes = json.dumps(response).encode('utf-8')
            resp_header = struct.pack('<I', len(resp_bytes))
            win32file.WriteFile(pipe, resp_header + resp_bytes)
            
        except pywintypes.error:
            pass # Client disconnected during read/write
        except Exception as e:
            logging.error(f"IPC client handler error: {e}")
            
    def process_message(self, msg_dict):
        req_id = msg_dict.get("request_id")
        msg_type = msg_dict.get("type")
        
        if msg_type == "PING":
            return {
                "protocol": "1.0",
                "request_id": req_id,
                "status": "ok",
                "payload": {}
            }
        else:
            return {
                "protocol": "1.0",
                "request_id": req_id,
                "status": "error",
                "error": "unknown transport message"
            }
