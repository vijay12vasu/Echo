"""
interfaces/status_server.py

Lightweight local HTTP server exposing Echo's status as JSON.
Bound strictly to 127.0.0.1 — no external network exposure.

Security:
    - Only GET /status is accepted
    - Non-GET methods return 405
    - Unknown paths return 404
    - No CORS headers (localhost-only, not needed)
    - No sensitive data in responses
    - Socket timeout prevents hung connections
    - Request size is implicitly bounded by HTTPServer
"""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from interfaces.status_manager import status_manager


class StatusHandler(BaseHTTPRequestHandler):
    """Handles HTTP requests for the Echo status endpoint."""
    
    # Socket timeout for individual connections (seconds)
    timeout = 5
    
    def do_GET(self):
        if self.path == '/status':
            try:
                status_json = status_manager.get_status_json()
                body = status_json.encode('utf-8')
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-cache, no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                
                self.wfile.write(body)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass  # Client disconnected — normal during rapid polling
            except Exception as e:
                print(f"[StatusServer] Exception on /status: {e}")
        else:
            self.send_response(404)
            self.end_headers()
    
    def do_POST(self):
        """Reject POST requests."""
        self.send_response(405)
        self.send_header('Allow', 'GET')
        self.end_headers()
    
    def do_PUT(self):
        """Reject PUT requests."""
        self.send_response(405)
        self.send_header('Allow', 'GET')
        self.end_headers()
    
    def do_DELETE(self):
        """Reject DELETE requests."""
        self.send_response(405)
        self.send_header('Allow', 'GET')
        self.end_headers()
            
    def log_message(self, format, *args):
        # Disable default HTTP logging to prevent console spam
        pass


class StatusServer:
    """Lightweight local HTTP server for taskbar status integration.
    
    Binds to 127.0.0.1 only. Runs on a daemon thread.
    Handles port conflicts gracefully.
    """
    
    def __init__(self, port: int = 8765):
        self.port = port
        self.server = None
        self.thread = None
        self._started = False
        
    def start(self):
        """Start the status server. Port conflicts are handled gracefully."""
        if self._started:
            return
            
        try:
            self.server = HTTPServer(('127.0.0.1', self.port), StatusHandler)
            self.server.socket.settimeout(1.0)  # Allow shutdown checks
            self.thread = threading.Thread(
                target=self.server.serve_forever,
                daemon=True,
                name="StatusServer"
            )
            self.thread.start()
            self._started = True
        except OSError as e:
            # Port already in use (WinError 10048) — degrade gracefully
            print(f"[StatusServer] Failed to bind to port {self.port}: {e}")
            print("[StatusServer] Taskbar status endpoint unavailable this session")
            self.server = None
        
    def stop(self):
        """Stop the status server cleanly."""
        if self.server and self._started:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            finally:
                self._started = False
