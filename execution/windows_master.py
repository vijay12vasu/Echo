"""Bounded, local Windows inspection helpers exposed through ToolExecutor."""

import json
import os
import platform
import re
import shutil
import subprocess
import time
import difflib
import ctypes
from datetime import datetime, timezone
import time

import psutil

from execution.files import resolve_user_path


def _result(operation, **values):
    return json.dumps({"success": True, "operation": operation, **values}, ensure_ascii=False)


def _error(operation, category, message, recoverable=True, **values):
    return json.dumps({"success": False, "operation": operation, "error_category": category,
                       "message": str(message), "recoverable": recoverable, **values}, ensure_ascii=False)


def get_drive_info(drive: str = "C:") -> str:
    """Return actual capacity/free/used space for one local drive."""
    try:
        target = resolve_user_path(drive)
        if re.fullmatch(r"[A-Za-z]:", target):
            target += "\\"
        usage = psutil.disk_usage(target)
        return _result("get_drive_info", drive=os.path.splitdrive(target)[0] or target,
                       total_bytes=usage.total, free_bytes=usage.free,
                       used_bytes=usage.used, usage_percent=usage.percent)
    except FileNotFoundError:
        return _error("get_drive_info", "not_found", f"Drive does not exist: {drive}")
    except PermissionError:
        return _error("get_drive_info", "permission_denied", f"Drive is not accessible: {drive}")
    except Exception as exc:
        return _error("get_drive_info", "inspection_failed", exc)


def analyze_drive_storage(drive: str = "C") -> str:
    """Read-only, bounded analysis of local drive usage, safe junk/caches, and large user items."""
    try:
        from execution.storage_analyzer import analyze_drive_storage as _run_analyze_drive_storage
        data = _run_analyze_drive_storage(drive)
        return json.dumps(data, ensure_ascii=False)
    except Exception as exc:
        return _error("analyze_drive_storage", "inspection_failed", exc)


def inspect_storage_category(category: str = "User Temp", drive: str = "C") -> str:
    """Read-only drill-down explaining a storage/cache category, path, counts, and top items."""
    try:
        from execution.storage_analyzer import inspect_storage_category as _run_inspect_storage_category
        data = _run_inspect_storage_category(category, drive)
        return json.dumps(data, ensure_ascii=False)
    except Exception as exc:
        return _error("inspect_storage_category", "inspection_failed", exc)


def clear_storage_category(category: str = "User Temp", drive: str = "C") -> str:
    """Safely clear an allowlisted junk/cache category (requires ToolExecutor confirmation)."""
    try:
        from execution.storage_analyzer import clear_storage_category as _run_clear_storage_category
        data = _run_clear_storage_category(category, drive)
        return json.dumps(data, ensure_ascii=False)
    except Exception as exc:
        return _error("clear_storage_category", "cleanup_failed", exc)


def find_largest_files(directory: str, limit: int = 10, max_entries: int = 20000,
                       timeout_seconds: float = 5.0) -> str:
    """Find largest files with bounded traversal and no symlink/reparse recursion."""
    try:
        root = resolve_user_path(directory)
        if not os.path.isdir(root):
            return _error("find_largest_files", "directory_not_found", f"Directory does not exist: {root}", path=root)
        limit = max(1, min(int(limit), 50))
        max_entries = max(100, min(int(max_entries), 100000))
        timeout_seconds = max(0.1, min(float(timeout_seconds), 15.0))
        started = time.monotonic()
        stack = [root]
        largest = []
        visited = 0
        inaccessible = 0
        truncated = False
        while stack:
            if visited >= max_entries or time.monotonic() - started >= timeout_seconds:
                truncated = True
                break
            current = stack.pop()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        visited += 1
                        if visited >= max_entries:
                            truncated = True
                            break
                        try:
                            if getattr(entry, "is_junction", lambda: False)():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                stat = entry.stat(follow_symlinks=False)
                                largest.append({"name": entry.name, "path": entry.path, "size_bytes": stat.st_size})
                        except (OSError, PermissionError):
                            inaccessible += 1
                        if time.monotonic() - started >= timeout_seconds:
                            truncated = True
                            break
                if truncated:
                    break
            except (OSError, PermissionError):
                inaccessible += 1
        largest.sort(key=lambda item: item["size_bytes"], reverse=True)
        return _result("find_largest_files", path=root, files=largest[:limit], files_examined=visited,
                       inaccessible_entries=inaccessible, truncated=truncated,
                       limit_reached=len(largest) > limit, elapsed_seconds=round(time.monotonic() - started, 3))
    except (TypeError, ValueError) as exc:
        return _error("find_largest_files", "invalid_argument", exc, recoverable=False)


def search_files_by_extension(directory: str, extension: str = ".pdf", max_entries: int = 20000,
                              timeout_seconds: float = 5.0) -> str:
    """Bounded recursive extension search; errors are never reported as an empty result."""
    root = resolve_user_path(directory)
    if not os.path.isdir(root):
        return _error("search_files", "directory_not_found", f"Directory does not exist: {root}", path=root)
    extension = extension if extension.startswith(".") else "." + extension
    extension = extension.lower()
    started = time.monotonic()
    stack, matches = [root], []
    visited = inaccessible = 0
    truncated = False
    while stack:
        if visited >= max(100, min(int(max_entries), 100000)) or time.monotonic() - started >= max(0.1, min(float(timeout_seconds), 15.0)):
            truncated = True
            break
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    visited += 1
                    try:
                        if getattr(entry, "is_junction", lambda: False)():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(extension):
                            matches.append(entry.path)
                    except OSError:
                        inaccessible += 1
                    if visited >= max_entries or time.monotonic() - started >= timeout_seconds:
                        truncated = True
                        break
        except OSError:
            inaccessible += 1
    return _result("search_files", path=root, extension=extension, matches=matches[:500],
                   match_count=len(matches), inaccessible_entries=inaccessible, truncated=truncated)


def get_top_memory_processes(limit: int = 10) -> str:
    """Return real processes sorted by resident memory, skipping inaccessible processes."""
    processes, inaccessible = [], 0
    scanned, truncated = 0, False
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        scanned += 1
        if scanned > 3000:
            truncated = True
            scanned = 3000
            break
        try:
            info = proc.info
            memory = getattr(info.get("memory_info"), "rss", 0)
            processes.append({"pid": info.get("pid"), "name": info.get("name") or "Unknown", "memory_bytes": memory})
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            inaccessible += 1
    processes.sort(key=lambda item: item["memory_bytes"], reverse=True)
    limit = max(1, min(int(limit), 50))
    return _result("get_top_memory_processes", processes=processes[:limit],
                   inaccessible_processes=inaccessible, processes_examined=scanned, truncated=truncated)


def get_wifi_info() -> str:
    """Inspect local Wi-Fi interface state using local OS APIs/commands only."""
    adapters = []
    for name, addresses in psutil.net_if_addrs().items():
        if not any(token in name.lower() for token in ("wi-fi", "wifi", "wireless", "wlan")):
            continue
        stats = psutil.net_if_stats().get(name)
        fields = {"adapter": name, "connected": bool(stats and stats.isup), "ipv4": [], "ipv6": [], "mac": None}
        for addr in addresses:
            if addr.family == getattr(psutil, "AF_LINK", object()):
                fields["mac"] = addr.address
            elif addr.family == 2:
                fields["ipv4"].append(addr.address)
            elif addr.family == 23 or addr.family == 10:
                fields["ipv6"].append(addr.address.split("%")[0])
        adapters.append(fields)
    wifi_text = ""
    ipconfig_text = ""
    command_error = None
    if os.name == "nt":
        try:
            completed = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True,
                                       text=True, timeout=5, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            wifi_text = completed.stdout or ""
            command_error = completed.stderr.strip() if completed.returncode and completed.stderr else None
            ipconfig = subprocess.run(["ipconfig", "/all"], capture_output=True, text=True,
                                      timeout=5, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ipconfig_text = ipconfig.stdout or ""
        except (OSError, subprocess.TimeoutExpired) as exc:
            command_error = str(exc)
    def parsed(label):
        match = re.search(r"^\s*" + re.escape(label) + r"\s*:\s*(.*?)\s*$", wifi_text, re.I | re.M)
        return match.group(1) if match else None
    def parsed_list(label):
        lines = ipconfig_text.splitlines()
        for index, line in enumerate(lines):
            match = re.match(r"\s*" + re.escape(label) + r".*?:\s*(.*)", line, re.I)
            if match:
                values = [match.group(1).strip()] if match.group(1).strip() else []
                for next_line in lines[index + 1:]:
                    if next_line.startswith((" ", "\t")) and next_line.strip() and ":" not in next_line:
                        values.append(next_line.strip())
                    else:
                        break
                return values
        return []
    radio_status = parsed("Radio status") or ""
    radio_disabled = bool(
        re.search(r"(?:software|hardware)\s+off", wifi_text, re.I)
        or "no wireless interface" in wifi_text.lower()
    )
    return _result("get_wifi_info", adapters=adapters, ssid=parsed("SSID"), state=parsed("State"),
                   signal=parsed("Signal"), channel=parsed("Channel"), radio_type=parsed("Radio type"),
                   radio_enabled=not radio_disabled, radio_status=radio_status or None,
                   gateway=parsed_list("Default Gateway"), dns=parsed_list("DNS Servers"),
                   local_command_error=command_error)


def _winrt_radios_prelude() -> str:
    return (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null; "
        "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
        "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
    )


def _set_winrt_radio_state(kind: str, enabled: bool, operation: str) -> str:
    """Toggle a Windows radio ('Bluetooth' or 'WiFi') via WinRT Radio API."""
    if os.name != "nt":
        return _error(operation, "unsupported_os", f"{kind} control is available only on Windows.", recoverable=False)
    target_state = "On" if bool(enabled) else "Off"
    script = (
        _winrt_radios_prelude()
        + "$req = [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]::RequestAccessAsync(); "
        "$acc = [string]($asTask.MakeGenericMethod([Windows.Devices.Radios.RadioAccessStatus]).Invoke($null, @($req)).GetAwaiter().GetResult()); "
        "$radOp = [Windows.Devices.Radios.Radio]::GetRadiosAsync(); "
        "$list = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null, @($radOp)).GetAwaiter().GetResult(); "
        + f"$radio = $list | Where-Object {{ $_.Kind -eq '{kind}' }} | Select-Object -First 1; "
        + "if (-not $radio) { [pscustomobject]@{ Access=$acc; Found=$false; State='Unavailable' } | ConvertTo-Json -Compress; exit 0 }; "
        + "if ($acc -ne 'Allowed') { [pscustomobject]@{ Access=$acc; Found=$true; State=[string]$radio.State } | ConvertTo-Json -Compress; exit 0 }; "
        + f"$setOp = $radio.SetStateAsync([Windows.Devices.Radios.RadioState]::{target_state}); "
        + "$setStatus = [string]($asTask.MakeGenericMethod([Windows.Devices.Radios.RadioAccessStatus]).Invoke($null, @($setOp)).GetAwaiter().GetResult()); "
        + "[pscustomobject]@{ Access=$acc; Found=$true; SetStatus=$setStatus; State=[string]$radio.State } | ConvertTo-Json -Compress"
    )
    try:
        output = _run_powershell(script, timeout_seconds=8.0)
        parsed = json.loads(output.strip()) if output.strip() else {}
        access = str(parsed.get("Access") or "Unknown")
        found = bool(parsed.get("Found"))
        if not found:
            return _error(operation, "radio_not_found", f"No toggleable {kind} radio adapter was found on this device.")
        if access != "Allowed":
            return _error(
                operation,
                "permission_denied",
                f"Windows denied permission to toggle {kind} ({access}). Check Windows Privacy / Radio permissions or use Quick Settings.",
            )
        set_status = str(parsed.get("SetStatus") or access)
        final_state = str(parsed.get("State") or "Unknown")
        if set_status != "Allowed":
            return _error(
                operation,
                "permission_denied",
                f"Windows blocked toggling {kind} ({set_status}). Current state remains {final_state}.",
            )
        return _result(
            operation,
            enabled=(final_state.lower() == "on"),
            requested_enabled=bool(enabled),
            state=final_state,
        )
    except Exception as exc:
        return _error(operation, "radio_control_failed", str(exc))


def get_bluetooth_status() -> str:
    """Read local Windows Bluetooth radio state and connected Bluetooth devices."""
    if os.name != "nt":
        return _error("get_bluetooth_status", "unsupported_os", "Bluetooth inspection is available only on Windows.", recoverable=False)
    try:
        output = _run_powershell(
            _winrt_radios_prelude()
            + "$radios = [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]::GetRadiosAsync(); "
            "$list = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null, @($radios)).GetAwaiter().GetResult(); "
            "$bt = $list | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1; "
            "$state = if ($bt) { [string]$bt.State } else { 'Unavailable' }; "
            "$devs = @(); "
            "if ($state -eq 'On') { "
            "$devs = @(Get-PnpDevice -Class Bluetooth -Status OK -ErrorAction SilentlyContinue | "
            "Where-Object { $_.FriendlyName -and $_.InstanceId -like 'BTHENUM\\DEV_*' } | "
            "Select-Object -ExpandProperty FriendlyName -Unique) }; "
            "[pscustomobject]@{ State=$state; Devices=$devs } | ConvertTo-Json -Depth 3 -Compress",
            timeout_seconds=6.0,
        )
        parsed = json.loads(output.strip()) if output.strip() else {}
        state = str(parsed.get("State") or "Unavailable")
        devices = parsed.get("Devices") or []
        if isinstance(devices, str):
            devices = [devices] if devices.strip() else []
        devices = [str(d).strip() for d in devices if str(d).strip()]
        return _result("get_bluetooth_status", state=state, enabled=(state.lower() == "on"), connected_devices=devices)
    except Exception as exc:
        return _error("get_bluetooth_status", "bluetooth_query_failed", str(exc))


def set_bluetooth_state(enabled: bool = True) -> str:
    """Turn local Windows Bluetooth radio ON or OFF via WinRT Radio API."""
    if not isinstance(enabled, bool):
        enabled = str(enabled).strip().lower() in {"1", "true", "on", "yes", "enable"}
    return _set_winrt_radio_state("Bluetooth", enabled, "set_bluetooth_state")


def set_wifi_state(enabled: bool = True) -> str:
    """Turn local Windows Wi-Fi radio ON or OFF via WinRT Radio API (with honest elevation error reporting)."""
    if not isinstance(enabled, bool):
        enabled = str(enabled).strip().lower() in {"1", "true", "on", "yes", "enable"}
    if os.name != "nt":
        return _error("set_wifi_state", "unsupported_os", "Wi-Fi control is available only on Windows.", recoverable=False)
    winrt_raw = _set_winrt_radio_state("WiFi", enabled, "set_wifi_state")
    try:
        winrt_data = json.loads(winrt_raw)
        if winrt_data.get("success"):
            return winrt_raw
        # Try netsh fallback if WinRT radio object wasn't exposed; report elevation requirement honestly.
        if winrt_data.get("error_category") == "radio_not_found":
            action = "enabled" if enabled else "disabled"
            proc = subprocess.run(
                ["netsh", "interface", "set", "interface", "name=Wi-Fi", f"admin={action}"],
                capture_output=True, text=True, timeout=6.0,
            )
            if proc.returncode == 0:
                return _result("set_wifi_state", enabled=bool(enabled), state=("On" if enabled else "Off"))
            detail = (proc.stderr or proc.stdout or "").strip()
            if "elevation" in detail.lower() or "administrator" in detail.lower() or "denied" in detail.lower():
                return _error("set_wifi_state", "elevation_required", f"Administrator permission is required to toggle Wi-Fi via netsh: {detail}")
    except Exception:
        pass
    return winrt_raw


def _with_endpoint_volume(callback):
    """Acquire CoreAudio IAudioEndpointVolume cleanly (handling COM apartment mode) and run callback."""
    import uuid
    from ctypes import POINTER, Structure, c_float, c_int, c_uint32, c_void_p, byref
    from ctypes.wintypes import BOOL, DWORD, HRESULT

    class _GUID(Structure):
        _fields_ = [("Data1", c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

        @classmethod
        def from_str(cls, text):
            u = uuid.UUID(text)
            return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))

    def _release(ptr):
        if ptr and getattr(ptr, "value", None):
            try:
                vtbl = ctypes.cast(ctypes.cast(ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
                ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(vtbl[2])(ptr)
            except Exception:
                pass

    enum_ptr = c_void_p()
    dev_ptr = c_void_p()
    vol_ptr = c_void_p()
    should_uninit = False
    try:
        ole32_raw = ctypes.windll.ole32
        ole32 = ctypes.OleDLL("ole32")
        # S_OK (0) or S_FALSE (1) require CoUninitialize; RPC_E_CHANGED_MODE
        # (-2147417850) means COM is already initialized on this thread and
        # CoreAudio CoCreateInstance works as-is.
        coinit_hr = ctypes.c_long(ole32_raw.CoInitializeEx(None, 2)).value
        if coinit_hr in (0, 1):
            should_uninit = True
        elif coinit_hr != -2147417850:
            raise OSError(f"CoInitializeEx failed with HRESULT {coinit_hr:#x}")
        clsid_enum = _GUID.from_str("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = _GUID.from_str("A95664D2-9614-4F35-A746-DE8DB63617E6")
        iid_vol = _GUID.from_str("5CDF2C82-841E-4546-9722-0CF74078229A")
        ole32.CoCreateInstance(byref(clsid_enum), None, 1, byref(iid_enum), byref(enum_ptr))
        enum_vtbl = ctypes.cast(ctypes.cast(enum_ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
        ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_int, c_int, POINTER(c_void_p))(enum_vtbl[4])(enum_ptr, 0, 1, byref(dev_ptr))
        dev_vtbl = ctypes.cast(ctypes.cast(dev_ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
        ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(_GUID), DWORD, c_void_p, POINTER(c_void_p))(dev_vtbl[3])(dev_ptr, byref(iid_vol), 1, None, byref(vol_ptr))
        vol_vtbl = ctypes.cast(ctypes.cast(vol_ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
        return callback(vol_ptr, vol_vtbl, c_float, BOOL, HRESULT)
    finally:
        _release(vol_ptr)
        _release(dev_ptr)
        _release(enum_ptr)
        if should_uninit:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass


def get_audio_status() -> str:
    """Read local Windows default audio output master volume percentage and mute state."""
    if os.name != "nt":
        return _error("get_audio_status", "unsupported_os", "Audio inspection is available only on Windows.", recoverable=False)
    try:
        from ctypes import c_void_p, byref

        def _read(vol_ptr, vol_vtbl, c_float, BOOL, HRESULT):
            scalar = c_float()
            muted = BOOL()
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, ctypes.POINTER(c_float))(vol_vtbl[9])(vol_ptr, byref(scalar))
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, ctypes.POINTER(BOOL))(vol_vtbl[15])(vol_ptr, byref(muted))
            return max(0, min(100, round(scalar.value * 100))), bool(muted.value)

        pct, is_muted = _with_endpoint_volume(_read)
        return _result("get_audio_status", volume_percent=pct, muted=is_muted)
    except Exception as exc:
        return _error("get_audio_status", "audio_query_failed", str(exc))


def set_volume(level: int) -> str:
    """Set local Windows default audio output master volume percentage (0-100)."""
    if os.name != "nt":
        return _error("set_volume", "unsupported_os", "Volume control is available only on Windows.", recoverable=False)
    try:
        target = max(0, min(100, int(round(float(level)))))
    except (TypeError, ValueError):
        return _error("set_volume", "invalid_argument", "Volume level must be a number from 0 to 100.", recoverable=False)
    try:
        from ctypes import c_void_p, byref

        def _write(vol_ptr, vol_vtbl, c_float, BOOL, HRESULT):
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_float, c_void_p)(vol_vtbl[7])(vol_ptr, c_float(target / 100.0), None)
            scalar = c_float()
            muted = BOOL()
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, ctypes.POINTER(c_float))(vol_vtbl[9])(vol_ptr, byref(scalar))
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, ctypes.POINTER(BOOL))(vol_vtbl[15])(vol_ptr, byref(muted))
            return max(0, min(100, round(scalar.value * 100))), bool(muted.value)

        actual_pct, actual_muted = _with_endpoint_volume(_write)
        return _result("set_volume", volume_percent=actual_pct, requested_percent=target, muted=actual_muted)
    except Exception as exc:
        return _error("set_volume", "volume_control_failed", str(exc))


def set_mute(muted: bool = True) -> str:
    """Mute or unmute local Windows default audio output via CoreAudio."""
    if os.name != "nt":
        return _error("set_mute", "unsupported_os", "Mute control is available only on Windows.", recoverable=False)
    if not isinstance(muted, bool):
        muted = str(muted).strip().lower() in {"1", "true", "on", "yes", "mute"}
    try:
        from ctypes import c_void_p, byref

        def _write(vol_ptr, vol_vtbl, c_float, BOOL, HRESULT):
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, BOOL, c_void_p)(vol_vtbl[14])(vol_ptr, BOOL(1 if muted else 0), None)
            scalar = c_float()
            cur_muted = BOOL()
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, ctypes.POINTER(c_float))(vol_vtbl[9])(vol_ptr, byref(scalar))
            ctypes.WINFUNCTYPE(HRESULT, c_void_p, ctypes.POINTER(BOOL))(vol_vtbl[15])(vol_ptr, byref(cur_muted))
            return max(0, min(100, round(scalar.value * 100))), bool(cur_muted.value)

        actual_pct, actual_muted = _with_endpoint_volume(_write)
        return _result("set_mute", muted=actual_muted, requested_muted=bool(muted), volume_percent=actual_pct)
    except Exception as exc:
        return _error("set_mute", "mute_control_failed", str(exc))


def get_brightness_status() -> str:
    """Read current local display brightness percentage on Windows."""
    if os.name != "nt":
        return _error("get_brightness_status", "unsupported_os", "Brightness inspection is available only on Windows.", recoverable=False)
    try:
        rows = _powershell_json(
            "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1 -Property CurrentBrightness",
            timeout_seconds=5.0,
        )
        if not rows or rows[0].get("CurrentBrightness") is None:
            return _error("get_brightness_status", "brightness_unavailable", "Screen brightness control was not reported by this display.")
        return _result("get_brightness_status", brightness_percent=int(rows[0]["CurrentBrightness"]))
    except Exception as exc:
        return _error("get_brightness_status", "brightness_query_failed", str(exc))


def set_brightness(level: int) -> str:
    """Set local Windows display brightness percentage (0-100) via WmiMonitorBrightnessMethods."""
    if os.name != "nt":
        return _error("set_brightness", "unsupported_os", "Brightness control is available only on Windows.", recoverable=False)
    try:
        target = max(0, min(100, int(round(float(level)))))
    except (TypeError, ValueError):
        return _error("set_brightness", "invalid_argument", "Brightness level must be a number from 0 to 100.", recoverable=False)
    try:
        output = _run_powershell(
            f"$lvl = [byte]{target}; "
            "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
            "if (-not $m) { throw 'Display brightness methods unavailable' }; "
            "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{Timeout=1; Brightness=$lvl} -ErrorAction Stop | Out-Null; "
            "$cur = (Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1).CurrentBrightness; "
            "[pscustomobject]@{ CurrentBrightness=$cur } | ConvertTo-Json -Compress",
            timeout_seconds=6.0,
        )
        parsed = json.loads(output.strip()) if output.strip() else {}
        actual = int(parsed.get("CurrentBrightness") if parsed.get("CurrentBrightness") is not None else target)
        return _result("set_brightness", brightness_percent=actual, requested_percent=target)
    except Exception as exc:
        return _error("set_brightness", "brightness_control_failed", str(exc))


def get_storage_overview() -> str:
    """Read local disk capacity, used bytes, and free bytes across all mounted drives."""
    drives = []
    seen = set()
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        partitions = []
    for part in partitions:
        mount = str(getattr(part, "mountpoint", "") or "")
        if not mount or mount.upper() in seen:
            continue
        if "cdrom" in str(getattr(part, "opts", "")).lower():
            continue
        try:
            usage = psutil.disk_usage(mount)
        except Exception:
            continue
        seen.add(mount.upper())
        label = mount.rstrip("\\") or mount
        drives.append({
            "drive": label,
            "total_bytes": int(usage.total),
            "used_bytes": int(usage.used),
            "free_bytes": int(usage.free),
            "usage_percent": float(usage.percent),
        })
    if not drives:
        try:
            usage = psutil.disk_usage("C:\\")
            drives.append({
                "drive": "C:",
                "total_bytes": int(usage.total),
                "used_bytes": int(usage.used),
                "free_bytes": int(usage.free),
                "usage_percent": float(usage.percent),
            })
        except Exception as exc:
            return _error("get_storage_overview", "storage_query_failed", str(exc))
    return _result("get_storage_overview", drives=drives, count=len(drives))


_POWERSHELL_MAX_OUTPUT = 1_000_000


def _run_powershell(script: str, timeout_seconds: float = 8.0) -> str:
    """Run one bounded, noninteractive local PowerShell query."""
    if os.name != "nt":
        raise OSError("This inspection is available only on Windows.")
    timeout_seconds = max(0.2, min(float(timeout_seconds), 20.0))
    completed = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=timeout_seconds, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode:
        raise RuntimeError((completed.stderr or completed.stdout or "PowerShell query failed")[:2000])
    return (completed.stdout or "")[:_POWERSHELL_MAX_OUTPUT]


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _powershell_json(script: str, timeout_seconds: float = 8.0):
    output = _run_powershell(script + " | ConvertTo-Json -Depth 5 -Compress", timeout_seconds)
    if not output.strip():
        return []
    parsed = json.loads(output)
    return parsed if isinstance(parsed, list) else [parsed]


def get_system_information() -> str:
    """Collect actual static and live laptop specifications from local APIs."""
    memory = psutil.virtual_memory()
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    resolution = None
    if os.name == "nt":
        try:
            resolution = [int(ctypes.windll.user32.GetSystemMetrics(0)),
                          int(ctypes.windll.user32.GetSystemMetrics(1))]
        except Exception:
            resolution = None
    gpus = []
    cpu_name = platform.processor() or platform.machine()
    storage = None
    drives = []
    device_model = None
    if os.name == "nt":
        try:
            hardware = _powershell_json(
                "$cpu=Get-CimInstance Win32_Processor | Select-Object -First 1; "
                "$computer=Get-CimInstance Win32_ComputerSystem | Select-Object -First 1; "
                "$gpu=@(Get-CimInstance Win32_VideoController | Select-Object -First 8); "
                "[pscustomobject]@{Cpu=$cpu.Name;Manufacturer=$computer.Manufacturer;Model=$computer.Model;Gpus=@($gpu | ForEach-Object {$_.Name})}", 6.0
            )
            if hardware:
                cpu_name = str(hardware[0].get("Cpu") or cpu_name)
                device_model = " ".join(str(hardware[0].get(key) or "").strip() for key in ("Manufacturer", "Model")).strip() or None
                gpus = [str(item).strip() for item in hardware[0].get("Gpus", []) if str(item).strip()]
        except Exception:
            gpus, device_model = [], None
        try:
            usage = psutil.disk_usage("C:\\")
            storage = {"drive": "C:", "total_bytes": int(usage.total),
                       "free_bytes": int(usage.free), "used_bytes": int(getattr(usage, "used", usage.total - usage.free))}
            drives.append(storage)
        except Exception:
            storage = None
    windows = platform.win32_ver() if os.name == "nt" else ("", "", "", "")
    result = {
        "success": True, "operation": "get_system_information",
        "os": platform.system(), "windows_release": windows[0] or platform.release(),
        "windows_version": windows[1] or platform.version(), "architecture": platform.machine(),
        "device_model": device_model, "cpu": cpu_name,
        "physical_cores": psutil.cpu_count(logical=False), "logical_cores": psutil.cpu_count(logical=True),
        "ram_total_bytes": int(memory.total), "ram_available_bytes": int(memory.available),
        "gpus": gpus or None, "screen_resolution": resolution,
        "primary_storage": storage,
        "local_drives": drives,
        "battery_percent": battery.percent if battery else None,
        "battery_charging": battery.power_plugged if battery else None,
        "battery_detected": battery is not None,
    }
    return json.dumps(result, ensure_ascii=False)


def get_processes(name_query: str = "", sort_by: str = "memory", limit: int = 10) -> str:
    """Return bounded real process data, optionally filtered and sorted by CPU/RAM."""
    sort_by = str(sort_by or "memory").lower()
    if sort_by not in {"memory", "cpu"}:
        return _error("get_processes", "invalid_argument", "sort_by must be memory or cpu", recoverable=False)
    query = str(name_query or "").strip().lower()[:100]
    limit = max(1, min(int(limit), 50))
    rows = []
    inaccessible = 0
    scanned, truncated = 0, False
    process_objects = {}
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        scanned += 1
        if scanned > 3000:
            truncated = True
            scanned = 3000
            break
        try:
            info = proc.info
            name = str(info.get("name") or "Unknown")
            if query and query not in name.lower():
                continue
            memory = getattr(info.get("memory_info"), "rss", 0) or 0
            rows.append({"pid": int(info["pid"]), "name": name, "memory_bytes": int(memory),
                         "cpu_percent": 0.0})
            process_objects[int(info["pid"])] = proc
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, KeyError):
            inaccessible += 1
    if sort_by == "cpu" and rows:
        for pid, proc in process_objects.items():
            try:
                proc.cpu_percent(None)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        time.sleep(0.1)
        for row in rows:
            proc = process_objects.get(row["pid"])
            if proc:
                try:
                    row["cpu_percent"] = max(0.0, float(proc.cpu_percent(None)))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    pass
    rows.sort(key=lambda item: item["cpu_percent" if sort_by == "cpu" else "memory_bytes"], reverse=True)
    return _result("get_processes", processes=rows[:limit], count=len(rows), sort_by=sort_by,
                   name_query=query, total_memory_bytes=sum(item["memory_bytes"] for item in rows),
                   inaccessible_processes=inaccessible, processes_examined=scanned, truncated=truncated)


def get_port_usage(port: int) -> str:
    """Inspect local TCP/UDP connections using one port, without network access."""
    try:
        port = int(port)
    except (TypeError, ValueError):
        return _error("get_port_usage", "invalid_argument", "Port must be an integer from 1 to 65535", recoverable=False)
    if not 1 <= port <= 65535:
        return _error("get_port_usage", "invalid_argument", "Port must be an integer from 1 to 65535", recoverable=False)
    rows = []
    inaccessible = 0
    try:
        connections = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError) as exc:
        return _error("get_port_usage", "inspection_failed", str(exc))
    for connection in connections:
        local = getattr(connection, "laddr", None)
        if not local or getattr(local, "port", None) != port:
            continue
        pid = getattr(connection, "pid", None)
        process_name = "Unknown"
        if pid is not None:
            try:
                process_name = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                inaccessible += 1
        remote = getattr(connection, "raddr", None)
        rows.append({
            "pid": pid,
            "name": process_name,
            "protocol": "TCP" if getattr(connection, "type", None) == 1 else "UDP",
            "status": str(getattr(connection, "status", "")),
            "local_address": getattr(local, "ip", ""),
            "local_port": port,
            "remote_address": getattr(remote, "ip", "") if remote else "",
            "remote_port": getattr(remote, "port", None) if remote else None,
        })
    rows.sort(key=lambda item: (item["name"].casefold(), item["pid"] or 0))
    return _result("get_port_usage", port=port, connections=rows[:100], count=len(rows),
                   inaccessible_processes=inaccessible, connectivity_tested=False)


def list_windows_services(query: str = "", state: str = "running", limit: int = 30) -> str:
    """Inspect a small, optionally filtered set of Windows services."""
    state = str(state or "all").lower()
    if state not in {"all", "running", "stopped"}:
        return _error("list_windows_services", "invalid_argument", "state must be all, running, or stopped", recoverable=False)
    limit = max(1, min(int(limit), 100))
    if os.name != "nt":
        return _error("list_windows_services", "unsupported_platform", "Windows services are available only on Windows")
    try:
        script = "Get-Service"
        if query:
            needle = str(query)[:80].replace("'", "''")
            script += f" | Where-Object {{ $_.Name -like '*{needle}*' -or $_.DisplayName -like '*{needle}*' }}"
        if state != "all":
            script += f" | Where-Object {{ $_.Status -eq '{state}' }}"
        script += f" | Select-Object -First {limit} Name,DisplayName,Status,StartType"
        services = _powershell_json(script, 7.0)
        return _result("list_windows_services", services=services, count=len(services), query=query, state=state)
    except Exception as exc:
        return _error("list_windows_services", "inspection_failed", exc)


def manage_windows_service(service_name: str, action: str) -> str:
    """Start/stop/restart an exact service, then observe and verify its final state."""
    action = str(action or "").lower()
    name = str(service_name or "").strip()[:128]
    if action not in {"start", "stop", "restart"}:
        return _error("manage_windows_service", "invalid_argument", "action must be start, stop, or restart", recoverable=False)
    if not name or not re.fullmatch(r"[A-Za-z0-9_. -]+", name):
        return _error("manage_windows_service", "invalid_argument", "An exact service name or display name is required", recoverable=False)
    if os.name != "nt":
        return _error("manage_windows_service", "unsupported_platform", "Windows services are available only on Windows")
    quoted = _ps_quote(name)
    command = {"start": "Start-Service", "stop": "Stop-Service", "restart": "Restart-Service"}[action]
    try:
        script = (f"$serviceMatches=@(Get-Service | Where-Object {{ $_.Name -eq {quoted} -or $_.DisplayName -eq {quoted} }}); "
                  "if ($serviceMatches.Count -ne 1) { throw 'Service name did not resolve to exactly one service' }; "
                  f"{command} -Name $serviceMatches[0].Name -ErrorAction Stop; Start-Sleep -Milliseconds 250; "
                  "Get-Service -Name $serviceMatches[0].Name | Select-Object Name,DisplayName,Status,StartType")
        rows = _powershell_json(script, 12.0)
        if len(rows) != 1:
            return _error("manage_windows_service", "verification_failed", "Service was not found or final state was unavailable")
        expected = {"start": "Running", "stop": "Stopped", "restart": "Running"}.get(action)
        verified = expected is None or str(rows[0].get("Status", "")).lower() == expected.lower()
        if not verified:
            return _error("manage_windows_service", "verification_failed",
                          f"Service action completed, but final status was {rows[0].get('Status')!r}; expected {expected}.",
                          action=action, service=rows[0], verified=False)
        return _result("manage_windows_service", action=action, service=rows[0], verified=verified)
    except Exception as exc:
        return _error("manage_windows_service", "operation_failed", exc)


def _read_uninstall_entries():
    """Read installed-app metadata from the standard Windows uninstall keys."""
    if os.name != "nt":
        return []
    import winreg
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", getattr(winreg, "KEY_WOW64_64KEY", 0)),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", getattr(winreg, "KEY_WOW64_32KEY", 0)),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0),
    ]
    rows = []
    for root, path, view in roots:
        try:
            with winreg.OpenKey(root, path, 0, winreg.KEY_READ | view) as key:
                for idx in range(min(winreg.QueryInfoKey(key)[0], 4000)):
                    try:
                        sub_name = winreg.EnumKey(key, idx)
                        with winreg.OpenKey(key, sub_name) as sub:
                            values = {}
                            for field in ("DisplayName", "DisplayVersion", "Publisher", "InstallLocation"):
                                try:
                                    values[field] = winreg.QueryValueEx(sub, field)[0]
                                except OSError:
                                    pass
                            if values.get("DisplayName"):
                                rows.append({"name": str(values["DisplayName"])[:200],
                                             "version": str(values.get("DisplayVersion", ""))[:80],
                                             "publisher": str(values.get("Publisher", ""))[:120],
                                             "install_location": str(values.get("InstallLocation", ""))[:500]})
                    except OSError:
                        continue
        except OSError:
            continue
    unique = {row["name"].casefold(): row for row in rows}
    return list(unique.values())


def list_installed_applications(query: str = "", limit: int = 50) -> str:
    if os.name != "nt":
        return _error("list_installed_applications", "unsupported_platform", "Installed Windows applications are available only on Windows")
    query = str(query or "").strip().casefold()[:100]
    limit = max(1, min(int(limit), 100))
    apps = [row for row in _read_uninstall_entries() if not query or query in row["name"].casefold()]
    apps.sort(key=lambda row: row["name"].casefold())
    return _result("list_installed_applications", applications=apps[:limit], count=len(apps), query=query)


def inspect_application_installation(app_name: str) -> str:
    """Check a fixed allowlist of developer/runtime installers and versions."""
    allowed = {"python": ("python", "--version"), "java": ("java", "-version"),
               "ollama": ("ollama", "--version")}
    name = str(app_name or "").strip().casefold()
    if name not in allowed:
        return _error("inspect_application_installation", "unsupported_application", "Supported checks: Python, Java, and Ollama", recoverable=False)
    executable, argument = allowed[name]
    path = shutil.which(executable)
    if not path:
        return _result("inspect_application_installation", application=name, installed=False, version=None)
    try:
        completed = subprocess.run([path, argument], capture_output=True, text=True, timeout=4,
                                   check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        output = (completed.stdout or completed.stderr or "").strip()[:300]
        return _result("inspect_application_installation", application=name, installed=True,
                       version=output or None, version_check_succeeded=completed.returncode == 0,
                       executable=path)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _error("inspect_application_installation", "version_check_failed", exc)


def _read_startup_registry_entries():
    import winreg
    rows = []
    locations = [
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "User Registry"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "System Registry"),
    ]
    for root, key_path, short_label in locations:
        try:
            with winreg.OpenKey(root, key_path) as key:
                for idx in range(min(winreg.QueryInfoKey(key)[1], 1000)):
                    try:
                        name, command, _ = winreg.EnumValue(key, idx)
                        rows.append({
                            "name": str(name)[:200],
                            "command": str(command)[:500],
                            "source": key_path,
                            "short_source": short_label,
                        })
                    except OSError:
                        continue
        except OSError:
            continue
    return rows


def list_startup_programs(query: str = "", limit: int = 100) -> str:
    """Read common Run keys and Startup folders without changing startup state."""
    if os.name != "nt":
        return _error("list_startup_programs", "unsupported_platform", "Startup entries are available only on Windows")
    try:
        rows = _read_startup_registry_entries()
    except Exception as exc:
        return _error("list_startup_programs", "inspection_failed", exc)
    for folder in (os.getenv("APPDATA", ""), os.getenv("PROGRAMDATA", "")):
        path = os.path.join(folder, r"Microsoft\Windows\Start Menu\Programs\Startup") if folder else ""
        try:
            for entry in os.scandir(path) if path and os.path.isdir(path) else []:
                rows.append({"name": entry.name[:200], "command": entry.path[:500], "source": "Startup folder"})
        except OSError:
            continue
    needle = str(query or "").strip().casefold()[:100]
    rows = [row for row in rows if not needle or needle in (row["name"] + row["command"]).casefold()]
    for row in rows:
        row["command"] = re.sub(
            r"(?i)(--?(?:password|token|secret|api[_-]?key|credential)(?:=|\s+))('(?:[^']|'')*'|\"[^\"]*\"|[^\s;&]+)",
            r"\1[REDACTED]", row["command"]
        )
    return _result("list_startup_programs", programs=rows[:max(1, min(int(limit), 200))], count=len(rows), query=needle)


def inspect_environment_variables(query: str = "") -> str:
    """Return bounded environment variable names/values with secret-like values redacted."""
    needle = str(query or "").strip().casefold()[:80]
    sensitive = ("secret", "token", "password", "passwd", "credential", "api_key", "apikey",
                 "private_key", "access_key", "auth")
    rows = []
    env_items = sorted(os.environ.items(), key=lambda pair: pair[0].casefold())
    exact_names = {name.casefold() for name, _ in env_items}
    for name, value in env_items:
        if needle and ((name.casefold() != needle) if needle in exact_names else needle not in name.casefold()):
            continue
        redacted = any(part in name.casefold() for part in sensitive)
        max_length = 32767 if name.casefold() == "path" else 4000
        value = "[REDACTED]" if redacted else str(value)[:max_length]
        rows.append({"name": name, "value": value, "redacted": redacted})
    return _result("inspect_environment_variables", variables=rows[:100], count=len(rows), query=needle)


def open_windows_settings(page: str = "home") -> str:
    """Open only a fixed allowlist of Windows Settings pages."""
    pages = {
        "home": "ms-settings:",
        "bluetooth": "ms-settings:bluetooth",
        "network": "ms-settings:network",
        "wifi": "ms-settings:network-wifi",
        "wi-fi": "ms-settings:network-wifi",
        "windows update": "ms-settings:windowsupdate",
        "windowsupdate": "ms-settings:windowsupdate",
        "update": "ms-settings:windowsupdate",
        "display": "ms-settings:display",
        "nightlight": "ms-settings:nightlight",
        "night light": "ms-settings:nightlight",
        "sound": "ms-settings:sound",
        "audio": "ms-settings:sound",
        "apps": "ms-settings:appsfeatures",
        "battery": "ms-settings:batterysaver",
        "batterysaver": "ms-settings:batterysaver",
        "battery saver": "ms-settings:batterysaver",
        "power": "ms-settings:powersleep",
        "storage": "ms-settings:storagesense",
        "personalization": "ms-settings:personalization",
        "theme": "ms-settings:personalization",
        "privacy": "ms-settings:privacy",
        "default apps": "ms-settings:defaultapps",
        "taskbar": "ms-settings:taskbar",
        "notifications": "ms-settings:notifications",
        "startup": "ms-settings:startupapps",
        "defender": "ms-settings:windowsdefender",
        "windows defender": "ms-settings:windowsdefender",
        "windows security": "ms-settings:windowsdefender",
        "security": "ms-settings:windowsdefender",
        "accounts": "ms-settings:accounts",
        "time": "ms-settings:dateandtime",
        "accessibility": "ms-settings:easeofaccess",
        "gaming": "ms-settings:gaming",
        "about": "ms-settings:about",
    }
    key = str(page or "home").strip().casefold()
    uri = pages.get(key)
    if uri is None:
        return _error(
            "open_windows_settings",
            "unsupported_page",
            "Supported pages: home, nightlight, batterysaver, windowsupdate, defender, sound, display, bluetooth, wifi, network, storage, apps, startup, privacy, personalization, taskbar, accounts, time, accessibility, gaming, about",
            recoverable=False,
        )
    if os.name != "nt":
        return _error("open_windows_settings", "unsupported_platform", "Windows Settings is available only on Windows")
    try:
        result = ctypes.windll.shell32.ShellExecuteW(None, "open", uri, None, None, 1)
        if result <= 32:
            return _error("open_windows_settings", "launch_failed", f"Windows Settings launch failed with code {result}")
        return _result("open_windows_settings", page=key, uri=uri, launched=True)
    except Exception as exc:
        return _error("open_windows_settings", "launch_failed", exc)


def get_recent_windows_events(level: str = "error", log_name: str = "System", limit: int = 10) -> str:
    """Query a small recent slice of System/Application event logs."""
    level = str(level or "error").lower()
    levels = {"critical": "1", "error": "1,2", "warning": "1,2,3"}
    if level not in levels:
        return _error("get_recent_windows_events", "invalid_argument", "level must be critical, error, or warning", recoverable=False)
    if log_name not in {"System", "Application"}:
        return _error("get_recent_windows_events", "invalid_argument", "Only System and Application logs are supported", recoverable=False)
    if os.name != "nt":
        return _error("get_recent_windows_events", "unsupported_platform", "Windows event logs are available only on Windows")
    limit = max(1, min(int(limit), 50))
    try:
        script = (f"Get-WinEvent -FilterHashtable @{{LogName={_ps_quote(log_name)};Level={levels[level]}}} "
                  f"-MaxEvents {limit} -ErrorAction SilentlyContinue | "
                  "Select-Object @{n='timestamp';e={$_.TimeCreated.ToString('o')}},@{n='source';e={$_.ProviderName}},"
                  "@{n='event_id';e={$_.Id}},@{n='level';e={$_.LevelDisplayName}},@{n='message';e={$_.Message}}")
        events = _powershell_json(script, 9.0)
        events = [{**event, "message": str(event.get("message", ""))[:500]} for event in events]
        return _result("get_recent_windows_events", events=events, count=len(events), level=level, log_name=log_name)
    except Exception as exc:
        return _error("get_recent_windows_events", "inspection_failed", exc)


def list_scheduled_tasks(query: str = "", limit: int = 100) -> str:
    """Read scheduled task name/path/state using a bounded PowerShell query."""
    if os.name != "nt":
        return _error("list_scheduled_tasks", "unsupported_platform", "Scheduled tasks are available only on Windows")
    query = str(query or "").strip()[:100]
    limit = max(1, min(int(limit), 200))
    try:
        filter_script = "Get-ScheduledTask"
        if query:
            needle = query.replace("'", "''")
            filter_script += f" | Where-Object {{ $_.TaskName -like '*{needle}*' -or $_.TaskPath -like '*{needle}*' }}"
        script = f"{filter_script} | Select-Object -First {limit} TaskName,TaskPath,State"
        tasks = _powershell_json(script, 8.0)
        return _result("list_scheduled_tasks", tasks=tasks, count=len(tasks), query=query)
    except Exception as exc:
        return _error("list_scheduled_tasks", "inspection_failed", exc)


def get_network_adapters() -> str:
    """Read adapters and assigned IP addresses from local interface APIs."""
    adapters = []
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        entries = []
        for address in addresses:
            if address.family in (2, 10, 23):
                entries.append({"family": "IPv6" if address.family in (10, 23) else "IPv4",
                                "address": str(address.address).split("%")[0],
                                "netmask": address.netmask, "broadcast": address.broadcast})
        status = stats.get(name)
        adapters.append({"name": name, "is_up": bool(status and status.isup),
                         "speed_mbps": status.speed if status else None, "addresses": entries})
    return _result("get_network_adapters", adapters=adapters, count=len(adapters))


def get_dns_configuration() -> str:
    """Read DNS servers from local ipconfig output; this does not test connectivity."""
    if os.name != "nt":
        return _error("get_dns_configuration", "unsupported_platform", "DNS adapter details are available only on Windows")
    try:
        output = subprocess.run(["ipconfig", "/all"], capture_output=True, text=True, timeout=5,
                                check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or ""
        servers, current_adapter = [], None
        for line in output.splitlines():
            if line and not line[0].isspace() and line.endswith(":"):
                current_adapter = line.strip().rstrip(":")[:200]
            if re.search(r"DNS Servers?\s*\.?.*:\s*(\S+)", line, re.I):
                match = re.search(r"DNS Servers?\s*\.?.*:\s*(\S+)", line, re.I)
                if match:
                    servers.append({"adapter": current_adapter, "server": match.group(1)})
            elif servers and line[:1].isspace() and re.match(r"\s+[0-9a-f:.%]+\s*$", line, re.I):
                servers.append({"adapter": current_adapter, "server": line.strip()})
        return _result("get_dns_configuration", dns_servers=servers, count=len(servers), connectivity_tested=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _error("get_dns_configuration", "inspection_failed", exc)


def test_network_reachability(target: str = "google") -> str:
    """Explicitly test one host; Google is internet-dependent, while router is local."""
    target = str(target or "google").strip()[:253]
    internet_test = target.casefold() in {"google", "internet"}
    if internet_test:
        up = any(stat.isup and name.lower() not in {"lo", "loopback"}
                 for name, stat in psutil.net_if_stats().items())
        if not up:
            return _result("test_network_reachability", target="www.google.com", dependency="internet",
                           attempted=False, reachable=False, reason="No active network adapter; no internet test was attempted.")
        target = "www.google.com"
    elif target.casefold() == "router":
        if os.name != "nt":
            return _error("test_network_reachability", "unsupported_platform", "Router discovery is available only on Windows")
        try:
            route = _run_powershell("(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric | Select-Object -First 1).NextHop", 4).strip()
            target = route
        except Exception as exc:
            return _error("test_network_reachability", "route_unavailable", exc)
        if not target:
            return _result("test_network_reachability", target="router", dependency="local_network",
                           attempted=False, reachable=False, reason="No default gateway was found.")
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", target):
        return _error("test_network_reachability", "invalid_target", "Use a host name, IP address, router, or Google", recoverable=False)
    try:
        completed = subprocess.run(["ping.exe", "-n", "1", "-w", "1200", target], capture_output=True,
                                   text=True, timeout=2.5, check=False,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reachable = completed.returncode == 0
        return _result("test_network_reachability", target=target,
                       dependency="internet" if internet_test else "local_network",
                       attempted=True, reachable=reachable,
                       summary=(completed.stdout or completed.stderr or "").strip()[-300:])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _result("test_network_reachability", target=target,
                       dependency="internet" if internet_test else "local_network",
                       attempted=True, reachable=False, reason=str(exc))


def find_largest_folders(directory: str, limit: int = 10, max_entries: int = 20000,
                         timeout_seconds: float = 6.0) -> str:
    """Estimate largest folder sizes with bounded traversal and no link following."""
    root = resolve_user_path(directory)
    if not os.path.isdir(root):
        return _error("find_largest_folders", "directory_not_found", f"Directory does not exist: {root}", path=root)
    limit, max_entries = max(1, min(int(limit), 50)), max(100, min(int(max_entries), 100000))
    started = time.monotonic()
    deadline = started + max(0.2, min(float(timeout_seconds), 15.0))
    sizes, visited, inaccessible, truncated = {}, 0, 0, False
    root_normalized = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
    root_prefix = root_normalized + os.sep
    stack = [root]
    while stack:
        current = stack.pop()
        if time.monotonic() >= deadline or visited >= max_entries:
            truncated = True
            break
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    visited += 1
                    try:
                        if getattr(entry, "is_junction", lambda: False)():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            stat = entry.stat(follow_symlinks=False)
                            parent = os.path.dirname(entry.path)
                            while parent:
                                parent_normalized = os.path.normcase(os.path.abspath(parent)).rstrip("\\/")
                                if parent_normalized != root_normalized and not parent_normalized.startswith(root_prefix):
                                    break
                                sizes[parent] = sizes.get(parent, 0) + stat.st_size
                                if parent_normalized == root_normalized:
                                    break
                                parent = os.path.dirname(parent)
                    except OSError:
                        inaccessible += 1
                    if visited >= max_entries or time.monotonic() >= deadline:
                        truncated = True
                        break
        except OSError:
            inaccessible += 1
    folders = [{"name": os.path.basename(path.rstrip("\\/")) or path, "path": path,
                "size_bytes": size} for path, size in sizes.items()
                if os.path.normcase(os.path.abspath(path)).rstrip("\\/") != root_normalized]
    folders.sort(key=lambda item: item["size_bytes"], reverse=True)
    return _result("find_largest_folders", path=root, folders=folders[:limit],
                   folders_examined=visited, inaccessible_entries=inaccessible, truncated=truncated,
                   elapsed_seconds=round(time.monotonic() - started, 3))


def find_large_files(directory: str, minimum_bytes: int = 1_073_741_824, limit: int = 50,
                     max_entries: int = 20000, timeout_seconds: float = 6.0) -> str:
    """Find files above a size threshold with bounded recursive scanning."""
    minimum_bytes = max(0, int(minimum_bytes))
    scanned = find_largest_files(directory, limit=50, max_entries=max_entries, timeout_seconds=timeout_seconds)
    try:
        data = json.loads(scanned)
    except (TypeError, ValueError):
        return _error("find_large_files", "scan_failed", scanned)
    if not data.get("success"):
        data["operation"] = "find_large_files"
        return json.dumps(data, ensure_ascii=False)
    matches = [item for item in data.get("files", []) if item.get("size_bytes", 0) >= minimum_bytes]
    data.update(operation="find_large_files", files=matches[:max(1, min(int(limit), 100))],
                match_count=len(matches), minimum_bytes=minimum_bytes)
    return json.dumps(data, ensure_ascii=False)


def get_folder_size(directory: str, max_entries: int = 20000, timeout_seconds: float = 6.0) -> str:
    """Calculate a folder's size under the same entry/time bounds as recursive search."""
    root = resolve_user_path(directory)
    if not os.path.isdir(root):
        return _error("get_folder_size", "directory_not_found", f"Directory does not exist: {root}", path=root)
    # A dedicated sum is needed because the largest-file helper intentionally returns only a ranked subset.
    started, total, visited, inaccessible, truncated = time.monotonic(), 0, 0, 0, False
    stack = [root]
    while stack:
        if visited >= max(100, min(int(max_entries), 100000)) or time.monotonic() - started >= max(0.2, min(float(timeout_seconds), 15.0)):
            truncated = True
            break
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    visited += 1
                    if visited >= max(100, min(int(max_entries), 100000)) or time.monotonic() - started >= max(0.2, min(float(timeout_seconds), 15.0)):
                        truncated = True
                        break
                    try:
                        if getattr(entry, "is_junction", lambda: False)():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        inaccessible += 1
        except OSError:
            inaccessible += 1
    return _result("get_folder_size", path=root, size_bytes=total, entries_examined=visited,
                   inaccessible_entries=inaccessible, truncated=truncated, elapsed_seconds=round(time.monotonic() - started, 3))


def compare_text_files(path_a: str, path_b: str, max_bytes: int = 2_000_000) -> str:
    """Compare two existing text files with bounded reads and concise unified diff."""
    try:
        max_bytes = max(1, min(int(max_bytes), 5_000_000))
        first, second = resolve_user_path(path_a), resolve_user_path(path_b)
        for path in (first, second):
            if not os.path.isfile(path):
                return _error("compare_text_files", "file_not_found", f"File does not exist: {path}", path=path)
            if os.path.getsize(path) > max_bytes:
                return _error("compare_text_files", "file_too_large", f"File exceeds {max_bytes} bytes: {path}", path=path)
        with open(first, "r", encoding="utf-8-sig", errors="replace") as f:
            lines_a = f.read(max_bytes + 1).splitlines()
        with open(second, "r", encoding="utf-8-sig", errors="replace") as f:
            lines_b = f.read(max_bytes + 1).splitlines()
        same = lines_a == lines_b
        diff = "" if same else "\n".join(list(difflib.unified_diff(lines_a, lines_b,
                    fromfile=os.path.basename(first), tofile=os.path.basename(second), lineterm=""))[:200])[:12000]
        return _result("compare_text_files", path_a=first, path_b=second, identical=same,
                       diff=diff, lines_a=len(lines_a), lines_b=len(lines_b))
    except (OSError, ValueError, TypeError) as exc:
        return _error("compare_text_files", "comparison_failed", exc)


def get_echo_self_status() -> str:
    """Read Echo's own live process RAM/CPU, local llama-server usage, and saved memory counts."""
    try:
        proc = psutil.Process(os.getpid())
        proc.cpu_percent(None)
        llama_procs = []
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                pname = str(p.info.get("name") or "").lower()
                if "llama-server" in pname:
                    p.cpu_percent(None)
                    llama_procs.append(p)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        time.sleep(0.08)
        echo_ram = int(proc.memory_info().rss)
        echo_cpu = round(max(0.0, float(proc.cpu_percent(None))), 1)
        uptime_seconds = round(max(0.0, time.time() - float(proc.create_time())), 1)

        llama_ram = 0
        llama_cpu = 0.0
        llama_pids = []
        for lp in llama_procs:
            try:
                llama_ram += int(lp.memory_info().rss)
                llama_cpu += max(0.0, float(lp.cpu_percent(None)))
                llama_pids.append(int(lp.pid))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        saved_preferences = 0
        saved_conversations = 0
        try:
            from config.constants import CONVERSATIONS_FILE, PROFILE_FILE
            if os.path.isfile(PROFILE_FILE):
                with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                    pdata = json.load(f)
                if isinstance(pdata, dict):
                    prefs = pdata.get("_echo_preferences_v1", [])
                    top_facts = [k for k in pdata if k not in ("_meta", "_echo_preferences_v1", "preferences")]
                    saved_preferences = len(prefs) if isinstance(prefs, list) else 0
                    saved_preferences += len(top_facts)
            if os.path.isfile(CONVERSATIONS_FILE):
                with open(CONVERSATIONS_FILE, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                if isinstance(cdata, list):
                    saved_conversations = len(cdata)
        except Exception:
            pass

        return _result(
            "get_echo_self_status",
            echo_pid=int(proc.pid),
            echo_ram_bytes=echo_ram,
            echo_cpu_percent=echo_cpu,
            echo_uptime_seconds=uptime_seconds,
            llama_running=bool(llama_pids),
            llama_pids=llama_pids,
            llama_ram_bytes=llama_ram,
            llama_cpu_percent=round(llama_cpu, 1),
            total_ram_bytes=echo_ram + llama_ram,
            saved_preferences=saved_preferences,
            saved_conversations=saved_conversations,
        )
    except Exception as exc:
        return _error("get_echo_self_status", "self_status_failed", str(exc))


def list_drives() -> str:
    """List all mounted local and external drives with label, type, and free/total GB."""
    try:
        drive_types = {0: "Unknown", 1: "No Root", 2: "Removable", 3: "Fixed", 4: "Network", 5: "CD-ROM", 6: "RAM Disk"}
        drives = []
        seen = set()
        for part in psutil.disk_partitions(all=False):
            mount = str(part.mountpoint or "").strip()
            if not mount or mount.upper() in seen:
                continue
            seen.add(mount.upper())
            label = ""
            dtype = "Fixed"
            if os.name == "nt":
                try:
                    dtype_code = int(ctypes.windll.kernel32.GetDriveTypeW(mount))
                    dtype = drive_types.get(dtype_code, "Fixed")
                except Exception:
                    pass
                try:
                    vol_buf = ctypes.create_unicode_buffer(256)
                    if ctypes.windll.kernel32.GetVolumeInformationW(mount, vol_buf, 256, None, None, None, None, 0):
                        label = str(vol_buf.value or "").strip()
                except Exception:
                    pass
            try:
                usage = psutil.disk_usage(mount)
                total_gb = round(usage.total / (1024 ** 3), 2)
                used_gb = round(usage.used / (1024 ** 3), 2)
                free_gb = round(usage.free / (1024 ** 3), 2)
                percent_used = float(usage.percent)
            except OSError:
                continue
            drives.append({
                "drive": mount.rstrip("\\"),
                "path": mount,
                "label": label or ("Local Disk" if dtype == "Fixed" else dtype),
                "type": dtype,
                "fstype": str(part.fstype or ""),
                "total_gb": total_gb,
                "used_gb": used_gb,
                "free_gb": free_gb,
                "percent_used": percent_used,
            })

        lines = [f"Mounted drives ({len(drives)}):"]
        for d in drives:
            lines.append(
                f"- **{d['drive']}** ({d['label']}, {d['type']}) — {d['free_gb']:.1f} GB free / {d['total_gb']:.1f} GB total ({d['percent_used']:.1f}% used)"
            )
        return _result("list_drives", drives=drives, count=len(drives), summary="\n".join(lines))
    except Exception as exc:
        return _error("list_drives", "inspection_failed", exc)


def shutdown_pc(delay_seconds: int = 0) -> str:
    """Shut down the Windows PC after optional delay (requires ToolExecutor confirmation)."""
    if os.name != "nt":
        return _error("shutdown_pc", "unsupported_platform", "PC power control is available only on Windows")
    try:
        delay = max(0, min(int(delay_seconds or 0), 86400))
        res = subprocess.run(["shutdown", "/s", "/t", str(delay)], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            return _error("shutdown_pc", "power_failed", (res.stderr or res.stdout or f"exit {res.returncode}").strip())
        msg = f"PC shutdown initiated ({delay}s delay)." if delay else "PC shutdown initiated."
        return _result("shutdown_pc", delay_seconds=delay, message=msg)
    except Exception as exc:
        return _error("shutdown_pc", "power_failed", exc)


def restart_pc(delay_seconds: int = 0) -> str:
    """Restart the Windows PC after optional delay (requires ToolExecutor confirmation)."""
    if os.name != "nt":
        return _error("restart_pc", "unsupported_platform", "PC power control is available only on Windows")
    try:
        delay = max(0, min(int(delay_seconds or 0), 86400))
        res = subprocess.run(["shutdown", "/r", "/t", str(delay)], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            return _error("restart_pc", "power_failed", (res.stderr or res.stdout or f"exit {res.returncode}").strip())
        msg = f"PC restart initiated ({delay}s delay)." if delay else "PC restart initiated."
        return _result("restart_pc", delay_seconds=delay, message=msg)
    except Exception as exc:
        return _error("restart_pc", "power_failed", exc)


def cancel_scheduled_power() -> str:
    """Cancel a pending Windows shutdown or restart."""
    if os.name != "nt":
        return _error("cancel_scheduled_power", "unsupported_platform", "PC power control is available only on Windows")
    try:
        res = subprocess.run(["shutdown", "/a"], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            if res.returncode == 1116 or "no shutdown" in detail.lower():
                return _result("cancel_scheduled_power", cancelled=False, message="No shutdown or restart was currently scheduled.")
            return _error("cancel_scheduled_power", "power_failed", detail or f"exit {res.returncode}")
        return _result("cancel_scheduled_power", cancelled=True, message="Cancelled the scheduled shutdown/restart.")
    except Exception as exc:
        return _error("cancel_scheduled_power", "power_failed", exc)


def sleep_pc() -> str:
    """Put the Windows PC to sleep via powrprof SetSuspendState."""
    if os.name != "nt":
        return _error("sleep_pc", "unsupported_platform", "PC sleep is available only on Windows")
    try:
        ok = ctypes.windll.powrprof.SetSuspendState(0, 0, 0)
        if not ok:
            return _error("sleep_pc", "power_failed", "Windows rejected the sleep request.")
        return _result("sleep_pc", message="Putting laptop to sleep.")
    except Exception as exc:
        return _error("sleep_pc", "power_failed", exc)


def hibernate_pc() -> str:
    """Hibernate the Windows PC cleanly, reporting honestly if disabled."""
    if os.name != "nt":
        return _error("hibernate_pc", "unsupported_platform", "PC hibernate is available only on Windows")
    try:
        res = subprocess.run(["shutdown", "/h"], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            return _error("hibernate_pc", "power_failed", detail or "Hibernation may be disabled on this device.")
        return _result("hibernate_pc", message="Hibernating the PC.")
    except Exception as exc:
        return _error("hibernate_pc", "power_failed", exc)


def lock_screen() -> str:
    """Lock the Windows session immediately."""
    if os.name != "nt":
        return _error("lock_screen", "unsupported_platform", "Screen lock is available only on Windows")
    try:
        ok = ctypes.windll.user32.LockWorkStation()
        if not ok:
            return _error("lock_screen", "power_failed", "Could not lock the Windows screen.")
        return _result("lock_screen", message="Screen locked.")
    except Exception as exc:
        return _error("lock_screen", "power_failed", exc)


def turn_off_display() -> str:
    """Turn off the Windows display monitor cleanly via SC_MONITORPOWER."""
    if os.name != "nt":
        return _error("turn_off_display", "unsupported_platform", "Display power control is available only on Windows")
    try:
        HWND_BROADCAST = 0xFFFF
        WM_SYSCOMMAND = 0x0112
        SC_MONITORPOWER = 0xF170
        ctypes.windll.user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)
        return _result("turn_off_display", message="Turned off the display.")
    except Exception as exc:
        return _error("turn_off_display", "power_failed", exc)


def set_dark_mode(enabled: bool = True) -> str:
    """Toggle Windows 11 App & System Light/Dark theme via Personalize registry and broadcast change."""
    if os.name != "nt":
        return _error("set_dark_mode", "unsupported_platform", "Windows theme control is available only on Windows")
    try:
        import winreg
        val = 0 if bool(enabled) else 1
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, val)
            winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, val)
        # Notify shell/explorer of ImmersiveColorSet theme change (best-effort)
        try:
            HWND_BROADCAST = 0xFFFF
            WM_SETTINGCHANGE = 0x001A
            SMTO_ABORTIFHUNG = 0x0002
            ctypes.windll.user32.SendMessageTimeoutW(
                HWND_BROADCAST, WM_SETTINGCHANGE, 0, "ImmersiveColorSet", SMTO_ABORTIFHUNG, 500, None
            )
        except Exception:
            pass
        mode_name = "Dark mode" if bool(enabled) else "Light mode"
        return _result("set_dark_mode", enabled=bool(enabled), message=f"Windows {mode_name} enabled.")
    except Exception as exc:
        return _error("set_dark_mode", "theme_failed", exc)


def media_control(action: str = "play_pause") -> str:
    """Send Windows virtual media key events (play_pause, next, previous, stop)."""
    if os.name != "nt":
        return _error("media_control", "unsupported_platform", "Media key controls are available only on Windows")
    act = " ".join(str(action or "").strip().lower().split()).replace("-", "_")
    aliases = {
        "play": "play_pause", "pause": "play_pause", "play_pause": "play_pause", "toggle": "play_pause",
        "next": "next", "next_track": "next", "skip": "next",
        "prev": "previous", "previous": "previous", "previous_track": "previous", "back": "previous",
        "stop": "stop",
    }
    norm_action = aliases.get(act)
    vk_map = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
    if not norm_action:
        return _error("media_control", "invalid_argument", "Supported actions: play_pause, next, previous, stop.", recoverable=False)
    try:
        vk = vk_map[norm_action]
        KEYEVENTF_KEYUP = 0x0002
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        return _result("media_control", action=norm_action, message=f"Sent media control: {norm_action.replace('_', '/')}.")
    except Exception as exc:
        return _error("media_control", "media_failed", exc)


def empty_recycle_bin(drive: str = "") -> str:
    """Empty the Windows Recycle Bin (requires explicit ToolExecutor confirmation)."""
    if os.name != "nt":
        return _error("empty_recycle_bin", "unsupported_platform", "Recycle Bin control is available only on Windows")
    try:
        flags = 0x0001 | 0x0002 | 0x0004  # NOCONFIRMATION | NOPROGRESSUI | NOSOUND
        root = None
        drive_label = "all drives"
        if str(drive or "").strip():
            letter = re.sub(r"[^a-zA-Z]", "", str(drive))[:1].upper()
            if letter:
                root = f"{letter}:\\"
                drive_label = f"{letter}:"
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, root, flags)
        # S_OK (0) or E_UNEXPECTED/empty (-2147418113 when already empty on some Windows builds)
        if hr not in (0, -2147418113):
            return _error("empty_recycle_bin", "recycle_bin_failed", f"SHEmptyRecycleBinW returned code {hr}.")
        return _result("empty_recycle_bin", drive=drive_label, message=f"Emptied Recycle Bin ({drive_label}).")
    except Exception as exc:
        return _error("empty_recycle_bin", "recycle_bin_failed", exc)


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def _read_system_power_status() -> dict:
    status = _SYSTEM_POWER_STATUS()
    plugged_in = None
    battery_percent = None
    battery_saver_on = False
    try:
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            if status.ACLineStatus in (0, 1):
                plugged_in = (status.ACLineStatus == 1)
            if status.BatteryLifePercent <= 100:
                battery_percent = int(status.BatteryLifePercent)
            battery_saver_on = bool(status.SystemStatusFlag & 1)
    except Exception:
        pass
    if battery_percent is None or plugged_in is None:
        try:
            batt = psutil.sensors_battery()
            if batt is not None:
                if battery_percent is None:
                    battery_percent = int(round(batt.percent))
                if plugged_in is None:
                    plugged_in = bool(batt.power_plugged)
        except Exception:
            pass
    return {
        "battery_saver_on": battery_saver_on,
        "plugged_in": plugged_in,
        "battery_percent": battery_percent,
    }


def _query_powercfg_timeouts(sub_guid: str, setting_guid: str) -> tuple[Optional[int], Optional[int]]:
    """Query AC/DC timeout in minutes via `powercfg /query SCHEME_CURRENT ...`."""
    try:
        proc = subprocess.run(
            ["powercfg", "/query", "SCHEME_CURRENT", sub_guid, setting_guid],
            capture_output=True, text=True, timeout=4.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = proc.stdout or ""
        ac_m = re.search(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
        dc_m = re.search(r"Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
        ac_min = round(int(ac_m.group(1), 16) / 60) if ac_m else None
        dc_min = round(int(dc_m.group(1), 16) / 60) if dc_m else None
        return ac_min, dc_min
    except Exception:
        return None, None


def get_power_and_battery_settings() -> str:
    """Read live Windows 11 active power plan, Battery Saver state, charge status, and screen/sleep timeouts."""
    if os.name != "nt":
        return _error("get_power_and_battery_settings", "unsupported_os", "Power settings are available only on Windows.", recoverable=False)
    try:
        power_plan = "Balanced"
        plan_guid = ""
        try:
            proc = subprocess.run(
                ["powercfg", "/getactivescheme"],
                capture_output=True, text=True, timeout=4.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            m = re.search(r"GUID:\s*([0-9a-fA-F-]+)\s*\(([^)]+)\)", proc.stdout or "")
            if m:
                plan_guid = m.group(1).strip()
                power_plan = m.group(2).strip()
        except Exception:
            pass

        pwr = _read_system_power_status()
        ac_screen, dc_screen = _query_powercfg_timeouts(
            "7516b95f-f776-4464-8c53-06167f40cc99",
            "3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e",
        )
        ac_sleep, dc_sleep = _query_powercfg_timeouts(
            "238c9fa8-0aad-41ed-83f4-97be242c8f20",
            "29f6c1db-86da-48c5-9fdb-f2b67b1f44da",
        )

        saver_str = "ON" if pwr["battery_saver_on"] else "OFF"
        plug_str = "Plugged in" if pwr["plugged_in"] is True else ("On battery" if pwr["plugged_in"] is False else "Unknown")
        batt_str = f"{pwr['battery_percent']}%" if pwr["battery_percent"] is not None else "N/A"
        lines = [
            f"Power plan: {power_plan}",
            f"Battery Saver: {saver_str} ({plug_str}, {batt_str})",
        ]
        if ac_screen is not None or dc_screen is not None:
            lines.append(f"Screen timeout: {ac_screen if ac_screen is not None else '?'} min AC / {dc_screen if dc_screen is not None else '?'} min battery")
        if ac_sleep is not None or dc_sleep is not None:
            lines.append(f"Sleep timeout: {ac_sleep if ac_sleep is not None else '?'} min AC / {dc_sleep if dc_sleep is not None else '?'} min battery")

        return _result(
            "get_power_and_battery_settings",
            power_plan=power_plan,
            power_plan_guid=plan_guid,
            battery_saver_on=pwr["battery_saver_on"],
            plugged_in=pwr["plugged_in"],
            battery_percent=pwr["battery_percent"],
            ac_screen_timeout_min=ac_screen,
            dc_screen_timeout_min=dc_screen,
            ac_sleep_timeout_min=ac_sleep,
            dc_sleep_timeout_min=dc_sleep,
            summary="\n".join(lines),
        )
    except Exception as exc:
        return _error("get_power_and_battery_settings", "power_query_failed", exc)


class _DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32),
        ("dmSpecVersion", ctypes.c_ushort),
        ("dmDriverVersion", ctypes.c_ushort),
        ("dmSize", ctypes.c_ushort),
        ("dmDriverExtra", ctypes.c_ushort),
        ("dmFields", ctypes.c_ulong),
        ("dmPositionX", ctypes.c_long),
        ("dmPositionY", ctypes.c_long),
        ("dmDisplayOrientation", ctypes.c_ulong),
        ("dmDisplayFixedOutput", ctypes.c_ulong),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", ctypes.c_ushort),
        ("dmBitsPerPel", ctypes.c_ulong),
        ("dmPelsWidth", ctypes.c_ulong),
        ("dmPelsHeight", ctypes.c_ulong),
        ("dmDisplayFlags", ctypes.c_ulong),
        ("dmDisplayFrequency", ctypes.c_ulong),
        ("dmICMMethod", ctypes.c_ulong),
        ("dmICMIntent", ctypes.c_ulong),
        ("dmMediaType", ctypes.c_ulong),
        ("dmDitherType", ctypes.c_ulong),
        ("dmReserved1", ctypes.c_ulong),
        ("dmReserved2", ctypes.c_ulong),
        ("dmPanningWidth", ctypes.c_ulong),
        ("dmPanningHeight", ctypes.c_ulong),
    ]


def get_display_settings() -> str:
    """Read live Windows 11 screen resolution, refresh rate (Hz), scale factor, and Light/Dark theme."""
    if os.name != "nt":
        return _error("get_display_settings", "unsupported_os", "Display settings are available only on Windows.", recoverable=False)
    try:
        width = 0
        height = 0
        refresh_hz = 0
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        ENUM_CURRENT_SETTINGS = -1
        if ctypes.windll.user32.EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
            width = int(dm.dmPelsWidth)
            height = int(dm.dmPelsHeight)
            refresh_hz = int(dm.dmDisplayFrequency)

        scale_percent = 100
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
            if dpi > 0:
                scale_percent = int(round((dpi / 96.0) * 100))
        except Exception:
            pass

        theme_mode = "Unknown"
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                apps_light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                theme_mode = "Light" if int(apps_light) == 1 else "Dark"
        except Exception:
            pass

        resolution = f"{width}x{height}" if width and height else "Unknown"
        summary = (
            f"Display: {resolution} @ {refresh_hz} Hz\n"
            f"Scale: {scale_percent}% | Theme: {theme_mode} mode"
        )
        return _result(
            "get_display_settings",
            width=width,
            height=height,
            resolution=resolution,
            refresh_rate_hz=refresh_hz,
            scale_percent=scale_percent,
            theme_mode=theme_mode,
            summary=summary,
        )
    except Exception as exc:
        return _error("get_display_settings", "display_query_failed", exc)


def _normalize_startup_source(raw_source: str, short_source: str = "") -> str:
    if short_source:
        return short_source
    low = str(raw_source or "").strip().lower()
    if low in {"user startup", "all users startup", "user registry", "system registry"}:
        return str(raw_source).strip().title() if " " in str(raw_source) else str(raw_source)
    if "local_machine" in low or "hklm" in low:
        return "System Registry"
    if "run" in low or "currentversion" in low:
        return "User Registry"
    return str(raw_source or "Startup")


def get_startup_apps(query: str = "", limit: int = 50) -> str:
    """List current user and machine startup apps from Registry Run keys and Startup folders cleanly."""
    if os.name != "nt":
        return _error("get_startup_apps", "unsupported_os", "Startup apps are available only on Windows.", recoverable=False)
    try:
        rows = _read_startup_registry_entries()
        for r in rows:
            r["source"] = _normalize_startup_source(r.get("source", ""), r.get("short_source", ""))
            r.pop("short_source", None)
        for folder_label, base in (("User Startup", os.getenv("APPDATA", "")), ("All Users Startup", os.getenv("PROGRAMDATA", ""))):
            path = os.path.join(base, r"Microsoft\Windows\Start Menu\Programs\Startup") if base else ""
            try:
                for entry in os.scandir(path) if path and os.path.isdir(path) else []:
                    ename = str(entry.name or "").strip()
                    elower = ename.lower()
                    if not ename or ename.startswith(".") or elower in {"desktop.ini", "thumbs.db"}:
                        continue
                    display_name = re.sub(r"\.lnk$", "", ename, flags=re.I).strip() or ename
                    rows.append({"name": display_name[:200], "command": entry.path[:500], "source": folder_label})
            except OSError:
                continue
        needle = str(query or "").strip().casefold()[:100]
        if needle:
            rows = [r for r in rows if needle in (r["name"] + " " + r["command"]).casefold()]
        cap = max(1, min(int(limit or 50), 200))
        sliced = rows[:cap]
        lines = [f"Startup Apps ({len(rows)} found):"]
        for idx, r in enumerate(sliced[:20], 1):
            lines.append(f"{idx}. {r['name']} ({r['source']})")
        if not rows:
            lines = ["No startup apps found in Run keys or Startup folders."]
        return _result("get_startup_apps", apps=sliced, programs=sliced, count=len(rows), summary="\n".join(lines))
    except Exception as exc:
        return _error("get_startup_apps", "startup_query_failed", exc)


def get_connected_bluetooth_devices() -> str:
    """List paired and currently connected Bluetooth devices cleanly alongside radio state."""
    if os.name != "nt":
        return _error("get_connected_bluetooth_devices", "unsupported_os", "Bluetooth inspection is available only on Windows.", recoverable=False)
    try:
        output = _run_powershell(
            _winrt_radios_prelude()
            + "$radios = [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]::GetRadiosAsync(); "
            "$list = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null, @($radios)).GetAwaiter().GetResult(); "
            "$bt = $list | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1; "
            "$state = if ($bt) { [string]$bt.State } else { 'Unavailable' }; "
            "$allDevs = @(Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -and $_.InstanceId -like 'BTHENUM\\DEV_*' }); "
            "$connected = @($allDevs | Where-Object { $_.Status -eq 'OK' } | Select-Object -ExpandProperty FriendlyName -Unique); "
            "$paired = @($allDevs | Select-Object -ExpandProperty FriendlyName -Unique); "
            "[pscustomobject]@{ State=$state; Connected=$connected; Paired=$paired } | ConvertTo-Json -Depth 3 -Compress",
            timeout_seconds=6.0,
        )
        parsed = json.loads(output.strip()) if output.strip() else {}
        state = str(parsed.get("State") or "Unavailable")
        radio_on = (state.lower() == "on")

        def _norm_list(val):
            if isinstance(val, str):
                return [val.strip()] if val.strip() else []
            return [str(v).strip() for v in (val or []) if str(v).strip()]

        connected = _norm_list(parsed.get("Connected"))
        paired = _norm_list(parsed.get("Paired"))
        if not radio_on:
            summary = f"Bluetooth is {state}. No devices connected."
        elif connected:
            summary = f"Bluetooth is ON. Connected device(s): {', '.join(connected)}."
        elif paired:
            summary = f"Bluetooth is ON. No active connections; paired devices: {', '.join(paired)}."
        else:
            summary = "Bluetooth is ON. No paired or connected devices found."
        return _result(
            "get_connected_bluetooth_devices",
            radio_enabled=radio_on,
            state=state,
            connected_devices=connected,
            paired_devices=paired,
            count=len(connected),
            summary=summary,
        )
    except Exception as exc:
        return _error("get_connected_bluetooth_devices", "bluetooth_query_failed", exc)


def set_power_mode(mode: str = "balanced") -> str:
    """Switch Windows power scheme cleanly (power_saver, balanced, performance)."""
    if os.name != "nt":
        return _error("set_power_mode", "unsupported_os", "Power mode control is available only on Windows.", recoverable=False)
    norm = " ".join(str(mode or "").strip().lower().replace("-", "_").split())
    aliases = {
        "power_saver": "power_saver", "power saver": "power_saver", "saver": "power_saver",
        "battery_saver": "power_saver", "battery saver": "power_saver", "eco": "power_saver",
        "balanced": "balanced",
        "performance": "performance", "high_performance": "performance", "high performance": "performance",
        "best_performance": "performance", "best performance": "performance",
    }
    target = aliases.get(norm)
    if not target:
        return _error("set_power_mode", "invalid_argument", "Supported power modes: power_saver, balanced, performance.", recoverable=False)
    guid_map = {
        "power_saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
        "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
        "performance": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
    }
    try:
        proc = subprocess.run(
            ["powercfg", "/setactive", guid_map[target]],
            capture_output=True, text=True, timeout=4.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            label = target.replace("_", " ").title()
            return _result("set_power_mode", mode=target, message=f"Set Windows power mode to {label}.")
        # Modern Standby systems often expose only Balanced plan and use Settings UI overlay; open power settings honestly
        open_windows_settings("power")
        return _result(
            "set_power_mode",
            mode=target,
            applied=False,
            fallback_settings_opened=True,
            message=f"Windows prevented setting scheme '{target}' silently (Modern Standby system); opened Power & Battery settings.",
        )
    except Exception as exc:
        return _error("set_power_mode", "power_mode_failed", exc)


def set_battery_saver(enabled: bool = True) -> str:
    """Toggle Windows Battery Saver threshold cleanly or open Battery Saver settings honestly if plugged in."""
    if os.name != "nt":
        return _error("set_battery_saver", "unsupported_os", "Battery Saver control is available only on Windows.", recoverable=False)
    if not isinstance(enabled, bool):
        enabled = str(enabled).strip().lower() in {"1", "true", "on", "yes", "enable"}
    try:
        pwr = _read_system_power_status()
        threshold = 100 if enabled else 20
        subprocess.run(
            ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_ENERGYSAVER", "ESBATTTHRESHOLD", str(threshold)],
            capture_output=True, text=True, timeout=4.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        subprocess.run(
            ["powercfg", "/setactive", "SCHEME_CURRENT"],
            capture_output=True, text=True, timeout=4.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        after = _read_system_power_status()
        if enabled and pwr.get("plugged_in") is True and not after.get("battery_saver_on"):
            open_windows_settings("batterysaver")
            return _result(
                "set_battery_saver",
                enabled=enabled,
                battery_saver_on=False,
                fallback_settings_opened=True,
                message="Your laptop is plugged in, so Windows prevents activating Battery Saver while charging; opened Battery Saver settings.",
            )
        state_word = "ON" if after.get("battery_saver_on") else "OFF"
        return _result(
            "set_battery_saver",
            enabled=enabled,
            battery_saver_on=bool(after.get("battery_saver_on")),
            message=f"Battery Saver threshold updated (Battery Saver is now {state_word}).",
        )
    except Exception as exc:
        return _error("set_battery_saver", "battery_saver_failed", exc)


def set_night_light(enabled: bool = True) -> str:
    """Toggle Night Light cleanly via CloudStore state when supported, or open Night Light settings honestly."""
    if os.name != "nt":
        return _error("set_night_light", "unsupported_os", "Night Light control is available only on Windows.", recoverable=False)
    if not isinstance(enabled, bool):
        enabled = str(enabled).strip().lower() in {"1", "true", "on", "yes", "enable"}
    try:
        import winreg
        key_path = (
            r"Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current"
            r"\default$windows.data.bluelightreduction.bluelightreductionstate"
            r"\windows.data.bluelightreduction.bluelightreductionstate"
        )
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                raw, reg_type = winreg.QueryValueEx(key, "Data")
                data = bytearray(raw)
                # Windows 11 CloudStore binary header: index 18 encodes enabled state (0x15 on / 0x13 off) when byte len > 24
                if len(data) > 24 and data[18] in (0x13, 0x15):
                    data[18] = 0x15 if enabled else 0x13
                    winreg.SetValueEx(key, "Data", 0, reg_type, bytes(data))
                    label = "ON" if enabled else "OFF"
                    return _result("set_night_light", enabled=enabled, message=f"Updated Night Light state to {label}.")
        except OSError:
            pass

        open_windows_settings("nightlight")
        return _result(
            "set_night_light",
            enabled=enabled,
            fallback_settings_opened=True,
            message="Opened Windows Night Light settings (Windows restricts direct background Night Light toggling cleanly on this build).",
        )
    except Exception as exc:
        return _error("set_night_light", "night_light_failed", exc)


def set_taskbar_autohide(enabled: bool = True) -> str:
    """Toggle Windows taskbar auto-hide via Explorer StuckRects3 registry setting and notify taskbar."""
    if os.name != "nt":
        return _error("set_taskbar_autohide", "unsupported_os", "Taskbar control is available only on Windows.", recoverable=False)
    if not isinstance(enabled, bool):
        enabled = str(enabled).strip().lower() in {"1", "true", "on", "yes", "enable"}
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            raw, reg_type = winreg.QueryValueEx(key, "Settings")
            data = bytearray(raw)
            if len(data) <= 8:
                return _error("set_taskbar_autohide", "taskbar_invalid_state", "Unexpected StuckRects3 buffer layout.")
            if enabled:
                data[8] |= 0x01
            else:
                data[8] &= ~0x01
            winreg.SetValueEx(key, "Settings", 0, reg_type, bytes(data))

        try:
            HWND_BROADCAST = 0xFFFF
            WM_SETTINGCHANGE = 0x001A
            SMTO_ABORTIFHUNG = 0x0002
            ctypes.windll.user32.SendMessageTimeoutW(
                HWND_BROADCAST, WM_SETTINGCHANGE, 0, "TraySettings", SMTO_ABORTIFHUNG, 500, None
            )
        except Exception:
            pass
        state_word = "enabled" if enabled else "disabled"
        return _result(
            "set_taskbar_autohide",
            enabled=enabled,
            message=f"Taskbar auto-hide {state_word}. (If Windows Explorer doesn't refresh immediately, Taskbar Settings or Explorer restart applies it.)",
        )
    except Exception as exc:
        return _error("set_taskbar_autohide", "taskbar_failed", exc)


def set_screen_timeout(minutes: int) -> str:
    """Set Windows AC and DC display monitor timeout in minutes (0 = Never, up to 480)."""
    if os.name != "nt":
        return _error("set_screen_timeout", "unsupported_os", "Screen timeout control is available only on Windows.", recoverable=False)
    try:
        m = int(minutes)
    except (TypeError, ValueError):
        return _error("set_screen_timeout", "invalid_argument", "Minutes must be a whole number between 0 and 480.", recoverable=False)
    if m < 0 or m > 480:
        return _error("set_screen_timeout", "invalid_argument", "Minutes must be between 0 (Never) and 480.", recoverable=False)
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p1 = subprocess.run(["powercfg", "/change", "monitor-timeout-ac", str(m)], capture_output=True, text=True, timeout=4.0, creationflags=flags)
        p2 = subprocess.run(["powercfg", "/change", "monitor-timeout-dc", str(m)], capture_output=True, text=True, timeout=4.0, creationflags=flags)
        if p1.returncode != 0 and p2.returncode != 0:
            err = (p1.stderr or p2.stderr or "powercfg rejected timeout change").strip()
            return _error("set_screen_timeout", "screen_timeout_failed", err)
        desc = "Never" if m == 0 else f"{m} minute(s)"
        return _result("set_screen_timeout", minutes=m, message=f"Set AC and DC screen timeout to {desc}.")
    except Exception as exc:
        return _error("set_screen_timeout", "screen_timeout_failed", exc)


def read_clipboard_text() -> str:
    """Read current clipboard text locally with a sensitive-content caution when keys/OTPs/cards appear."""
    try:
        from execution.clipboard import read_clipboard
        raw = str(read_clipboard() or "")
        if not raw or raw == "Clipboard is empty or does not contain text.":
            return _result("read_clipboard_text", empty=True, text="", summary="Your clipboard is currently empty (or doesn't contain text).")
        if raw.startswith("Failed to read clipboard:"):
            return _error("read_clipboard_text", "clipboard_failed", raw)
        from brain.ai.privacy_scrubber import contains_sensitive_text
        has_secret = contains_sensitive_text(raw)
        caution = " (Caution: clipboard appears to contain a key, OTP, card, or password — kept strictly local.)" if has_secret else ""
        preview = raw[:1500] + ("...(truncated)" if len(raw) > 1500 else "")
        return _result(
            "read_clipboard_text",
            empty=False,
            has_sensitive=has_secret,
            length=len(raw),
            text=preview,
            summary=f"Clipboard content{caution}:\n{preview}",
        )
    except Exception as exc:
        return _error("read_clipboard_text", "clipboard_failed", exc)


def describe_screen_locally(question: str = "Describe what is on this screen concisely.") -> str:
    """Capture screenshot locally and inspect via Ollama Vision or local OCR/context fallback."""
    try:
        from execution.screen_vision import describe_screen_locally as _run_describe
        return _run_describe(question=question)
    except Exception as exc:
        return _error("describe_screen_locally", "vision_failed", exc)


def look_at_screen() -> str:
    """Read the active non-Echo window and local WinRT OCR text safely with secret scrubbing."""
    try:
        from execution.screen_vision import _get_topmost_non_echo_window, capture_active_screen_context_local
        from execution.pilot_screen import detect_sensitive_context

        win = _get_topmost_non_echo_window() or {}
        if isinstance(win, dict) and win:
            blocked, reason = detect_sensitive_context(str(win.get("title") or ""), "", [])
            if blocked:
                return json.dumps({
                    "success": False,
                    "blocked": True,
                    "operation": "look_at_screen",
                    "summary": reason or "Blocked: sensitive password, UAC, or banking screen cannot be inspected.",
                }, ensure_ascii=False)

        ctx = capture_active_screen_context_local()
        if not ctx:
            return _result(
                "look_at_screen",
                screen_context="",
                summary="I checked the desktop, and there is no readable active window text right now.",
            )
        return _result("look_at_screen", screen_context=ctx, summary=ctx)
    except Exception as exc:
        return _error("look_at_screen", "vision_failed", exc)


def list_taskbar_apps() -> str:
    """Inspect Windows taskbar buttons left-to-right locally (UIA with visible window fallback)."""
    try:
        from execution.screen_vision import list_taskbar_apps_local
        data = list_taskbar_apps_local()
        return json.dumps({"operation": "list_taskbar_apps", **data}, ensure_ascii=False)
    except Exception as exc:
        return _error("list_taskbar_apps", "taskbar_failed", exc)


def open_taskbar_app(app_or_slot: str) -> str:
    """Open or focus a pinned/running Windows 11 taskbar app by slot number (1-9) or app name via Win+1..9."""
    raw = " ".join(str(app_or_slot or "").strip().split())
    if not raw:
        return _error("open_taskbar_app", "missing_target", "Specify a taskbar app name or slot (1-9).")

    try:
        from execution.pilot_mode import run_pilot_task
        from execution.screen_vision import _clean_taskbar_app_label, list_taskbar_apps_local

        ordinal_map = {
            "1": 1, "1st": 1, "first": 1, "one": 1,
            "2": 2, "2nd": 2, "second": 2, "two": 2,
            "3": 3, "3rd": 3, "third": 3, "three": 3,
            "4": 4, "4th": 4, "fourth": 4, "four": 4,
            "5": 5, "5th": 5, "fifth": 5, "five": 5,
            "6": 6, "6th": 6, "sixth": 6, "six": 6,
            "7": 7, "7th": 7, "seventh": 7, "seven": 7,
            "8": 8, "8th": 8, "eighth": 8, "eight": 8,
            "9": 9, "9th": 9, "ninth": 9, "nine": 9,
        }
        cleaned_query = re.sub(r"\s+(?:from|on|in)\s+(?:the\s+)?taskbar$", "", raw, flags=re.IGNORECASE).strip()
        cleaned_query = re.sub(r"^(?:slot|app|number|#)\s*", "", cleaned_query, flags=re.IGNORECASE).strip()
        low_q = _clean_taskbar_app_label(cleaned_query).lower()

        slot: int = ordinal_map.get(low_q, 0)
        if not slot and low_q.isdigit():
            slot = int(low_q)

        if slot:
            if slot < 1 or slot > 9:
                return _error("open_taskbar_app", "slot_out_of_range", f"Win+1..9 only supports slots 1-9 (got {slot}).")
            pilot_res = json.loads(run_pilot_task(f"press win+{slot}"))
            if not pilot_res.get("success"):
                return json.dumps({
                    "success": False,
                    "operation": "open_taskbar_app",
                    "slot": slot,
                    "summary": pilot_res.get("summary") or f"Could not open taskbar slot {slot}.",
                }, ensure_ascii=False)
            return json.dumps({
                "success": True,
                "operation": "open_taskbar_app",
                "slot": slot,
                "summary": f"Opened taskbar app {slot}.",
            }, ensure_ascii=False)

        tb_data = list_taskbar_apps_local() or {}
        apps = tb_data.get("apps") or []
        matched = None
        for app in apps:
            aname = _clean_taskbar_app_label(app.get("name") or "")
            alow = aname.lower()
            if low_q == alow or (low_q and re.search(rf"\b{re.escape(low_q)}\b", alow)):
                matched = {**app, "clean_name": aname}
                break
        if matched is None and len(low_q) >= 3:
            for app in apps:
                aname = _clean_taskbar_app_label(app.get("name") or "")
                if low_q in aname.lower():
                    matched = {**app, "clean_name": aname}
                    break
        if matched is None:
            tb_summary = tb_data.get("summary") or "No taskbar apps detected."
            return json.dumps({
                "success": False,
                "operation": "open_taskbar_app",
                "summary": f"Could not find '{raw}' on the taskbar.\n{tb_summary}",
            }, ensure_ascii=False)

        found_slot = int(matched.get("slot") or 0)
        clean_name = matched.get("clean_name") or str(matched.get("name") or raw)
        if found_slot < 1 or found_slot > 9:
            return json.dumps({
                "success": False,
                "operation": "open_taskbar_app",
                "app": clean_name,
                "slot": found_slot,
                "summary": f"Found '{clean_name}' at taskbar slot {found_slot}, outside Win+1..9.",
            }, ensure_ascii=False)

        pilot_res = json.loads(run_pilot_task(f"press win+{found_slot}"))
        if not pilot_res.get("success"):
            return json.dumps({
                "success": False,
                "operation": "open_taskbar_app",
                "app": clean_name,
                "slot": found_slot,
                "summary": pilot_res.get("summary") or f"Could not open {clean_name}.",
            }, ensure_ascii=False)
        return json.dumps({
            "success": True,
            "operation": "open_taskbar_app",
            "app": clean_name,
            "slot": found_slot,
            "summary": f"Opened {clean_name}.",
        }, ensure_ascii=False)
    except Exception as exc:
        return _error("open_taskbar_app", "taskbar_launch_failed", exc)


def run_pilot_task(instruction: str, max_steps: int = 8) -> str:
    """Execute a bounded UIA+OCR Safe Pilot GUI task locally with kill-switch & safety gates."""
    try:
        from execution.pilot_mode import run_pilot_task as _run_pilot
        return _run_pilot(instruction=instruction, max_steps=max_steps)
    except Exception as exc:
        return _error("run_pilot_task", "pilot_failed", exc)


def stop_pilot_task() -> str:
    """Immediately stop any running Safe Pilot GUI automation task."""
    try:
        from execution.pilot_mode import stop_active_pilot
        stopped = stop_active_pilot("Stopped by user command.")
        msg = "Stopped active Pilot task." if stopped else "No Pilot task is currently running."
        return _result("stop_pilot_task", stopped=stopped, summary=msg)
    except Exception as exc:
        return _error("stop_pilot_task", "pilot_failed", exc)


def pause_pilot_task() -> str:
    """Pause the currently running Safe Pilot GUI automation task."""
    try:
        from execution.pilot_mode import pause_active_pilot
        paused = pause_active_pilot()
        msg = "Paused active Pilot task." if paused else "No Pilot task is currently running."
        return _result("pause_pilot_task", paused=paused, summary=msg)
    except Exception as exc:
        return _error("pause_pilot_task", "pilot_failed", exc)


def resume_pilot_task() -> str:
    """Resume the currently paused Safe Pilot GUI automation task."""
    try:
        from execution.pilot_mode import resume_active_pilot
        resumed = resume_active_pilot()
        msg = "Resumed Pilot task." if resumed else "No paused Pilot task is currently running."
        return _result("resume_pilot_task", resumed=resumed, summary=msg)
    except Exception as exc:
        return _error("resume_pilot_task", "pilot_failed", exc)
