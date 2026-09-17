"""
brain/ai/cerebras.py

Wraps Cerebras - runs open models on chips built specifically for
fast inference. Free tier: ~1M tokens/day, 14,400 requests/day, no
credit card. OpenAI-compatible API, so this mirrors groq.py exactly.

Using gpt-oss-120b, not llama-3.3-70b/qwen-3-32b - Cerebras has those
two scheduled for deprecation, and picking the actively-recommended
model now avoids a random 404 later (exactly the kind of silent,
confusing failure that broke the Ollama fallback before).
"""

import json

from cerebras.cloud.sdk import Cerebras

from config.settings import CEREBRAS_API_KEY
from brain.ai.base_model import BaseModel


class CerebrasModel(BaseModel):

    MAX_TOOL_ROUNDS = 4
    REQUEST_TIMEOUT_SECONDS = 15

    def __init__(self, model="gpt-oss-120b"):
        self.client = Cerebras(api_key=CEREBRAS_API_KEY, timeout=self.REQUEST_TIMEOUT_SECONDS)
        self.model = model

    def generate(self, prompt: str) -> str:

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}]
        )

        return response.choices[0].message.content

    def chat_with_tools(self, prompt: str, tool_schemas: list, executor) -> tuple[str, list[str]]:
        """Same shape as GroqModel.chat_with_tools - see that file for
        the detailed reasoning, identical here since both APIs are
        OpenAI-compatible."""

        messages = [{"role": "user", "content": prompt}]
        tools_used = []

        for _ in range(self.MAX_TOOL_ROUNDS):

            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=tool_schemas
            )

            choice = response.choices[0]
            response_message = choice.message
            messages.append(response_message)

            tool_calls = response_message.tool_calls or []

            if not tool_calls:
                if choice.message.content:
                    return choice.message.content, tools_used
                raise ValueError(
                    f"Cerebras returned no text and no tool calls "
                    f"(finish_reason: {choice.finish_reason})"
                )

            for call in tool_calls:

                raw_arguments = call.function.arguments

                if isinstance(raw_arguments, str) and raw_arguments.strip():
                    arguments = json.loads(raw_arguments)
                else:
                    arguments = raw_arguments or {}

                result = executor.execute(call.function.name, arguments)
                tools_used.append(call.function.name)

                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result
                })

        raise ValueError(
            f"Cerebras made {self.MAX_TOOL_ROUNDS} rounds of tool calls "
            "without producing a final answer - stopping to avoid an "
            "infinite loop."
        )