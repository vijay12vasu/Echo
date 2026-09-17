from abc import ABC, abstractmethod


class BaseModel(ABC):

    @abstractmethod
    def generate(self, prompt: str, timeout: float = None) -> str:
        pass
        
    def chat_with_tools(self, prompt: str, tool_schemas: list, executor, timeout: float = None) -> tuple[str, list[str]]:
        raise NotImplementedError()
        
    def is_healthy(self) -> bool:
        return True