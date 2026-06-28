import google.generativeai as genai

from config.settings import GEMINI_API_KEY
from brain.ai.base_model import BaseModel


class GeminiModel(BaseModel):

    def __init__(self, model="gemini-2.5-flash"):
        genai.configure(api_key=GEMINI_API_KEY)
        self.model = genai.GenerativeModel(model)

    def generate(self, prompt: str) -> str:

        response = self.model.generate_content(prompt)

        return response.text