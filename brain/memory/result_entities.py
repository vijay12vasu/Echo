"""Compact, bounded snapshots of entities returned by tools."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re


@dataclass
class ResultEntity:
    id: str
    type: str
    name: str
    path: str = ""
    index: int = 0
    metadata: dict = field(default_factory=dict)
    source_operation: str = ""
    created_at: str = ""
    valid_until: str = ""

    def to_dict(self):
        return asdict(self)


def _entity(kind, name, path, index, operation, timestamp, metadata=None):
    digest = hashlib.sha1(f"{operation}|{path}|{name}|{index}|{timestamp}".encode("utf-8", errors="replace")).hexdigest()[:16]
    created = datetime.fromisoformat(timestamp)
    return ResultEntity(digest, kind, str(name or ""), str(path or ""), index,
                        metadata or {}, operation, timestamp,
                        (created + timedelta(hours=6)).isoformat()).to_dict()


def build_tool_result_snapshot(tool_name, arguments, result, success=True, created_at=None):
    """Build a small serializable record; it performs no external I/O."""
    created_at = created_at or datetime.now(timezone.utc).isoformat()
    arguments = dict(arguments or {})
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    text = text[:30000]
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        data = None
    operation = (data.get("operation") if isinstance(data, dict) else None) or tool_name
    path = (data.get("path") if isinstance(data, dict) else None) or arguments.get("path") or arguments.get("directory") or ""
    entities = []
    list_result = False

    if isinstance(data, dict):
        items = (data.get("items") or data.get("files") or data.get("folders") or data.get("matches")
                 or data.get("drives") or data.get("processes") or data.get("connections")
                 or data.get("tabs") or data.get("adapters") or data.get("services") or data.get("applications")
                 or data.get("programs") or data.get("events") or data.get("tasks") or data.get("dns_servers"))
        if isinstance(items, list):
            list_result = True
            for index, item in enumerate(items[:100], 1):
                if isinstance(item, str):
                    item_path = item
                    name = os.path.basename(item.rstrip("\\/")) or item
                    kind = "folder" if item.endswith(("\\", "/")) else "file"
                    metadata = {}
                elif isinstance(item, dict):
                    item_path = item.get("path") or item.get("url") or item.get("TaskPath") or ""
                    name = (item.get("name") or item.get("title") or item.get("adapter") or item.get("process")
                            or item.get("DisplayName") or item.get("TaskName") or item.get("source")
                            or os.path.basename(str(item_path).rstrip("\\/")))
                    kind = ("process" if "pid" in item else "network_adapter" if "adapter" in item
                            else "chrome_tab" if "url" in item else "service" if "Status" in item and "Name" in item
                            else "scheduled_task" if "TaskName" in item else "application" if "version" in item
                            else "windows_event" if "event_id" in item
                            else "startup_program" if "command" in item and "source" in item
                            else "environment_variable" if "redacted" in item
                            else "folder" if items is data.get("folders") else "file")
                    metadata = {k: v for k, v in item.items() if k not in {
                        "path", "name", "title", "url", "adapter", "process", "DisplayName",
                        "TaskName", "source", "TaskPath"
                    }}
                else:
                    continue
                entities.append(_entity(kind, name, item_path, index, operation, created_at, metadata))
        if not list_result and operation == "analyze_drive_storage":
            list_result = True
            for bucket, kind in (
                ("safe_to_clean", "storage_category"),
                ("large_folders", "folder"),
                ("large_files", "file"),
                ("large_downloads", "file"),
            ):
                for item in (data.get(bucket) or [])[:25]:
                    if not isinstance(item, dict):
                        continue
                    item_name = str(item.get("label") or item.get("name") or "")
                    item_path = str(item.get("path") or "")
                    if not item_name and not item_path:
                        continue
                    entities.append(
                        _entity(
                            kind,
                            item_name or os.path.basename(item_path),
                            item_path,
                            len(entities) + 1,
                            operation,
                            created_at,
                            {"size_bytes": item.get("size_bytes", 0), "bucket": bucket},
                        )
                    )
        if not list_result and operation == "inspect_storage_category":
            top_items = data.get("top_items") or []
            list_result = bool(top_items)
            for item in top_items[:25]:
                if not isinstance(item, dict):
                    continue
                entities.append(
                    _entity(
                        "file",
                        str(item.get("name") or os.path.basename(str(item.get("path", "")))),
                        str(item.get("path") or ""),
                        len(entities) + 1,
                        operation,
                        created_at,
                        {"size_bytes": item.get("size_bytes", 0), "category": data.get("category", "")},
                    )
                )
            if not entities and data.get("path"):
                entities.append(
                    _entity(
                        "storage_category",
                        str(data.get("category") or "Storage Category"),
                        str(data.get("path") or ""),
                        1,
                        operation,
                        created_at,
                        {"size_bytes": data.get("total_bytes", 0)},
                    )
                )
        if not list_result and operation in {"get_drive_info", "get_wifi_info", "get_network_info"}:
            list_result = operation in {"get_wifi_info", "get_network_info"}
            if operation == "get_drive_info":
                entities.append(_entity("drive", data.get("drive", ""), data.get("drive", ""), 1, operation, created_at,
                                        {k: v for k, v in data.items() if k not in {"success", "operation", "drive"}}))

    if not entities and tool_name == "list_directory":
        list_result = True
        try:
            from execution.files import resolve_user_path
            path = resolve_user_path(str(arguments.get("path", "")))
        except Exception:
            path = str(arguments.get("path", ""))
        if " is empty." not in text:
            for index, line in enumerate(text.splitlines(), 1):
                if not line.startswith("- "):
                    continue
                name = line[2:].strip()
                item_path = os.path.join(path, name)
                kind = "folder" if os.path.isdir(item_path) else "file"
                metadata = {}
                if kind == "file":
                    try:
                        metadata["size_bytes"] = os.path.getsize(item_path)
                    except OSError:
                        pass
                entities.append(_entity(kind, name, item_path, len(entities) + 1, operation, created_at, metadata))

    if not entities and tool_name == "list_processes":
        list_result = True
        for line in text.splitlines():
            match = re.search(r"PID:\s*(\d+).*?Mem:\s*([\d.]+)\s*MB\s*\|\s*(.+)$", line)
            if match:
                entities.append(_entity("process", match.group(3).strip(), "", len(entities) + 1,
                                        operation, created_at,
                                        {"pid": int(match.group(1)), "memory_bytes": int(float(match.group(2)) * 1024 * 1024)}))

    if not entities and tool_name in {"list_tabs", "chrome_list_tabs"}:
        list_result = True
        for line in text.splitlines():
            match = re.search(r"ID:\s*(\d+)\s*-\s*(.*?)\s+\((https?://.+)\)\s*$", line)
            if match:
                entities.append(_entity("chrome_tab", match.group(2), match.group(3), len(entities) + 1,
                                        operation, created_at, {"tab_id": int(match.group(1))}))
                continue
            uia_match = re.match(r"^\s*(\d+)\.\s+\[[\*\s]\]\s+\[([^\]]+)\]\s+(.+?)\s*$", line)
            if uia_match:
                tag = uia_match.group(2).strip()
                parts = [p.strip() for p in tag.split("•", 1)]
                browser = parts[0]
                account = parts[1] if len(parts) > 1 else ""
                entities.append(_entity(
                    "chrome_tab",
                    uia_match.group(3).strip(),
                    "",
                    len(entities) + 1,
                    operation,
                    created_at,
                    {"browser": browser, "account": account, "tab_index": int(uia_match.group(1))},
                ))

    if not entities and tool_name == "get_file_info":
        path_match = re.search(r"^Path:\s*(.+)$", text, re.M)
        type_match = re.search(r"^Type:\s*(File|Directory)$", text, re.M | re.I)
        size_match = re.search(r"^Size:\s*([\d.]+)\s*MB$", text, re.M | re.I)
        modified_match = re.search(r"^Modified:\s*(.+)$", text, re.M)
        if path_match and type_match:
            item_path = path_match.group(1).strip()
            metadata = {}
            if size_match:
                metadata["size_bytes"] = int(float(size_match.group(1)) * 1024 * 1024)
            if modified_match:
                metadata["modified"] = modified_match.group(1).strip()
            entities.append(_entity("folder" if type_match.group(1).lower() == "directory" else "file",
                                    os.path.basename(item_path.rstrip("\\/")) or item_path,
                                    item_path, 1, operation, created_at, metadata))

    if not entities and tool_name == "get_folder_size" and isinstance(data, dict) and data.get("path"):
        entities.append(_entity("folder", os.path.basename(str(data["path"]).rstrip("\\/")) or data["path"],
                                data["path"], 1, operation, created_at,
                                {"size_bytes": data.get("size_bytes"), "truncated": data.get("truncated", False)}))

    if not entities and tool_name == "get_browser_state":
        match = re.search(r"Active Tab:\s*(.*?)\s+\(URL:\s*(.*?),\s*ID:\s*(\d+)\)", text)
        if match:
            entities.append(_entity("chrome_tab", match.group(1), match.group(2), 1, operation,
                                    created_at, {"tab_id": int(match.group(3))}))

    if not entities and tool_name == "get_network_info":
        list_result = True
        for line in text.splitlines():
            match = re.match(r"-\s*(.+?):\s*(Up|Down)(?:\s*\((.*?)\))?", line)
            if match:
                entities.append(_entity("network_adapter", match.group(1), "", len(entities) + 1,
                                        operation, created_at,
                                        {"state": match.group(2), "speed": match.group(3)}))

    if not entities and tool_name in {"search_files", "search_local_files"}:
        list_result = True
        for line in text.splitlines():
            candidate = line[2:].strip() if line.startswith("- ") else ""
            if candidate:
                entities.append(_entity("file", os.path.basename(candidate), candidate, len(entities) + 1, operation, created_at))

    if tool_name in {"create_folder", "open_file", "open_folder", "open_path_in_explorer"}:
        if success:
            entity_path = path
            if entity_path:
                try:
                    from execution.files import resolve_user_path
                    entity_path = resolve_user_path(str(entity_path))
                    path = entity_path
                except Exception:
                    pass
                kind = "folder" if tool_name in {"create_folder", "open_folder"} or os.path.isdir(entity_path) else "file"
                entities.append(_entity(kind, os.path.basename(entity_path.rstrip("\\/")) or entity_path,
                                        entity_path, 1, operation, created_at))

    if tool_name in {"read_file", "read_document_text", "open_url", "new_tab"} and success:
        entity_path = arguments.get("path") or arguments.get("url")
        if entity_path:
            kind = "url" if tool_name in {"open_url", "new_tab"} else "file"
            entities.append(_entity(kind, os.path.basename(str(entity_path).rstrip("\\/")) or str(entity_path),
                                    str(entity_path), 1, operation, created_at,
                                    {"content_retained": False} if kind == "file" else {}))

    if success and tool_name in {"delete_file", "delete_folder", "copy_file", "move_file", "rename_file"}:
        entity_path = arguments.get("path") if tool_name.startswith("delete_") else (
            arguments.get("destination") or arguments.get("new_path")
        )
        if entity_path:
            try:
                from execution.files import resolve_user_path
                entity_path = resolve_user_path(str(entity_path))
            except Exception:
                entity_path = str(entity_path)
            kind = "folder" if tool_name == "delete_folder" or os.path.isdir(entity_path) else "file"
            entities.append(_entity(kind, os.path.basename(entity_path.rstrip("\\/")) or entity_path,
                                    entity_path, 1, operation, created_at,
                                    {"deleted": True} if tool_name.startswith("delete_") else {"changed": True}))

    primary_path = ""
    folder_path = ""
    if isinstance(data, dict):
        primary_path = str(data.get("primary_path") or data.get("path") or path or "")
        folder_path = str(data.get("folder_path") or (
            primary_path if operation in {
                "inspect_storage_category", "browse_folder", "list_directory",
                "create_folder", "open_folder",
            } else ""
        ))
        if not folder_path and operation == "scan_user_files_by_category" and entities:
            first_path = str(entities[0].get("path") or "")
            if first_path:
                folder_path = os.path.dirname(first_path)
        if not folder_path and operation in {"open_in_explorer", "open_path_in_explorer"}:
            if data.get("path_type") == "folder":
                folder_path = primary_path
            elif primary_path:
                folder_path = os.path.dirname(primary_path)
    elif path:
        primary_path = str(path)
        if tool_name in {"list_directory", "browse_folder", "create_folder", "open_folder"}:
            folder_path = primary_path

    snapshot = {
        "tool": tool_name,
        "operation": operation,
        "arguments": arguments,
        "success": bool(success),
        "result": text,
        "structured_data": data if isinstance(data, (dict, list)) else None,
        "path": path,
        "primary_path": primary_path or path,
        "folder_path": folder_path,
        "entities": entities[:100],
        "count": data.get("match_count", data.get("count", len(entities))) if isinstance(data, dict) else len(entities),
        "list_result": list_result,
        "created_at": created_at,
        "expires_at": (datetime.fromisoformat(created_at) + timedelta(hours=6)).isoformat(),
    }
    return snapshot
