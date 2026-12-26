"""Background/synchronous memory synthesizer ("One Brain" user summary layer)."""

import re
import threading
from typing import Dict, List, Optional


_SECRET_RE = re.compile(
    r"(?i)(?:password|passcode|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|secret|credential|"
    r"\b(?:sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{12,}|github_pat_[a-z0-9_]{12,}|"
    r"xox[baprs]-[a-z0-9-]{12,}|akia[a-z0-9]{12,}|eyj[a-z0-9_-]{20,})\b)"
)


class MemorySynthesizer:
    """
    Consolidates durable personal facts, projects, goals, habits, and corrections
    into ProfileMemory + a compact _echo_memory_summary_v1 portrait (<= 600 chars).
    """

    MAX_SUMMARY_CHARS = 600

    # Key aliases so updating e.g. favorite_language also replaces favorite_programming_language
    _KEY_ALIASES = {
        "favorite_programming_language": "favorite_language",
        "favorite_language": "favorite_language",
        "preferred_language": "favorite_language",
        "programming_language": "favorite_language",
    }

    def __init__(self, profile_memory=None, knowledge_base=None):
        self.profile = profile_memory
        self.knowledge = knowledge_base
        self._lock = threading.Lock()

    @classmethod
    def _canonical_key(cls, raw_key: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", str(raw_key or "").strip().lower()).strip("_")[:60]

    @classmethod
    def _canonical_family(cls, raw_key: str) -> str:
        norm = cls._canonical_key(raw_key)
        return cls._KEY_ALIASES.get(norm, norm)

    @staticmethod
    def _clean_value(raw_val: str) -> str:
        val = " ".join(str(raw_val or "").strip(" .,!?;:\"'").split())
        if len(val) > 120:
            val = val[:120].rsplit(" ", 1)[0]
        return val

    def extract_durable_facts(self, user_msg: str, ai_reply: str = "") -> List[Dict[str, str]]:
        """
        Deterministically extract durable facts, projects, preferences, goals,
        habits, and explicit contradictions from natural conversational statements.
        """
        text = " ".join(str(user_msg or "").strip().split())
        if not text or _SECRET_RE.search(text):
            return []

        lower = text.lower()
        # Questions don't assert new durable facts unless framed as "remember..."
        if text.endswith("?") and "remember" not in lower:
            return []

        facts: List[Dict[str, str]] = []

        # 1. Contradiction / replacement switches ("Actually I switched from Java to Python")
        switch_match = re.search(
            r"\b(?:actually[, ]+)?(?:i\s+)?(?:switched|moved|changed|migrated)\s+from\s+([a-z0-9+#._ -]{1,40}?)\s+to\s+([a-z0-9+#._ -]{1,40}?)(?:[.!,;]|$|\s+(?:for|because|now))",
            text,
            re.IGNORECASE,
        )
        if switch_match:
            old_val = self._clean_value(switch_match.group(1))
            new_val = self._clean_value(switch_match.group(2))
            if old_val and new_val and old_val.lower() != new_val.lower():
                facts.append({
                    "key": "primary_tool_or_language",
                    "value": new_val,
                    "replaces": old_val,
                    "source": "explicit",
                    "label": "Preference/Switch",
                })

        no_longer_match = re.search(
            r"\bi\s+(?:no\s+longer|stopped)\s+(?:use|using|like)\s+([a-z0-9+#._ -]{1,40}?)(?:,|;|\s+and)?\s+(?:now\s+i\s+use|i\s+use|i\s+prefer)\s+([a-z0-9+#._ -]{1,40}?)(?:[.!,;]|$)",
            text,
            re.IGNORECASE,
        )
        if no_longer_match:
            old_val = self._clean_value(no_longer_match.group(1))
            new_val = self._clean_value(no_longer_match.group(2))
            if old_val and new_val:
                facts.append({
                    "key": "primary_tool_or_language",
                    "value": new_val,
                    "replaces": old_val,
                    "source": "explicit",
                    "label": "Preference/Switch",
                })

        # 2. Favorite statements ("My favorite language is Rust")
        fav_match = re.search(
            r"\b(?:my\s+)?favou?rite\s+([a-z][a-z0-9 _-]{0,35}?)\s+is\s+([^.!?\n]+)[.!?]*$",
            text,
            re.IGNORECASE,
        )
        if fav_match:
            cat = self._canonical_key(f"favorite_{fav_match.group(1)}")
            val = self._clean_value(fav_match.group(2))
            if cat and val:
                facts.append({"key": cat, "value": val, "replaces": "", "source": "explicit", "label": cat})

        # 3. Role / Occupation / Study ("I'm a computer science student", "I work as a ...")
        role_match = re.search(
            r"\b(?:i\s+am|i'm)\s+(?:a|an)\s+([a-z][a-z0-9 ,/_-]{2,60}?)(?:\s+(?:working on|building|focused on|studying|at|in)\b|[.!?;]|$)",
            text,
            re.IGNORECASE,
        )
        if role_match:
            role_val = self._clean_value(role_match.group(1))
            # Skip transient emotional/physical states
            transient = {"tired", "hungry", "sick", "bored", "busy", "happy", "sad", "mad", "upset", "ready", "fine", "good", "fan of"}
            if role_val and role_val.lower() not in transient and not role_val.lower().startswith(("little ", "bit ")):
                facts.append({"key": "user_role", "value": role_val, "replaces": "", "source": "inferred", "label": "Role"})

        # 4. Active project / building ("I'm working on Echo in Python", "building a desktop AI called Echo")
        called_proj = re.search(
            r"\b(?:building|creating|developing|making|working on)\s+(?:a|an|my|the)?\s*([^.!?,]+?\s+called\s+[a-z0-9_.-]+(?:\s+(?:in|with|using)\s+[a-z0-9+#._ ,/-]+)?)(?:[.!,;]|$)",
            text,
            re.IGNORECASE,
        )
        if called_proj:
            proj_val = self._clean_value(called_proj.group(1))
            if proj_val:
                facts.append({"key": "active_project", "value": proj_val, "replaces": "", "source": "inferred", "label": "Project"})
        else:
            work_proj = re.search(
                r"\b(?:working on|building|developing)\s+(?:a|an|my|the)?\s*([a-z0-9_+#.-]+(?:\s+(?:app|ai|tool|assistant|project|website|system|script))?(?:\s+(?:in|with|using)\s+[a-z0-9+#._ -]+)?)(?:[.!,;]|$)",
                text,
                re.IGNORECASE,
            )
            if work_proj and not re.search(r"\b(?:wasn't|not|never|stopped)\s+(?:working on|building|developing)\b", text, re.IGNORECASE):
                proj_val = self._clean_value(work_proj.group(1))
                if proj_val and proj_val.lower() not in {"it", "this", "that", "something"}:
                    facts.append({"key": "active_project", "value": proj_val, "replaces": "", "source": "inferred", "label": "Project"})

        # 5. UI / style / workflow preferences & habits ("I prefer short dark-mode UIs")
        pref_match = re.search(
            r"\bi\s+(?:always\s+|usually\s+|generally\s+)?prefer\s+([^.!?\n]{3,80})(?:[.!?]|$)",
            text,
            re.IGNORECASE,
        )
        if pref_match:
            pref_val = self._clean_value(pref_match.group(1))
            if pref_val:
                facts.append({"key": "workflow_preference", "value": pref_val, "replaces": "", "source": "inferred", "label": "Preference"})

        habit_match = re.search(
            r"\bi\s+(?:usually|always)\s+([^.!?\n]{4,80})(?:[.!?]|$)",
            text,
            re.IGNORECASE,
        )
        if habit_match and not pref_match:
            habit_val = self._clean_value(habit_match.group(1))
            if habit_val:
                facts.append({"key": "user_habit", "value": habit_val, "replaces": "", "source": "inferred", "label": "Habit"})

        # 6. Explicit goals ("My goal is to ...")
        goal_match = re.search(
            r"\bmy\s+(?:main\s+)?goal\s+is\s+(?:to\s+)?([^.!?\n]{4,90})(?:[.!?]|$)",
            text,
            re.IGNORECASE,
        )
        if goal_match:
            goal_val = self._clean_value(goal_match.group(1))
            if goal_val:
                facts.append({"key": "user_goal", "value": goal_val, "replaces": "", "source": "explicit", "label": "Goal"})

        return facts

    def _resolve_contradiction_in_profile(self, replaces_val: str, new_val: str, preferred_key: str) -> None:
        """Replace outdated preference entries matching `replaces_val` with `new_val`."""
        if not self.profile:
            return
        old_lower = str(replaces_val or "").strip().lower()
        existing = self.profile.preferences() or []
        updated_any = False

        for item in existing:
            k = str(item.get("key") or "").strip()
            v = str(item.get("value") or "").strip()
            if not k or not v:
                continue
            v_lower = v.lower()
            canonical_item = self._canonical_family(k)
            canonical_new = self._canonical_family(preferred_key)

            # Match by old value mention OR canonical key family (e.g., favorite_programming_language)
            if (old_lower and (old_lower == v_lower or old_lower in v_lower)) or (
                canonical_item == canonical_new and k != preferred_key
            ):
                if k != preferred_key and old_lower and "language" in k:
                    # Update the exact semantic key (e.g. favorite_programming_language -> Python)
                    self.profile.remember_preference(k, new_val, source="explicit", confidence=1.0)
                    updated_any = True
                elif old_lower and old_lower == v_lower:
                    self.profile.remember_preference(k, new_val, source="explicit", confidence=1.0)
                    updated_any = True
                elif old_lower and old_lower in v_lower:
                    # Replace inside composite strings like "Echo in Java" -> "Echo in Python"
                    replaced = re.sub(rf"\b{re.escape(replaces_val)}\b", new_val, v, flags=re.IGNORECASE)
                    self.profile.remember_preference(k, replaced, source=item.get("source", "explicit"), confidence=1.0)
                    updated_any = True

        # Always keep canonical primary key clean unless updating the more specific favorite key succeeded
        if preferred_key == "primary_tool_or_language" and updated_any:
            self.profile.forget_preference("primary_tool_or_language")
        else:
            # Remove conflicting sibling key aliases (e.g. favorite_language vs favorite_programming_language)
            canon_target = self._canonical_family(preferred_key)
            for item in list(self.profile.preferences() or []):
                k = str(item.get("key") or "")
                if k and k != preferred_key and self._canonical_family(k) == canon_target:
                    self.profile.forget_preference(k)
            self.profile.remember_preference(preferred_key, new_val, source="explicit", confidence=1.0)

    def rebuild_memory_summary(self) -> str:
        """Build a concise, deduplicated summary (<= 600 chars) from ProfileMemory."""
        if not self.profile:
            return ""
        parts: List[str] = []
        seen_vals = set()

        try:
            data = self.profile.load() or {}
        except Exception:
            data = {}

        if isinstance(data, dict):
            name = str(data.get("name") or "").strip()
            if name:
                parts.append(f"Name: {name}")
                seen_vals.add(name.lower())

        try:
            prefs = self.profile.preferences() or []
        except Exception:
            prefs = []

        label_map = {
            "user_role": "Role",
            "active_project": "Project",
            "user_goal": "Goal",
            "workflow_preference": "Prefers",
            "user_habit": "Habit",
            "favorite_language": "Favorite language",
            "favorite_programming_language": "Favorite programming language",
        }

        # Deduplicate while ordering explicit/important keys first
        ordered = sorted(
            [p for p in prefs if isinstance(p, dict)],
            key=lambda p: (
                0 if p.get("source") == "explicit" else 1,
                -int(p.get("reinforcement_count", 0) or 0),
                str(p.get("updated_at") or ""),
            ),
        )
        for item in ordered:
            k = str(item.get("key") or "").strip()
            v = str(item.get("value") or "").strip()
            if not k or not v or v.lower() in seen_vals:
                continue
            label = label_map.get(k) or k.replace("_", " ").capitalize()
            snippet = f"{label}: {v}"
            # Ensure total remains well within 600 chars
            projected = "; ".join(parts + [snippet])
            if len(projected) > self.MAX_SUMMARY_CHARS:
                break
            parts.append(snippet)
            seen_vals.add(v.lower())

        summary = "; ".join(parts)
        return self.profile.set_memory_summary(summary)

    def consolidate_turn(
        self,
        user_msg: str,
        ai_reply: str = "",
        *,
        project: Optional[str] = None,
        async_mode: bool = False,
    ) -> str:
        """Consolidate durable facts and refresh _echo_memory_summary_v1."""
        if async_mode:
            t = threading.Thread(
                target=self._consolidate_sync,
                args=(user_msg, ai_reply, project),
                daemon=True,
            )
            t.start()
            return ""
        return self._consolidate_sync(user_msg, ai_reply, project)

    def _consolidate_sync(self, user_msg: str, ai_reply: str = "", project: Optional[str] = None) -> str:
        if not self.profile:
            return ""
        with self._lock:
            facts = self.extract_durable_facts(user_msg, ai_reply)
            changed = False
            for fact in facts:
                key = fact["key"]
                val = fact["value"]
                replaces = fact.get("replaces") or ""
                source = fact.get("source", "inferred")
                if replaces:
                    self._resolve_contradiction_in_profile(replaces, val, key)
                    changed = True
                else:
                    # Detect sibling alias match: if identical value exists on sibling key, keep it intact;
                    # if different value exists, remove stale sibling so contradictions resolve cleanly.
                    fam = self._canonical_family(key)
                    existing_prefs = list(self.profile.preferences() or [])
                    same_family_items = [
                        item for item in existing_prefs
                        if str(item.get("key") or "") and self._canonical_family(str(item.get("key") or "")) == fam
                    ]
                    if any(
                        str(item.get("key") or "") != key
                        and str(item.get("value") or "").strip().lower() == val.lower()
                        for item in same_family_items
                    ):
                        continue
                    for item in same_family_items:
                        old_k = str(item.get("key") or "")
                        if old_k and old_k != key:
                            self.profile.forget_preference(old_k)
                            changed = True
                    # Explicit updates override even prior inferred/explicit keys cleanly
                    if source == "explicit" or not any(
                        str(item.get("key") or "") == key and item.get("source") == "explicit"
                        for item in (self.profile.preferences() or [])
                    ):
                        if self.profile.remember_preference(
                            key,
                            val,
                            source=source,
                            confidence=1.0 if source == "explicit" else 0.72,
                        ):
                            changed = True

            current_summary = ""
            try:
                current_summary = self.profile.get_memory_summary()
            except Exception:
                current_summary = ""
            if changed or not current_summary:
                return self.rebuild_memory_summary()
            return current_summary
