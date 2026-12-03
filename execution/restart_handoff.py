"""Authenticated, secret-free on-disk signals for Echo restart handoff."""

import json
import os
import re
import time
import uuid


_STAGE_SUFFIXES = {"accepted": ".ready", "ui_ready": ".ui_ready"}
_HANDOFF_FILENAME_RE = re.compile(
    r"^handoff_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(?:ready|ui_ready)$",
    re.IGNORECASE,
)


def handoff_signal_path(directory, secret, stage):
    """Resolve a marker path only for a valid UUID and known lifecycle stage."""
    try:
        parsed = uuid.UUID(str(secret))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("Invalid restart handoff token") from exc
    if stage not in _STAGE_SUFFIXES:
        raise ValueError("Invalid restart handoff stage")
    return os.path.join(directory, f"handoff_{parsed}{_STAGE_SUFFIXES[stage]}")


def publish_handoff_signal(directory, secret, stage, *, process_id, parent_pid):
    """Create a process-bound signal without storing or logging the secret."""
    path = handoff_signal_path(directory, secret, stage)
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps({
        "process_id": int(process_id),
        "parent_pid": int(parent_pid),
        "stage": stage,
    }, separators=(",", ":"))
    # Exclusive creation prevents stale or pre-planted files from being
    # mistaken for this process's acknowledgement.
    with open(path, "x", encoding="utf-8") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return path


def read_handoff_signal(directory, secret, stage):
    path = handoff_signal_path(directory, secret, stage)
    try:
        with open(path, "r", encoding="utf-8") as stream:
            payload = json.load(stream)
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("stage") != stage:
        return None
    try:
        payload["process_id"] = int(payload["process_id"])
        payload["parent_pid"] = int(payload["parent_pid"])
    except (KeyError, TypeError, ValueError):
        return None
    return payload


def remove_handoff_signal(directory, secret, stage):
    try:
        os.remove(handoff_signal_path(directory, secret, stage))
    except FileNotFoundError:
        pass


def cleanup_stale_handoff_signals(directory, *, max_age_seconds=3600.0, exclude_secret=None):
    """Remove orphaned handoff marker files without touching databases or active handoffs."""
    if not directory or not os.path.isdir(directory):
        return 0
    excluded_prefix = None
    if exclude_secret:
        try:
            excluded_prefix = f"handoff_{uuid.UUID(str(exclude_secret))}."
        except (AttributeError, TypeError, ValueError):
            excluded_prefix = None

    now = time.time()
    removed = 0
    try:
        entries = os.listdir(directory)
    except OSError:
        return 0

    for name in entries:
        if not _HANDOFF_FILENAME_RE.match(name):
            continue
        if excluded_prefix and name.lower().startswith(excluded_prefix.lower()):
            continue
        path = os.path.join(directory, name)
        try:
            if max_age_seconds > 0 and (now - os.path.getmtime(path)) < max_age_seconds:
                continue
            os.remove(path)
            removed += 1
        except OSError:
            pass
    return removed
