import json
import logging
from typing import Dict, List, Set, Any, Optional
from enum import Enum
from brain.ai.tools import CANONICAL_TOOL_SCHEMAS

logger = logging.getLogger(__name__)

class CapabilityCategory(str, Enum):
    CORE = "core"
    FILESYSTEM = "filesystem"
    OS_CONTROL = "os_control"
    WINDOWS = "windows"
    GUI_AUTOMATION = "gui_automation"
    VISION = "vision"
    TERMINAL = "terminal"
    KNOWLEDGE = "knowledge"
    BROWSER = "browser"
    SYSTEM = "system"

class Capability:
    """Metadata describing a cohesive set of tools or abilities."""
    
    def __init__(
        self,
        id: str,
        name: str,
        category: CapabilityCategory,
        description: str,
        tools: List[str],
        requires_internet: bool = False,
        offline_capable: bool = True,
        requires_gui: bool = False,
        resource_cost: str = "low", # 'low', 'medium', 'high'
        requires_confirmation: bool = False,
        tags: List[str] = None
    ):
        self.id = id
        self.name = name
        self.category = category
        self.description = description
        self.tools = tools
        self.requires_internet = requires_internet
        self.offline_capable = offline_capable
        self.requires_gui = requires_gui
        self.resource_cost = resource_cost
        self.requires_confirmation = requires_confirmation
        self.tags = tags or []

class CapabilityRegistry:
    """Central registry of Echo's capabilities."""
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(CapabilityRegistry, cls).__new__(cls)
            cls._instance._init()
        return cls._instance
        
    def _init(self):
        self.capabilities: Dict[str, Capability] = {}
        self._register_default_capabilities()
        
    def _register_default_capabilities(self):
        # 1. Core (always available, basic utilities)
        self.register(Capability(
            id="core_utils",
            name="Core Utilities",
            category=CapabilityCategory.CORE,
            description="Basic required tools like reminders.",
            tools=["set_reminder"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["remind", "timer", "schedule", "alert"]
        ))
        
        # 2. Browser
        self.register(Capability(
            id="browser_automation",
            name="Browser Agent",
            category=CapabilityCategory.BROWSER,
            description="Web browsing, searching, and interaction.",
            tools=[
                "open_url", "inspect_webpage", "click_web_element",
                "type_into_web_element", "read_webpage", "scroll_webpage", 
                "go_back", "search_web", "chrome_get_active_page"
            ],
            requires_internet=True,
            offline_capable=False,  # Can theoretically open local HTML, but usually web
            resource_cost="high",
            tags=["search", "web", "browser", "website", "http", "www", "duckduckgo", "google", "online", "download", "chrome", "page", "url", "youtube", "navigate", "site", "inspect"]
        ))
        
        # 3. File System
        self.register(Capability(
            id="filesystem_management",
            name="File System Management",
            category=CapabilityCategory.FILESYSTEM,
            description="Read, write, search, and manage local files and folders.",
            tools=[
                "create_word_document", "read_file", "write_file", "append_file",
                "create_folder", "list_directory", "search_files", "search_local_files",
                "search_files_anywhere", "scan_user_files_by_category",
                "rename_file", "move_file", "copy_file", "delete_file", "delete_folder",
                "open_file", "open_folder", "open_path_in_explorer"
            ],
            requires_internet=False,
            offline_capable=True,
            resource_cost="medium",
            requires_confirmation=False,
            tags=["file", "folder", "directory", "document", "txt", "docx", "write", "read", "save", "delete", "rename"]
        ))
        
        # 4. OS Control
        self.register(Capability(
            id="os_application_control",
            name="OS Application Control",
            category=CapabilityCategory.OS_CONTROL,
            description="Launch, close, and check status of desktop applications.",
            tools=["open_application", "close_application", "is_application_running", "open_folder_in_app"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["app", "application", "launch", "open", "run", "spotify", "chrome", "notepad", "vscode", "program", "close"]
        ))
        
        # 5. Windows Management
        self.register(Capability(
            id="window_management",
            name="Window Management",
            category=CapabilityCategory.WINDOWS,
            description="Focus, resize, minimize, maximize, and list OS windows.",
            tools=[
                "focus_window", "list_open_windows", "minimize_window", "maximize_window",
                "restore_window", "close_window", "move_resize_window", "get_active_window"
            ],
            requires_internet=False,
            offline_capable=True,
            requires_gui=True,
            resource_cost="low",
            tags=["window", "maximize", "minimize", "focus", "restore", "switch"]
        ))
        
        # 8. High-Level Workflows
        self.register(Capability(
            id="high_level_workflow",
            name="High-Level OS Workflow",
            category=CapabilityCategory.OS_CONTROL,
            description="Complex, multi-step smart application interactions (open + focus + inspect).",
            tools=["interact_with_application", "perform_cross_application_transfer", "safe_click_ui", "safe_type_ui"],
            requires_internet=False,
            offline_capable=True,
            requires_gui=True,
            resource_cost="medium",
            tags=["workflow", "interact", "smart", "transfer", "safe click", "safe type"]
        ))
        
        # 6. GUI Automation
        self.register(Capability(
            id="gui_automation",
            name="GUI Automation",
            category=CapabilityCategory.GUI_AUTOMATION,
            description="Safe UIA+OCR desktop Pilot automation, mouse and keyboard control, UI inspection.",
            tools=[
                "run_pilot_task", "stop_pilot_task", "pause_pilot_task", "resume_pilot_task",
                "click_at", "drag_to", "type_text", "press_key", "hotkey",
                "inspect_active_window_ui", "click_ui_element", "type_into_ui_element"
            ],
            requires_internet=False,
            offline_capable=True,
            requires_gui=True,
            resource_cost="medium",
            tags=["pilot", "click", "type", "mouse", "keyboard", "ui", "inspect window", "button", "automation"]
        ))
        
        # 7. Vision
        self.register(Capability(
            id="screen_vision",
            name="Screen Vision",
            category=CapabilityCategory.VISION,
            description="Capture and analyze the screen locally using Ollama vision models or local OCR fallback.",
            tools=["describe_screen_locally", "describe_screen", "analyze_screen", "find_on_screen"],
            requires_internet=False,
            offline_capable=True,
            requires_gui=True,
            resource_cost="medium",
            tags=["look", "see", "screenshot", "screen", "visual", "where is", "read the screen", "whats on my screen"]
        ))
        
        # 8. Terminal
        self.register(Capability(
            id="terminal_execution",
            name="Terminal Execution",
            category=CapabilityCategory.TERMINAL,
            description="Run one locally validated, bounded CMD or PowerShell command without requiring internet access.",
            tools=["execute_command"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="medium",
            requires_confirmation=False,
            tags=["cmd", "powershell", "terminal", "shell", "command", "run command", "run powershell", "run cmd", "systeminfo", "ipconfig", "tracert", "nslookup", "hostname", "whoami", "tasklist", "netstat", "dir", "get-process", "get-service", "get-computerinfo", "get-netadapter", "get-netipconfiguration", "get-nettcpconnection", "get-childitem", "get-item", "get-volume", "get-ciminstance", "get-date", "get-location", "get-command", "get-psdrive", "test-connection", "resolve-dnsname", "get-winevent"]
        ))
        
        # 9. Knowledge & Forensics
        self.register(Capability(
            id="knowledge_forensics",
            name="Knowledge and Forensics",
            category=CapabilityCategory.KNOWLEDGE,
            description="Search past knowledge and retrieve failure forensics.",
            tools=["get_recent_failures", "search_knowledge"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["failure", "error", "knowledge", "history", "why did it fail", "past"]
        ))
        
        # 10. Clipboard
        self.register(Capability(
            id="clipboard",
            name="Clipboard Access",
            category=CapabilityCategory.CORE, # Often needed alongside text
            description="Read and write OS clipboard.",
            tools=["read_clipboard_text", "read_clipboard", "write_clipboard"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["clipboard", "copy", "paste"]
        ))
        
        # 11. System State
        self.register(Capability(
            id="system_state",
            name="System State",
            category=CapabilityCategory.SYSTEM,
            description="Inspect actual local hardware, Windows, battery, CPU, and RAM state.",
            tools=["get_hardware_profile", "get_live_system_state", "get_system_information"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["system", "hardware", "battery", "cpu", "memory", "ram", "specs", "laptop specifications", "screen resolution", "gpu", "windows version", "state"]
        ))

        self.register(Capability(
            id="windows_administration",
            name="Windows Administration and Diagnostics",
            category=CapabilityCategory.SYSTEM,
            description="Local process, service, application, startup, environment, event, scheduled-task, and network inspection.",
            tools=["get_processes", "get_process_info", "get_top_memory_processes", "terminate_process",
                   "list_windows_services", "manage_windows_service", "list_installed_applications",
                   "inspect_application_installation", "list_startup_programs", "inspect_environment_variables",
                   "get_recent_windows_events", "list_scheduled_tasks", "get_network_adapters", "get_port_usage",
                   "get_dns_configuration", "test_network_reachability", "open_windows_settings"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["process", "processes", "ram usage", "cpu usage", "chrome processes", "python processes",
                  "pid", "terminate", "service", "windows update", "mongodb service", "installed applications",
                  "python installed", "java version", "ollama installed", "startup", "starts automatically",
                  "environment variable", "path", "java_home", "event log", "windows errors", "crash",
                  "scheduled tasks", "network adapter", "dns", "ping router", "google reachable", "internet not working",
                  "port", "listening port", "what is using port",
                  "settings", "bluetooth settings"]
        ))

        self.register(Capability(
            id="windows_storage_analysis",
            name="Windows Storage Analysis",
            category=CapabilityCategory.FILESYSTEM,
            description="Bounded local scans for largest folders, large files, folder size, and text-file comparison.",
            tools=["get_drive_info", "find_largest_files", "find_largest_folders", "find_large_files",
                   "get_folder_size", "get_file_info", "compare_text_files", "search_files_by_extension"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="medium",
            tags=["largest folders", "biggest folders", "what is using", "drive space", "files larger than",
                  "largest files on c", "space is downloads using", "desktop using", "file information", "file modified date",
                  "compare text files"]
        ))

        self.register(Capability(
            id="windows_local_inspection",
            name="Windows Local Inspection",
            category=CapabilityCategory.SYSTEM,
            description="Inspect and control local drive storage, files, processes, network adapters, Bluetooth, audio volume, brightness, Wi-Fi, and Echo's own resource usage without internet access.",
            tools=["get_drive_info", "analyze_drive_storage", "inspect_storage_category", "clear_storage_category", "get_storage_overview", "list_drives",
                   "find_largest_files", "search_files_by_extension", "browse_folder", "search_files_anywhere", "scan_user_files_by_category",
                   "get_top_memory_processes", "get_wifi_info", "get_bluetooth_status", "get_audio_status",
                   "get_brightness_status", "set_brightness", "set_volume", "set_mute",
                   "set_bluetooth_state", "set_wifi_state", "set_dark_mode", "media_control",
                   "shutdown_pc", "restart_pc", "cancel_scheduled_power", "sleep_pc", "hibernate_pc",
                   "lock_screen", "turn_off_display", "empty_recycle_bin", "open_windows_settings",
                   "get_power_and_battery_settings", "get_display_settings", "get_startup_apps",
                   "get_connected_bluetooth_devices", "set_power_mode", "set_battery_saver",
                   "set_night_light", "set_taskbar_autohide", "set_screen_timeout",
                   "get_echo_self_status", "get_network_info", "get_port_usage",
                   "list_directory", "search_files", "create_folder", "delete_folder", "delete_file",
                   "zip_path", "unzip_archive",
                   "open_file", "open_folder", "open_path_in_explorer", "open_in_explorer"],
            requires_internet=False,
            offline_capable=True,
            resource_cost="low",
            tags=["drive storage", "disk space", "drives", "largest files", "largest file", "downloads",
                  "desktop", "pdf", "wifi", "wi-fi", "wireless", "bluetooth", "volume", "muted", "brightness",
                  "processes", "process", "using the most ram", "ram processes", "network configuration",
                  "file explorer", "open the first", "open that file", "open that folder", "open downloads"]
        ))
        
        # 12. Browser
        self.register(Capability(
            id="browser",
            name="Browser and Web Navigation",
            category=CapabilityCategory.BROWSER,
            description="Control Chrome, navigate websites, inspect pages, and interact with web elements.",
            tools=[
                "open_url", "inspect_webpage", "click_web_element", "type_into_web_element",
                "read_webpage", "scroll_webpage", "go_back", "search_web", "new_tab",
                "close_tab", "list_tabs", "activate_tab", "get_browser_state",
                "chrome_list_tabs", "chrome_get_active_page", "chrome_open_tab",
                "chrome_switch_tab", "chrome_close_tab"
            ],
            requires_internet=True,
            offline_capable=False,
            resource_cost="medium",
            tags=["browser", "chrome", "web", "internet", "website", "url", "tab", "search", "google", "youtube", "navigate", "page"]
        ))

    def register(self, capability: Capability):
        self.capabilities[capability.id] = capability

    def select_capabilities_for_task(self, task_prompt: str, is_offline: bool = False) -> List[Capability]:
        """
        Lightweight deterministic capability selection.
        Avoids LLM calls to keep selection fast and token-efficient.
        """
        prompt = task_prompt.lower()
        selected = set()
        
        # Always include CORE category
        for cap in self.capabilities.values():
            if cap.category == CapabilityCategory.CORE:
                if not (is_offline and not cap.offline_capable):
                    selected.add(cap.id)
                    
        # Check tags for explicit intent
        for cap in self.capabilities.values():
            if is_offline and not cap.offline_capable:
                continue
                
            for tag in cap.tags:
                if tag in prompt:
                    # Token boundary check for simple words to avoid false positive
                    if len(tag) <= 4:
                        import re
                        if re.search(r'\b' + re.escape(tag) + r'\b', prompt):
                            selected.add(cap.id)
                            break
                    else:
                        selected.add(cap.id)
                        break
        
        # Heuristic fallback: if it has action intent but no capabilities triggered, inject safe basics
        from brain.ai.router import has_action_intent
        if len(selected) == len([c for c in self.capabilities.values() if c.category == CapabilityCategory.CORE]):
            if has_action_intent(prompt):
                if "filesystem_management" in self.capabilities:
                    selected.add("filesystem_management")
                if "os_application_control" in self.capabilities:
                    selected.add("os_application_control")
        
        return [self.capabilities[cid] for cid in selected]

    def get_schemas_for_capabilities(self, capabilities: List[Capability]) -> List[Dict[str, Any]]:
        """Returns the actual JSON schemas for the tools provided by the given capabilities."""
        tool_names = set()
        for cap in capabilities:
            tool_names.update(cap.tools)
            
        schemas = [s for s in CANONICAL_TOOL_SCHEMAS if s["function"]["name"] in tool_names]
        return schemas
        
    def get_tools_for_capabilities(self, capabilities: List[Capability]) -> List[Any]:
        """Returns the actual python function objects for the given capabilities."""
        tool_names = set()
        for cap in capabilities:
            tool_names.update(cap.tools)
            
        from brain.ai.tools import AVAILABLE_TOOLS
        tools = [t for t in AVAILABLE_TOOLS if t.__name__ in tool_names]
        return tools

    def get_all_schemas(self) -> List[Dict[str, Any]]:
        """Fallback to get all schemas if intelligent routing is bypassed."""
        return CANONICAL_TOOL_SCHEMAS
