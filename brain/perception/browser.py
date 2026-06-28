import win32gui


def get_browser():

    hwnd = win32gui.GetForegroundWindow()

    title = win32gui.GetWindowText(hwnd)

    print("Foreground:", title)

    return {

        "browser": "",

        "title": title

    }