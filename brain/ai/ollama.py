try:
    import ollama
except ImportError:  # Keep Echo able to start when the optional local SDK is absent.
    ollama = None
import platform
import time
import re

from config.settings import OLLAMA_TIMEOUT
from brain.ai.base_model import BaseModel, ThinkTagStreamFilter, strip_think_tags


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
    HOST = "http://127.0.0.1:11434"

    def __init__(self, model=None):
        self.requested_model = model
        self.model = model
        self.available_models = ()
        self.is_offline = False
        self._detect_model()

    def _detect_model(self):
        try:
            if ollama is None:
                self.is_offline = True
                return
            client = ollama.Client(host=self.HOST, timeout=2.0)
            models_info = client.list()
            models_list = getattr(models_info, "models", None)
            if models_list is None and isinstance(models_info, dict):
                models_list = models_info.get("models", [])
            
            if not models_list:
                self.is_offline = True
                return
                
            model_names = []
            for model_info in models_list:
                if isinstance(model_info, dict):
                    name = model_info.get("model") or model_info.get("name")
                else:
                    name = getattr(model_info, "model", None) or getattr(model_info, "name", None)
                if name:
                    model_names.append(name)
            self.available_models = tuple(model_names)

            if self.requested_model:
                requested = self.requested_model
                candidates = [requested]
                if ":" not in requested:
                    candidates.append(f"{requested}:latest")
                resolved = next((name for name in candidates if name in model_names), None)
                if resolved is None:
                    self.is_offline = True
                    return
                self.model = resolved
                return

            is_arm64 = platform.machine().lower() in ("arm64", "aarch64")
            preferred_order = ("qwen3:4b", "qwen3:8b", "llama3") if is_arm64 else ("qwen3:8b", "qwen3:4b", "llama3")
            for preferred in preferred_order:
                if preferred in model_names:
                    self.model = preferred
                    break
            if not self.model and model_names:
                self.model = model_names[0]
            self.is_offline = not bool(self.model)

        except Exception:
            self.is_offline = True

    def _chat(self, timeout: float = None, **kwargs):
        """Wraps ollama.chat() with timeout handling and think=False."""
        if ollama is None:
            raise RuntimeError("The Ollama Python package is not installed.")
        # Keep Ollama's configured generation allowance. Router timeouts are
        # adaptive budgets for hosted providers and can be too short for a
        # local model's cold load or first response.
        actual_timeout = max(timeout, OLLAMA_TIMEOUT) if timeout is not None else OLLAMA_TIMEOUT
        client_start = time.perf_counter()
        client = ollama.Client(host=self.HOST, timeout=actual_timeout)
        client_setup_ms = (time.perf_counter() - client_start) * 1000
        messages = kwargs.get("messages") or []
        roles = ",".join(str(message.get("role", "unknown")) for message in messages)
        message_text = "\n".join(str(message.get("content", "")) for message in messages)
        allowed_sections = {
            "USER MESSAGE", "USER PROFILE", "SITUATION", "CONVERSATION HISTORY",
            "CONVERSATION STATE", "SYSTEM CONTEXT", "RECENT EVENTS",
            "INTERNAL SIGNALS", "RESPONSE GUIDANCE",
        }
        sections = sorted(
            set(re.findall(r"^===\s*([A-Z][A-Z _-]*)\s*===$", message_text, re.MULTILINE))
            & allowed_sections
        )
        model_name = str(kwargs.get("model", self.model))
        print(
            f"[Ollama Diagnostics] model={model_name} roles={roles or 'none'} "
            f"messages={len(messages)} chars={len(message_text)} "
            f"sections={','.join(sections) or 'none'} tools={len(kwargs.get('tools') or [])} "
            f"stream={bool(kwargs.get('stream', False))} client_setup_ms={client_setup_ms:.1f}"
        )
        request_start = time.perf_counter()
        try:
            response = client.chat(think=False, **kwargs)
        except TypeError:
            response = client.chat(**kwargs)
        request_wall_seconds = time.perf_counter() - request_start
        metrics = {}
        for metric in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
            value = response.get(metric) if isinstance(response, dict) else getattr(response, metric, None)
            if isinstance(value, (int, float)):
                metrics[metric] = value / 1_000_000_000
        metric_text = " ".join(f"{key}_s={value:.3f}" for key, value in metrics.items())
        server_total = metrics.get("total_duration")
        overhead = max(0.0, request_wall_seconds - server_total) if server_total is not None else None
        overhead_text = f" client_transport_and_decode_s={overhead:.3f}" if overhead is not None else ""
        print(
            f"[Ollama Profiling] request_wall_s={request_wall_seconds:.3f} "
            f"{metric_text}{overhead_text}".rstrip()
        )
        return response

    def is_healthy(self) -> bool:
        if self.is_offline:
            return False
        try:
            if ollama is None:
                return False
            client = ollama.Client(host=self.HOST, timeout=2.0)
            client.list()
            return True
        except Exception:
            return False

    def generate(self, prompt: str, timeout: float = None, messages: list = None) -> str:

        chat_messages = list(messages) if messages else [{"role": "user", "content": prompt}]
        response = self._chat(
            timeout=timeout,
            model=self.model,
            messages=chat_messages,
        )

        return strip_think_tags(response["message"]["content"])

    def describe_with_image(
        self,
        prompt: str,
        image_path: str,
        model: str = None,
        timeout: float = None,
    ) -> dict:
        """Inspect a local image strictly through local Ollama Vision (with local OCR fallback)."""
        del timeout
        from execution.screen_vision import analyze_image_locally
        return analyze_image_locally(
            image_path=image_path,
            question=prompt,
            model=model,
            host=self.HOST,
        )

    def generate_stream(self, prompt: str, on_chunk=None, timeout: float = None, messages: list = None):
        """Stream response deltas from Ollama while stripping any `<think>` blocks."""
        if ollama is None:
            raise RuntimeError("The Ollama Python package is not installed.")
        actual_timeout = max(timeout, OLLAMA_TIMEOUT) if timeout is not None else OLLAMA_TIMEOUT
        client = ollama.Client(host=self.HOST, timeout=actual_timeout)
        chat_messages = list(messages) if messages else [{"role": "user", "content": prompt}]
        kwargs = {
            "model": self.model,
            "messages": chat_messages,
            "stream": True,
        }
        try:
            stream = client.chat(think=False, **kwargs)
        except TypeError:
            stream = client.chat(**kwargs)

        tag_filter = ThinkTagStreamFilter()
        for chunk in stream:
            if isinstance(chunk, dict):
                delta = (chunk.get("message") or {}).get("content", "")
            else:
                msg = getattr(chunk, "message", None)
                delta = getattr(msg, "content", "") if msg is not None else ""
            if delta:
                clean = tag_filter.feed(delta)
                if clean:
                    if on_chunk:
                        on_chunk(clean)
                    yield clean
        trailing = tag_filter.flush()
        if trailing:
            if on_chunk:
                on_chunk(trailing)
            yield trailing

    def chat_with_tools(self, prompt: str, tools: list, tool_executor, timeout: float = None, messages: list = None) -> tuple[str, list[str]]:
        """Same shared-executor pattern as Gemini/Groq, so a
        confirmation-gated tool is respected even on the last fallback.

        Loops instead of a single fixed exchange - same reasoning as
        brain/ai/groq.py.
        """

        messages = list(messages) if messages else [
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

            parse_start = time.perf_counter()
            response_message = response.message
            tool_calls = response_message.tool_calls
            response_content = response_message.content
            parse_elapsed = time.perf_counter() - parse_start
            print(f"[Ollama Profiling] response parsing took: {parse_elapsed:.3f}s")

            messages.append(response_message)

            if not tool_calls:

                if response_content:
                    return response_content, tools_used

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
