"""
Opens a desktop application by name using tiered dynamic discovery.
No hardcoded paths. Caches successful discoveries for fast offline execution.
"""

import os
import json
import winreg
import shutil
import subprocess
import psutil

try:
    import win32com.client
    HAS_WIN32COM = True
except ImportError:
    HAS_WIN32COM = False

from config.constants import DATABASE_DIR

APP_CACHE_FILE = os.path.join(DATABASE_DIR, "app_cache.json")

# Simple fallback for things that might not be registered nicely
APP_ALIASES = {
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "edge": "msedge.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "task manager": "taskmgr.exe",
    "paint": "mspaint.exe",
}

def _load_cache() -> dict:
    if os.path.exists(APP_CACHE_FILE):
        try:
            with open(APP_CACHE_FILE, "r") as f:
                return json.load(f)
        except:
            return {}
    return {}

def _save_cache(cache: dict):
    try:
        os.makedirs(os.path.dirname(APP_CACHE_FILE), exist_ok=True)
        with open(APP_CACHE_FILE, "w") as f:
            json.dump(cache, f)
    except:
        pass

def discover_application(app_name: str) -> str:
    """Finds the absolute path to an executable using a tiered search."""
    app_name_lower = str(app_name or "").lower().strip()
    if (not app_name_lower or len(app_name_lower) > 80
            or any(char in app_name_lower for char in ("/", "\\", ":"))
            or app_name_lower.endswith((".exe", ".bat", ".cmd", ".ps1"))):
        return None
    
    # Check simple aliases first for built-in windows tools
    if app_name_lower in APP_ALIASES:
        path = shutil.which(APP_ALIASES[app_name_lower])
        if path: return path
    
    # 1. Check cache
    cache = _load_cache()
    if app_name_lower in cache:
        cached_path = cache[app_name_lower]
        if os.path.exists(cached_path):
            return cached_path
            
    # Normalize
    search_name = app_name_lower
    if search_name == "chrome": search_name = "google chrome"
    if search_name in ("vscode", "vs code"): search_name = "visual studio code"
    
    found_path = None
    
    # 2. Check Registry App Paths
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                subkey_name = winreg.EnumKey(key, i)
                if search_name in subkey_name.lower() or app_name_lower in subkey_name.lower():
                    with winreg.OpenKey(key, subkey_name) as subkey:
                        try:
                            val = winreg.QueryValue(subkey, None)
                            if val and os.path.exists(val):
                                found_path = val
                                break
                        except:
                            pass
    except Exception:
        pass
        
    if found_path:
        cache[app_name_lower] = found_path
        _save_cache(cache)
        return found_path
        
    # 3. Check Start Menu
    if HAS_WIN32COM:
        start_menu_dirs = [
            os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
            os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")
        ]
        try:
            shell = win32com.client.Dispatch("WScript.Shell")
            for d in start_menu_dirs:
                if not os.path.exists(d): continue
                for root, dirs, files in os.walk(d):
                    for f in files:
                        if f.endswith(".lnk"):
                            if search_name in f.lower() or app_name_lower in f.lower():
                                try:
                                    shortcut = shell.CreateShortCut(os.path.join(root, f))
                                    target = shortcut.Targetpath
                                    if target and target.endswith(".exe") and os.path.exists(target):
                                        found_path = target
                                        break
                                except:
                                    pass
                    if found_path: break
                if found_path: break
        except Exception:
            pass
            
    if found_path:
        cache[app_name_lower] = found_path
        _save_cache(cache)
        return found_path
        
    # 4. Check PATH
    exe_name = app_name_lower if app_name_lower.endswith(".exe") else f"{app_name_lower}.exe"
    path = shutil.which(exe_name)
    if path:
        cache[app_name_lower] = path
        _save_cache(cache)
        return path
        
    return None

def open_application(app_name: str, arguments: str = None) -> str:
    """Opens a desktop application by dynamically discovering its path, optionally passing arguments."""
    app_name = str(app_name or "").strip()
    # Models may name a friendly app, but executable paths and explicit binaries
    # are never accepted as launch targets. Resolution stays in the approved
    # alias/registry/Start Menu/PATH discovery layer.
    if (not app_name or len(app_name) > 80 or any(char in app_name for char in ("/", "\\", ":"))
            or app_name.lower().endswith((".exe", ".bat", ".cmd", ".ps1"))):
        return "Application launch requires a friendly registered application name; executable paths are not accepted."
    if arguments:
        return "Application launch arguments are disabled; ask to open the application by its friendly name."
    exe_path = discover_application(app_name)
    
    if not exe_path:
        return f"Couldn't find {app_name} installed at any known location."
        
    try:
        import time
        if arguments:
            subprocess.Popen([exe_path, arguments])
            # Verify process spawned
            for _ in range(10):
                if is_application_running(app_name):
                    return f"Opened {app_name} with arguments."
                time.sleep(0.5)
            return f"Attempted to open {app_name} with arguments, but could not verify it is running."
        else:
            subprocess.Popen([exe_path])
            # Verify process spawned
            for _ in range(10):
                if is_application_running(app_name):
                    return f"Opened {app_name}."
                time.sleep(0.5)
            return f"Attempted to open {app_name}, but could not verify it is running."
    except Exception as e:
        return f"Couldn't open {app_name}: {e}"

def open_folder_in_app(folder_path: str, app_name: str) -> str:
    """Opens a specific folder path in an application (e.g. VS Code)."""
    if not os.path.exists(folder_path):
        return f"Folder not found: {folder_path}"
        
    exe_path = discover_application(app_name)
    if not exe_path:
        return f"Couldn't find {app_name} installed."
        
    try:
        subprocess.Popen([exe_path, folder_path])
        return f"Opened {folder_path} in {app_name}."
    except Exception as e:
        return f"Couldn't open folder in {app_name}: {e}"

def is_application_running(app_name: str) -> bool:
    """Checks if an application is running by matching the discovered executable name."""
    exe_path = discover_application(app_name)
    target_exe = os.path.basename(exe_path).lower() if exe_path else (app_name.lower() + ".exe")
        
    for proc in psutil.process_iter(['name']):
        try:
            if proc.info['name'] and proc.info['name'].lower() == target_exe:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
            
    return False

def close_application(app_name: str) -> str:
    """Closes an application gracefully if possible."""
    exe_path = discover_application(app_name)
    target_exe = os.path.basename(exe_path).lower() if exe_path else (app_name.lower() + ".exe")
        
    closed = False
    for proc in psutil.process_iter(['name']):
        try:
            if proc.info['name'] and proc.info['name'].lower() == target_exe:
                proc.terminate()
                closed = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
            
    if closed:
        return f"Closed {app_name}."
    else:
        return f"Could not find running process for {app_name}."
