import os
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY")
CEREBRAS_MODEL = os.getenv("CEREBRAS_MODEL", "gpt-oss-120b")

OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))

# Local LLM settings
LOCAL_LLM_EXECUTABLE = os.getenv("LOCAL_LLM_EXECUTABLE", r"llama_cpp\llama-server.exe")
LOCAL_LLM_MODEL = os.getenv("LOCAL_LLM_MODEL", r"models\qwen2.5-3b-instruct\qwen2.5-3b-instruct-q4_k_m.gguf")
LOCAL_LLM_HOST = os.getenv("LOCAL_LLM_HOST", "127.0.0.1")
LOCAL_LLM_PORT = int(os.getenv("LOCAL_LLM_PORT", "8085"))
LOCAL_LLM_CONTEXT_SIZE = int(os.getenv("LOCAL_LLM_CONTEXT_SIZE", "2048"))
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
import os

# Legacy roots removed, use current root directory relative to settings.py
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWLEDGE_ROOTS = [PROJECT_ROOT]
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

# Proactive Conversation Engine settings
PROACTIVE_CONVERSATION_ENABLED = os.getenv("PROACTIVE_CONVERSATION_ENABLED", "true").lower() == "true"
PROACTIVE_QUIET_HOURS_START = os.getenv("PROACTIVE_QUIET_HOURS_START", "22:00")
PROACTIVE_QUIET_HOURS_END = os.getenv("PROACTIVE_QUIET_HOURS_END", "08:00")
PROACTIVE_IDLE_TRIGGER_SECONDS = int(os.getenv("PROACTIVE_IDLE_TRIGGER_SECONDS", "180"))
PROACTIVE_MIN_COOLDOWN_SECONDS = int(os.getenv("PROACTIVE_MIN_COOLDOWN_SECONDS", "1200"))
PROACTIVE_MAX_PER_HOUR = int(os.getenv("PROACTIVE_MAX_PER_HOUR", "2"))

# Perceived latency / response style settings
CONCISE_RESPONSES = os.getenv("ECHO_CONCISE_RESPONSES", "true").lower() == "true"

# Chat presentation idle timeout (clears visible bubbles only; stored memory stays intact)
CHAT_IDLE_CLEAR_MINUTES = float(os.getenv("ECHO_CHAT_IDLE_CLEAR_MINUTES", "30"))

