import psutil
import platform
import os
import json

_hardware_profile_cache = None

def get_hardware_profile() -> str:
    """Gets static hardware information like CPU, RAM capacity, GPU, NPU, and Windows version. Caches the result."""
    global _hardware_profile_cache
    if _hardware_profile_cache:
        return _hardware_profile_cache
        
    try:
        # Basic Platform info
        system = platform.system()
        release = platform.release()
        version = platform.version()
        machine = platform.machine()
        processor = platform.processor()
        
        # RAM
        ram_gb = round(psutil.virtual_memory().total / (1024.**3), 2)
        
        # CPU cores
        physical_cores = psutil.cpu_count(logical=False)
        total_cores = psutil.cpu_count(logical=True)
        
        # Disk total capacity (using C: drive as primary)
        try:
            disk_total_gb = round(psutil.disk_usage('C:\\').total / (1024.**3), 2)
        except:
            disk_total_gb = "Unknown"
            
        # Try to get GPU/NPU via wmi if available (Windows only)
        gpu_info = "Unknown (wmi module not available or not Windows)"
        npu_info = "Not Detected"
        
        if system == "Windows":
            try:
                import wmi
                w = wmi.WMI()
                gpus = w.Win32_VideoController()
                gpu_names = [g.Name for g in gpus]
                gpu_info = ", ".join(gpu_names) if gpu_names else "None Found"
                
                # Check for NPU by looking at PnP entities
                pnps = w.Win32_PnPEntity()
                npus = [p.Caption for p in pnps if p.Caption and ("NPU" in p.Caption.upper() or "NEURAL PROCESSING UNIT" in p.Caption.upper())]
                if npus:
                    npu_info = ", ".join(npus)
            except Exception:
                gpu_info = "Query failed"
                npu_info = "Query failed"
                
        profile = (
            f"OS: {system} {release} ({version})\n"
            f"Architecture: {machine}\n"
            f"Processor: {processor}\n"
            f"CPU Cores: {physical_cores} physical, {total_cores} logical\n"
            f"Total RAM: {ram_gb} GB\n"
            f"Total Storage (C:): {disk_total_gb} GB\n"
            f"GPU: {gpu_info}\n"
            f"NPU: {npu_info}"
        )
        _hardware_profile_cache = profile
        return profile
    except Exception as e:
        return f"Failed to retrieve hardware profile: {e}"


def get_live_system_state() -> str:
    """Gets live system stats like CPU usage, RAM usage, Battery percentage, and charging state."""
    try:
        cpu_usage = psutil.cpu_percent(interval=0.5)
        
        mem = psutil.virtual_memory()
        ram_usage_percent = mem.percent
        ram_avail_gb = round(mem.available / (1024.**3), 2)
        
        try:
            disk_usage = psutil.disk_usage('C:\\')
            disk_free_gb = round(disk_usage.free / (1024.**3), 2)
            disk_percent = disk_usage.percent
        except:
            disk_free_gb = "Unknown"
            disk_percent = "Unknown"
            
        battery_info = "No battery detected / Desktop"
        if hasattr(psutil, "sensors_battery"):
            battery = psutil.sensors_battery()
            if battery:
                percent = battery.percent
                charging = "Charging" if battery.power_plugged else "Not Charging"
                
                if battery.secsleft < 0:
                    time_left = "Calculating/Unknown"
                else:
                    time_left = f"{battery.secsleft // 60} minutes"
                    
                battery_info = f"{percent}% ({charging}, {time_left} remaining)"
                
        state = (
            f"CPU Usage: {cpu_usage}%\n"
            f"RAM Usage: {ram_usage_percent}% ({ram_avail_gb} GB available)\n"
            f"Storage (C:) Free: {disk_free_gb} GB ({disk_percent}% used)\n"
            f"Battery: {battery_info}"
        )
        return state
    except Exception as e:
        return f"Failed to retrieve live system state: {e}"


def get_network_info() -> str:
    """Gets basic network interface and connection information."""
    try:
        net_io = psutil.net_io_counters()
        info = f"Bytes Sent: {net_io.bytes_sent / (1024**2):.2f} MB\n"
        info += f"Bytes Received: {net_io.bytes_recv / (1024**2):.2f} MB\n\n"
        
        info += "Network Interfaces:\n"
        stats = psutil.net_if_stats()
        for name, stat in stats.items():
            status = "Up" if stat.isup else "Down"
            speed = f"{stat.speed} Mbps" if stat.speed > 0 else "Unknown Speed"
            info += f"- {name}: {status} ({speed})\n"
        return info
    except Exception as e:
        return f"Failed to retrieve network info: {e}"


def list_processes() -> str:
    """Lists currently running processes with their PIDs, skipping idle/system if possible."""
    try:
        processes = []
        truncated = False
        for index, proc in enumerate(psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_info']), 1):
            if index > 3000:
                truncated = True
                break
            try:
                name = proc.info['name']
                pid = proc.info['pid']
                if name.lower() in ("system idle process", "system", "registry"):
                    continue
                mem_mb = getattr(proc.info.get('memory_info'), 'rss', 0) / (1024**2)
                processes.append((pid, name, mem_mb))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        
        # Sort by memory usage descending
        processes.sort(key=lambda x: x[2], reverse=True)
        
        result = "Top Processes (by memory):\n"
        for pid, name, mem in processes[:50]:
            result += f"PID: {pid:<6} | Mem: {mem:>7.1f} MB | {name}\n"
        if truncated:
            result += "Process scan was capped at 3000 entries.\n"
            
        return result
    except Exception as e:
        return f"Failed to list processes: {e}"


def get_process_info(identifier: str) -> str:
    """Gets detailed information for a specific process by PID or exact name."""
    try:
        target_pid = None
        if identifier.isdigit():
            target_pid = int(identifier)
            
        found_procs = []
        for index, proc in enumerate(psutil.process_iter(['pid', 'name', 'exe', 'status', 'create_time', 'memory_info', 'cpu_percent']), 1):
            if index > 3000:
                break
            try:
                if target_pid is not None:
                    if proc.info['pid'] == target_pid:
                        found_procs.append(proc)
                        break
                elif identifier.lower() in str(proc.info['name']).lower():
                    found_procs.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
                
        if not found_procs:
            return f"No process found matching '{identifier}'."
            
        result = ""
        for proc in found_procs[:5]:
            info = proc.info
            mem_mb = getattr(info.get('memory_info'), 'rss', 0) / (1024**2)
            result += (
                f"PID: {info['pid']}\n"
                f"Name: {info['name']}\n"
                f"Status: {info['status']}\n"
                f"Memory: {mem_mb:.1f} MB\n"
                f"CPU: {info['cpu_percent']}%\n"
                f"Path: {info['exe']}\n"
                f"---\n"
            )
        return result
    except Exception as e:
        return f"Failed to get process info: {e}"


def terminate_process(identifier: str) -> str:
    """Terminates a process by PID or exact name. Requires confirmation."""
    try:
        target_pid = int(identifier) if str(identifier).isdigit() else None
        matches = []
        for index, proc in enumerate(psutil.process_iter(['pid', 'name']), 1):
            if index > 3000:
                break
            try:
                info = proc.info
                matched = int(info['pid']) == target_pid if target_pid is not None else str(identifier).casefold() == str(info.get('name', '')).casefold()
                if matched:
                    matches.append(proc)
                    if target_pid is not None or len(matches) > 1:
                        break
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, KeyError):
                continue

        if not matches:
            return json.dumps({"success": False, "operation": "terminate_process",
                               "message": f"No process found matching '{identifier}'."})
        if target_pid is None and len(matches) > 1:
            return json.dumps({"success": False, "operation": "terminate_process",
                               "error_category": "ambiguous_process", "message": "More than one process has that exact name. Use its PID.",
                               "processes": [{"pid": proc.info.get("pid"), "name": proc.info.get("name")} for proc in matches]}, ensure_ascii=False)

        proc = matches[0]
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
            stopped = not proc.is_running()
        except psutil.TimeoutExpired:
            stopped = False
        process = {"name": proc.info.get("name"), "pid": int(proc.info["pid"]), "verified_stopped": stopped}
        if not stopped:
            return json.dumps({"success": False, "operation": "terminate_process",
                               "message": "Termination was requested but verification did not confirm the process stopped.",
                               "processes": [process]}, ensure_ascii=False)
        return json.dumps({"success": True, "operation": "terminate_process",
                           "message": "Successfully terminated and verified.", "processes": [process]}, ensure_ascii=False)
    except psutil.TimeoutExpired:
        return json.dumps({"success": False, "operation": "terminate_process",
                           "message": f"Termination timed out; process state could not be verified for '{identifier}'."})
    except Exception as e:
        return json.dumps({"success": False, "operation": "terminate_process",
                           "message": f"Failed to terminate process: {e}"})
