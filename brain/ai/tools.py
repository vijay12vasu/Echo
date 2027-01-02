from brain.vision.analyzer import analyze_screen, find_on_screen
"""
Central registry of tools Echo is allowed to offer to the AI model.
"""

from execution.files import (
    create_word_document, read_file, write_file, append_file, create_folder,
    list_directory, search_files, rename_file, move_file, copy_file, delete_file, delete_folder,
    check_file_exists, get_file_info
)
from execution.reminders import set_reminder
from execution.applications import open_application, close_application, is_application_running
from execution.screen import describe_screen
from execution.windows import (
    focus_window, list_windows, minimize_window, maximize_window,
    restore_window, close_window, move_resize_window, get_active_window,
    get_screen_info
)
from execution.mouse import click, drag_to, scroll, move_cursor, get_cursor_position
from execution.keyboard import type_text, press_key, hotkey, copy_text, paste_text, select_all
from execution.ui_automation import (
    inspect_active_window_ui, click_ui_element, type_into_ui_element
)
from execution.terminal import execute_command
from execution.clipboard import read_clipboard, write_clipboard
from execution.forensics_tools import get_recent_failures
from execution.knowledge_tools import search_knowledge
from execution.chrome_native import (
    open_url, inspect_webpage, click_web_element, type_into_web_element,
    read_webpage, scroll_webpage, go_back, search_web,
    new_tab, close_tab, list_tabs, activate_tab, get_browser_state,
    chrome_list_tabs, chrome_get_active_page, chrome_open_tab,
    chrome_switch_tab, chrome_close_tab,
)
from execution.system import (
    get_hardware_profile, get_live_system_state, get_network_info,
    list_processes, get_process_info, terminate_process
)
from execution.windows_master import (
    get_drive_info, analyze_drive_storage, inspect_storage_category, clear_storage_category, get_storage_overview, list_drives,
    find_largest_files, search_files_by_extension,
    get_top_memory_processes, get_wifi_info, get_bluetooth_status, get_audio_status, get_brightness_status,
    set_brightness, set_volume, set_mute, set_bluetooth_state, set_wifi_state, get_echo_self_status,
    shutdown_pc, restart_pc, cancel_scheduled_power, sleep_pc, hibernate_pc, lock_screen, turn_off_display,
    set_dark_mode, media_control, empty_recycle_bin,
    get_system_information, get_processes, list_windows_services, manage_windows_service,
    list_installed_applications, inspect_application_installation, list_startup_programs,
    inspect_environment_variables, get_recent_windows_events, list_scheduled_tasks,
    get_network_adapters, get_dns_configuration, test_network_reachability,
    get_port_usage,
    find_largest_folders, find_large_files, get_folder_size, compare_text_files,
    open_windows_settings,
    get_power_and_battery_settings, get_display_settings, get_startup_apps, get_connected_bluetooth_devices,
    set_power_mode, set_battery_saver, set_night_light, set_taskbar_autohide, set_screen_timeout,
    read_clipboard_text, describe_screen_locally, look_at_screen, list_taskbar_apps, open_taskbar_app, run_pilot_task, stop_pilot_task, pause_pilot_task, resume_pilot_task,
)
from execution.open_items import open_file, open_folder, open_path_in_explorer, open_in_explorer
from execution.applications import open_folder_in_app
from execution.files import search_local_files, browse_folder, search_files_anywhere, scan_user_files_by_category, zip_path, unzip_archive
from execution.workflow import interact_with_application, perform_cross_application_transfer, safe_click_ui, safe_type_ui
from execution.documents import read_document_text, search_document, extract_document_metadata
from execution.terminal import execute_command


AVAILABLE_TOOLS = [
    execute_command,
    interact_with_application,
    perform_cross_application_transfer,
    safe_click_ui,
    safe_type_ui,
    set_reminder,
    open_application,
    close_application,
    is_application_running,
    open_folder_in_app,
    focus_window,
    list_windows,
    minimize_window,
    maximize_window,
    restore_window,
    close_window,
    move_resize_window,
    get_active_window,
    get_screen_info,
    click,
    drag_to,
    scroll,
    move_cursor,
    get_cursor_position,
    type_text,
    press_key,
    hotkey,
    copy_text,
    paste_text,
    select_all,
    read_file,
    write_file,
    append_file,
    create_word_document,
    create_folder,
    list_directory,
    search_files,
    search_local_files,
    rename_file,
    move_file,
    copy_file,
    delete_file,
    delete_folder,
    open_url, inspect_webpage, click_web_element, type_into_web_element, read_webpage, scroll_webpage, go_back, search_web,
    new_tab, close_tab, list_tabs, activate_tab,
    chrome_list_tabs, chrome_get_active_page, chrome_open_tab, chrome_switch_tab, chrome_close_tab,
    inspect_active_window_ui, click_ui_element, type_into_ui_element,
    read_clipboard,
    write_clipboard,
    get_hardware_profile,
    get_live_system_state,
    get_recent_failures,
    search_knowledge,
    read_document_text,
    search_document,
    extract_document_metadata,
    get_browser_state,
    get_network_info,
    list_processes,
    get_process_info,
    terminate_process,
    check_file_exists,
    get_file_info,
    get_drive_info,
    analyze_drive_storage,
    inspect_storage_category,
    clear_storage_category,
    get_storage_overview,
    list_drives,
    find_largest_files,
    search_files_by_extension,
    get_top_memory_processes,
    get_wifi_info,
    get_bluetooth_status,
    get_audio_status,
    get_brightness_status,
    set_brightness,
    set_volume,
    set_mute,
    set_bluetooth_state,
    set_wifi_state,
    set_dark_mode,
    media_control,
    shutdown_pc,
    restart_pc,
    cancel_scheduled_power,
    sleep_pc,
    hibernate_pc,
    lock_screen,
    turn_off_display,
    empty_recycle_bin,
    get_echo_self_status,
    open_file,
    open_folder,
    open_path_in_explorer,
    open_in_explorer,
    browse_folder,
    search_files_anywhere,
    scan_user_files_by_category,
    zip_path,
    unzip_archive,
    get_system_information,
    get_processes,
    list_windows_services,
    manage_windows_service,
    list_installed_applications,
    inspect_application_installation,
    list_startup_programs,
    inspect_environment_variables,
    get_recent_windows_events,
    list_scheduled_tasks,
    get_network_adapters,
    get_dns_configuration,
    test_network_reachability,
    get_port_usage,
    find_largest_folders,
    find_large_files,
    get_folder_size,
    compare_text_files,
    open_windows_settings,
    get_power_and_battery_settings,
    get_display_settings,
    get_startup_apps,
    get_connected_bluetooth_devices,
    set_power_mode,
    set_battery_saver,
    set_night_light,
    set_taskbar_autohide,
    set_screen_timeout,
    read_clipboard_text,
    describe_screen_locally,
    look_at_screen,
    list_taskbar_apps,
    open_taskbar_app,
    run_pilot_task,
    stop_pilot_task,
    pause_pilot_task,
    resume_pilot_task,
]

TOOL_FUNCTIONS = {tool.__name__: tool for tool in AVAILABLE_TOOLS}

CANONICAL_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Searches the web using a search engine and opens the resulting page in the browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The query to search for."
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "execute_command",
            "description": "Runs one bounded, allowlisted CMD or PowerShell command locally. Read-only commands run without confirmation; service, process, and other consequential commands require confirmation. Prefer safer Echo tools for supported file, process, service, and network tasks. Chained commands, scripts, Python execution, encoded commands, registry writes, firewall changes, and arbitrary executables are blocked. Results include stdout, stderr, exit code, timing, timeout, cancellation, truncation, and status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The command string to execute."
                    },
                    "session_id": {
                        "type": "string",
                        "description": "Optional task/session ID used to label and cancel this controlled command (letters, digits, dot, underscore, dash; max 64)."
                    },
                    "shell": {
                        "type": "string",
                        "enum": ["powershell", "cmd"],
                        "description": "The allowlisted shell to use. Defaults to PowerShell."
                    },
                    "cwd": {
                        "type": "string",
                        "description": "Optional explicitly requested working directory. If omitted, uses the current session CWD."
                    },
                    "timeout_seconds": {
                        "type": "integer",
                        "description": "Maximum execution time in seconds, from 1 to 120. Defaults to an operation-specific limit."
                    }
                },
                "required": [
                    "command"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_browser_state",
            "description": "Gets the current active tab state (URL, Title, ID) from the secure Chrome Extension.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "new_tab",
            "description": "Opens a URL in a new Chrome tab.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string"
                    }
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "close_tab",
            "description": "Closes the specified Chrome tab by ID, or the active tab if omitted.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tab_id": {
                        "type": "integer",
                        "description": "Optional tab ID to close."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_tabs",
            "description": "Lists all open Chrome tabs and their IDs.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "activate_tab",
            "description": "Switches to the specified Chrome tab by ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tab_id": {
                        "type": "integer"
                    }
                },
                "required": ["tab_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "chrome_list_tabs",
            "description": "Lists all open tabs across Chrome profiles and supported browsers (Edge, Brave, Firefox, Opera, Vivaldi).",
            "parameters": {
                "type": "object",
                "properties": {
                    "browser_filter": {
                        "type": "string",
                        "description": "Optional browser filter: chrome, edge, brave, firefox, opera, or vivaldi."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "chrome_get_active_page",
            "description": "Gets the active browser tab's title, URL, and sanitized readable text content without needing an extension.",
            "parameters": {
                "type": "object",
                "properties": {
                    "include_content": {
                        "type": "boolean",
                        "description": "Whether to extract sanitized visible page text (capped at 12,000 chars)."
                    },
                    "browser_filter": {
                        "type": "string",
                        "description": "Optional browser filter: chrome, edge, brave, firefox, opera, or vivaldi."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "chrome_open_tab",
            "description": "Opens a validated http:// or https:// URL in a browser tab.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The http:// or https:// URL to open."
                    },
                    "browser_filter": {
                        "type": "string",
                        "description": "Optional target browser: chrome, edge, brave, firefox, opera, or vivaldi."
                    }
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "chrome_switch_tab",
            "description": "Switches focus to an open browser tab by tab_id or title/URL/index query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tab_id": {
                        "type": "integer",
                        "description": "Optional Chrome tab ID."
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional case-insensitive title, URL, or tab index."
                    },
                    "browser_filter": {
                        "type": "string",
                        "description": "Optional browser filter."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "chrome_close_tab",
            "description": "Closes ONLY a single matched browser tab by tab_id, title query, or the active tab if omitted.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tab_id": {
                        "type": "integer",
                        "description": "Optional Chrome tab ID to close."
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional title query identifying the single tab to close."
                    },
                    "browser_filter": {
                        "type": "string",
                        "description": "Optional browser filter."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_word_document",
            "description": "Create a Word (.docx) document with real, well-written content about a topic, and open it automatically. Use this whenever the user asks to create, write, or save a Word document, report, or note as a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": "A short name for the file, without any extension (for example 'meeting_notes'). Do not include a folder path."
                    },
                    "title": {
                        "type": "string",
                        "description": "Heading text placed at the top of the document."
                    },
                    "topic": {
                        "type": "string",
                        "description": "A brief description of what the document should be about (e.g., 'Summary of recent AI news'). The AI will draft content based on this."
                    }
                },
                "required": [
                    "filename",
                    "title",
                    "topic"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "interact_with_application",
            "description": "High-level action: Safely opens or focuses an application and inspects its state. Use this instead of manually calling open_application -> focus_window -> inspect_active_window_ui.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string",
                        "description": "Name of the application to interact with (e.g., 'notepad')."
                    },
                    "objective": {
                        "type": "string",
                        "description": "The goal you want to achieve in this application."
                    }
                },
                "required": ["app_name", "objective"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "perform_cross_application_transfer",
            "description": "Sets up a context for moving data between two applications.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source_app": {
                        "type": "string",
                        "description": "Application to copy from."
                    },
                    "target_app": {
                        "type": "string",
                        "description": "Application to paste/insert to."
                    },
                    "transfer_goal": {
                        "type": "string",
                        "description": "What exactly you are trying to transfer."
                    }
                },
                "required": ["source_app", "target_app", "transfer_goal"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "safe_click_ui",
            "description": "Clicks a UI element safely, ensuring the target application is still active.",
            "parameters": {
                "type": "object",
                "properties": {
                    "echo_id": {
                        "type": "string",
                        "description": "The ID of the UI element to click."
                    },
                    "expected_app": {
                        "type": "string",
                        "description": "The application you expect to be focused (e.g., 'notepad')."
                    }
                },
                "required": ["echo_id", "expected_app"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "safe_type_ui",
            "description": "Types text into a UI element safely, ensuring the target application is still active.",
            "parameters": {
                "type": "object",
                "properties": {
                    "echo_id": {
                        "type": "string",
                        "description": "The ID of the UI element."
                    },
                    "text": {
                        "type": "string",
                        "description": "Text to type."
                    },
                    "expected_app": {
                        "type": "string",
                        "description": "The application you expect to be focused."
                    }
                },
                "required": ["echo_id", "text", "expected_app"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": "Schedule a reminder that Echo will bring up on its own once it's due. Use this whenever the user asks to be reminded, notified, or told something at a later time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "What Echo should say when the reminder fires."
                    },
                    "when": {
                        "type": "string",
                        "description": "When to remind the user. Either a clock time today (e.g. '2pm', '14:30') or a relative offset (e.g. 'in 20 minutes', 'in 1 hour')."
                    }
                },
                "required": [
                    "message",
                    "when"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_application",
            "description": "Opens a desktop application by name (e.g. 'chrome', 'notepad', 'vscode', 'spotify'). Use this whenever the user asks to open, launch, or start an application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string",
                        "description": "Name of the application to open."
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "focus_window",
            "description": "Brings an already-open window to the front and gives it focus, by partial name match (e.g. 'chrome', 'notepad', 'vs code'). Use this when the user asks to switch to, bring up, or focus a specific already-open window or app. Does not launch anything new - use open_application for that.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string",
                        "description": "Name or partial name of the window to focus."
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_open_windows",
            "description": "Lists the titles of all currently open windows. Use this when the user asks what windows/apps they currently have open.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "click_at",
            "description": "Moves the real mouse to (x, y) screen coordinates and clicks. Requires exact coordinates - Echo cannot yet see the screen and figure out coordinates itself, so only use this if the user gave you a specific location or you already know it from context. Always requires the user's confirmation before it runs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {
                        "type": "integer",
                        "description": "X coordinate on screen."
                    },
                    "y": {
                        "type": "integer",
                        "description": "Y coordinate on screen."
                    },
                    "button": {
                        "type": "string",
                        "description": "'left', 'right', or 'middle'. Defaults to 'left'."
                    },
                    "clicks": {
                        "type": "integer",
                        "description": "1 for a single click, 2 for a double-click. Defaults to 1."
                    }
                },
                "required": [
                    "x",
                    "y"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "drag_to",
            "description": "Drags the mouse from its current position to (x, y). Always requires the user's confirmation before it runs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {
                        "type": "integer",
                        "description": "Target X coordinate."
                    },
                    "y": {
                        "type": "integer",
                        "description": "Target Y coordinate."
                    }
                },
                "required": [
                    "x",
                    "y"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "description": "Scrolls the mouse wheel. Positive scrolls up, negative scrolls down.",
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {
                        "type": "integer",
                        "description": "Positive = up, negative = down."
                    }
                },
                "required": [
                    "amount"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Types text on the real keyboard, wherever the cursor currently is focused. Always requires the user's confirmation before it runs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "The text to type."
                    }
                },
                "required": [
                    "text"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "press_key",
            "description": "Presses a single named key (e.g. 'enter', 'tab', 'esc', 'backspace'). Always requires the user's confirmation before it runs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Name of the key to press."
                    }
                },
                "required": [
                    "key"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "hotkey",
            "description": "Presses a key combination together, e.g. ['ctrl', 'c'] for copy. Always requires the user's confirmation before it runs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {
                        "type": "array",
                        "items": {
                            "type": "string"
                        },
                        "description": "Keys to press together, e.g. ['ctrl', 'c']."
                    }
                },
                "required": [
                    "keys"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "close_application",
            "description": "Closes an application gracefully or forcefully by name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "is_application_running",
            "description": "Checks if an application is currently running.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "minimize_window",
            "description": "Minimizes a window by partial title match.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "maximize_window",
            "description": "Maximizes a window by partial title match.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "restore_window",
            "description": "Restores a minimized or maximized window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "close_window",
            "description": "Closes a window by partial title match.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "move_resize_window",
            "description": "Moves and/or resizes a window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string"
                    },
                    "x": {
                        "type": "integer"
                    },
                    "y": {
                        "type": "integer"
                    },
                    "width": {
                        "type": "integer"
                    },
                    "height": {
                        "type": "integer"
                    }
                },
                "required": [
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_active_window",
            "description": "Returns the title of the currently focused/active OS window.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "move_to",
            "description": "Moves the OS cursor to absolute screen coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {
                        "type": "integer"
                    },
                    "y": {
                        "type": "integer"
                    },
                    "duration": {
                        "type": "number",
                        "description": "Time in seconds"
                    }
                },
                "required": [
                    "x",
                    "y"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "copy_text",
            "description": "Sends Ctrl+C to copy selected text to the clipboard.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "paste_text",
            "description": "Sends Ctrl+V to paste text from the clipboard.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "select_all",
            "description": "Sends Ctrl+A to select all content in the current focus.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_clipboard",
            "description": "Reads text from the OS clipboard.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_clipboard",
            "description": "Writes text to the OS clipboard.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string"
                    }
                },
                "required": [
                    "text"
                ]
            }
        }
    },

    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Reads the contents of a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Writes content to a file. For user folders, pass logical paths such as Desktop\\name.txt or Downloads\\name.txt; do not guess a C:\\Users profile path. Requires overwrite=True to overwrite.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "content": {
                        "type": "string"
                    },
                    "overwrite": {
                        "type": "boolean"
                    }
                },
                "required": [
                    "path",
                    "content"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "append_file",
            "description": "Appends content to the end of a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "content": {
                        "type": "string"
                    }
                },
                "required": [
                    "path",
                    "content"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_folder",
            "description": "Creates a new folder/directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "Lists contents of a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Searches for files matching a query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {
                        "type": "string"
                    },
                    "query": {
                        "type": "string"
                    }
                },
                "required": [
                    "directory",
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "rename_file",
            "description": "Renames a file or folder. User folders may be addressed with logical paths such as Desktop\\old.txt; do not guess a C:\\Users profile path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "old_path": {
                        "type": "string"
                    },
                    "new_path": {
                        "type": "string"
                    }
                },
                "required": [
                    "old_path",
                    "new_path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "move_file",
            "description": "Moves a file or folder. User folders may be addressed with logical paths such as Desktop\\name.txt or Downloads\\name.txt; do not guess a C:\\Users profile path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string"
                    },
                    "destination": {
                        "type": "string"
                    }
                },
                "required": [
                    "source",
                    "destination"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "copy_file",
            "description": "Copies a file to a new location. User folders may be addressed with logical paths such as Desktop\\name.txt or Downloads\\name.txt; do not guess a C:\\Users profile path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string"
                    },
                    "destination": {
                        "type": "string"
                    }
                },
                "required": [
                    "source",
                    "destination"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "Deletes a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_folder",
            "description": "Deletes a folder and all its contents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_failures",
            "description": "Retrieves recent historical failures and forensics analysis to help understand why previous tasks or actions failed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Number of recent failures to retrieve. Default is 5."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "Searches the local project's knowledge base using keyword and semantic retrieval. Use this to find information about the project's architecture, documentation, files, or existing code logic. Do NOT use this for generic knowledge that the LLM already knows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query (e.g., 'how does recovery system work')."
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Opens a URL in the user's active Chrome browser via the secure extension. Use this whenever the user asks to navigate to a website or open a link.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string"
                    }
                },
                "required": [
                    "url"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_webpage",
            "description": "Returns a semantic summary of the current webpage including interactive elements and their echo_ids.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "click_web_element",
            "description": "Clicks a web element identified by its echo_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "echo_id": {
                        "type": "string"
                    },
                    "is_consequential_action": {
                        "type": "boolean",
                        "description": "Must be True if this click performs a final submit, payment, transfer, purchase, or major account change."
                    }
                },
                "required": [
                    "echo_id"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type_into_web_element",
            "description": "Types text into a web element identified by its echo_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "echo_id": {
                        "type": "string"
                    },
                    "text": {
                        "type": "string"
                    },
                    "is_consequential_action": {
                        "type": "boolean",
                        "description": "Must be True if typing this text constitutes a final consequential action (e.g. entering a password or confirming a transfer)."
                    }
                },
                "required": [
                    "echo_id",
                    "text"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_webpage",
            "description": "Reads the visible text of the current webpage.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_active_window_ui",
            "description": "Returns a structured semantic summary of the interactive elements in the currently active OS window.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "click_ui_element",
            "description": "Clicks an OS UI element by searching for its semantic description in the active window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "element_description": {
                        "type": "string",
                        "description": "A JSON string describing the target element (e.g. '{\"type\": \"Button\", \"name\": \"Save\"}'). You may also just provide the name of the element as a plain string."
                    },
                    "is_consequential_action": {
                        "type": "boolean",
                        "description": "Must be True if this click performs a final submit, payment, transfer, purchase, or major account change."
                    }
                },
                "required": [
                    "element_description"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type_into_ui_element",
            "description": "Types text into an OS UI element by searching for its semantic description in the active window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "element_description": {
                        "type": "string",
                        "description": "A JSON string describing the target element (e.g. '{\"type\": \"Edit\", \"name\": \"Username\"}'). You may also just provide the name of the element as a plain string."
                    },
                    "text": {
                        "type": "string"
                    },
                    "is_consequential_action": {
                        "type": "boolean",
                        "description": "Must be True if typing this text constitutes a final consequential action (e.g. entering a password or confirming a transfer)."
                    }
                },
                "required": [
                    "element_description",
                    "text"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "scroll_webpage",
            "description": "Scrolls the current webpage 'up' or 'down'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string"
                    }
                },
                "required": [
                    "direction"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "go_back",
            "description": "Navigates back in browser history.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_hardware_profile",
            "description": "Gets static hardware information like CPU, RAM capacity, GPU, NPU, and Windows version.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_live_system_state",
            "description": "Gets live system stats like CPU usage, RAM usage, Battery percentage, and charging state.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_folder_in_app",
            "description": "Opens a specific folder path in an application (e.g., VS Code or Eclipse).",
            "parameters": {
                "type": "object",
                "properties": {
                    "folder_path": {
                        "type": "string"
                    },
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "folder_path",
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_local_files",
            "description": "Searches the local filesystem for files or folders matching a query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "directory": {
                        "type": "string",
                        "description": "Optional directory to limit search"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_document_text",
            "description": "Reads structured content from a PDF, Excel, or CSV document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "section": {
                        "type": "string",
                        "description": "Optional page number for PDFs or sheet name for Excel."
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "extract_document_metadata",
            "description": "Retrieves metadata such as author, page count, or sheet names from a document.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_document",
            "description": "Searches for a specific text query within a PDF, Excel, or CSV document and returns the surrounding context.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "query": {
                        "type": "string"
                    }
                },
                "required": [
                    "path",
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_network_info",
            "description": "Gets basic network interface and connection information.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_processes",
            "description": "Lists currently running processes with their PIDs.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_process_info",
            "description": "Gets detailed information for a specific process by PID or exact name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "identifier": {
                        "type": "string",
                        "description": "The PID or exact name of the process."
                    }
                },
                "required": ["identifier"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "terminate_process",
            "description": "Terminates a process by PID or exact name. Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "identifier": {
                        "type": "string",
                        "description": "The PID or exact name of the process to terminate."
                    }
                },
                "required": ["identifier"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_file_exists",
            "description": "Checks if a file or directory exists at the given path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_file_info",
            "description": "Gets basic metadata about a file or directory (size, creation time, modification time).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": ["path"]
            }
        }
    }
    ,{
        "type": "function", "function": {
            "name": "get_drive_info", "description": "Returns actual total, used, free and percent capacity for a local drive.",
            "parameters": {"type": "object", "properties": {"drive": {"type": "string", "description": "Drive letter such as C: or C:\\; defaults to C:."}}, "required": [], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "find_largest_files", "description": "Finds the largest files beneath a specified local directory with bounded traversal.",
            "parameters": {"type": "object", "properties": {"directory": {"type": "string"}, "limit": {"type": "integer"}, "max_entries": {"type": "integer"}, "timeout_seconds": {"type": "number"}}, "required": ["directory"], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "search_files_by_extension", "description": "Searches a local directory recursively for files with an extension such as .pdf.",
            "parameters": {"type": "object", "properties": {"directory": {"type": "string"}, "extension": {"type": "string"}, "max_entries": {"type": "integer"}, "timeout_seconds": {"type": "number"}}, "required": ["directory"], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "get_top_memory_processes", "description": "Returns running processes sorted by resident memory use.",
            "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}}, "required": [], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "get_wifi_info", "description": "Reads local Wi-Fi adapter, connection, SSID and signal details without internet access.",
            "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "open_file", "description": "Validates an existing local file and opens it with the Windows default associated application.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "open_folder", "description": "Validates an existing local folder and opens it in Windows File Explorer.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}
        }
    },
    {
        "type": "function", "function": {
            "name": "open_path_in_explorer", "description": "Opens a validated local path in Explorer, selecting it when it is a file.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}
        }
    },
    {"type": "function", "function": {"name": "get_system_information", "description": "Returns actual local OS, CPU, RAM, GPU, screen and battery details.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_processes", "description": "Lists local processes filtered by name and sorted by memory or CPU.", "parameters": {"type": "object", "properties": {"name_query": {"type": "string"}, "sort_by": {"type": "string", "enum": ["memory", "cpu"]}, "limit": {"type": "integer"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_windows_services", "description": "Read-only, bounded listing of Windows services.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "state": {"type": "string", "enum": ["all", "running", "stopped"]}, "limit": {"type": "integer"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "manage_windows_service", "description": "Start, stop, or restart one exact Windows service; ToolExecutor requires confirmation and the tool verifies the final state.", "parameters": {"type": "object", "properties": {"service_name": {"type": "string"}, "action": {"type": "string", "enum": ["start", "stop", "restart"]}}, "required": ["service_name", "action"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_installed_applications", "description": "Reads installed application names and versions from local uninstall registry entries.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "inspect_application_installation", "description": "Checks whether Python, Java, or Ollama is installed and reports its local version.", "parameters": {"type": "object", "properties": {"app_name": {"type": "string", "enum": ["python", "java", "ollama"]}}, "required": ["app_name"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_startup_programs", "description": "Read-only listing of Windows Run entries and Startup-folder items.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "inspect_environment_variables", "description": "Lists local environment variables; secret-like variable values are redacted.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_recent_windows_events", "description": "Returns a bounded number of recent critical/error/warning events from System or Application logs.", "parameters": {"type": "object", "properties": {"level": {"type": "string", "enum": ["critical", "error", "warning"]}, "log_name": {"type": "string", "enum": ["System", "Application"]}, "limit": {"type": "integer"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_scheduled_tasks", "description": "Read-only, bounded inspection of Windows scheduled tasks.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_network_adapters", "description": "Reads local network adapter status and assigned addresses without an internet request.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_dns_configuration", "description": "Reads local DNS adapter configuration; does not test internet reachability.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "test_network_reachability", "description": "Explicitly pings router (local network) or Google (internet-dependent); reports when no attempt was made.", "parameters": {"type": "object", "properties": {"target": {"type": "string", "enum": ["router", "google", "internet"]}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "find_largest_folders", "description": "Estimates the largest folders under a bounded scan and timeout.", "parameters": {"type": "object", "properties": {"directory": {"type": "string"}, "limit": {"type": "integer"}, "max_entries": {"type": "integer"}, "timeout_seconds": {"type": "number"}}, "required": ["directory"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "find_large_files", "description": "Finds files at or above a byte threshold using bounded local traversal.", "parameters": {"type": "object", "properties": {"directory": {"type": "string"}, "minimum_bytes": {"type": "integer"}, "limit": {"type": "integer"}, "max_entries": {"type": "integer"}, "timeout_seconds": {"type": "number"}}, "required": ["directory"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_folder_size", "description": "Calculates a folder's size under bounded traversal and timeout.", "parameters": {"type": "object", "properties": {"directory": {"type": "string"}, "max_entries": {"type": "integer"}, "timeout_seconds": {"type": "number"}}, "required": ["directory"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "compare_text_files", "description": "Compares two existing text files with bounded reads and returns a concise diff.", "parameters": {"type": "object", "properties": {"path_a": {"type": "string"}, "path_b": {"type": "string"}, "max_bytes": {"type": "integer"}}, "required": ["path_a", "path_b"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "open_windows_settings", "description": "Opens a fixed allowlist of Windows Settings pages.", "parameters": {"type": "object", "properties": {"page": {"type": "string", "enum": ["home", "bluetooth", "network", "wifi", "wi-fi", "windows update", "update", "display", "sound", "audio", "apps", "battery", "power", "storage", "personalization", "theme", "privacy", "default apps", "taskbar", "notifications", "startup", "about"]}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_port_usage", "description": "Reads local TCP and UDP connections for one port and reports process/PID where available. This does not contact the network.", "parameters": {"type": "object", "properties": {"port": {"type": "integer", "minimum": 1, "maximum": 65535}}, "required": ["port"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_bluetooth_status", "description": "Reads local Windows Bluetooth radio state (On/Off) and connected Bluetooth devices without internet access.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_audio_status", "description": "Reads local Windows master audio output volume percentage and mute state without internet access.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_brightness_status", "description": "Reads current local display brightness percentage without internet access.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_brightness", "description": "Sets local Windows display brightness percentage (0 to 100).", "parameters": {"type": "object", "properties": {"level": {"type": "integer", "minimum": 0, "maximum": 100}}, "required": ["level"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_volume", "description": "Sets local Windows master audio output volume percentage (0 to 100).", "parameters": {"type": "object", "properties": {"level": {"type": "integer", "minimum": 0, "maximum": 100}}, "required": ["level"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_mute", "description": "Mutes or unmutes local Windows default audio output.", "parameters": {"type": "object", "properties": {"muted": {"type": "boolean"}}, "required": ["muted"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_bluetooth_state", "description": "Turns local Windows Bluetooth radio ON or OFF.", "parameters": {"type": "object", "properties": {"enabled": {"type": "boolean"}}, "required": ["enabled"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_wifi_state", "description": "Turns local Windows Wi-Fi radio ON or OFF.", "parameters": {"type": "object", "properties": {"enabled": {"type": "boolean"}}, "required": ["enabled"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_echo_self_status", "description": "Reads Echo's own process RAM/CPU, local llama-server usage, and memory counts.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "analyze_drive_storage", "description": "Read-only bounded scan of a local drive (C:, D:, etc.) reporting safe-to-clean caches/junk/Recycle Bin and large user files/folders.", "parameters": {"type": "object", "properties": {"drive": {"type": "string", "description": "Drive letter such as C or D; defaults to C."}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "inspect_storage_category", "description": "Read-only local drill-down explaining a storage or cache category (e.g. User Temp, Windows Temp, Crash Dumps, pip Cache, npm Cache, uv Cache, Recycle Bin), its path, file count, and largest items.", "parameters": {"type": "object", "properties": {"category": {"type": "string", "description": "Storage category or folder name from a drive scan."}, "drive": {"type": "string", "description": "Drive letter such as C or D; defaults to C."}}, "required": ["category"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "clear_storage_category", "description": "Safely clears an allowlisted junk or cache category (User Temp, Windows Temp, Crash Dumps, pip/npm/uv Cache, Recycle Bin); requires user confirmation.", "parameters": {"type": "object", "properties": {"category": {"type": "string", "description": "Allowlisted junk/cache category name."}, "drive": {"type": "string", "description": "Drive letter such as C or D; defaults to C."}}, "required": ["category"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_storage_overview", "description": "Reads storage totals and free space across all local mounted drives without internet access.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_drives", "description": "Lists all mounted local and external drives with letter, label, type, free/total GB.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "open_in_explorer", "description": "Opens any existing folder in Windows File Explorer or highlights a file (/select).", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "select": {"type": "boolean"}}, "required": ["path"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "browse_folder", "description": "Lists subfolders and files with sizes and modified dates across any readable local/external drive or folder.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "sort_by": {"type": "string", "enum": ["name", "size", "modified"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, "required": ["path"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "search_files_anywhere", "description": "Fast bounded search for files or folders across a specified drive/folder or across user folders and mounted drives.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "root": {"type": "string"}, "max_results": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": ["query"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "scan_user_files_by_category", "description": "Fast local scanner for user files by everyday category (movies, videos, music, photos, pdfs, documents, installers) across PC drives or a specific folder/drive.", "parameters": {"type": "object", "properties": {"category": {"type": "string"}, "scope": {"type": "string"}, "max_results": {"type": "integer", "minimum": 1, "maximum": 200}, "min_size_mb": {"type": "number", "minimum": 0}, "deep": {"type": "boolean"}}, "required": ["category"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "zip_path", "description": "Creates a zip archive from a local file or folder safely.", "parameters": {"type": "object", "properties": {"source": {"type": "string"}, "destination": {"type": "string"}}, "required": ["source"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "unzip_archive", "description": "Safely extracts a zip archive into a destination folder with Zip-Slip protection.", "parameters": {"type": "object", "properties": {"archive_path": {"type": "string"}, "destination": {"type": "string"}}, "required": ["archive_path"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "shutdown_pc", "description": "Shuts down the Windows PC after optional delay (requires user confirmation).", "parameters": {"type": "object", "properties": {"delay_seconds": {"type": "integer", "minimum": 0, "maximum": 86400}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "restart_pc", "description": "Restarts the Windows PC after optional delay (requires user confirmation).", "parameters": {"type": "object", "properties": {"delay_seconds": {"type": "integer", "minimum": 0, "maximum": 86400}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "cancel_scheduled_power", "description": "Cancels a pending Windows shutdown or restart.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "sleep_pc", "description": "Puts the Windows laptop/PC to sleep.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "hibernate_pc", "description": "Hibernates the Windows laptop/PC.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "lock_screen", "description": "Locks the Windows session immediately.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "turn_off_display", "description": "Turns off the Windows display monitor.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_dark_mode", "description": "Toggles Windows 11 App & System Light/Dark mode.", "parameters": {"type": "object", "properties": {"enabled": {"type": "boolean"}}, "required": ["enabled"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "media_control", "description": "Sends Windows media playback controls (play_pause, next, previous, stop).", "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}}, "required": ["action"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "empty_recycle_bin", "description": "Empties the Windows Recycle Bin (requires user confirmation).", "parameters": {"type": "object", "properties": {"drive": {"type": "string"}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_power_and_battery_settings", "description": "Reads active Windows power plan/mode, Battery Saver state, plugged-in status, and screen/sleep timeouts.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_display_settings", "description": "Reads current screen resolution, refresh rate (Hz), scale factor, and Dark/Light theme mode.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_startup_apps", "description": "Lists apps configured to run on Windows startup (Registry Run keys and Startup folders).", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_connected_bluetooth_devices", "description": "Lists connected and paired Bluetooth devices alongside radio status.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_power_mode", "description": "Switches Windows power plan/mode (power_saver, balanced, performance).", "parameters": {"type": "object", "properties": {"mode": {"type": "string", "enum": ["power_saver", "balanced", "performance"]}}, "required": ["mode"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_battery_saver", "description": "Turns Windows Battery Saver threshold ON or OFF cleanly or opens Battery Saver settings if plugged in.", "parameters": {"type": "object", "properties": {"enabled": {"type": "boolean"}}, "required": ["enabled"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_night_light", "description": "Toggles Windows Night Light or opens Night Light settings if OS restricts direct toggling.", "parameters": {"type": "object", "properties": {"enabled": {"type": "boolean"}}, "required": ["enabled"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_taskbar_autohide", "description": "Enables or disables automatic hiding of the Windows 11 taskbar.", "parameters": {"type": "object", "properties": {"enabled": {"type": "boolean"}}, "required": ["enabled"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_screen_timeout", "description": "Sets AC and DC Windows display screen timeout in minutes (0 = Never).", "parameters": {"type": "object", "properties": {"minutes": {"type": "integer", "minimum": 0, "maximum": 480}}, "required": ["minutes"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "read_clipboard_text", "description": "Reads local Windows clipboard text safely without contacting any cloud service.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "describe_screen_locally", "description": "Captures the local desktop screen and analyzes it using local Ollama vision or local OCR fallback.", "parameters": {"type": "object", "properties": {"question": {"type": "string", "description": "Question about what is currently visible on the screen."}}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "look_at_screen", "description": "Read-only local inspection of the active non-Echo window title and local WinRT OCR text (automatically hides Echo chatbox and scrubs secrets; skips sensitive password/UAC/banking screens).", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_taskbar_apps", "description": "Read-only local inspection of Windows 11 taskbar apps sorted left-to-right (slots 1..N) via UIA or visible window fallback.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "open_taskbar_app", "description": "Open or focus a pinned/running Windows 11 taskbar app by app name (e.g. 'WhatsApp', 'Brave') or slot number ('1'..'9') using Win+1..9.", "parameters": {"type": "object", "properties": {"app_or_slot": {"type": "string", "description": "App name on the taskbar or 1-based slot number 1-9."}}, "required": ["app_or_slot"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "run_pilot_task", "description": "Runs Safe Windows Pilot GUI automation step-by-step using local UIA + WinRT OCR with password/banking blocks, CAPTCHA/2FA auto-pause checkpoints, risky click confirmation gates, and Esc kill switch.", "parameters": {"type": "object", "properties": {"instruction": {"type": "string"}, "max_steps": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["instruction"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "stop_pilot_task", "description": "Immediately aborts any active Windows Pilot GUI task.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "pause_pilot_task", "description": "Pauses the currently running Windows Pilot GUI task.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "resume_pilot_task", "description": "Resumes the paused Windows Pilot GUI task.", "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}}
]
