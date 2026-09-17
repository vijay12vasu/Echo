import os
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY")
NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY")

OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))

# Local LLM settings
LOCAL_LLM_EXECUTABLE = os.getenv("LOCAL_LLM_EXECUTABLE", r"llama_cpp\llama-server.exe")
LOCAL_LLM_MODEL = os.getenv("LOCAL_LLM_MODEL", r"models\qwen2.5-3b-instruct\qwen2.5-3b-instruct-q4_k_m.gguf")
LOCAL_LLM_HOST = os.getenv("LOCAL_LLM_HOST", "127.0.0.1")
LOCAL_LLM_PORT = int(os.getenv("LOCAL_LLM_PORT", "8085"))
LOCAL_LLM_CONTEXT_SIZE = int(os.getenv("LOCAL_LLM_CONTEXT_SIZE", "8192"))
LOCAL_LLM_STARTUP_TIMEOUT = int(os.getenv("LOCAL_LLM_STARTUP_TIMEOUT", "120"))
LOCAL_LLM_REQUEST_TIMEOUT = int(os.getenv("LOCAL_LLM_REQUEST_TIMEOUT", "120"))

FORCE_LOCAL_MODE = os.getenv("FORCE_LOCAL_MODE", "false").lower() == "true"

SEMANTIC_CACHE_ENABLED = os.getenv("SEMANTIC_CACHE_ENABLED", "true").lower() == "true"
SEMANTIC_CACHE_THRESHOLD = float(os.getenv("SEMANTIC_CACHE_THRESHOLD", "0.85"))
SEMANTIC_CACHE_TTL = int(os.getenv("SEMANTIC_CACHE_TTL", "86400"))

AGENT_ORCHESTRATOR_ENABLED = os.getenv("AGENT_ORCHESTRATOR_ENABLED", "true").lower() == "true"
AGENT_MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "15"))
AGENT_TIMEOUT_SECONDS = int(os.getenv("AGENT_TIMEOUT_SECONDS", "300"))
AGENT_MAX_RECOVERY_ATTEMPTS = int(os.getenv("AGENT_MAX_RECOVERY_ATTEMPTS", "3"))

COMMAND_TIMEOUT = int(os.getenv("COMMAND_TIMEOUT", "60"))
MAX_COMMAND_OUTPUT = int(os.getenv("MAX_COMMAND_OUTPUT", "4000"))
MAX_COMMAND_RETRIES = int(os.getenv("MAX_COMMAND_RETRIES", "2"))

KNOWLEDGE_ENABLED = os.getenv("KNOWLEDGE_ENABLED", "true").lower() == "true"
KNOWLEDGE_ROOTS = [r"D:\echoAI_structure\echoAIfinal"] # Start with the project dir
KNOWLEDGE_MAX_FILE_SIZE = int(os.getenv("KNOWLEDGE_MAX_FILE_SIZE", "1048576")) # 1MB limit
KNOWLEDGE_CHUNK_SIZE = int(os.getenv("KNOWLEDGE_CHUNK_SIZE", "1000")) # 1000 chars per chunk
KNOWLEDGE_TOP_K = int(os.getenv("KNOWLEDGE_TOP_K", "5"))

AUTO_RECOVERY_ENABLED = os.getenv("AUTO_RECOVERY_ENABLED", "true").lower() == "true"
STRICT_VERIFICATION_ENABLED = os.getenv("STRICT_VERIFICATION_ENABLED", "true").lower() == "true"
FAILURE_FORENSICS_ENABLED = os.getenv("FAILURE_FORENSICS_ENABLED", "true").lower() == "true"
UI_AUTOMATION_ENABLED = os.getenv("UI_AUTOMATION_ENABLED", "false").lower() == "true"
COMPUTER_CONTROL_DEBUG = os.getenv("COMPUTER_CONTROL_DEBUG", "false").lower() == "true"
DESKTOP_NOTIFICATIONS_ENABLED = os.getenv("DESKTOP_NOTIFICATIONS_ENABLED", "true").lower() == "true"
MEMORY_DEBOUNCE_SECONDS = int(os.getenv("MEMORY_DEBOUNCE_SECONDS", "5"))