from brain.ai.ollama import OllamaModel


model = OllamaModel()

response = model.generate("Say hello in one sentence.")

print(response)