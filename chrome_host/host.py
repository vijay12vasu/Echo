import sys
import struct
import json
import logging
import os
import threading

LOG_FILE = os.path.join(os.path.dirname(__file__), "native_host.log")
logging.basicConfig(filename=LOG_FILE, level=logging.DEBUG, 
                    format='%(asctime)s %(levelname)s: %(message)s')

MAX_MESSAGE_SIZE = 1024 * 1024  # 1MB limit
IPC_PIPE_NAME = r"\\.\pipe\Echo_Chrome_IPC"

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
    import win32pipe
    import pywintypes
    import time
    buf = b''
    while len(buf) < size:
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

def setup_io():
    """Ensure stdin/stdout are in binary mode on Windows."""
    if sys.platform == "win32":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)

def read_message():
    """Read a JSON message from Chrome stdin with 4-byte length prefix."""
    raw_length = sys.stdin.buffer.read(4)
    if not raw_length:
        return None
    if len(raw_length) < 4:
        return None
        
    msg_length = struct.unpack('<I', raw_length)[0]
    if msg_length > MAX_MESSAGE_SIZE:
        logging.error(f"Message size {msg_length} bytes exceeds 1MB limit.")
        return None
        
    msg_data = sys.stdin.buffer.read(msg_length)
    if len(msg_data) < msg_length:
        return None
        
    try:
        return json.loads(msg_data.decode('utf-8'))
    except json.JSONDecodeError:
        return None

def proxy_stdin_to_pipe(handle):
    import win32file
    seq_id_counter = 1
    while True:
        try:
            msg_dict = read_message()
            if not msg_dict:
                logging.info("Chrome closed stdin or error.")
                break
            
            msg_dict["seq_id"] = seq_id_counter
            seq_id_counter += 1
            
            logging.debug(f"Chrome -> Pipe: {msg_dict.get('type')}")
            payload = json.dumps(msg_dict).encode('utf-8')
            header = struct.pack('<I', len(payload))
            win32file.WriteFile(handle, header + payload)
            win32file.FlushFileBuffers(handle)
        except Exception as e:
            logging.error(f"Error in stdin proxy thread: {e}")
            break
    try:
        win32file.CloseHandle(handle)
    except:
        pass
    os._exit(0)

def proxy_pipe_to_stdout(handle):
    import win32file
    while True:
        try:
            header_in = read_exactly_ipc(handle, 4)
            if len(header_in) < 4:
                logging.info("Pipe closed.")
                break
            msg_len = struct.unpack('<I', header_in)[0]
            if msg_len > MAX_MESSAGE_SIZE:
                break
            payload_in = read_exactly_ipc(handle, msg_len)
            if len(payload_in) < msg_len:
                break
                
            logging.debug(f"Pipe -> Chrome")
            sys.stdout.buffer.write(header_in)
            sys.stdout.buffer.write(payload_in)
            sys.stdout.buffer.flush()
        except Exception as e:
            logging.error(f"Error in pipe proxy thread: {e}")
            break
    try:
        win32file.CloseHandle(handle)
    except:
        pass
    os._exit(0)

def main():
    logging.info("Echo Chrome Native Messaging Host - Persistent Proxy started.")
    if len(sys.argv) > 1:
        logging.info(f"Launched by Chrome for origin: {sys.argv[1]}")
    
    setup_io()
    
    handle = get_ipc_handle()
    if not handle:
        logging.error("Could not connect to IPC pipe. Exiting.")
        sys.exit(1)
        
    try:
        import win32file
        token_path = os.path.join(os.path.dirname(__file__), "..", "data", "chrome_token.txt")
        with open(token_path, "r") as f:
            token = f.read().strip()
            
        auth_msg = {
            "protocol": "1.0",
            "type": "AUTH",
            "token": token,
            "session_id": "chrome-ext-session",
            "request_id": "auth-1"
        }
        payload = json.dumps(auth_msg).encode('utf-8')
        header = struct.pack('<I', len(payload))
        win32file.WriteFile(handle, header + payload)
        logging.info("Sent AUTH message to pipe.")
    except Exception as e:
        logging.error(f"Failed to authenticate: {e}")
        sys.exit(1)
        
    t1 = threading.Thread(target=proxy_stdin_to_pipe, args=(handle,), daemon=True)
    t2 = threading.Thread(target=proxy_pipe_to_stdout, args=(handle,), daemon=True)
    t1.start()
    t2.start()
    
    t1.join()
    t2.join()

if __name__ == '__main__':
    main()
