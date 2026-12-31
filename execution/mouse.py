import ctypes
from ctypes import wintypes
import time

user32 = ctypes.windll.user32

class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

# Windows input constants for SendInput
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800

class MOUSEINPUT(ctypes.Structure):
    _fields_ = (("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)))

class INPUT_I(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT),)

class INPUT(ctypes.Structure):
    _fields_ = (("type", ctypes.c_ulong),
                ("ii", INPUT_I))

def _validate_bounds(x: int, y: int) -> bool:
    """Validates if coordinates are within the virtual screen bounds."""
    v_x = user32.GetSystemMetrics(76) # SM_XVIRTUALSCREEN
    v_y = user32.GetSystemMetrics(77) # SM_YVIRTUALSCREEN
    v_w = user32.GetSystemMetrics(78) # SM_CXVIRTUALSCREEN
    v_h = user32.GetSystemMetrics(79) # SM_CYVIRTUALSCREEN
    
    return (v_x <= x <= v_x + v_w) and (v_y <= y <= v_y + v_h)

def get_cursor_position() -> dict:
    """Returns the current cursor coordinates."""
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return {"x": pt.x, "y": pt.y}

def move_cursor(x: int, y: int) -> str:
    """Moves the cursor to absolute coordinates using native Win32 APIs."""
    if not _validate_bounds(x, y):
        return f"Error: Coordinates ({x}, {y}) are outside the screen bounds."
        
    user32.SetCursorPos(x, y)
    
    # Verify move
    pos = get_cursor_position()
    return f"Moved cursor to ({pos['x']}, {pos['y']})"

def click(x: int = None, y: int = None, button: str = "left", clicks: int = 1) -> str:
    """Clicks the mouse using SendInput. Safe and robust."""
    if x is not None and y is not None:
        move_res = move_cursor(x, y)
        if "Error" in move_res:
            return move_res
            
    down_flag = MOUSEEVENTF_LEFTDOWN
    up_flag = MOUSEEVENTF_LEFTUP
    if button == "right":
        down_flag = MOUSEEVENTF_RIGHTDOWN
        up_flag = MOUSEEVENTF_RIGHTUP
    elif button == "middle":
        down_flag = MOUSEEVENTF_MIDDLEDOWN
        up_flag = MOUSEEVENTF_MIDDLEUP
        
    extra = ctypes.c_ulong(0)
    ii_down = INPUT_I()
    ii_down.mi = MOUSEINPUT(0, 0, 0, down_flag, 0, ctypes.pointer(extra))
    inp_down = INPUT(ctypes.c_ulong(INPUT_MOUSE), ii_down)
    
    ii_up = INPUT_I()
    ii_up.mi = MOUSEINPUT(0, 0, 0, up_flag, 0, ctypes.pointer(extra))
    inp_up = INPUT(ctypes.c_ulong(INPUT_MOUSE), ii_up)
    
    for _ in range(clicks):
        user32.SendInput(1, ctypes.pointer(inp_down), ctypes.sizeof(inp_down))
        time.sleep(0.05)
        user32.SendInput(1, ctypes.pointer(inp_up), ctypes.sizeof(inp_up))
        time.sleep(0.05)
        
    pos = get_cursor_position()
    return f"Clicked {button} at ({pos['x']}, {pos['y']}) {clicks} time(s)."

def drag_to(x: int, y: int, button: str = "left", duration: float = 0.4) -> str:
    """Drags the mouse to the specified coordinates."""
    if not _validate_bounds(x, y):
        return f"Error: Coordinates ({x}, {y}) are outside the screen bounds."
        
    down_flag = MOUSEEVENTF_LEFTDOWN
    up_flag = MOUSEEVENTF_LEFTUP
    if button == "right":
        down_flag = MOUSEEVENTF_RIGHTDOWN
        up_flag = MOUSEEVENTF_RIGHTUP
    elif button == "middle":
        down_flag = MOUSEEVENTF_MIDDLEDOWN
        up_flag = MOUSEEVENTF_MIDDLEUP
        
    extra = ctypes.c_ulong(0)
    ii_down = INPUT_I()
    ii_down.mi = MOUSEINPUT(0, 0, 0, down_flag, 0, ctypes.pointer(extra))
    inp_down = INPUT(ctypes.c_ulong(INPUT_MOUSE), ii_down)
    
    ii_up = INPUT_I()
    ii_up.mi = MOUSEINPUT(0, 0, 0, up_flag, 0, ctypes.pointer(extra))
    inp_up = INPUT(ctypes.c_ulong(INPUT_MOUSE), ii_up)
    
    user32.SendInput(1, ctypes.pointer(inp_down), ctypes.sizeof(inp_down))
    time.sleep(0.1)
    user32.SetCursorPos(x, y)
    time.sleep(duration)
    user32.SendInput(1, ctypes.pointer(inp_up), ctypes.sizeof(inp_up))
    
    return f"Dragged {button} to ({x}, {y})."

def scroll_units(delta: int, x: int = None, y: int = None) -> str:
    """Scrolls the mouse wheel by raw Win32 wheel units (120 = 1 notch), optionally moving cursor first."""
    if x is not None and y is not None:
        move_res = move_cursor(int(x), int(y))
        if "Error" in move_res:
            return move_res
        time.sleep(0.06)
    extra = ctypes.c_ulong(0)
    ii = INPUT_I()
    ii.mi = MOUSEINPUT(0, 0, ctypes.c_ulong(int(delta)), MOUSEEVENTF_WHEEL, 0, ctypes.pointer(extra))
    inp = INPUT(ctypes.c_ulong(INPUT_MOUSE), ii)

    user32.SendInput(1, ctypes.pointer(inp), ctypes.sizeof(inp))
    return f"Scrolled by {delta} wheel units."


def scroll(amount: int, x: int = None, y: int = None) -> str:
    """Scrolls the mouse wheel by notch count, optionally positioning the cursor at (x, y) first."""
    scroll_units(int(amount) * 120, x=x, y=y)
    return f"Scrolled by {amount} units."