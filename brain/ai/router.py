from brain.ai.ollama import OllamaModel
from brain.ai.gemini import GeminiModel
from brain.ai.groq import GroqModel
from brain.ai.tools import GROQ_TOOL_SCHEMAS


class AIRouter:

    def __init__(self, tool_executor):

        self.ollama = OllamaModel()
        self.gemini = GeminiModel()
        self.groq = GroqModel()

        # Shared across every provider so a tool flagged as needing
        # confirmation (config/permissions.py) is respected no matter
        # which one ends up answering.
        self.tool_executor = tool_executor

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

    def generate_with_tools(self, prompt: str, tools: list) -> tuple[str, list[str]]:
        """Three-step fallback chain, fastest first: Gemini -> Groq ->
        Ollama. All three now share the same ToolExecutor instance, so
        permission checks (config/permissions.py) apply no matter
        which one actually answers.
        """

        try:

            return self.gemini.chat_with_tools(prompt, tools, self.tool_executor)

        except Exception as e:

            print("Gemini failed, trying Groq:", e)

        try:

            return self.groq.chat_with_tools(prompt, GROQ_TOOL_SCHEMAS, self.tool_executor)

        except Exception as e:

            print("Groq failed, falling back to Ollama:", e)

        return self.ollama.chat_with_tools(prompt, tools, self.tool_executor)