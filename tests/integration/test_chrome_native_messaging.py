import os
import sys
import struct
import json
import subprocess
import pytest

HOST_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "chrome_host", "host.py")

def run_host(input_bytes, timeout=2.0):
    """Run the Native Messaging host with the given binary input and return (returncode, stdout, stderr)."""
    try:
        result = subprocess.run(
            [sys.executable, HOST_SCRIPT],
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
            # We do NOT use text=True because Native Messaging requires binary OS pipes
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        pytest.fail(f"Host process hung and timed out after {timeout} seconds.")

def pack_message(msg_dict):
    """Helper to pack a JSON message into Native Messaging framing using explicit little-endian."""
    msg_bytes = json.dumps(msg_dict).encode('utf-8')
    return struct.pack('<I', len(msg_bytes)) + msg_bytes

def unpack_responses(stdout_bytes):
    """Helper to parse one or more Native Messaging framed responses from stdout."""
    responses = []
    offset = 0
    while offset + 4 <= len(stdout_bytes):
        msg_len = struct.unpack('<I', stdout_bytes[offset:offset+4])[0]
        offset += 4
        if offset + msg_len > len(stdout_bytes):
            pytest.fail(f"Truncated response from host: expected {msg_len} bytes, got {len(stdout_bytes) - offset}")
        
        msg_bytes = stdout_bytes[offset:offset+msg_len]
        try:
            responses.append(json.loads(msg_bytes.decode('utf-8')))
        except json.JSONDecodeError:
            pytest.fail(f"Host returned invalid JSON: {msg_bytes}")
        offset += msg_len
        
    # Ensure stdout purity: any extra bytes outside the framed messages indicate contamination
    if offset != len(stdout_bytes):
        pytest.fail(f"Stdout contamination detected: {len(stdout_bytes) - offset} extra bytes found.")
        
    return responses

class TestChromeNativeMessagingStage1:
    """Automated integration tests for the Stage 1 Native Messaging boundary."""

    def test_valid_single_message(self):
        msg = {"request_id": "req-1", "action": "ping"}
        input_data = pack_message(msg)
        
        rc, stdout, stderr = run_host(input_data)
        
        # Expect successful framing loop termination on EOF
        assert rc == 0
        responses = unpack_responses(stdout)
        assert len(responses) == 1
        assert responses[0]["status"] == "success"
        assert responses[0]["request_id"] == "req-1"

    def test_multiple_sequential_messages(self):
        msg1 = {"request_id": "req-1", "action": "ping1"}
        msg2 = {"request_id": "req-2", "action": "ping2"}
        input_data = pack_message(msg1) + pack_message(msg2)
        
        rc, stdout, stderr = run_host(input_data)
        
        assert rc == 0
        responses = unpack_responses(stdout)
        assert len(responses) == 2
        assert responses[0]["request_id"] == "req-1"
        assert responses[1]["request_id"] == "req-2"
        
    def test_clean_eof(self):
        rc, stdout, stderr = run_host(b"")
        assert rc == 0
        assert stdout == b""
        
    def test_truncated_header(self):
        # 3 bytes only, fewer than 4-byte requirement
        input_data = b'\x01\x00\x00'
        rc, stdout, stderr = run_host(input_data)
        
        # Spec: safe termination without hanging (sys.exit(1))
        assert rc == 1
        assert stdout == b""
        
    def test_truncated_payload(self):
        # Declare 10 bytes, provide only 5
        input_data = struct.pack('<I', 10) + b'{"a":'
        rc, stdout, stderr = run_host(input_data)
        
        assert rc == 1
        assert stdout == b""
        
    def test_oversized_payload_rejection(self):
        # Declare 1,048,577 bytes (1MB + 1). Use explicit little-endian.
        input_data = struct.pack('<I', 1024 * 1024 + 1)
        rc, stdout, stderr = run_host(input_data)
        
        # Expect immediate rejection without trying to read the payload
        assert rc == 1
        assert stdout == b""
        
    def test_exact_1mb_boundary(self):
        # Spec says max message size is capped at 1MB (1,048,576).
        payload = {"x": "y" * (1024 * 1024 - 100)}
        msg_bytes = json.dumps(payload).encode('utf-8')
        
        # Adjust size to exactly 1MB
        diff = (1024 * 1024) - len(msg_bytes)
        payload["x"] += "y" * diff
        msg_bytes = json.dumps(payload).encode('utf-8')
        assert len(msg_bytes) == 1024 * 1024
        
        input_data = struct.pack('<I', len(msg_bytes)) + msg_bytes
        
        # Should be accepted and processed
        rc, stdout, stderr = run_host(input_data)
        assert rc == 0
        responses = unpack_responses(stdout)
        assert len(responses) == 1
        
    def test_malformed_json(self):
        # Valid length, invalid JSON string
        msg_bytes = b'{"bad_json": true,'
        input_data = struct.pack('<I', len(msg_bytes)) + msg_bytes
        
        rc, stdout, stderr = run_host(input_data)
        
        # Expect safe termination on JSON decode failure
        assert rc == 1
        assert stdout == b""
        
    def test_zero_length_payload(self):
        # Zero length means 0 bytes payload, which is an empty string, which is invalid JSON.
        input_data = struct.pack('<I', 0)
        
        rc, stdout, stderr = run_host(input_data)
        
        assert rc == 1
        assert stdout == b""
        
    def test_stdout_purity(self):
        input_data = pack_message({"request_id": "pure-test"})
        rc, stdout, stderr = run_host(input_data)
        
        assert rc == 0
        
        # Explicitly verify the exact raw bytes match the expected frame,
        # with absolutely zero extra newlines or diagnostic prints.
        expected_resp = {
            "request_id": "pure-test", 
            "status": "success", 
            "message": "Stage 1 Native Messaging Foundation: Message received successfully."
        }
        exp_bytes = json.dumps(expected_resp).encode('utf-8')
        exact_expected_stdout = struct.pack('<I', len(exp_bytes)) + exp_bytes
        
        assert stdout == exact_expected_stdout
        
    def test_eof_after_valid_message(self):
        # Sending a message and then immediately closing stdin
        # validates the graceful fallback from processing to EOF cleanup.
        input_data = pack_message({"request_id": "test-eof"})
        rc, stdout, stderr = run_host(input_data)
        
        assert rc == 0
        responses = unpack_responses(stdout)
        assert len(responses) == 1
