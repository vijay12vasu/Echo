import ollama

from brain.ai.base_model import BaseModel


class OllamaModel(BaseModel):

    def __init__(self, model="qwen3:4b"):
        self.model = model

    def generate(self, prompt: str) -> str:

        response = ollama.chat(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ]
        )

        return response["message"]["content"]

    def chat_with_tools(self, prompt: str, tools: list, tool_executor) -> tuple[str, list[str]]:
        """Same shared-executor pattern as Gemini/Groq, so a
        confirmation-gated tool is respected even on the last fallback.
        """

        messages = [
            {
                "role": "user",
                "content": prompt
            }
        ]

        response = ollama.chat(
            model=self.model,
            messages=messages,
            tools=tools
        )

        messages.append(response.message)

        tool_calls = response.message.tool_calls

        tools_used = []

        if tool_calls:

            for call in tool_calls:

                result = tool_executor.execute(
                    call.function.name,
                    call.function.arguments
                )

                tools_used.append(call.function.name)

                messages.append({
                    "role": "tool",
                    "tool_name": call.function.name,
                    "content": result
                })

            response = ollama.chat(
                model=self.model,
                messages=messages,
                tools=tools
            )

        return response.message.content, tools_used