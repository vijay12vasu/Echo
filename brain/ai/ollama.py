import ollama
import time
from httpx import ReadTimeout, ConnectError

from config.settings import OLLAMA_TIMEOUT
from brain.ai.base_model import BaseModel


class OllamaModel(BaseModel):
    """
    Local fallback provider - runs entirely on this machine, no API
    key, no daily quota, but slower since there's no dedicated AI
    hardware behind it. Last link in AIRouter's fallback chain.
    """

    CAPABILITIES = {
        "chat": True,
        "tools": True,
        "offline": True,
        "complex": True
    }

    MAX_TOOL_ROUNDS = 4

    def __init__(self, model=None):
        self.model = model
        self.is_offline = False
        if not self.model:
            self._detect_model()

    def _detect_model(self):
        try:
            client = ollama.Client(timeout=2.0)
            models_info = client.list()
            models_list = getattr(models_info, "models", None)
            if models_list is None and isinstance(models_info, dict):
                models_list = models_info.get("models", [])
            
            if not models_list:
                self.is_offline = True
                return
                
            model_names = [m.model if hasattr(m, "model") else m.get("name") for m in models_list]
            for preferred in ["qwen3:8b", "qwen3:4b", "llama3"]:
                if preferred in model_names:
                    self.model = preferred
                    break
            if not self.model and model_names:
                self.model = model_names[0]
                
        except (Exception, ConnectError):
            self.is_offline = True

    def _chat(self, timeout: float = None, **kwargs):
        """Wraps ollama.chat() with timeout handling and think=False."""
        actual_timeout = max(timeout, OLLAMA_TIMEOUT) if timeout else OLLAMA_TIMEOUT
        client = ollama.Client(timeout=actual_timeout)
        try:
            return client.chat(think=False, **kwargs)
        except TypeError:
            return client.chat(**kwargs)

    def is_healthy(self) -> bool:
        if self.is_offline:
            return False
        try:
            client = ollama.Client(timeout=2.0)
            client.list()
            return True
        except Exception:
            return False

    def generate(self, prompt: str, timeout: float = None) -> str:

        response = self._chat(
            timeout=timeout,
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ]
        )

        return response["message"]["content"]

    def chat_with_tools(self, prompt: str, tools: list, tool_executor, timeout: float = None) -> tuple[str, list[str]]:
        """Same shared-executor pattern as Gemini/Groq, so a
        confirmation-gated tool is respected even on the last fallback.

        Loops instead of a single fixed exchange - same reasoning as
        brain/ai/groq.py.
        """

        messages = [
            {
                "role": "user",
                "content": prompt
            }
        ]

        tools_used = []

        for _ in range(self.MAX_TOOL_ROUNDS):

            response = self._chat(
                timeout=timeout,
                model=self.model,
                messages=messages,
                tools=tools
            )

            messages.append(response.message)

            tool_calls = response.message.tool_calls

            if not tool_calls:

                if response.message.content:
                    return response.message.content, tools_used

                raise ValueError("Ollama returned no text and no tool calls.")

            for call in tool_calls:

                # Same normalization as brain/ai/groq.py - a
                # zero-parameter tool call can come back as None rather
                # than an empty mapping, which would otherwise crash
                # when unpacked as **arguments.
                arguments = call.function.arguments or {}

                result = tool_executor.execute(
                    call.function.name,
                    arguments
                )

                tools_used.append(call.function.name)

                messages.append({
                    "role": "tool",
                    "tool_name": call.function.name,
                    "content": result
                })

        raise ValueError(
            f"Ollama made {self.MAX_TOOL_ROUNDS} rounds of tool calls "
            "without producing a final answer - stopping to avoid an "
            "infinite loop."
        )