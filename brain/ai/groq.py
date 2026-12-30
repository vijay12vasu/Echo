import json

from groq import Groq

from config.settings import GROQ_API_KEY, GROQ_MODEL
from brain.ai.base_model import BaseModel, ThinkTagStreamFilter


class GroqModel(BaseModel):
    """
    Wraps Groq - a company that runs open models (including Meta's
    Llama) on hardware built specifically for AI, which is why it's
    typically very fast. Free to use, no credit card required.
    """

    # Safety cap on how many back-and-forth tool rounds one message
    # can trigger. Without a limit, a model that keeps deciding to call
    # more tools (or gets stuck re-calling the same one) would loop
    # forever - this guarantees the function always returns, one way
    # or another, after a bounded number of exchanges.
    MAX_TOOL_ROUNDS = 4
    
    CAPABILITIES = {
        "chat": True,
        "tools": True,
        "fast": True,
        "cloud": True
    }

    # Groq is normally fast enough that this rarely matters, but
    # without SOME limit a rare hung request has nothing forcing it to
    # fail over to Ollama in reasonable time. Matches gemini.py's
    # timeout so neither provider can stall the reply much longer than
    # the other.
    REQUEST_TIMEOUT_SECONDS = 5

    def __init__(self, model=None):
        self.model = model or GROQ_MODEL or "llama-3.3-70b-versatile"
        self.client = Groq(api_key=GROQ_API_KEY, timeout=self.REQUEST_TIMEOUT_SECONDS) if GROQ_API_KEY else None

    def is_healthy(self) -> bool:
        if not self.client:
            return False
        try:
            self.client.models.list(timeout=2.0)
            return True
        except Exception:
            return False

    def generate(self, prompt: str, timeout: float = None, messages: list = None) -> str:
        if not self.client:
            raise ValueError("GROQ_API_KEY is not set.")

        import copy
        chat_messages = copy.deepcopy(messages) if messages else [{"role": "user", "content": prompt}]
        response = self.client.chat.completions.create(
            model=self.model,
            messages=chat_messages,
            timeout=timeout or self.REQUEST_TIMEOUT_SECONDS
        )

        return response.choices[0].message.content

    def generate_stream(self, prompt: str, on_chunk=None, timeout: float = None, messages: list = None):
        """Stream incremental token deltas from Groq chat completions."""
        if not self.client:
            raise ValueError("GROQ_API_KEY is not set.")

        import copy
        chat_messages = copy.deepcopy(messages) if messages else [{"role": "user", "content": prompt}]
        stream = self.client.chat.completions.create(
            model=self.model,
            messages=chat_messages,
            stream=True,
            timeout=timeout or self.REQUEST_TIMEOUT_SECONDS,
        )
        tag_filter = ThinkTagStreamFilter()
        for chunk in stream:
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta_obj = getattr(choices[0], "delta", None)
            delta = getattr(delta_obj, "content", None) if delta_obj is not None else None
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

    def chat_with_tools(self, prompt: str, tool_schemas: list, executor, timeout: float = None, messages: list = None) -> tuple[str, list[str]]:
        """Send a prompt with tools available, run any tools the model
        asks for through the shared ToolExecutor, and return its final
        natural-language reply.

        Loops rather than doing a single fixed exchange - a model can
        legitimately decide it needs a SECOND round of tool calls
        after seeing the first tool's result. Keeps going until the
        model actually finishes (no more tool calls, real content), or
        MAX_TOOL_ROUNDS is hit as a safety valve.

        Args:
            prompt: The full prompt Brain built for this message.
            tool_schemas: Pre-built tool descriptions in the format Groq
                expects (see GROQ_TOOL_SCHEMAS in brain/ai/tools.py).
            executor: The single ToolExecutor shared across all
                providers - see brain/ai/tool_executor.py.

        Returns:
            A tuple of (final_reply, tool_names_used).
        """

        if not self.client:
            raise ValueError("GROQ_API_KEY is not set.")

        import copy
        messages = copy.deepcopy(messages) if messages else [
            {
                "role": "user",
                "content": prompt
            }
        ]

        tools_used = []

        safe_schemas = copy.deepcopy(tool_schemas)
        for schema in safe_schemas:
            props = schema.get("function", {}).get("parameters", {}).get("properties", {})
            if not props:
                schema["function"]["parameters"]["properties"] = {
                    "dummy": {
                        "type": "string",
                        "description": "Ignore this parameter."
                    }
                }

        for _ in range(self.MAX_TOOL_ROUNDS):

            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=safe_schemas,
                timeout=timeout or self.REQUEST_TIMEOUT_SECONDS
            )

            choice = response.choices[0]
            response_message = choice.message

            messages.append(response_message)

            tool_calls = response_message.tool_calls or []

            if not tool_calls:

                if choice.message.content:
                    return choice.message.content, tools_used

                raise ValueError(
                    f"Groq returned no text and no tool calls "
                    f"(finish_reason: {choice.finish_reason})"
                )

            for call in tool_calls:

                raw_arguments = call.function.arguments

                # For a tool with NO parameters (like describe_screen),
                # Groq can hand back arguments as the literal Python
                # value None instead of an empty JSON string like "{}".
                # json.loads() only ever runs on an actual string, so
                # None slipped through unnoticed and got unpacked
                # directly as **None - which Python can't do, since
                # None isn't a mapping. Normalizing every falsy/empty
                # case to {} here means a zero-argument tool always
                # gets called as func(), regardless of which shape
                # Groq happened to send back.
                if isinstance(raw_arguments, str) and raw_arguments.strip():
                    arguments = json.loads(raw_arguments)
                else:
                    arguments = raw_arguments or {}

                if "dummy" in arguments:
                    del arguments["dummy"]

                result = executor.execute(call.function.name, arguments)

                tools_used.append(call.function.name)

                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result
                })

        raise ValueError(
            f"Groq made {self.MAX_TOOL_ROUNDS} rounds of tool calls "
            "without producing a final answer - stopping to avoid an "
            "infinite loop."
        )