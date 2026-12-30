import io

from google import genai
from google.genai import types

from config.settings import GEMINI_API_KEY, GEMINI_MODEL
from brain.ai.base_model import BaseModel, ThinkTagStreamFilter


class GeminiModel(BaseModel):
    """
    Wraps Google's Gemini models via the current `google-genai` package.

    Tool calls are now handled manually (ask -> execute -> ask again),
    the same shape as Groq's chat_with_tools, instead of the SDK's
    automatic function calling used before. That change wasn't just
    for consistency: automatic function calling runs the Python
    function directly with nothing in between, so a tool flagged as
    needing confirmation (config/permissions.py) would have run
    immediately anyway whenever Gemini answered first. Routing through
    the same shared ToolExecutor as Groq/Ollama is what makes
    confirmation actually work regardless of which provider answers.

    Bonus fix: automatic function calling also never reported which
    tool ran (tools_used was always []) - manual calling reports it
    properly now.
    """

    # Without this, a slow/hanging Gemini request had no explicit
    # limit and could sit waiting far longer than it takes Groq to
    # simply answer instead - AIRouter's fallback chain only helps if
    # a failing call actually raises in reasonable time. 15s is
    # generous for a normal reply; anything slower than that, we'd
    # rather fail over to Groq than keep waiting.
    MAX_TOOL_ROUNDS = 4
    REQUEST_TIMEOUT_MS = 10_000

    CAPABILITIES = {
        "chat": True,
        "tools": True,
        "complex": True,
        "cloud": True,
        "vision": True
    }

    def __init__(self, model=None):
        self.model = model or GEMINI_MODEL or "gemini-3.5-flash-lite"
        self.client = None
        if GEMINI_API_KEY:
            self.client = genai.Client(
                api_key=GEMINI_API_KEY,
                http_options=types.HttpOptions(
                    timeout=self.REQUEST_TIMEOUT_MS,
                    # The SDK retries a failed request automatically (up
                    # to 4 times, waiting longer each time - confirmed
                    # from logs/ai.log to add up to 2+ minutes on a single
                    # 429). That's wasted time here specifically: the free
                    # tier's quota is a DAILY limit, so retrying seconds
                    # later can never succeed - it can only ever delay how
                    # fast AIRouter moves on to Groq. http_status_codes=[]
                    # means nothing triggers an automatic retry; a failure
                    # raises immediately instead.
                    retry_options=types.HttpRetryOptions(http_status_codes=[])
                )
            )

    def is_healthy(self) -> bool:
        if not GEMINI_API_KEY:
            return False
        try:
            # Recreate lightweight client for quick ping
            client = genai.Client(
                api_key=GEMINI_API_KEY,
                http_options=types.HttpOptions(timeout=2000, retry_options=types.HttpRetryOptions(http_status_codes=[]))
            )
            client.models.get(model=self.model)
            return True
        except Exception:
            return False

    def _extract_text(self, response) -> str:
        """Safely pulls text out of a Gemini response.

        response.text can silently be None - not raise an exception -
        in several situations (a safety filter blocking the reply, an
        empty candidate, the model returning only a function call with
        no accompanying text, etc). Left unchecked, that None quietly
        flows all the way out to the user as the literal string "None"
        once something downstream calls str() on it or embeds it in an
        f-string - which is exactly what was happening before this
        check existed, in TWO separate places (describe_image, and
        chat_with_tools' final reply after a tool call completes).

        Raising a real exception here instead matters for a second
        reason beyond just a clearer error: AIRouter's fallback chain
        (Gemini -> Groq -> Ollama, see brain/ai/router.py) only moves
        to the next provider when the current one raises. A silent
        None was being treated as "Gemini succeeded" and the fallback
        chain never engaged - this fixes that too, not just the
        symptom.
        """

        if response.text:
            return response.text

        reason = "unknown"

        if response.candidates:
            reason = response.candidates[0].finish_reason

        raise ValueError(f"Gemini returned no text (finish_reason: {reason})")

    def _client_for_timeout(self, timeout: float = None):
        if timeout is None:
            return self.client
        timeout_ms = max(10_000, int(float(timeout) * 1000))
        return genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(http_status_codes=[]),
            ),
        )

    def _prepare_gemini_inputs(self, prompt: str, messages: list = None):
        """Convert optional ChatGPT-style messages into Gemini Content list + system_instruction."""
        if not messages:
            return [types.Content(role="user", parts=[types.Part(text=prompt)])], None
        sys_parts = []
        contents = []
        for m in messages:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "user").lower()
            text = str(m.get("content") or "")
            if not text:
                continue
            if role == "system":
                sys_parts.append(text)
            elif role == "assistant":
                contents.append(types.Content(role="model", parts=[types.Part(text=text)]))
            else:
                contents.append(types.Content(role="user", parts=[types.Part(text=text)]))
        if not contents:
            contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
        sys_inst = "\n\n".join(sys_parts) if sys_parts else None
        return contents, sys_inst

    def generate(self, prompt: str, timeout: float = None, messages: list = None) -> str:
        if not self.client:
            raise ValueError("GEMINI_API_KEY is not set.")

        client = self._client_for_timeout(timeout)
        if messages:
            contents, sys_inst = self._prepare_gemini_inputs(prompt, messages)
            cfg = types.GenerateContentConfig(system_instruction=sys_inst) if sys_inst else None
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=cfg,
            )
        else:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt
            )

        return self._extract_text(response)

    def describe_image(self, image, prompt: str) -> str:
        """Sends a PIL Image alongside a text prompt and returns
        Gemini's description. Separate from chat_with_tools on purpose
        - this isn't a tool-calling conversation, just a single
        one-shot "here's an image, describe it" request.

        Images are converted to raw PNG bytes and wrapped in a
        types.Part, matching the same Content/Part structure already
        used in chat_with_tools rather than introducing a different
        pattern for this one method.
        """

        if not self.client:
            raise ValueError("GEMINI_API_KEY is not set.")

        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        image_bytes = buffer.getvalue()

        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part(text=prompt),
                    types.Part.from_bytes(
                        data=image_bytes,
                        mime_type="image/png"
                    )
                ]
            )
        ]

        response = self.client.models.generate_content(
            model=self.model,
            contents=contents
        )

        return self._extract_text(response)

    def generate_stream(self, prompt: str, on_chunk=None, timeout: float = None, messages: list = None):
        """Stream incremental text chunks from Gemini while filtering think tags."""
        if not self.client:
            raise ValueError("GEMINI_API_KEY is not set.")

        client = self._client_for_timeout(timeout)

        tag_filter = ThinkTagStreamFilter()
        stream_fn = getattr(client.models, "generate_content_stream", None)
        if not callable(stream_fn):
            text = self.generate(prompt, timeout=timeout, messages=messages)
            if text:
                if on_chunk:
                    on_chunk(text)
                yield text
            return

        emitted_any = False
        if messages:
            contents, sys_inst = self._prepare_gemini_inputs(prompt, messages)
            cfg = types.GenerateContentConfig(system_instruction=sys_inst) if sys_inst else None
            stream_iter = stream_fn(model=self.model, contents=contents, config=cfg)
        else:
            stream_iter = stream_fn(model=self.model, contents=prompt)
        for chunk in stream_iter:
            delta = getattr(chunk, "text", None) or ""
            if delta:
                clean = tag_filter.feed(delta)
                if clean:
                    emitted_any = True
                    if on_chunk:
                        on_chunk(clean)
                    yield clean
        trailing = tag_filter.flush()
        if trailing:
            emitted_any = True
            if on_chunk:
                on_chunk(trailing)
            yield trailing
        if not emitted_any:
            raise ValueError("Gemini stream returned no text")

    def chat_with_tools(self, prompt: str, tools: list, executor, timeout: float = None, messages: list = None) -> tuple[str, list[str]]:
        """Send a prompt/messages with tools available, run tool calls through ToolExecutor (max 3 rounds)."""

        if not self.client:
            raise ValueError("GEMINI_API_KEY is not set.")

        contents, sys_inst = self._prepare_gemini_inputs(prompt, messages)
        cfg_kwargs = {
            "tools": tools,
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
        }
        if sys_inst:
            cfg_kwargs["system_instruction"] = sys_inst
        config = types.GenerateContentConfig(**cfg_kwargs)

        client = self._client_for_timeout(timeout)
        tools_used = []
        max_rounds = 3

        for _ in range(max_rounds):
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
            candidate_content = response.candidates[0].content
            function_calls = [
                part.function_call
                for part in (candidate_content.parts or [])
                if part.function_call
            ]
            if not function_calls:
                return self._extract_text(response), tools_used

            contents.append(candidate_content)
            response_parts = []
            for call in function_calls:
                arguments = dict(call.args) if call.args else {}
                result = executor.execute(call.name, arguments)
                tools_used.append(call.name)
                response_parts.append(
                    types.Part.from_function_response(
                        name=call.name,
                        response={"result": result},
                    )
                )
            contents.append(types.Content(role="user", parts=response_parts))

        final_response = client.models.generate_content(
            model=self.model,
            contents=contents,
            config=config,
        )
        return self._extract_text(final_response), tools_used