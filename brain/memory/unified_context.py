"""Single unified context & prompt builder ("One Brain, Many Voices")."""

from datetime import datetime
import re
from typing import Any, Dict, List, Optional


_PUBLIC_STYLE_PREF_KEYS = frozenset({
    "response_length",
    "response_tone",
    "topics_of_interest",
    "old_task_references",
    "task_completion_chat",
})

_TEMPORAL_RECALL_RE = re.compile(
    r"\b(?:yesterday|earlier(?:\s+today)?|last\s+time|previously|"
    r"what\s+were\s+we\s+talking\s+about|what\s+did\s+we\s+(?:discuss|talk\s+about)|"
    r"where\s+did\s+we\s+leave\s+off|remind\s+me\s+what\s+we)\b",
    re.IGNORECASE,
)
_FOLLOWUP_EXPANSION_RE = re.compile(
    r"\b(?:it|that|this|they|them|those|these|more|why|continue|resume|back\s+to|what\s+about|how\s+about)\b",
    re.IGNORECASE,
)
_GREETING_EXACT = frozenset({
    "hi", "hello", "hey", "yo", "hello echo", "hey echo", "hi echo",
    "good morning", "good afternoon", "good evening",
})


class UnifiedMemoryContextBuilder:
    """
    Assembles the identical, model-agnostic memory and persona context for every
    Echo inference call regardless of which local or cloud model serves the turn.
    """

    OFFLINE_RECENT_TURNS = 6
    ONLINE_RECENT_TURNS = 10
    ONLINE_MESSAGE_TURNS = 12
    OFFLINE_CAPS = (160, 200)
    ONLINE_CAPS = (400, 650)
    ZERO_EMPTY_PROMISES_RULE = (
        "Only offer follow-up actions you can genuinely execute with your local/browser tools; "
        "never ask filler follow-up questions on simple facts, and always ground follow-ups in recent turns and real tool outputs."
    )

    def __init__(self, memory=None, conversation_state=None, personality=None, ai_router=None):
        self.memory = memory
        self.conversation_state = conversation_state
        self.personality = personality
        self.ai = ai_router

    @classmethod
    def is_temporal_recall_query(cls, user_message: str) -> bool:
        return bool(_TEMPORAL_RECALL_RE.search(str(user_message or "")))

    @staticmethod
    def is_identity_question(user_message: str) -> bool:
        text = " ".join(str(user_message or "").lower().strip().rstrip(".!?").split())
        text = re.sub(r"^(?:hey|hi|hello)(?:\s+echo)?(?:\s*[,:-]+\s*|\s+)", "", text)
        return bool(
            re.match(
                r"^(?:who are you|who r u|what are you|who is echo|tell me about yourself|introduce yourself|what can you do|"
                r"are you (?:groq|gemini|qwen|cerebras|ollama|phi4|gpt|chatgpt|claude|an?\s+ai(?:\s+language\s+model)?|a\s+bot)|"
                r"(?:what|which)\s+(?:models?|llms?)\s+(?:do\s+you\s+use|are\s+you(?:\s+using)?)|"
                r"what\s+model\s+are\s+you|"
                r"who (?:created|made|built|developed|programmed|designed|owns) (?:you|echo)|"
                r"who (?:do you belong|are you owned) to|"
                r"who(?:'s|s| is) your (?:creator|maker|developer|author|owner|boss))\b",
                text,
            )
        )

    @staticmethod
    def is_live_system_or_math_question(user_message: str) -> bool:
        q = str(user_message or "").lower()
        if re.search(r"\d", q) and re.search(r"[+\-*/%^=]", q):
            return True
        return bool(
            re.search(
                r"\b(?:battery|ram|memory|cpu|gpu|specs?|specifications?|storage|disk|drive|"
                r"process(?:es)?|apps?|running right now)\b",
                q,
            )
        )

    @staticmethod
    def is_detailed_request(text: str) -> bool:
        t = str(text or "").lower()
        keywords = (
            "in detail", "detailed", "step by step", "elaborate",
            "explain thoroughly", "comprehensive", "deep dive", "in-depth",
            "full explanation", "walk me through", "long answer", "thoroughly",
        )
        return any(kw in t for kw in keywords)

    def _is_confirmed_online(self) -> bool:
        ai = self.ai
        if ai is None:
            return False
        if getattr(ai, "force_local_mode", False) is False and getattr(ai, "online_provider_available", "UNSET") is None:
            ensure_fn = getattr(ai, "_ensure_network_sampled", None)
            if callable(ensure_fn):
                ensure_fn()
        return getattr(ai, "force_local_mode", False) is False and getattr(ai, "online_provider_available", None) is True

    def expand_search_query(self, user_message: str, recent_chat: List[Dict[str, Any]]) -> str:
        msg = str(user_message or "").strip()
        if not msg:
            return msg

        words = msg.split()
        needs_expansion = len(words) <= 7 or bool(_FOLLOWUP_EXPANSION_RE.search(msg))
        if not needs_expansion:
            return msg

        cs = self.conversation_state
        if cs is not None:
            expand_fn = getattr(cs, "expand_query", None)
            if callable(expand_fn):
                try:
                    expanded = expand_fn(msg)
                    if isinstance(expanded, str) and expanded and expanded != msg:
                        return expanded
                except Exception:
                    pass

        extras: List[str] = []
        state = getattr(cs, "state", None) if cs else None
        if isinstance(state, dict):
            for key in ("current_topic", "previous_topic"):
                val = str(state.get(key) or "").strip()
                if val and val.lower() not in msg.lower():
                    extras.append(val)
                    break

        if not extras and isinstance(recent_chat, list) and recent_chat:
            last_user = str(recent_chat[-1].get("user", "") or "").strip()
            if last_user and last_user.lower() != msg.lower():
                extras.append(last_user[:120])

        return f"{msg} {' '.join(extras)}".strip() if extras else msg

    def format_active_topics(self) -> Dict[str, str]:
        """Return compact active thread & multi-topic stack sections."""
        cs = self.conversation_state
        state = getattr(cs, "state", None) if cs else None
        if not isinstance(state, dict):
            return {"thread": "", "stack": ""}

        thread_lines: List[str] = []
        current_topic = str(state.get("current_topic") or "").strip()
        previous_topic = str(state.get("previous_topic") or "").strip()
        decisions = [str(x).strip() for x in (state.get("recent_decisions") or []) if str(x).strip()]
        issues = [str(x).strip() for x in (state.get("unresolved_issues") or []) if str(x).strip()]

        if current_topic:
            thread_lines.append(f"Current topic: {current_topic}")
        if previous_topic and previous_topic.lower() != current_topic.lower():
            thread_lines.append(f"Previous topic: {previous_topic}")
        if decisions:
            thread_lines.append(f"Recent decisions: {'; '.join(decisions[-2:])}")
        if issues:
            thread_lines.append(f"Unresolved issues: {'; '.join(issues[-2:])}")

        stack_lines: List[str] = []
        raw_stack = state.get("topic_stack")
        if isinstance(raw_stack, list):
            for idx, entry in enumerate(raw_stack[:5], 1):
                if not isinstance(entry, dict):
                    continue
                t_name = str(entry.get("topic") or "").strip()
                if not t_name:
                    continue
                ctx = str(entry.get("context") or "").strip()
                status_tag = "active" if idx == 1 else "paused"
                if ctx:
                    stack_lines.append(f"{idx}. [{status_tag}] {t_name}: {ctx[:110]}")
                else:
                    stack_lines.append(f"{idx}. [{status_tag}] {t_name}")

        return {
            "thread": "\n".join(thread_lines),
            "stack": "\n".join(stack_lines),
        }

    def format_profile_and_summary(self, query: str, *, include_sensitive_personal: bool) -> Dict[str, str]:
        """Collect synthesized summary + explicit preferences with cloud/local privacy filtering."""
        profile_mem = getattr(self.memory, "profile", None) if self.memory else None
        if not profile_mem:
            return {"about_user": "", "preferences": ""}

        about_user = ""
        if include_sensitive_personal:
            get_summary = getattr(profile_mem, "get_memory_summary", None)
            if callable(get_summary):
                try:
                    raw_summary = get_summary()
                    about_user = raw_summary.strip() if isinstance(raw_summary, str) else ""
                except Exception:
                    about_user = ""

        lines: List[str] = []
        seen_keys = set()
        query_tokens = {
            tok for tok in re.findall(r"[a-z0-9_]+", str(query or "").lower())
            if len(tok) >= 3 and tok not in {"what", "are", "was", "the", "for", "and", "you", "your", "have", "about"}
        }
        matched_pref_keys: List[str] = []

        try:
            prefs = profile_mem.preferences()
            if isinstance(prefs, list):
                for item in prefs:
                    if not isinstance(item, dict):
                        continue
                    key = str(item.get("key", "")).strip()
                    val = item.get("value")
                    source = item.get("source", "explicit")
                    if not key or val in (None, "") or source not in (None, "explicit", "inferred"):
                        continue
                    if not include_sensitive_personal and key not in _PUBLIC_STYLE_PREF_KEYS:
                        continue
                    lines.append(f"- {key}: {val}")
                    seen_keys.add(key)
                    if query_tokens:
                        key_tokens = {
                            tok for tok in re.findall(r"[a-z0-9]+", key.lower())
                            if len(tok) >= 3 and tok not in {"favorite", "user"}
                        } or {tok for tok in re.findall(r"[a-z0-9]+", key.lower()) if len(tok) >= 3}
                        if key_tokens & query_tokens:
                            matched_pref_keys.append(key)
        except Exception:
            pass

        if matched_pref_keys:
            touch_fn = getattr(profile_mem, "touch_preferences", None)
            if callable(touch_fn):
                try:
                    touch_fn(matched_pref_keys)
                except Exception:
                    pass

        if include_sensitive_personal:
            try:
                data = profile_mem.load()
                if isinstance(data, dict):
                    for key, val in data.items():
                        if key in ("_meta", "preferences") or key in seen_keys:
                            continue
                        if isinstance(val, (str, int, float, bool)) and str(val).strip():
                            lines.append(f"- {key}: {val}")
                            seen_keys.add(key)
            except Exception:
                pass

        return {
            "about_user": about_user,
            "preferences": "\n".join(lines),
        }

    def collect_recent_exchanges(
        self,
        user_message: str,
        *,
        is_online: bool,
        is_temporal_recall: bool,
        max_online_turns: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Pull shared ConversationMemory window across all providers."""
        online_limit = max_online_turns if max_online_turns is not None else self.ONLINE_RECENT_TURNS
        max_recent = online_limit if is_online else self.OFFLINE_RECENT_TURNS
        conv_mem = getattr(self.memory, "conversation", None) if self.memory else None
        if not conv_mem:
            return []
        try:
            exchanges = conv_mem.load()
        except Exception:
            return []
        if not isinstance(exchanges, list) or not exchanges:
            return []

        allowed = {
            "CASUAL_CONVERSATION", "EMOTIONAL_EXPRESSION", "REQUEST_FOR_ADVICE",
            "GREETING", "FAST_CONVERSATION", "GENERAL_QUESTION", "CLARIFICATION",
            "TASK_CONTINUATION", "CONVERSATIONAL", "INDEPENDENT_REQUEST", "MEMORY_REFERENCE",
        }
        if not is_temporal_recall:
            allowed.add("DETERMINISTIC")

        current_session = exchanges[-1].get("session_id")
        session_exchanges: List[Dict[str, Any]] = []
        for item in exchanges[-40:]:
            if not isinstance(item, dict):
                continue
            if current_session and item.get("session_id") != current_session:
                continue
            intent_val = str(item.get("intent", ""))
            if not intent_val or intent_val in allowed:
                session_exchanges.append(item)

        if current_session and len(session_exchanges) < 2:
            now_dt = datetime.now()
            prior_recent: List[Dict[str, Any]] = []
            for item in exchanges[-40:]:
                if not isinstance(item, dict) or item.get("session_id") == current_session:
                    continue
                intent_val = str(item.get("intent", ""))
                if intent_val and intent_val not in allowed:
                    continue
                ts_raw = str(item.get("time") or "").strip()
                if not ts_raw:
                    continue
                try:
                    item_dt = datetime.fromisoformat(ts_raw)
                    if item_dt.tzinfo is not None:
                        item_dt = item_dt.astimezone().replace(tzinfo=None)
                    if 0 <= (now_dt - item_dt).total_seconds() <= 48 * 3600:
                        prior_recent.append(item)
                except ValueError:
                    continue
            return (prior_recent[-3:] + session_exchanges)[-max_recent:]

        return session_exchanges[-max_recent:]

    def retrieve_relevant_memories(
        self,
        user_message: str,
        recent_chat: List[Dict[str, Any]],
        *,
        is_online: bool,
        is_temporal_recall: bool,
        active_project: Optional[str] = None,
    ) -> List[str]:
        retrieved_history: List[str] = []
        kb = getattr(self.memory, "knowledge", None) if self.memory else None
        if not kb:
            return retrieved_history

        search_fn = getattr(kb, "search_conversations", None)
        search_query = self.expand_search_query(user_message, recent_chat)
        recent_user_texts = {str(item.get("user", "")).strip().lower() for item in recent_chat}

        if callable(search_fn):
            try:
                kb_results = search_fn(
                    search_query,
                    limit=4 if is_online else 3,
                    active_project=active_project,
                )
                if isinstance(kb_results, list):
                    for res in kb_results:
                        if not isinstance(res, dict):
                            continue
                        u_msg = str(res.get("user_msg", "")).strip()
                        if u_msg and u_msg.lower() in recent_user_texts:
                            continue
                        conf = str(res.get("confidence", "low")).lower()
                        score = float(res.get("score", 0.0))
                        if conf in ("high", "medium") or score >= 0.30:
                            if res.get("type") == "summary":
                                retrieved_history.append(f"Summary: {str(res.get('summary_text', ''))[:220]}")
                            else:
                                retrieved_history.append(
                                    f"User: {u_msg[:180]}\nEcho: {str(res.get('ai_reply', ''))[:220]}"
                                )
            except Exception:
                retrieved_history = []

        if is_temporal_recall and callable(getattr(kb, "recent_summaries", None)):
            try:
                existing_lower = "\n".join(retrieved_history).lower()
                summaries = kb.recent_summaries(limit=3)
                if isinstance(summaries, list):
                    for item in summaries:
                        if not isinstance(item, dict):
                            continue
                        stext = str(item.get("summary_text", "")).strip()
                        if stext and stext[:80].lower() not in existing_lower:
                            ts_label = str(item.get("timestamp", "") or "")[:10]
                            prefix = f"Summary ({ts_label}): " if ts_label else "Summary: "
                            retrieved_history.append(f"{prefix}{stext[:220]}")
            except Exception:
                pass

        if is_temporal_recall and callable(getattr(kb, "recent_substantive_exchanges", None)):
            try:
                existing_lower = "\n".join(retrieved_history).lower()
                sub_rows = kb.recent_substantive_exchanges(limit=3, min_importance=0.45)
                if isinstance(sub_rows, list):
                    for item in sub_rows:
                        if not isinstance(item, dict):
                            continue
                        u_msg = str(item.get("user_msg", "")).strip()
                        if not u_msg or u_msg.lower() in recent_user_texts or u_msg[:60].lower() in existing_lower:
                            continue
                        retrieved_history.append(
                            f"User: {u_msg[:180]}\nEcho: {str(item.get('ai_reply', ''))[:220]}"
                        )
            except Exception:
                pass

        return retrieved_history

    def _format_recent_tool_list_context(self, *, is_online: bool) -> str:
        """Provide recent structured list items so analytical follow-ups never need to rescan disk."""
        conv = getattr(self.memory, "conversation", None) if self.memory else None
        if not conv or not hasattr(conv, "latest_tool_result"):
            return ""
        try:
            latest = conv.latest_tool_result(list_result=True) or conv.latest_tool_result(list_result=None)
        except Exception:
            return ""
        if not isinstance(latest, dict):
            return ""
        snap = latest.get("result") or {}
        if not isinstance(snap, dict) or not snap.get("success", True):
            return ""
        op = str(snap.get("operation") or "")
        entities = snap.get("entities") or []
        if op not in {
            "scan_user_files_by_category", "get_startup_apps", "list_startup_programs",
            "browse_folder", "search_files_anywhere", "analyze_drive_storage", "chrome_list_tabs",
        } or not entities:
            return ""
        max_items = 60 if is_online else 20
        cap_chars = 3500 if is_online else 1200
        lines = []
        for idx, item in enumerate(entities[:max_items], 1):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            meta = item.get("metadata") or {}
            extra_bits = []
            if meta.get("size_bytes"):
                gb = float(meta["size_bytes"]) / (1024 ** 3)
                extra_bits.append(f"{gb:.2f} GB" if gb >= 1.0 else f"{float(meta['size_bytes']) / (1024 ** 2):.1f} MB")
            if meta.get("source"):
                extra_bits.append(str(meta["source"]))
            if item.get("path"):
                extra_bits.append(str(item["path"]))
            suffix = f" ({', '.join(extra_bits)})" if extra_bits else ""
            lines.append(f"{idx}. {name}{suffix}")
        if not lines:
            return ""
        rendered = "\n".join(lines)[:cap_chars]
        return f"=== LATEST TOOL LIST DATA ({op}) ===\n{rendered}"

    def _assemble_context(
        self,
        user_message: str,
        *,
        intent_label: str,
        guidance: str = "",
        is_standalone_greeting: bool = False,
        personal_query: bool = False,
        active_project: Optional[str] = None,
        situational_context: str = "",
        result_context: str = "",
        system_context: str = "",
        recent_events: str = "",
        internal_signals: str = "",
        extra_context: str = "",
        include_tool_rules: bool = False,
        include_promise_rule: bool = False,
        max_online_turns: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Shared context/budget assembly used by both build_prompt() and build_messages()."""
        is_identity = self.is_identity_question(user_message)
        is_temporal = self.is_temporal_recall_query(user_message)
        confirmed_online = self._is_confirmed_online()
        has_attachments = "=== ATTACHMENTS ===" in str(user_message or "")
        will_use_cloud = confirmed_online and (not personal_query) and (not has_attachments)
        is_online_budget = confirmed_online and not has_attachments

        skip_memory_history = (
            is_standalone_greeting
            or is_identity
            or self.is_live_system_or_math_question(user_message)
        )

        include_sensitive_personal = bool(personal_query or not will_use_cloud)
        profile_sections = self.format_profile_and_summary(
            user_message,
            include_sensitive_personal=include_sensitive_personal,
        )

        recent_chat: List[Dict[str, Any]] = []
        retrieved_history: List[str] = []
        if not skip_memory_history:
            recent_chat = self.collect_recent_exchanges(
                user_message,
                is_online=is_online_budget,
                is_temporal_recall=is_temporal,
                max_online_turns=max_online_turns,
            )
            retrieved_history = self.retrieve_relevant_memories(
                user_message,
                recent_chat,
                is_online=is_online_budget,
                is_temporal_recall=is_temporal,
                active_project=active_project,
            )

        topic_sections = {"thread": "", "stack": ""} if skip_memory_history else self.format_active_topics()

        from brain.cognition.personality_engine import PersonalityEngine

        head_parts: List[str] = []
        if guidance:
            if "NOT separate AIs" not in guidance:
                guidance = f"{guidance}\n- {PersonalityEngine.MAIN_AI_IDENTITY_RULE}"
            if "BANNED CLICHES" not in guidance:
                guidance = f"{guidance}\n- {PersonalityEngine.BANNED_BOT_CLICHES_RULE}"
            head_parts.append(f"=== ECHO PERSONALITY ===\n{guidance}")
        else:
            head_parts.append(
                "=== ECHO PERSONALITY ===\n"
                f"{PersonalityEngine.core_voice_guidance()}"
            )

        head_parts.append(
            "=== ECHO REAL CAPABILITIES & PROBLEM-SOLVING ===\n"
            f"{PersonalityEngine.ECHO_SELF_AWARENESS_RULES}"
        )

        if not is_standalone_greeting:
            style_mem = getattr(self.memory, "style", None) if self.memory else None
            format_style = getattr(style_mem, "format_prompt_block", None)
            if callable(format_style):
                try:
                    style_block = str(format_style() or "").strip()
                    if style_block:
                        head_parts.append(style_block)
                except Exception:
                    pass

            playbook_mem = getattr(self.memory, "playbook", None) if self.memory else None
            format_playbook = getattr(playbook_mem, "format_prompt_block", None)
            if callable(format_playbook):
                try:
                    playbook_block = str(format_playbook(query=user_message, max_items=6, for_cloud=will_use_cloud) or "").strip()
                    if playbook_block:
                        head_parts.append(playbook_block)
                except Exception:
                    pass

        if personal_query:
            if not profile_sections["about_user"] and not profile_sections["preferences"] and not retrieved_history:
                head_parts.append(
                    "=== ECHO PERSONAL CONTEXT (LOCAL-ONLY) ===\n"
                    "Handled locally. No personal user facts or preferences are saved yet — answer warmly as Echo "
                    "(e.g., 'I don't know much about you yet — tell me a bit about yourself and I'll remember it!')."
                )
            else:
                head_parts.append("=== ECHO PERSONAL CONTEXT (LOCAL-ONLY) ===\nHandled locally using Echo's saved memory.")

        if profile_sections["about_user"]:
            head_parts.append(f"=== ABOUT THIS USER ===\n{profile_sections['about_user']}")

        if profile_sections["preferences"]:
            head_parts.append(f"=== EXPLICIT USER PREFERENCES ===\n{profile_sections['preferences']}")

        if is_identity:
            owner_name = ""
            identity_desc = ""
            try:
                id_mem = getattr(self.memory, "identity", None) if self.memory else None
                id_data = id_mem.load() if id_mem else None
                if isinstance(id_data, dict):
                    owner_name = str(id_data.get("creator") or "").strip()
                elif id_data is not None:
                    owner_name = str(getattr(id_data, "creator", "") or "").strip()
                    describe_fn = getattr(id_data, "describe_self", None)
                    if callable(describe_fn):
                        identity_desc = str(describe_fn() or "").strip()
            except Exception:
                owner_name = ""
            if not owner_name:
                try:
                    prof_mem = getattr(self.memory, "profile", None) if self.memory else None
                    prof_data = prof_mem.load() if prof_mem else None
                    if isinstance(prof_data, dict):
                        raw_owner = str(prof_data.get("name") or "").strip()
                        owner_name = raw_owner.title() if raw_owner and raw_owner.islower() else raw_owner
                except Exception:
                    owner_name = ""
            if not owner_name:
                owner_name = "Vijay"
            creator_line = (
                f"You were created by {owner_name} and built as his personal AI desktop companion. "
                "Never use generic third-party phrasing like 'the developers behind this companion'. "
            )
            identity_core = identity_desc or (
                "You are Echo, the user's single main offline-first personal AI desktop companion for Windows 11. "
                "Local and cloud language models (Qwen, Ollama, Groq, Cerebras, Gemini) are strictly internal knowledge "
                "and reasoning tools that you use behind the scenes — they are NOT separate AIs."
            )
            head_parts.append(
                "=== ECHO IDENTITY ===\n"
                + identity_core + " "
                + creator_line
                + "You manage local Windows tasks, files, and memory locally with confirmation before sensitive actions. "
                "Answer directly in first person as Echo."
            )

        if topic_sections["thread"]:
            head_parts.append(f"=== ACTIVE CONVERSATION THREAD ===\n{topic_sections['thread']}")
        if topic_sections["stack"]:
            head_parts.append(f"=== ACTIVE TOPICS ===\n{topic_sections['stack']}")

        if situational_context:
            head_parts.append(f"=== SITUATION ===\n{situational_context}")
        if result_context:
            head_parts.append(f"=== RELEVANT PREVIOUS RESULT ===\n{result_context}")
        if system_context:
            head_parts.append(f"=== SYSTEM CONTEXT ===\n{system_context}")
        if recent_events:
            head_parts.append(f"=== RECENT EVENTS ===\n{recent_events}")
        if internal_signals:
            head_parts.append(f"=== INTERNAL SIGNALS ===\n{internal_signals}")

        trust_target = (
            "=== ABOUT THIS USER ===, === EXPLICIT USER PREFERENCES ===, or retrieved memories"
            if profile_sections["about_user"]
            else "=== EXPLICIT USER PREFERENCES === or retrieved memories"
        )
        guidance_lines = [
            "=== RESPONSE GUIDANCE ===",
            "Answer ONLY === USER MESSAGE === directly; resolve pronouns from memory and never repeat prior replies.",
            f"- Trust {trust_target} as real user memory, NEVER claim they were a hallucination.",
            "- NEVER invent, fabricate, or assume facts not in memory; if unknown, honestly state that you don't recall.",
        ]
        if include_promise_rule:
            guidance_lines.append(f"- {self.ZERO_EMPTY_PROMISES_RULE}")
        if include_tool_rules:
            guidance_lines.append(
                "- If a tool's result says it requires confirmation, ask the user to confirm - do NOT say it's already done."
            )

        from config.settings import CONCISE_RESPONSES
        if CONCISE_RESPONSES and not self.is_detailed_request(user_message):
            guidance_lines.append(
                "- Reply in 1-2 short sentences and stop; skip generic follow-up questions or extra emojis."
            )
        elif self.is_detailed_request(user_message):
            guidance_lines.append(
                "- The user requested a detailed explanation. Provide a thorough, comprehensive, step-by-step answer."
            )

        return {
            "head_parts": head_parts,
            "recent_chat": recent_chat,
            "retrieved_history": retrieved_history,
            "guidance_block": "\n".join(guidance_lines),
            "is_online_budget": is_online_budget,
            "intent_label": intent_label,
            "extra_context": str(extra_context or "").strip(),
        }

    def build_prompt(
        self,
        user_message: str,
        *,
        intent_label: str,
        guidance: str = "",
        is_standalone_greeting: bool = False,
        personal_query: bool = False,
        active_project: Optional[str] = None,
        situational_context: str = "",
        result_context: str = "",
        system_context: str = "",
        recent_events: str = "",
        internal_signals: str = "",
        extra_context: str = "",
        include_tool_rules: bool = False,
    ) -> str:
        """Build a unified, model-agnostic prompt containing persona, summary, topics, chat, and recall."""
        ctx = self._assemble_context(
            user_message,
            intent_label=intent_label,
            guidance=guidance,
            is_standalone_greeting=is_standalone_greeting,
            personal_query=personal_query,
            active_project=active_project,
            situational_context=situational_context,
            result_context=result_context,
            system_context=system_context,
            recent_events=recent_events,
            internal_signals=internal_signals,
            extra_context=extra_context,
            include_tool_rules=include_tool_rules,
            include_promise_rule=False,
            max_online_turns=self.ONLINE_RECENT_TURNS,
        )
        parts: List[str] = list(ctx["head_parts"])
        recent_chat = ctx["recent_chat"]
        is_online_budget = ctx["is_online_budget"]
        u_cap, a_cap = self.ONLINE_CAPS if is_online_budget else self.OFFLINE_CAPS

        if recent_chat:
            if is_online_budget:
                rendered_turns = [
                    f"User: {str(item.get('user', ''))[:u_cap]}\nEcho: {str(item.get('assistant', ''))[:a_cap]}"
                    for item in recent_chat
                ]
            else:
                rendered_turns = []
                total_turns = len(recent_chat)
                for idx, item in enumerate(recent_chat):
                    from_end = total_turns - 1 - idx
                    tu_cap, ta_cap = (105, 120) if from_end < 2 else (55, 70)
                    rendered_turns.append(
                        f"User: {str(item.get('user', ''))[:tu_cap]}\nEcho: {str(item.get('assistant', ''))[:ta_cap]}"
                    )
            parts.append("=== RELEVANT RECENT CHAT ===\n" + "\n".join(rendered_turns))

        if ctx["retrieved_history"]:
            parts.append("=== RELEVANT PAST CONVERSATIONS (RETRIEVED) ===\n" + "\n".join(ctx["retrieved_history"]))

        tool_list_ctx = self._format_recent_tool_list_context(is_online=is_online_budget)
        if tool_list_ctx:
            parts.append(tool_list_ctx)

        if ctx["extra_context"]:
            parts.append(ctx["extra_context"])

        parts.append(f"=== USER MESSAGE ===\n{user_message}")
        parts.append(f"=== INTENT ===\n{intent_label}")
        parts.append(ctx["guidance_block"])
        return "\n".join(parts)

    def build_messages(
        self,
        user_message: str,
        *,
        intent_label: str,
        guidance: str = "",
        is_standalone_greeting: bool = False,
        personal_query: bool = False,
        active_project: Optional[str] = None,
        situational_context: str = "",
        result_context: str = "",
        system_context: str = "",
        recent_events: str = "",
        internal_signals: str = "",
        extra_context: str = "",
        include_tool_rules: bool = False,
    ) -> List[Dict[str, str]]:
        """Build structured multi-turn ChatGPT/Gemini-style messages preserving the last Echo turn in full."""
        ctx = self._assemble_context(
            user_message,
            intent_label=intent_label,
            guidance=guidance,
            is_standalone_greeting=is_standalone_greeting,
            personal_query=personal_query,
            active_project=active_project,
            situational_context=situational_context,
            result_context=result_context,
            system_context=system_context,
            recent_events=recent_events,
            internal_signals=internal_signals,
            extra_context=extra_context,
            include_tool_rules=include_tool_rules,
            include_promise_rule=True,
            max_online_turns=self.ONLINE_MESSAGE_TURNS,
        )

        system_parts: List[str] = list(ctx["head_parts"])
        if ctx["retrieved_history"]:
            system_parts.append("=== RELEVANT PAST CONVERSATIONS (RETRIEVED) ===\n" + "\n".join(ctx["retrieved_history"]))
        tool_list_ctx = self._format_recent_tool_list_context(is_online=ctx["is_online_budget"])
        if tool_list_ctx:
            system_parts.append(tool_list_ctx)
        system_parts.append(ctx["guidance_block"])

        messages: List[Dict[str, str]] = [
            {"role": "system", "content": "\n\n".join(system_parts)}
        ]

        recent_chat = ctx["recent_chat"]
        is_online_budget = ctx["is_online_budget"]
        u_cap, a_cap = self.ONLINE_CAPS if is_online_budget else self.OFFLINE_CAPS
        total_turns = len(recent_chat)
        for idx, item in enumerate(recent_chat):
            is_immediately_previous = (idx == total_turns - 1)
            if is_immediately_previous:
                # Never truncate away Echo's immediately preceding offer or tool output
                tu_cap = 500 if is_online_budget else 240
                ta_cap = 2000 if is_online_budget else 800
            elif is_online_budget:
                tu_cap, ta_cap = u_cap, a_cap
            else:
                from_end = total_turns - 1 - idx
                tu_cap, ta_cap = (120, 180) if from_end < 3 else (70, 95)

            u_txt = str(item.get("user", "") or "").strip()[:tu_cap]
            a_txt = str(item.get("assistant", "") or "").strip()[:ta_cap]
            if u_txt:
                messages.append({"role": "user", "content": u_txt})
            if a_txt:
                messages.append({"role": "assistant", "content": a_txt})

        final_user = f"{ctx['extra_context']}\n\n{user_message}" if ctx["extra_context"] else str(user_message)
        messages.append({"role": "user", "content": final_user})
        return messages
