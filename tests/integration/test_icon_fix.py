import os
import unittest
import win32com.client

class TestIconsAndShortcuts(unittest.TestCase):
    def setUp(self):
        self.project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.icon_path = os.path.join(self.project_root, "assets", "echo_icon.ico")

    def test_echo_icon_exists(self):
        self.assertTrue(os.path.exists(self.icon_path), f"Icon missing at {self.icon_path}")

    def test_startup_shortcut_icon(self):
        startup_folder = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup")
        shortcut_path = os.path.join(startup_folder, "Echo.lnk")
        if os.path.exists(shortcut_path):
            shell = win32com.client.Dispatch("WScript.Shell")
            shortcut = shell.CreateShortCut(shortcut_path)
            actual_icon = shortcut.IconLocation.split(',')[0]
            if actual_icon:
                self.assertEqual(os.path.basename(actual_icon).lower(), os.path.basename(self.icon_path).lower(), "Shortcut icon is incorrect")

if __name__ == "__main__":
    unittest.main()
