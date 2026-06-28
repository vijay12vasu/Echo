from brain.ai.ollama import OllamaModel
from brain.ai.gemini import GeminiModel


class AIRouter:

    def __init__(self):

        self.ollama = OllamaModel()
        self.gemini = GeminiModel()

    def generate(self, task, prompt):

        task = task.lower()

        local_tasks = {

            "chat",
            "reasoning",
            "planning",
            "coding",
            "teaching",
            "analysis",
            "reflection",
            "memory"

        }

        cloud_tasks = {

            "vision",
            "image",
            "ocr",
            "web"

        }

        if task in local_tasks:

            try:

                return self.ollama.generate(prompt)

            except Exception as e:

                print("Ollama failed:", e)

                return self.gemini.generate(prompt)

        elif task in cloud_tasks:

            return self.gemini.generate(prompt)

        else:

            return self.ollama.generate(prompt)