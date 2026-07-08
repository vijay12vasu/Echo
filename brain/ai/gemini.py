from google import genai
from google.genai import types

from config.settings import GEMINI_API_KEY
from brain.ai.base_model import BaseModel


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

    def __init__(self, model="gemini-2.5-flash"):
        self.client = genai.Client(api_key=GEMINI_API_KEY)
        self.model = model

    def generate(self, prompt: str) -> str:

        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt
        )

        return response.text

    def chat_with_tools(self, prompt: str, tools: list, executor) -> tuple[str, list[str]]:
        """Send a prompt with tools available, run any tools the model
        asks for through the shared ToolExecutor, and return the final
        natural-language reply.

        Args:
            prompt: The full prompt Brain built for this message.
            tools: Raw Python functions (see brain/ai/tools.py) - used
                only so the SDK can build each tool's schema from its
                type hints/docstring; the functions are never called
                directly by the SDK anymore.
            executor: The single ToolExecutor shared across all
                providers - see brain/ai/tool_executor.py.

        Returns:
            A tuple of (final_reply, tool_names_used).
        """

        config = types.GenerateContentConfig(
            tools=tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            )
        )

        contents = [
            types.Content(role="user", parts=[types.Part(text=prompt)])
        ]

        response = self.client.models.generate_content(
            model=self.model,
            contents=contents,
            config=config
        )

        candidate_content = response.candidates[0].content

        function_calls = [
            part.function_call
            for part in candidate_content.parts
            if part.function_call
        ]

        if not function_calls:
            return response.text, []

        contents.append(candidate_content)

        tools_used = []
        response_parts = []

        for call in function_calls:

            arguments = dict(call.args) if call.args else {}

            result = executor.execute(call.name, arguments)

            tools_used.append(call.name)

            response_parts.append(
                types.Part.from_function_response(
                    name=call.name,
                    response={"result": result}
                )
            )

        contents.append(types.Content(role="user", parts=response_parts))

        final_response = self.client.models.generate_content(
            model=self.model,
            contents=contents,
            config=config
        )

        return final_response.text, tools_used