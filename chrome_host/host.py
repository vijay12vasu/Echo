import sys
import struct
import json
import logging
import os

LOG_FILE = os.path.join(os.path.dirname(__file__), "native_host.log")
logging.basicConfig(filename=LOG_FILE, level=logging.DEBUG, 
                    format='%(asctime)s %(levelname)s: %(message)s')

MAX_MESSAGE_SIZE = 1024 * 1024  # 1MB limit
IPC_PIPE_NAME = r"\\.\pipe\EchoAI_Chrome_IPC"

def get_ipc_handle():
    import win32file
    import win32pipe
    import pywintypes
    try:
        win32pipe.WaitNamedPipe(IPC_PIPE_NAME, 500)
        handle = win32file.CreateFile(
            IPC_PIPE_NAME,
            win32file.GENERIC_READ | win32file.GENERIC_WRITE,
            0,
            None,
            win32file.OPEN_EXISTING,
            0,
            None
        )
        return handle
    except pywintypes.error as e:
        logging.error(f"Failed to connect to IPC pipe: {e}")
        return None

def read_exactly_ipc(handle, size):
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

def send_ipc_message(msg_dict):
    handle = get_ipc_handle()
    if not handle:
        return {"request_id": msg_dict.get("request_id"), "status": "error", "error": "EchoAI server unavailable"}
        
    import win32file
    import pywintypes
    try:
        payload = json.dumps(msg_dict).encode('utf-8')
        header = struct.pack('<I', len(payload))
        
        win32file.WriteFile(handle, header + payload)
        
        header_in = read_exactly_ipc(handle, 4)
        if len(header_in) < 4:
            return {"request_id": msg_dict.get("request_id"), "status": "error", "error": "IPC truncated header"}
            
        msg_len = struct.unpack('<I', header_in)[0]
        if msg_len > MAX_MESSAGE_SIZE:
            return {"request_id": msg_dict.get("request_id"), "status": "error", "error": "IPC oversized payload"}
            
        payload_in = read_exactly_ipc(handle, msg_len)
        if len(payload_in) < msg_len:
            return {"request_id": msg_dict.get("request_id"), "status": "error", "error": "IPC truncated payload"}
            
        try:
            return json.loads(payload_in.decode('utf-8'))
        except json.JSONDecodeError:
            return {"request_id": msg_dict.get("request_id"), "status": "error", "error": "IPC invalid JSON"}
            
    except pywintypes.error as e:
        return {"request_id": msg_dict.get("request_id"), "status": "error", "error": "IPC communication error"}
    finally:
        try:
            win32file.CloseHandle(handle)
        except Exception:
            pass

def setup_io():
    """Ensure stdin/stdout are in binary mode on Windows."""
    if sys.platform == "win32":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)

def send_message(message_dict):
    """Send a JSON message to Chrome stdout with 4-byte length prefix."""
    try:
        message_bytes = json.dumps(message_dict).encode('utf-8')
        sys.stdout.buffer.write(struct.pack('<I', len(message_bytes)))
        sys.stdout.buffer.write(message_bytes)
        sys.stdout.buffer.flush()
    except Exception as e:
        logging.error(f"Failed to send message: {e}")
        sys.exit(1)

def read_message():
    """Read a JSON message from Chrome stdin with 4-byte length prefix."""
    raw_length = sys.stdin.buffer.read(4)
    if not raw_length:
        logging.info("EOF from Chrome. Exiting.")
        sys.exit(0)
        
    if len(raw_length) < 4:
        logging.error("Failed to read 4-byte length prefix.")
        sys.exit(1)
        
    msg_length = struct.unpack('<I', raw_length)[0]
    
    if msg_length > MAX_MESSAGE_SIZE:
        logging.error(f"Message size {msg_length} bytes exceeds 1MB limit.")
        sys.exit(1)
        
    msg_data = sys.stdin.buffer.read(msg_length)
    if len(msg_data) < msg_length:
        logging.error("Incomplete message body received.")
        sys.exit(1)
        
    try:
        msg_dict = json.loads(msg_data.decode('utf-8'))
        return msg_dict
    except json.JSONDecodeError as e:
        logging.error(f"Malformed JSON received: {e}")
        sys.exit(1)

def main():
    logging.info("EchoAI Chrome Native Messaging Host Foundation started.")
    
    if len(sys.argv) > 1:
        logging.info(f"Launched by Chrome for origin: {sys.argv[1]}")
    
    setup_io()
    
    # Stage 1: Basic echo loop to validate framing
    while True:
        try:
            msg = read_message()
            logging.debug(f"Received: {msg}")
            
            # Stage 2A routing
            req_id = msg.get("request_id", "unknown")
            
            if msg.get("type") == "PING":
                response = send_ipc_message(msg)
                send_message(response)
            else:
                # Simple echo response for Stage 1 validation
                response = {
                    "request_id": req_id,
                    "status": "success",
                    "message": "Stage 1 Native Messaging Foundation: Message received successfully."
                }
                send_message(response)
            
        except SystemExit:
            raise
        except Exception as e:
            logging.error(f"Unexpected error in host loop: {e}")
            sys.exit(1)

if __name__ == '__main__':
    main()
