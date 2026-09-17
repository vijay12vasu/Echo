import psutil
import platform
import os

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
