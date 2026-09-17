"""
brain/ai/router.py

Intelligent AI Router with dynamic fallback and health awareness.
"""

import socket
import time
from datetime import datetime

from brain.ai.ollama import OllamaModel
from brain.ai.gemini import GeminiModel
from brain.ai.groq import GroqModel
from brain.ai.nvidia import NvidiaModel
from brain.ai.local_llm import LocalLLMProvider
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS
from brain.ai.health import ProviderHealthManager, HealthState
from config.constants import AI_TIMING_LOG_FILE


def _log_timing(line: str):
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(AI_TIMING_LOG_FILE, "a") as f:
            f.write(f"[{timestamp}] {line}\n")
    except Exception:
        pass


def _has_internet(timeout: float = 1.5) -> bool:
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=timeout).close()
        return True
    except OSError:
        return False


def has_action_intent(prompt: str) -> bool:
    """Detects if the user is explicitly requesting a computer action (open, close, create, etc.)."""
    prompt = prompt.lower().strip()
    
    # Common action verbs that require tools
    action_verbs = [
        "open", "launch", "start", "close", "kill", "create", "make", 
        "write", "run", "search", "find", "read", "delete", "remove", 
        "send", "click", "type", "move", "copy", "paste", "rename", "execute",
        "save", "list", "add", "change", "edit"
    ]
    
    # 1. Imperative mood: starts with an action verb (e.g. "Open Chrome", "Find the file")
    first_word = prompt.split()[0] if prompt.split() else ""
    if first_word in action_verbs:
        return True
        
    # 2. Polite imperative (e.g. "Can you open Chrome?", "Please open Chrome")
    if prompt.startswith("can you ") or prompt.startswith("could you ") or prompt.startswith("please ") or prompt.startswith("could we "):
        for verb in action_verbs:
            if f" {verb} " in f" {prompt} ":
                return True
                
    # 3. Explicit task phrasing
    task_phrases = ["fix the bug", "set up", "configure", "install", "download", "remind me"]
    if any(phrase in prompt for phrase in task_phrases):
        return True
        
    # Prevent false positives like "I'm using Google Drive"
    if prompt.startswith("i'm using ") or prompt.startswith("we're using "):
        return False
        
    return False

def is_multi_step(prompt: str) -> bool:
    """Lightweight deterministic check if a prompt contains multiple sequential actions or complex tasks."""
    prompt = prompt.lower()
    
    if not has_action_intent(prompt):
        return False
        
    # Explicit sequential markers
    sequential_markers = [" and then ", " next ", " finally ", " after that ", " step 1 ", " first ", " second "]
    if any(marker in prompt for marker in sequential_markers):
        return True
        
    action_words = [
        "create", "open", "write", "run", "search", "find", "read", "delete", "send", 
        "click", "type", "move", "copy", "paste", "rename", "execute", "launch", "close",
        "add", "change", "edit"
    ]
    found_actions = sum(1 for w in action_words if w in prompt.split())
    if found_actions >= 2 and (" and " in prompt or "," in prompt):
        return True
        
    return False


class AIRouter:

    def __init__(self, tool_executor):
        self.ollama = OllamaModel()
        self.gemini = GeminiModel()
        self.groq = GroqModel()
        self.nvidia = NvidiaModel()
        self.local_qwen = LocalLLMProvider()
        
        self.providers = {
            "gemini": self.gemini,
            "groq": self.groq,
            "nvidia": self.nvidia,
            "local_qwen": self.local_qwen,
        }
        
        # Add Ollama only if it's online
        if not self.ollama.is_offline:
            self.providers["ollama"] = self.ollama
        
        self.health = ProviderHealthManager()
        for name, provider in self.providers.items():
            self.health.register_provider(name, provider.CAPABILITIES)
            
        # Optional: check if API keys are set. We can mock this for now or check imported keys.
        from config.settings import GROQ_API_KEY, NVIDIA_API_KEY, GEMINI_API_KEY, FORCE_LOCAL_MODE
        if not GROQ_API_KEY:
            self.health.get_health("groq").state = HealthState.UNAVAILABLE
        if not NVIDIA_API_KEY:
            self.health.get_health("nvidia").state = HealthState.UNAVAILABLE
        if not GEMINI_API_KEY:
            self.health.get_health("gemini").state = HealthState.UNAVAILABLE

        self.tool_executor = tool_executor
        self.orchestrator = None # Injected by Brain
        self.memory = None       # Injected by Brain
        
        self.on_status = None
        self.on_progress = None
        self.override_provider = None
        self.force_local_mode = FORCE_LOCAL_MODE
        self.last_used_provider = None
        self.consecutive_failures = 0
        
        import threading
        self._recovery_thread = threading.Thread(target=self._recovery_loop, daemon=True)
        self._recovery_thread.start()

    def _recovery_loop(self):
        while True:
            time.sleep(10)
            for name, provider in self.providers.items():
                health = self.health.get_health(name)
                if not health or health.state == HealthState.HEALTHY:
                    continue
                
                # Check if cooldown has expired
                if time.time() >= health.cooldown_until and health.cooldown_until > 0:
                    try:
                        # Attempt lightweight ping
                        if provider.is_healthy():
                            health.state = HealthState.HEALTHY
                            health.cooldown_until = 0.0
                            health.consecutive_failures = 0
                            print(f"[Router] Background Recovery: {name.upper()} is healthy again!")
                        else:
                            # Still failing, extend cooldown using adaptive logic via record_failure
                            print(f"[Router] Background Recovery: {name.upper()} ping failed, extending cooldown.")
                            self.health.record_failure(name, "background_ping", Exception("Ping failed"))
                    except Exception as e:
                        print(f"[Router] Background Recovery: {name.upper()} ping error: {e}")
                        self.health.record_failure(name, "background_ping", e)

    def is_failing(self) -> bool:
        if not _has_internet():
            return True
        for name, provider in self.providers.items():
            if name == "ollama": continue
            health = self.health.get_health(name)
            if health and health.is_available():
                return False
        return True

    def _get_local_context_summary(self) -> str:
        if hasattr(self, 'conversation_state'):
            state = self.conversation_state.get_context()
            task = state.get("current_task")
            topic = state.get("current_topic")
            issues = state.get("unresolved_issues", [])
            decisions = state.get("recent_decisions", [])
            
            parts = []
            if task or topic:
                desc = task if task else topic
                parts.append(f"We were working on {desc}")
            
            if decisions:
                decs = [d.replace("Fixed: ", "") for d in decisions if d]
                if decs:
                    parts.append(f"mainly focusing on {' and '.join(decs[:2])}")
            
            if issues:
                parts.append(f"specifically looking at the {' and '.join(issues[:2])} issue")
                
            if parts:
                return ", ".join(parts) + "."
        
        return "I don't have enough recent context to determine that."

    def _get_failure_message(self, prompt: str = "") -> str:
        prompt_clean = "".join(c for c in prompt.lower() if c.isalnum() or c.isspace()).strip()
        
        # 1. Conversational acknowledgments
        if prompt_clean in ["ok", "okay", "got it", "alright", "cool", "understood", "fine"]:
            return "👍"
            
        # 2. Return greetings
        if prompt_clean in ["im back", "back", "hello again", "i returned", "im here", "hello", "hi", "are you back", "are you working"]:
            return "Welcome back 😄 (Cloud providers are still unavailable though 🔌)"
            
        # 3. Explanations for why it's failing
        if "why" in prompt_clean and ("answer" in prompt_clean or "fail" in prompt_clean or "work" in prompt_clean):
            return "Because my AI providers aren't responding right now. I'm still here though."
            
        if "what happened" in prompt_clean or "what is wrong" in prompt_clean:
            return "The cloud providers are timing out right now. I can still handle local tasks while they recover."
            
        if prompt_clean in ["what were we doing", "what was i doing", "where were we", "continue", "remind me what we were doing"]:
            return self._get_local_context_summary()
        
        # Look at the end of the prompt for the actual user message
        if prompt:
            prompt_lower = prompt.lower()
            if "why" in prompt_lower.split()[-10:]:
                if self.force_local_mode:
                    return "Because the local models failed to respond or timed out, and cloud fallback is disabled in Local Mode."
                return "Because my connection to the AI provider failed. All backup servers also timed out."
                
        if self.force_local_mode:
            return "Local inference engines are unavailable. (Cloud fallback is disabled in Local Mode)"
            
        failures = [
            "I'm sorry, but all my AI providers are currently unavailable. Please check your internet connection or try again later.",
            "I couldn't reach any of my language models (Groq, Gemini, or Ollama).",
            "Network timeout. All AI providers failed to respond."
        ]
        import random
        return random.choice(failures)

    def _notify(self, text: str, run_id: str = None):
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:
                pass
        
        # Emit to Presence Event Bus
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            bus = PresenceEventBus()
            bus.emit(PresenceEvent(
                type="status_thinking",
                source="router",
                priority=3,  # Low — just status text
                data={"text": text, "provider": text.replace("Thinking (", "").rstrip(")...") if "Thinking" in text else ""},
            ))
        except Exception:
            pass

    def _notify_event(self, event_data: dict):
        if self.on_progress:
            try:
                self.on_progress(event_data)
            except Exception:
                pass
        
        # Emit to Presence Event Bus
        try:
            from brain.presence.event_bus import PresenceEventBus, PresenceEvent
            bus = PresenceEventBus()
            
            task_event = event_data.get("event", "")
            if task_event in ("task_completed", "task_failed", "task_cancelled"):
                priority = 1  # High — completion events
            else:
                priority = 2  # Normal — progress updates
            
            bus.emit(PresenceEvent(
                type="task_progress",
                source="orchestrator",
                priority=priority,
                data=event_data,
                coalesce_key=f"task_progress_{event_data.get('run_id', '')}" if priority == 2 else "",
            ))
        except Exception:
            pass

    def _classify(self, task: str, prompt: str, has_tools: bool) -> str:
        if not _has_internet():
            return "OFFLINE"
            
        if has_tools:
            return "TOOL_USE"
            
        task = task.lower()
        
        if "code" in task or "coding" in task:
            return "CODING"
            
        if "reason" in task or "plan" in task or "complex" in task:
            return "REASONING"
            
        cloud_tasks = {"vision", "image", "ocr", "web", "search"}
        if any(t in task for t in cloud_tasks):
            return "RESEARCH"
            
        if "fast" in task:
            return "FAST_RESPONSE"
            
        return "SIMPLE_CHAT"

    def _deterministic_route(self, prompt: str):
        """Pre-router for instant local-first execution of predictable intents."""
        import re
        import threading
        
        p = prompt.lower().strip()
            
        p = p.lower().strip()
        
        # Remove punctuation for easier matching
        p_clean = re.sub(r'[^\w\s]', '', p)
        
        # 0.5 Fast Math
        math_match = re.match(r"^([\d\s\+\-\*\/\(\)\.]+)$", p)
        if math_match:
            try:
                # safe eval
                expr = math_match.group(1).strip()
                if expr and any(c.isdigit() for c in expr):
                    result = str(eval(expr, {"__builtins__": None}, {}))
                    return result, ["fast_math"]
            except Exception:
                pass
        
        
        # 0. Greetings
        greetings = ["hi", "hello", "hey", "hey echo", "yo", "good morning", "good afternoon", "good evening", "sup", "whats up", "good night"]
        if p_clean in greetings:
            import random
            replies = ["Hey 😄 What's up?", "Yo! What's up?", "Hey, I'm here.", "What's up?", "Hey buddy 👋"]
            response = random.choice(replies)
            if self.orchestrator and self.orchestrator.has_active_run():
                response = f"I'm still working on that task. {response}"
            return response, ["casual_chat"]
        
        if "thank" in p_clean and len(p_clean.split()) < 4:
            import random
            replies = ["You're welcome!", "No problem!", "Anytime!"]
            return random.choice(replies), ["casual_chat"]
        
        # 1. System state queries
        battery_keywords = ["battery", "how much battery", "is my laptop charging", "is it charging", "what is my battery", "whats my battery"]
        if p_clean in battery_keywords or "battery" in p_clean:
            return self.tool_executor.execute("get_live_system_state", {}), ["get_live_system_state"]
            
        ram_keywords = ["ram", "how much ram", "memory usage", "how much memory", "what is my ram", "whats my ram"]
        if p_clean in ram_keywords or "ram" in p_clean.split():
            return self.tool_executor.execute("get_live_system_state", {}), ["get_live_system_state"]
            
        cpu_keywords = ["cpu usage", "is my cpu high", "cpu", "whats my cpu", "what is my cpu"]
        if p_clean in cpu_keywords:
            return self.tool_executor.execute("get_hardware_profile", {}), ["get_hardware_profile"]
            
        # 2. Local memory queries (must bypass screen context)
        memory_queries = [
            "what were we doing", "what was i doing", "where were we", 
            "continue", "remind me what we were doing", 
            "what were we working on", "what were we working on?",
            "whats my current task", "what's my current task", "what is my current task",
            "where did we stop", "what did we just do"
        ]
        if p_clean in memory_queries:
            return self._get_local_context_summary(), ["local_memory"]
            
        # 3. Restart commands
        restart_keywords = ["restart echo", "restart yourself", "reboot echo", "restart the assistant"]
        if p_clean in restart_keywords or p_clean.startswith("restart echo"):
            def _do_restart():
                time.sleep(1.0) # Let the "Restarting Echo..." message reach the UI
                from execution.lifecycle import LifecycleManager
                lm = LifecycleManager(self.orchestrator)
                result = lm.restart_echo()
                if result:
                    # If it returns a string, it failed. Push a toast.
                    try:
                        from interfaces.notifications import notification_manager
                        notification_manager.notify_response_completed(
                            message="Restart Failed",
                            result=result,
                            is_focused=False
                        )
                    except Exception:
                        pass
            
            threading.Thread(target=_do_restart, daemon=True).start()
            return "🔄 Restarting Echo...", ["restart_echo"]
            
        # 3. Deterministic Selection
        selection_match = re.match(r"^(1|2|3|4|5|6|7|8|9|first|second|third|number [1-9])$", p_clean)
        if selection_match and self.memory and hasattr(self.memory.conversation, 'pending_selection') and self.memory.conversation.pending_selection:
            # We bypass LLM and resolve the selection
            sel = p_clean.replace("number ", "").replace("first", "1").replace("second", "2").replace("third", "3")
            try:
                idx = int(sel) - 1
                if 0 <= idx < len(self.memory.conversation.pending_selection):
                    target = self.memory.conversation.pending_selection[idx]
                    self.memory.conversation.pending_selection = None
                    import os
                    os.startfile(target)
                    return f"Opened {target}", ["open_selection"]
            except Exception:
                pass

        # 4. Application / Object launching (Tiered resolution)
        open_in_match = re.match(r"^open\s+(.*?)\s+in\s+(.+)$", p)
        if open_in_match:
            obj = open_in_match.group(1).strip()
            app = open_in_match.group(2).strip()
            return self.tool_executor.execute("open_folder_in_app", {"folder_path": obj, "app_name": app}), ["open_folder_in_app"]
            
        open_match = re.match(r"^open\s+(.+)$", p_clean)
        if open_match:
            target = open_match.group(1).strip()
            if " and " not in target:
                from execution.applications import discover_application
                import os
                
                # A. Known application
                if discover_application(target):
                    return self.tool_executor.execute("open_application", {"app_name": target}), ["open_application"]
                    
                # B. Known Windows folder
                special_folders = {
                    "downloads": os.path.join(os.path.expanduser("~"), "Downloads"),
                    "documents": os.path.join(os.path.expanduser("~"), "Documents"),
                    "desktop": os.path.join(os.path.expanduser("~"), "Desktop")
                }
                if target in special_folders:
                    os.startfile(special_folders[target])
                    return f"Opened {target.capitalize()}.", ["open_folder"]
                    
                # C. Existing path (File or Folder)
                if os.path.exists(target):
                    os.startfile(target)
                    return f"Opened {target}.", ["open_path"]
                    
                # D. If it doesn't match deterministically, we let the LLM handle it
                pass

        # 5. File Search (Find [File])
        find_match = re.match(r"^(find|search for)\s+(.+)$", p_clean)
        if find_match:
            query = find_match.group(2).strip()
            if " and " not in query:
                return self.tool_executor.execute("search_local_files", {"query": query}), ["search_local_files"]

        # 6. Hardware Profile Queries
        hw_keywords = ["what is my cpu", "whats my processor", "what gpu", "do i have an npu", "windows version", "my computer specs"]
        if any(p_clean == kw for kw in hw_keywords) or (len(p_clean.split()) <= 2 and p_clean in ["cpu", "gpu", "npu"]):
            return self.tool_executor.execute("get_hardware_profile", {}), ["get_hardware_profile"]
            
        # 7. Provider commands
        local_keywords = ["switch to local mode", "use local ai", "go offline", "enable local mode", "offline mode"]
        if p_clean in local_keywords:
            self.force_local_mode = True
            self.override_provider = None
            return "Switched to Local/Offline Mode. Cloud providers are now disabled.", []
            
        normal_keywords = ["switch to normal mode", "use cloud ai", "go online", "enable normal mode", "disable local mode", "switch back to normal mode"]
        if p_clean in normal_keywords:
            self.force_local_mode = False
            self.override_provider = None
            return "Switched to Normal Mode. Cloud providers are now available.", []
            
        if p_clean in ["go back to automatic", "go back to auto", "let echo choose", "choose the best ai"]:
            self.override_provider = None
            self.force_local_mode = False
            return "Switched back to automatic routing.", []
            
        provider_match = re.match(r"^(?:use|switch to|try)\s+(groq|nvidia|gemini|ollama|local_qwen|auto|local model|local ai)$", p_clean)
        if provider_match:
            provider = provider_match.group(1).strip()
            if provider in ["local model", "local ai"]:
                provider = "ollama"
            elif provider == "auto":
                self.override_provider = None
                self.force_local_mode = False
                return "Switched back to automatic routing.", []
            
            self.override_provider = provider
            return f"Switched to {provider.capitalize()}.", []
            
        if p_clean in ["which ai are you using", "what model is this", "what ai is this", "current ai"]:
            mode_text = "Local/Offline Mode" if self.force_local_mode else "Normal Mode"
            if self.override_provider:
                return f"I'm currently locked to {self.override_provider.capitalize()} ({mode_text}).", []
            else:
                last_used = self.last_used_provider or "none"
                return f"I'm using automatic routing ({mode_text}). The last used provider was {last_used.capitalize()}.", []
            
        return None

    def _get_provider_chain(self, classification: str, requires_tools: bool) -> list:
        # If user forced a provider, put it first (or only).
        if self.override_provider and self.override_provider in self.providers:
            return [(self.override_provider, self.providers[self.override_provider])]
            
        if classification == "OFFLINE" or self.force_local_mode:
            offline_chain = []
            if "local_qwen" in self.providers and self.providers["local_qwen"].is_healthy():
                offline_chain.append(("local_qwen", self.providers["local_qwen"]))
            if not self.ollama.is_offline:
                offline_chain.append(("ollama", self.ollama))
            return offline_chain
            
        # Filter available providers
        available = []
        for name, provider in self.providers.items():
            health = self.health.get_health(name)
            if health and not health.is_available():
                continue
            if requires_tools and not provider.CAPABILITIES.get("tools"):
                continue
            available.append((name, provider))
            
        # Sort based on adaptive scoring
        def get_score(p_tuple):
            name, provider = p_tuple
            health = self.health.get_health(name)
            
            capability_score = 0.0
            health_score = 50.0 - (health.consecutive_failures * 5.0)
            reliability_score = 0.0
            latency_score = 0.0
            
            # --- NORMAL MODE SCORING ---
            # In normal online mode, prefer the healthiest/fastest cloud provider.
            # Local providers are available as fallbacks but not prioritized.
            
            # Base capability scores: cloud providers are faster and more capable
            if name == "groq":
                capability_score += 200.0  # Fastest cloud provider
            elif name == "gemini":
                capability_score += 180.0  # Strong all-around
            elif name == "nvidia":
                capability_score += 160.0  # Good cloud option
            elif name == "local_qwen":
                capability_score += 80.0   # Local fallback
            elif name == "ollama":
                capability_score += 70.0   # Local fallback
            
            # Task-specific bonuses for complex tasks (cloud excels)
            if classification in ("RESEARCH",):
                if name == "gemini":
                    capability_score += 300.0  # Gemini is best for research
                elif name in ("groq", "nvidia"):
                    capability_score += 200.0
                    
            if classification in ("REASONING", "CODING"):
                if name in ("groq", "nvidia", "gemini"):
                    capability_score += 250.0  # Cloud is much better at complex reasoning
                
            if classification in ("SIMPLE_CHAT", "FAST_RESPONSE"):
                # For simple tasks, speed is king
                if name == "groq": capability_score += 50.0
                elif name == "nvidia": capability_score += 30.0
                elif name == "gemini": capability_score += 20.0
                
            # Historical reliability and latency
            if classification in health.stats:
                stats = health.stats[classification]
                reliability_score += (stats.ewma_success_rate * 20.0)
                if stats.p95_latency > 0:
                    # Do NOT penalize local models for latency (latency != intelligence)
                    if name not in ("local_qwen", "ollama"):
                        latency_score -= (stats.p95_latency * 5.0)
            
            provider_score = capability_score + health_score + reliability_score + latency_score
            return provider_score
            
        available.sort(key=get_score, reverse=True)
        return available

    def generate(self, task: str, prompt: str):
        classification = self._classify(task, prompt, has_tools=False)
        chain = self._get_provider_chain(classification, requires_tools=False)
        
        mode_str = "LOCAL_ONLY" if self.force_local_mode or classification == "OFFLINE" else "NORMAL"
        print(f"[Router] Task: {classification} | Mode: {mode_str}")
        if not chain:
            return self._get_failure_message(prompt)
            
        for name, provider in chain:
            health = self.health.get_health(name)
            
            # Calculate dynamic timeout based on P95 latency
            p95 = 0.0
            if classification in health.stats:
                p95 = health.stats[classification].p95_latency
            
            hard_cap = 15.0 if classification in ("CODING", "REASONING", "RESEARCH") else 10.0
            dynamic_timeout = max(10.0, min(hard_cap, p95 * 1.5 + 1.0))
            
            print(f"[Router] Selected: {name.upper()} | Health: {health.state.name} | Timeout: {dynamic_timeout:.1f}s")
            self._notify(f"Thinking ({name.capitalize()})...")
            
            start = time.perf_counter()
            try:
                result = provider.generate(prompt, timeout=dynamic_timeout)
                elapsed = time.perf_counter() - start
                
                print(f"[Router] Result: SUCCESS | Latency: {elapsed:.2f}s")
                self.health.record_success(name, classification, elapsed)
                self.last_used_provider = name
                self.consecutive_failures = 0
                self._fallback_idx = 0
                return result
            except Exception as e:
                err_str = str(e)
                from config.settings import NVIDIA_API_KEY
                if NVIDIA_API_KEY:
                    err_str = err_str.replace(NVIDIA_API_KEY, "***")
                    
                print(f"[Router] {name.upper()} failed: {err_str}")
                self.health.record_failure(name, classification, err_str)
                
                health_state = self.health.get_health(name).state.name
                cooldown = self.health.get_health(name).cooldown_until - time.time()
                print(f"[Router] Result: {health_state} | Cooldown: {cooldown:.1f}s")
                _log_timing(f"{name.upper()} failed ({err_str})")
                
                if len(chain) > 1 and name != chain[-1][0]:
                    print(f"[Router] Fallback -> next provider")
                    if name == "ollama":
                        print(f"[Router] LOCAL_ESCALATION: Escaping to cloud providers due to local failure/timeout.")
                    
        self.consecutive_failures += 1
        return self._get_failure_message(prompt)

    def generate_with_tools(self, prompt: str, tools: list, is_planning: bool = False):
        classification = self._classify("", prompt, has_tools=bool(tools))
        chain = self._get_provider_chain(classification, requires_tools=bool(tools))
        
        mode_str = "LOCAL_ONLY" if self.force_local_mode or classification == "OFFLINE" else "NORMAL"
        print(f"[Router] Tool Task: {classification} | Mode: {mode_str}")
        if not chain:
            return self._get_failure_message(prompt), []
            
        for name, provider in chain:
            health = self.health.get_health(name)
            
            p95 = 0.0
            if classification in health.stats:
                p95 = health.stats[classification].p95_latency
            
            hard_cap = 20.0 if classification in ("CODING", "REASONING", "RESEARCH") else 15.0
            dynamic_timeout = max(10.0, min(hard_cap, p95 * 1.5 + 1.5))
            
            print(f"[Router] Selected: {name.upper()} | Health: {health.state.name} | Timeout: {dynamic_timeout:.1f}s")
            self._notify(f"Thinking ({name.capitalize()})...")
            
            start = time.perf_counter()
            
            try:
                if name in ("groq", "nvidia"):
                    # Only include schemas for tools that are present in the requested `tools` list
                    requested_names = {t.__name__ for t in tools}
                    current_tools = [s for s in CANONICAL_TOOL_SCHEMAS if s["function"]["name"] in requested_names]
                else:
                    current_tools = tools
                
                result = provider.chat_with_tools(
                    prompt,
                    current_tools,
                    self.tool_executor,
                    timeout=dynamic_timeout
                )
                
                elapsed = time.perf_counter() - start
                print(f"[Router] Result: SUCCESS | Latency: {elapsed:.2f}s")
                self.health.record_success(name, classification, elapsed)
                self.last_used_provider = name
                self.consecutive_failures = 0
                self._fallback_idx = 0
                _log_timing(f"{name.upper()} answered in {elapsed:.1f}s")
                
                return result
                
            except Exception as e:
                err_str = str(e)
                from config.settings import NVIDIA_API_KEY
                if NVIDIA_API_KEY:
                    err_str = err_str.replace(NVIDIA_API_KEY, "***")
                    
                print(f"[Router] {name.upper()} failed: {err_str}")
                self.health.record_failure(name, classification, err_str)
                
                health_state = self.health.get_health(name).state.name
                cooldown = self.health.get_health(name).cooldown_until - time.time()
                print(f"[Router] Result: {health_state} | Cooldown: {cooldown:.1f}s")
                _log_timing(f"{name.upper()} failed after {time.perf_counter()-start:.1f}s ({err_str})")
                
                if len(chain) > 1 and name != chain[-1][0]:
                    print(f"[Router] Fallback -> next provider")
                    if name == "ollama":
                        print(f"[Router] LOCAL_ESCALATION: Escaping to cloud providers due to local failure/timeout.")

        self.consecutive_failures += 1
        return (
            self._get_failure_message(prompt),
            [],
        )