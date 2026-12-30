"""
brain/ai/cerebras.py

Cerebras Cloud API provider using urllib (no extra dependencies).
Supports chat, OpenAI-compatible SSE streaming, and tool calling.
"""

import copy
import json
import urllib.error
import urllib.request

from brain.ai.base_model import BaseModel, stream_openai_sse, strip_think_tags
from config.settings import CEREBRAS_API_KEY, CEREBRAS_MODEL


class CerebrasModel(BaseModel):
    """Wraps Cerebras Cloud's OpenAI-compatible chat completions endpoint."""

    MAX_TOOL_ROUNDS = 4
    REQUEST_TIMEOUT_SECONDS = 8

    CAPABILITIES = {
        "chat": True,
        "tools": True,
        "fast": True,
        "complex": True,
        "cloud": True,
    }

    def __init__(self, model: str | None = None):
        self.api_key = CEREBRAS_API_KEY
        self.model = model or CEREBRAS_MODEL or "gpt-oss-120b"
        self.url = "https://api.cerebras.ai/v1/chat/completions"

    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "Accept": accept,
            "User-Agent": "Echo/1.1",
        }

    def _build_payload(
        self,
        messages: list,
        *,
        tools: list | None = None,
        stream: bool = False,
    ) -> dict:
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.5,
            "max_tokens": 1024,
        }
        model_lower = str(self.model or "").lower()
        if model_lower.startswith("qwen-3.8"):
            # Skip slow hidden reasoning traces for responsive interactive replies
            payload["reasoning_effort"] = "none"
        elif model_lower.startswith("gpt-oss"):
            payload["reasoning_effort"] = "low"
        if tools:
            payload["tools"] = tools
        if stream:
            payload["stream"] = True
        return payload

    def _post(self, payload: dict, timeout: float | None = None) -> dict:
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers("application/json"),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.REQUEST_TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8", errors="replace")
            raise ValueError(f"Cerebras API Error {e.code}: {error_body}")
        except Exception as e:
            raise ValueError(f"Cerebras API request failed: {e}")

    def is_healthy(self) -> bool:
        if not self.api_key:
            return False
        req = urllib.request.Request(
            "https://api.cerebras.ai/v1/models",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "Echo/1.1",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=2.0) as response:
                return response.status == 200
        except Exception:
            return False

    def generate(self, prompt: str, timeout: float | None = None, messages: list | None = None) -> str:
        if not self.api_key:
            raise ValueError("CEREBRAS_API_KEY is not set.")
        chat_messages = copy.deepcopy(messages) if messages else [{"role": "user", "content": prompt}]
        payload = self._build_payload(chat_messages)
        data = self._post(payload, timeout=timeout)
        content = data["choices"][0]["message"].get("content") or ""
        return strip_think_tags(content) or content

    def generate_stream(self, prompt: str, on_chunk=None, timeout: float | None = None, messages: list | None = None):
        """Stream incremental deltas from Cerebras's OpenAI-compatible SSE endpoint."""
        if not self.api_key:
            raise ValueError("CEREBRAS_API_KEY is not set.")
        chat_messages = copy.deepcopy(messages) if messages else [{"role": "user", "content": prompt}]
        payload = self._build_payload(chat_messages, stream=True)
        yield from stream_openai_sse(
            self.url,
            self._headers("text/event-stream"),
            payload,
            timeout or self.REQUEST_TIMEOUT_SECONDS,
            on_chunk=on_chunk,
            error_prefix="Cerebras API",
        )

    def chat_with_tools(
        self,
        prompt: str,
        tool_schemas: list,
        executor,
        timeout: float | None = None,
        messages: list | None = None,
    ) -> tuple[str, list[str]]:
        if not self.api_key:
            raise ValueError("CEREBRAS_API_KEY is not set.")

        messages = copy.deepcopy(messages) if messages else [{"role": "user", "content": prompt}]
        tools_used: list[str] = []

        safe_schemas = None
        if tool_schemas:
            safe_schemas = copy.deepcopy(tool_schemas)
            for schema in safe_schemas:
                props = schema.get("function", {}).get("parameters", {}).get("properties", {})
                if not props:
                    schema["function"]["parameters"]["properties"] = {
                        "dummy": {
                            "type": "string",
                            "description": "Ignore this parameter.",
                        }
                    }

        for _ in range(self.MAX_TOOL_ROUNDS):
            payload = self._build_payload(messages, tools=safe_schemas)
            data = self._post(payload, timeout=timeout)
            choice = data["choices"][0]
            message = choice["message"]
            tool_calls = message.get("tool_calls") or []

            assistant_msg: dict = {
                "role": "assistant",
                "content": message.get("content"),
            }
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)

            if not tool_calls:
                content = message.get("content")
                if content:
                    return strip_think_tags(content) or content, tools_used
                raise ValueError(
                    f"Cerebras returned no text and no tool calls "
                    f"(finish_reason: {choice.get('finish_reason')})"
                )

            for call in tool_calls:
                fn_info = call.get("function") or {}
                fn_name = fn_info.get("name")
                raw_args = fn_info.get("arguments")
                if isinstance(raw_args, str) and raw_args.strip():
                    arguments = json.loads(raw_args)
                elif isinstance(raw_args, dict):
                    arguments = dict(raw_args)
                else:
                    arguments = {}
                if "dummy" in arguments:
                    del arguments["dummy"]

                result = executor.execute(fn_name, arguments)
                tools_used.append(fn_name)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id"),
                        "content": result,
                    }
                )

        raise ValueError(
            f"Cerebras made {self.MAX_TOOL_ROUNDS} rounds of tool calls "
            "without producing a final answer - stopping to avoid an infinite loop."
        )
