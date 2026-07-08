import json

from groq import Groq

from config.settings import GROQ_API_KEY
from brain.ai.base_model import BaseModel


class GroqModel(BaseModel):
    """
    Wraps Groq - a company that runs open models (including Meta's
    Llama) on hardware built specifically for AI, which is why it's
    typically very fast. Free to use, no credit card required.
    """

    def __init__(self, model="llama-3.3-70b-versatile"):
        self.client = Groq(api_key=GROQ_API_KEY)
        self.model = model

    def generate(self, prompt: str) -> str:

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ]
        )

        return response.choices[0].message.content

    def chat_with_tools(self, prompt: str, tool_schemas: list, executor) -> tuple[str, list[str]]:
        """Send a prompt with tools available, run any tools the model
        asks for through the shared ToolExecutor, and return its final
        natural-language reply.

        Args:
            prompt: The full prompt Brain built for this message.
            tool_schemas: Pre-built tool descriptions in the format Groq
                expects (see GROQ_TOOL_SCHEMAS in brain/ai/tools.py).
            executor: The single ToolExecutor shared across all
                providers - see brain/ai/tool_executor.py.

        Returns:
            A tuple of (final_reply, tool_names_used).
        """

        messages = [
            {
                "role": "user",
                "content": prompt
            }
        ]

        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            tools=tool_schemas
        )

        response_message = response.choices[0].message

        messages.append(response_message)

        tool_calls = response_message.tool_calls or []

        tools_used = []

        if tool_calls:

            for call in tool_calls:

                arguments = call.function.arguments

                if isinstance(arguments, str):
                    arguments = json.loads(arguments)

                result = executor.execute(call.function.name, arguments)

                tools_used.append(call.function.name)

                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result
                })

            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=tool_schemas
            )

        return response.choices[0].message.content, tools_used