import json
import urllib.request
import urllib.error

from config.settings import NVIDIA_API_KEY
from brain.ai.base_model import BaseModel, stream_openai_sse


class NvidiaModel(BaseModel):
    """
    Wraps NVIDIA NIM, providing access to top-tier models (like Llama 3) 
    running on NVIDIA's cloud infrastructure.
    """

    MAX_TOOL_ROUNDS = 4
    REQUEST_TIMEOUT_SECONDS = 5

    CAPABILITIES = {
        "chat": True,
        "tools": True,
        "complex": True,
        "cloud": True,
        "vision": True
    }

    def __init__(self, model="nvidia/llama-3.1-nemotron-70b-instruct"):
        self.api_key = NVIDIA_API_KEY
        self.model = model
        self.url = "https://integrate.api.nvidia.com/v1/chat/completions"

    def _post(self, payload: dict, timeout: float = None) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json"
        }
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.REQUEST_TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8")
            raise ValueError(f"NVIDIA API Error {e.code}: {error_body}")
        except Exception as e:
            raise ValueError(f"NVIDIA API request failed: {e}")

    def is_healthy(self) -> bool:
        if not self.api_key:
            return False
        req = urllib.request.Request(
            "https://integrate.api.nvidia.com/v1/models",
            headers={"Authorization": f"Bearer {self.api_key}"},
            method="GET"
        )
        try:
            with urllib.request.urlopen(req, timeout=2.0) as response:
                return response.status == 200
        except Exception:
            return False

    def generate(self, prompt: str, timeout: float = None) -> str:
        if not self.api_key:
            raise ValueError("NVIDIA_API_KEY is not set.")

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.5,
            "max_tokens": 1024
        }
        
        data = self._post(payload, timeout=timeout)
        return data["choices"][0]["message"]["content"]

    def generate_stream(self, prompt: str, on_chunk=None, timeout: float = None):
        """Stream incremental deltas from NVIDIA NIM's OpenAI-compatible SSE endpoint."""
        if not self.api_key:
            raise ValueError("NVIDIA_API_KEY is not set.")

        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.5,
            "max_tokens": 1024,
            "stream": True,
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "text/event-stream",
        }
        yield from stream_openai_sse(
            self.url,
            headers,
            payload,
            timeout or self.REQUEST_TIMEOUT_SECONDS,
            on_chunk=on_chunk,
            error_prefix="NVIDIA API",
        )

    def chat_with_tools(self, prompt: str, tool_schemas: list, executor, timeout: float = None) -> tuple[str, list[str]]:
        if not self.api_key:
            raise ValueError("NVIDIA_API_KEY is not set.")

        messages = [
            {
                "role": "user",
                "content": prompt
            }
        ]

        tools_used = []

        for _ in range(self.MAX_TOOL_ROUNDS):
            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": 0.5,
                "max_tokens": 1024
            }
            if tool_schemas:
                payload["tools"] = tool_schemas

            data = self._post(payload, timeout=timeout)
            choice = data["choices"][0]
            message = choice["message"]

            tool_calls = message.get("tool_calls") or []

            assistant_msg = {
                "role": "assistant",
                "content": message.get("content")
            }
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            
            messages.append(assistant_msg)

            if not tool_calls:
                if message.get("content"):
                    return message["content"], tools_used

                raise ValueError(
                    f"NVIDIA returned no text and no tool calls "
                    f"(finish_reason: {choice.get('finish_reason')})"
                )

            for call in tool_calls:
                function_name = call["function"]["name"]
                raw_arguments = call["function"].get("arguments", "")

                if isinstance(raw_arguments, str) and raw_arguments.strip():
                    arguments = json.loads(raw_arguments)
                else:
                    arguments = raw_arguments or {}

                result = executor.execute(function_name, arguments)
                tools_used.append(function_name)

                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": result,
                    "name": function_name
                })

        raise ValueError(
            f"NVIDIA made {self.MAX_TOOL_ROUNDS} rounds of tool calls "
            "without producing a final answer - stopping to avoid an "
            "infinite loop."
        )
