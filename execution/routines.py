"""
execution/routines.py

Zero-AI instant multi-step user routines stored locally in database/routines.json.
Adapted cleanly from OpenUltron's routine engine (Apache License 2.0) and executed
sequentially through Echo's ToolExecutor gateway.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import config.constants as constants


MAX_ROUTINES = 50


def _default_routines_path() -> str:
    explicit = getattr(constants, "ROUTINES_FILE", None)
    if explicit:
        return str(explicit)
    db_dir = getattr(constants, "DATABASE_DIR", os.path.join(constants.BASE_DIR, "database"))
    return os.path.join(db_dir, "routines.json")


def _normalize_key(phrase: str) -> str:
    text = str(phrase or "").strip().lower().replace("\u2019", "'")
    text = re.sub(
        r"^(?:(?:hey|ok|okay)\s+)?(?:echo[\s,.!]+)?(?:(?:please|can you|could you)\s+)*",
        "",
        text,
    )
    text = re.sub(r"[^\w\s]+", " ", text)
    return " ".join(text.split())


def parse_routine_step(step_text: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Map one natural routine step deterministically to a safe Echo ToolExecutor call."""
    raw = " ".join(str(step_text or "").strip().strip(".,;!?").split())
    if not raw:
        return None
    low = raw.lower()

    # Brightness ("set brightness to 40", "brightness 40", "brightness 40%")
    m_bright = re.fullmatch(
        r"(?:set\s+)?brightness(?:\s+(?:to|at))?\s+(\d{1,3})\s*%?",
        low,
    )
    if m_bright:
        return ("set_brightness", {"level": max(0, min(100, int(m_bright.group(1))))})

    # Mute / unmute
    if re.fullmatch(r"mute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers?|laptop|pc))?", low):
        return ("set_mute", {"muted": True})
    if re.fullmatch(r"unmute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers?|laptop|pc))?", low):
        return ("set_mute", {"muted": False})

    # Volume ("set volume to 60", "volume 60%")
    m_vol = re.fullmatch(
        r"(?:set\s+)?volume(?:\s+(?:to|at))?\s+(\d{1,3})\s*%?",
        low,
    )
    if m_vol:
        return ("set_volume", {"level": max(0, min(100, int(m_vol.group(1))))})

    # Dark / light mode
    m_dark = re.fullmatch(r"(?:(?:turn|switch|enable|set)\s+)?(dark|light)\s*(?:mode|theme)?(?:\s+(on|off))?", low)
    if m_dark and ("on" in low or "off" in low or low.startswith(("enable", "turn", "switch", "set", "dark", "light"))):
        mode_word, state_word = m_dark.group(1), (m_dark.group(2) or "on")
        enabled = (state_word == "on") if mode_word == "dark" else (state_word == "off")
        return ("set_dark_mode", {"enabled": enabled})

    # Night light / Battery saver / Wi-Fi / Bluetooth
    m_nl = re.fullmatch(r"(?:turn|switch)?\s*(enable|disable|on|off)?\s*night\s*light(?:\s+(on|off))?", low)
    if m_nl and ("night light" in low):
        off_flag = "off" in low or "disable" in low
        return ("set_night_light", {"enabled": not off_flag})

    m_bs = re.fullmatch(r"(?:turn|switch)?\s*(enable|disable|on|off)?\s*battery\s*saver(?:\s+(on|off))?", low)
    if m_bs and ("battery saver" in low):
        off_flag = "off" in low or "disable" in low
        return ("set_battery_saver", {"enabled": not off_flag})

    m_wifi = re.fullmatch(r"(?:turn|switch)?\s*(enable|disable|on|off)?\s*wi-?fi(?:\s+(on|off))?", low)
    if m_wifi and ("wifi" in low or "wi-fi" in low):
        off_flag = "off" in low or "disable" in low
        return ("set_wifi_state", {"enabled": not off_flag})

    m_bt = re.fullmatch(r"(?:turn|switch)?\s*(enable|disable|on|off)?\s*bluetooth(?:\s+(on|off))?", low)
    if m_bt and ("bluetooth" in low):
        off_flag = "off" in low or "disable" in low
        return ("set_bluetooth_state", {"enabled": not off_flag})

    # Power / session shortcuts
    if re.fullmatch(r"lock\s+(?:the\s+|my\s+)?(?:screen|pc|laptop|workstation)", low):
        return ("lock_screen", {})
    if re.fullmatch(r"sleep(?:\s+(?:the\s+|my\s+)?(?:pc|laptop))?", low):
        return ("sleep_pc", {})

    # Media controls
    if re.fullmatch(r"(?:play\s*pause|pause\s+music|pause\s+media|play\s+music)", low):
        return ("media_control", {"action": "play_pause"})
    if re.fullmatch(r"(?:next\s+(?:track|song)|skip\s+(?:track|song))", low):
        return ("media_control", {"action": "next"})

    # Open / close application (avoid hijacking Echo boxes or Chrome tabs)
    m_open = re.fullmatch(r"(?:open|launch|start)\s+(.+)", low)
    if m_open:
        app = m_open.group(1).strip()
        if app and not re.search(r"\b(?:tab|tabs|box|boxes|chatbox)\b", app):
            # Preserve clean capitalization from raw string
            app_raw = re.sub(r"^(?:open|launch|start)\s+", "", raw, flags=re.IGNORECASE).strip()
            return ("open_application", {"app_name": app_raw})

    m_close = re.fullmatch(r"(?:close|quit|exit)\s+(.+)", low)
    if m_close:
        app = m_close.group(1).strip()
        if app and not re.search(r"\b(?:tab|tabs|box|boxes|chatbox|echochat|echochats)\b", app):
            app_raw = re.sub(r"^(?:close|quit|exit)\s+", "", raw, flags=re.IGNORECASE).strip()
            return ("close_application", {"app_name": app_raw})

    return None


def split_routine_steps(steps_text: str) -> List[str]:
    """Split a comma/semicolon/'and'/'then' separated step string into individual steps."""
    raw = str(steps_text or "").strip()
    if not raw:
        return []
    parts = re.split(r"\s*(?:,|;|\band\s+then\b|\bthen\b|\band\b)\s*", raw, flags=re.IGNORECASE)
    return [p.strip(" .") for p in parts if p and p.strip(" .")]


class RoutineManager:
    """Zero-AI persistent manager for user-defined multi-step desktop routines."""

    def __init__(self, routines_file: Optional[str] = None):
        self._explicit_file = routines_file

    @property
    def file_path(self) -> str:
        return self._explicit_file or _default_routines_path()

    def load(self) -> List[Dict[str, Any]]:
        path = self.file_path
        if not os.path.isfile(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [
                    r for r in data
                    if isinstance(r, dict) and isinstance(r.get("trigger"), str) and isinstance(r.get("steps"), list)
                ]
        except Exception:
            pass
        return []

    def save(self, routines: List[Dict[str, Any]]) -> None:
        path = self.file_path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(routines[:MAX_ROUTINES], f, indent=2, ensure_ascii=False)

    def create_or_update(self, trigger: str, steps: List[str]) -> Dict[str, Any]:
        clean_trigger = " ".join(str(trigger or "").strip().strip("\"'").split())
        parsed_steps: List[Dict[str, Any]] = []
        invalid_steps: List[str] = []
        for s in steps:
            mapped = parse_routine_step(s)
            if mapped is None:
                invalid_steps.append(s)
            else:
                parsed_steps.append({"raw": s, "tool": mapped[0], "arguments": mapped[1]})
        if not clean_trigger:
            return {"success": False, "message": "Please name the routine trigger phrase."}
        if invalid_steps or not parsed_steps:
            bad = ", ".join(invalid_steps) if invalid_steps else "no recognized actions"
            return {"success": False, "message": f"I couldn't map routine step(s): {bad}."}

        items = self.load()
        norm = _normalize_key(clean_trigger)
        items = [r for r in items if _normalize_key(r.get("trigger", "")) != norm]
        entry = {"trigger": clean_trigger, "steps": parsed_steps}
        items.append(entry)
        self.save(items)
        return {"success": True, "routine": entry}

    def find(self, phrase: str) -> Optional[Dict[str, Any]]:
        norm = _normalize_key(phrase)
        if not norm:
            return None
        for r in self.load():
            if _normalize_key(r.get("trigger", "")) == norm:
                return r
        return None

    def delete(self, trigger: str) -> bool:
        norm = _normalize_key(trigger)
        items = self.load()
        remaining = [r for r in items if _normalize_key(r.get("trigger", "")) != norm]
        if len(remaining) == len(items):
            return False
        self.save(remaining)
        return True

    def list_routines(self) -> List[Dict[str, Any]]:
        return self.load()

    def parse_command(self, prompt: str) -> Optional[Dict[str, Any]]:
        """Parse create / list / delete / run routine commands without touching LLMs."""
        raw = " ".join(str(prompt or "").strip().split())
        if not raw:
            return None
        low = raw.lower().rstrip(".!?")

        # 1. List routines
        if re.fullmatch(
            r"(?:(?:what(?:'s|\s+are)|list|show(?:\s+me)?)\s+)?(?:all\s+)?(?:my\s+)?routines|"
            r"what\s+routines\s+(?:do\s+i\s+have|are\s+there)",
            low,
        ):
            return {"action": "list"}

        # 2. Delete routine
        m_del = re.fullmatch(
            r"(?:delete|remove|forget)\s+(?:the\s+|my\s+)?(?:routine\s+(.+)|(.+?)\s+routine)",
            raw.rstrip(".!?"),
            re.IGNORECASE,
        )
        if m_del:
            target = (m_del.group(1) or m_del.group(2) or "").strip().strip("\"'")
            return {"action": "delete", "trigger": target}

        # 3. Create routine ("when I say X, ..." / "create routine X: ...")
        m_when = re.match(
            r"^(?:when(?:ever)?|if|every\s+time)\s+i\s+say\s+(.+?)\s*[,:]\s*(.+)$",
            raw.rstrip(".!?"),
            re.IGNORECASE,
        )
        if m_when:
            steps = split_routine_steps(m_when.group(2))
            if steps and all(parse_routine_step(s) is not None for s in steps):
                return {"action": "create", "trigger": m_when.group(1).strip(), "steps": steps}

        m_create = re.match(
            r"^(?:create|make|add|set\s+up|new)\s+(?:a\s+|an\s+)?(?:new\s+)?routine\s+(?:called\s+|named\s+)?(.+?)\s*[:,-]\s*(.+)$",
            raw.rstrip(".!?"),
            re.IGNORECASE,
        )
        if m_create:
            steps = split_routine_steps(m_create.group(2))
            if steps and all(parse_routine_step(s) is not None for s in steps):
                return {"action": "create", "trigger": m_create.group(1).strip(), "steps": steps}

        # Also support "create routine <trigger> to <step> and <step>"
        m_create_to = re.match(
            r"^(?:create|make|add|set\s+up)\s+(?:a\s+|an\s+)?(?:new\s+)?routine\s+(?:called\s+|named\s+)?(.+?)\s+to\s+(.+)$",
            raw.rstrip(".!?"),
            re.IGNORECASE,
        )
        if m_create_to:
            steps = split_routine_steps(m_create_to.group(2))
            if steps and all(parse_routine_step(s) is not None for s in steps):
                return {"action": "create", "trigger": m_create_to.group(1).strip(), "steps": steps}

        # 4. Run saved routine ("focus mode" or "run routine focus mode")
        m_run = re.fullmatch(
            r"(?:(?:run|start|trigger|execute)\s+(?:the\s+|my\s+)?routine\s+(.+)|"
            r"(?:run|trigger)\s+(.+))",
            raw.rstrip(".!?"),
            re.IGNORECASE,
        )
        if m_run:
            candidate = (m_run.group(1) or m_run.group(2) or "").strip()
            found = self.find(candidate)
            if found is not None:
                return {"action": "run", "routine": found}

        found_direct = self.find(raw)
        if found_direct is not None:
            return {"action": "run", "routine": found_direct}

        return None

    def execute_command(self, cmd: Dict[str, Any], tool_executor) -> Tuple[str, List[str]]:
        """Execute a parsed routine command deterministically through *tool_executor*."""
        action = str((cmd or {}).get("action") or "")

        if action == "list":
            items = self.list_routines()
            if not items:
                return (
                    "You have no saved routines yet. Try: 'when I say focus mode, set brightness to 40, mute volume, open VS Code'.",
                    ["routine_manager"],
                )
            lines = [f"Saved routines ({len(items)}):"]
            for idx, r in enumerate(items, 1):
                step_desc = ", ".join(s.get("raw", "") for s in r.get("steps", []))
                lines.append(f"{idx}. \"{r.get('trigger', '')}\" -> {step_desc}")
            return "\n".join(lines), ["routine_manager"]

        if action == "delete":
            trigger = str(cmd.get("trigger") or "")
            if self.delete(trigger):
                return f"Deleted routine \"{trigger}\".", ["routine_manager"]
            return f"I couldn't find a routine named \"{trigger}\".", ["routine_manager"]

        if action == "create":
            res = self.create_or_update(cmd.get("trigger", ""), cmd.get("steps") or [])
            if not res.get("success"):
                return str(res.get("message") or "Could not save routine."), ["routine_manager"]
            routine = res["routine"]
            step_desc = ", ".join(s.get("raw", "") for s in routine.get("steps", []))
            return f"Saved routine \"{routine['trigger']}\": {step_desc}.", ["routine_manager"]

        if action == "run":
            routine = cmd.get("routine") or {}
            trigger = str(routine.get("trigger") or "routine")
            steps = list(routine.get("steps") or [])
            outcomes: List[str] = []
            tools_ran: List[str] = []
            for step in steps:
                tool_name = str(step.get("tool") or "")
                args = dict(step.get("arguments") or {})
                if not tool_name:
                    continue
                raw_res = tool_executor.execute(tool_name, args)
                tools_ran.append(tool_name)
                pending = tool_executor.take_pending() if hasattr(tool_executor, "take_pending") else None
                if pending:
                    # Hand confirmation gate cleanly back to Brain
                    tool_executor.pending_action = pending
                    outcomes.append(str(raw_res))
                    break
                summary = str(raw_res)
                try:
                    parsed = json.loads(raw_res)
                    if isinstance(parsed, dict):
                        summary = parsed.get("summary") or parsed.get("message") or raw_res
                except (TypeError, ValueError):
                    pass
                outcomes.append(str(summary))
            if not outcomes:
                return f"Routine \"{trigger}\" has no executable steps.", ["routine_manager"]
            return f"Ran routine \"{trigger}\": " + " | ".join(outcomes), (tools_ran or ["routine_manager"])

        return "Unknown routine command.", ["routine_manager"]
