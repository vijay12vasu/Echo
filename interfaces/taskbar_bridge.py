"""
interfaces/taskbar_bridge.py

Native Windows Taskbar progress bar integration via ITaskbarList3 COM.

Uses the standard Windows COM interface to set progress bar state on
Echo's taskbar button. No Windhawk, no C++, no external dependencies
beyond the built-in `comtypes` package.

Thread Safety:
    All public methods must be called from the Qt GUI thread.
    The EchoUIController marshals calls via QueuedConnection signals.

Failure Behavior:
    All COM calls are wrapped in try/except. If the COM interface
    is unavailable (e.g., headless environment, COM not initialized),
    the bridge silently degrades to a no-op. Echo continues normally.
"""

import ctypes
import ctypes.wintypes
import threading
from typing import Optional


# --- ITaskbarList3 progress bar flags ---
# https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-itaskbarlist3-setprogressstate
TBPF_NOPROGRESS = 0x00000000
TBPF_INDETERMINATE = 0x00000001
TBPF_NORMAL = 0x00000002
TBPF_ERROR = 0x00000004
TBPF_PAUSED = 0x00000008

# COM GUIDs
CLSID_TaskbarList = '{56FDF344-FD6D-11d0-958A-006097C9A090}'
IID_ITaskbarList3 = '{ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf}'


class TaskbarProgressBridge:
    """
    Manages the Windows taskbar progress bar for the Echo window.
    
    Usage:
        bridge = TaskbarProgressBridge()
        bridge.set_hwnd(chat_window.winId())
        bridge.set_state("working")   # pulsing green
        bridge.set_state("waiting")   # yellow bar
        bridge.set_state("idle")      # clear progress
    """
    
    # Map Echo presence states to (TBPF_flag, progress_value_or_None)
    # If progress_value is None, no SetProgressValue call is made (used for INDETERMINATE).
    # If progress_value is (completed, total), SetProgressValue is called.
    _STATE_MAP = {
        "idle":        (TBPF_NOPROGRESS, None),
        "listening":   (TBPF_NOPROGRESS, None),
        "startup":     (TBPF_INDETERMINATE, None),
        "thinking":    (TBPF_INDETERMINATE, None),
        "working":     (TBPF_INDETERMINATE, None),
        "waiting":     (TBPF_PAUSED, (100, 100)),
        "recovering":  (TBPF_PAUSED, (50, 100)),
        "completed":   (TBPF_NORMAL, (100, 100)),
        "attention":   (TBPF_ERROR, (100, 100)),
        "paused":      (TBPF_PAUSED, (50, 100)),
        "background":  (TBPF_INDETERMINATE, None),
    }
    
    def __init__(self):
        self._hwnd: Optional[int] = None
        self._itbl3 = None
        self._initialized = False
        self._current_state: str = "idle"
        self._init_com()
    
    def _init_com(self):
        """Initialize the ITaskbarList3 COM object via manual vtable definition."""
        try:
            import comtypes
            from comtypes import IUnknown, GUID as ComGUID, HRESULT, COMMETHOD
            
            class ITaskbarList(IUnknown):
                _iid_ = ComGUID('{56FDF342-FD6D-11d0-958A-006097C9A090}')
                _methods_ = [
                    COMMETHOD([], HRESULT, 'HrInit'),
                    COMMETHOD([], HRESULT, 'AddTab',
                              (['in'], ctypes.wintypes.HWND, 'hwnd')),
                    COMMETHOD([], HRESULT, 'DeleteTab',
                              (['in'], ctypes.wintypes.HWND, 'hwnd')),
                    COMMETHOD([], HRESULT, 'ActivateTab',
                              (['in'], ctypes.wintypes.HWND, 'hwnd')),
                    COMMETHOD([], HRESULT, 'SetActiveAlt',
                              (['in'], ctypes.wintypes.HWND, 'hwnd')),
                ]
            
            class ITaskbarList2(ITaskbarList):
                _iid_ = ComGUID('{602D4995-B13A-429b-A66E-1935E44F4317}')
                _methods_ = [
                    COMMETHOD([], HRESULT, 'MarkFullscreenWindow',
                              (['in'], ctypes.wintypes.HWND, 'hwnd'),
                              (['in'], ctypes.wintypes.BOOL, 'fFullscreen')),
                ]
            
            class ITaskbarList3(ITaskbarList2):
                _iid_ = ComGUID(IID_ITaskbarList3)
                _methods_ = [
                    COMMETHOD([], HRESULT, 'SetProgressValue',
                              (['in'], ctypes.wintypes.HWND, 'hwnd'),
                              (['in'], ctypes.c_ulonglong, 'ullCompleted'),
                              (['in'], ctypes.c_ulonglong, 'ullTotal')),
                    COMMETHOD([], HRESULT, 'SetProgressState',
                              (['in'], ctypes.wintypes.HWND, 'hwnd'),
                              (['in'], ctypes.c_int, 'tbpfFlags')),
                ]
            
            clsid = ComGUID(CLSID_TaskbarList)
            self._itbl3 = comtypes.CoCreateInstance(
                clsid,
                interface=ITaskbarList3,
                clsctx=comtypes.CLSCTX_INPROC_SERVER
            )
            
            try:
                self._itbl3.HrInit()
            except Exception as e:
                if "Not implemented" not in str(e):
                    raise
                    
            self._initialized = True
            print("[TaskbarBridge] ITaskbarList3 COM initialized successfully")
            
        except ImportError:
            print("[TaskbarBridge] comtypes not available - taskbar progress disabled")
            self._initialized = False
        except Exception as e:
            print(f"[TaskbarBridge] COM initialization failed: {e}")
            self._initialized = False
    
    def set_hwnd(self, hwnd_value):
        """
        Set the target window handle.
        
        Args:
            hwnd_value: The native HWND from QWidget.winId() (an integer sip.voidptr on PySide6)
        """
        if hwnd_value is None:
            self._hwnd = None
            return
            
        try:
            # PySide6 winId() returns a voidptr; int() extracts the integer HWND
            self._hwnd = int(hwnd_value)
            if self._hwnd == 0:
                self._hwnd = None
                print("[TaskbarBridge] Warning: winId() returned 0 - window not yet created")
            else:
                print(f"[TaskbarBridge] HWND set to {self._hwnd}")
        except (TypeError, ValueError) as e:
            print(f"[TaskbarBridge] Failed to convert HWND: {e}")
            self._hwnd = None
    
    @property
    def is_available(self) -> bool:
        """Whether the taskbar bridge is initialized and has a valid HWND."""
        return self._initialized and self._hwnd is not None
    
    def set_state(self, state: str, progress: Optional[int] = None):
        """
        Set the taskbar progress state based on Echo's presence state.
        
        Args:
            state: One of the PresenceState string values (idle, working, waiting, etc.)
            progress: Optional progress percentage (0-100) for WORKING state.
                      If provided and state is "working", shows a determinate green bar.
        """
        if not self.is_available:
            return
        
        self._current_state = state
        
        # Look up the mapping
        tbpf_flag, value_pair = self._STATE_MAP.get(state, (TBPF_NOPROGRESS, None))
        
        # If working with explicit progress, use determinate bar
        if state == "working" and progress is not None and 0 <= progress <= 100:
            tbpf_flag = TBPF_NORMAL
            value_pair = (progress, 100)
        
        self._apply(tbpf_flag, value_pair)
    
    def clear(self):
        """Clear the taskbar progress indicator."""
        self.set_state("idle")
    
    def _apply(self, flag: int, value_pair: Optional[tuple]):
        """Apply the progress state via COM. All errors are caught."""
        if not self.is_available:
            return
            
        try:
            hwnd = ctypes.wintypes.HWND(self._hwnd)
            
            # Set the progress state flag first
            self._itbl3.SetProgressState(hwnd, flag)
            
            # Set the progress value if applicable
            if value_pair is not None:
                completed, total = value_pair
                self._itbl3.SetProgressValue(hwnd, completed, total)
                
        except Exception as e:
            # Never crash Echo for a taskbar cosmetic failure
            print(f"[TaskbarBridge] Progress state update failed: {e}")


# Module-level singleton
_bridge_instance: Optional[TaskbarProgressBridge] = None
_bridge_lock = threading.Lock()

def get_taskbar_bridge() -> TaskbarProgressBridge:
    """Get or create the singleton TaskbarProgressBridge."""
    global _bridge_instance
    with _bridge_lock:
        if _bridge_instance is None:
            _bridge_instance = TaskbarProgressBridge()
        return _bridge_instance
