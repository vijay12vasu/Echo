import ollama

from brain.ai.base_model import BaseModel


class OllamaModel(BaseModel):

    def __init__(self, model="qwen3:8b"):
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