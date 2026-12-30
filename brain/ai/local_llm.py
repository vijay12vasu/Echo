import os
import time
import json
import urllib.request
import urllib.error
import subprocess
import threading
import atexit

from brain.ai.base_model import BaseModel, ThinkTagStreamFilter, stream_openai_sse, strip_think_tags
from config.settings import (
    LOCAL_LLM_EXECUTABLE,
    LOCAL_LLM_MODEL,
    LOCAL_LLM_HOST,
    LOCAL_LLM_PORT,
    LOCAL_LLM_CONTEXT_SIZE,
    LOCAL_LLM_STARTUP_TIMEOUT,
    LOCAL_LLM_REQUEST_TIMEOUT
)

class LocalInferenceManager:
    """Singleton manager for the local llama-server subprocess."""
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(LocalInferenceManager, cls).__new__(cls)
                cls._instance._init()
            return cls._instance
            
    def _init(self):
        self._process = None
        self._is_starting = False
        self._start_lock = threading.RLock()
        
        # Absolute paths for reliability
        workspace_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.executable_path = os.path.join(workspace_root, LOCAL_LLM_EXECUTABLE)
        self.model_path = os.path.join(workspace_root, LOCAL_LLM_MODEL)
        self.base_url = f"http://{LOCAL_LLM_HOST}:{LOCAL_LLM_PORT}"
        self.health_url = f"{self.base_url}/health"
        self.api_url = f"{self.base_url}/v1/chat/completions"
        
        atexit.register(self.stop)

    def _is_endpoint_healthy(self) -> bool:
        try:
            req = urllib.request.Request(self.health_url, method="GET")
            with urllib.request.urlopen(req, timeout=1.0) as response:
                return response.status == 200
        except Exception:
            return False

    def is_ready(self) -> bool:
        """Pings the health endpoint to see if this or an already-running local server is ready."""
        if self._process is not None and self._process.poll() is not None:
            self._process = None
            return False
        return self._is_endpoint_healthy()

    def _stop_locked(self):
        if self._process:
            try:
                self._process.terminate()
                self._process.wait(timeout=2.0)
            except Exception:
                pass
            finally:
                if self._process.poll() is None:
                    try:
                        self._process.kill()
                    except Exception:
                        pass
                self._process = None

    def _wait_for_ready(self, wait_timeout: float = 15.0) -> bool:
        """Poll /health up to wait_timeout while no fatal process exit occurred."""
        deadline = time.time() + max(0.5, float(wait_timeout))
        while time.time() < deadline:
            if self._process is not None and self._process.poll() is not None:
                self._process = None
                return False
            if self._is_endpoint_healthy():
                return True
            time.sleep(0.4)
        return False

    def start(self):
        """Lazily starts the server and waits cleanly for /health readiness."""
        with self._start_lock:
            if self.is_ready():
                return

            if not os.path.exists(self.executable_path):
                raise FileNotFoundError(f"Local LLM executable not found: {self.executable_path}")
            if not os.path.exists(self.model_path):
                raise FileNotFoundError(f"Local LLM model not found: {self.model_path}")

            thread_count = max(2, min(8, os.cpu_count() or 4))
            ctx_size = min(int(LOCAL_LLM_CONTEXT_SIZE), 2048) if int(LOCAL_LLM_CONTEXT_SIZE) > 0 else 2048
            cmd = [
                self.executable_path,
                "-m", self.model_path,
                "--host", LOCAL_LLM_HOST,
                "--port", str(LOCAL_LLM_PORT),
                "-c", str(ctx_size),
                "--threads", str(thread_count),
            ]

            startupinfo = None
            creationflags = 0
            if os.name == 'nt':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                # CREATE_NO_WINDOW is 0x08000000
                creationflags = 0x08000000

            for attempt in range(2):
                # Clean up any prior dead/unresponsive process before starting
                self._stop_locked()
                self._is_starting = True
                try:
                    self._process = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        cwd=os.path.dirname(self.executable_path),
                        startupinfo=startupinfo,
                        creationflags=creationflags
                    )

                    start_time = time.time()
                    ready = False
                    crashed = False
                    while time.time() - start_time < LOCAL_LLM_STARTUP_TIMEOUT:
                        if self._process.poll() is not None:
                            self._process = None
                            crashed = True
                            break

                        if self.is_ready():
                            ready = True
                            break
                        time.sleep(0.5)

                    if ready:
                        return
                finally:
                    self._is_starting = False

                if crashed:
                    # Brief backoff allows a restarting previous server to finish releasing the port
                    if attempt == 0:
                        time.sleep(0.5)
                        if self.is_ready():
                            return
                        continue
                    raise RuntimeError("Local LLM server crashed during startup.")

                self._stop_locked()
                raise TimeoutError("Local LLM server failed to become ready within timeout.")
                
    def stop(self):
        """Gracefully stops the spawned server subprocess."""
        with self._start_lock:
            self._stop_locked()

class LocalLLMProvider(BaseModel):
    """
    Qwen2.5-3B local provider using llama-server.
    Integrates seamlessly into the AIRouter chain.
    """
    CAPABILITIES = {
        "chat": True,
        "tools": True,
        "offline": True,
        "complex": True
    }
    
    MAX_TOOL_ROUNDS = 4
    
    def __init__(self):
        self.manager = LocalInferenceManager()
        
    def is_healthy(self) -> bool:
        """
        Check if the provider *can* be used. We don't want to start the server
        just for a health check. We return True as long as the binaries exist.
        If it fails to start during actual generation, generate() will raise an error
        which AIRouter will catch and mark as failed.
        """
        return os.path.exists(self.manager.executable_path) and os.path.exists(self.manager.model_path)
        
    def _ensure_running(self):
        if not self.manager.is_ready():
            self.manager.start()
            
    def _post(self, payload: dict, timeout: float = None) -> dict:
        timeout = timeout or LOCAL_LLM_REQUEST_TIMEOUT
        
        req = urllib.request.Request(
            self.manager.api_url, 
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method="POST"
        )
        
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read().decode('utf-8')
                return json.loads(body)
        except urllib.error.HTTPError as e:
            body = e.read().decode('utf-8')
            raise RuntimeError(f"Local API HTTP Error: {e.code} - {body}")
        except (ConnectionResetError, urllib.error.URLError):
            # Recover once if a restarting server dropped the socket mid-boot
            if self.manager._wait_for_ready(wait_timeout=15.0):
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    body = response.read().decode('utf-8')
                    return json.loads(body)
            self.manager.start()
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read().decode('utf-8')
                return json.loads(body)
            
    def generate(self, prompt: str, timeout: float = None, messages: list = None) -> str:
        self._ensure_running()
        
        # Override aggressive router timeouts (e.g. 10s) with local timeout
        actual_timeout = max(timeout, LOCAL_LLM_REQUEST_TIMEOUT) if timeout else LOCAL_LLM_REQUEST_TIMEOUT
        
        chat_messages = list(messages) if messages else [{"role": "user", "content": prompt}]
        payload = {
            "messages": chat_messages,
            "temperature": 0.1, # Slightly deterministic
            "stream": False
        }
        
        result = self._post(payload, timeout=actual_timeout)
        try:
            return strip_think_tags(result["choices"][0]["message"]["content"])
        except (KeyError, IndexError) as e:
            raise ValueError(f"Malformed response from local API: {result}") from e

    def generate_stream(self, prompt: str, on_chunk=None, timeout: float = None, messages: list = None):
        """Stream response deltas incrementally from llama-server SSE endpoint."""
        self._ensure_running()

        actual_timeout = max(timeout, LOCAL_LLM_REQUEST_TIMEOUT) if timeout else LOCAL_LLM_REQUEST_TIMEOUT
        chat_messages = list(messages) if messages else [{"role": "user", "content": prompt}]
        payload = {
            "messages": chat_messages,
            "temperature": 0.1,
            "stream": True,
        }
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        yield from stream_openai_sse(
            self.manager.api_url,
            headers,
            payload,
            actual_timeout,
            on_chunk=on_chunk,
            error_prefix="Local API",
        )
            
    def chat_with_tools(self, prompt: str, tools: list, tool_executor, timeout: float = None, messages: list = None) -> tuple[str, list[str]]:
        self._ensure_running()
        
        actual_timeout = max(timeout, LOCAL_LLM_REQUEST_TIMEOUT) if timeout else LOCAL_LLM_REQUEST_TIMEOUT
        
        # Translate Echo's canonical tools to OpenAI format for llama-server
        oai_tools = []
        for t in tools:
            if isinstance(t, dict):
                oai_tools.append(t)
            else:
                oai_tools.append(t)
                
        messages = list(messages) if messages else [{"role": "user", "content": prompt}]
        tools_used = []
        
        for _ in range(self.MAX_TOOL_ROUNDS):
            payload = {
                "messages": messages,
                "temperature": 0.1,
                "stream": False
            }
            if oai_tools:
                payload["tools"] = oai_tools
                
            result = self._post(payload, timeout=actual_timeout)
            
            try:
                response_msg = result["choices"][0]["message"]
            except (KeyError, IndexError) as e:
                raise ValueError(f"Malformed response from local API: {result}") from e
                
            messages.append(response_msg)
            tool_calls = response_msg.get("tool_calls", [])
            
            if not tool_calls:
                content = response_msg.get("content", "")
                if content:
                    return content, tools_used
                raise ValueError("Local provider returned no text and no tool calls.")
                
            for call in tool_calls:
                # llama.cpp server uses OpenAI schema
                fn_name = call["function"]["name"]
                args_str = call["function"]["arguments"]
                
                try:
                    arguments = json.loads(args_str) if args_str else {}
                except json.JSONDecodeError:
                    arguments = {}
                    
                result_text = tool_executor.execute(fn_name, arguments)
                tools_used.append(fn_name)
                
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", "call_123"), # Ensure an ID exists
                    "name": fn_name,
                    "content": result_text
                })
                
        raise ValueError(f"Local provider made {self.MAX_TOOL_ROUNDS} rounds of tool calls without finishing.")
