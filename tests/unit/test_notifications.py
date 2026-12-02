import unittest
from unittest.mock import patch, MagicMock
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from interfaces.notifications import NotificationManager
from config import settings

class TestNotificationManager(unittest.TestCase):

    def setUp(self):
        # We mock the Toaster to avoid spamming actual Windows toasts during CI tests
        self.toaster_patcher = patch('interfaces.notifications.WindowsToaster')
        self.mock_toaster_class = self.toaster_patcher.start()
        self.mock_toaster = self.mock_toaster_class.return_value

        self.manager = NotificationManager()
        self.original_flag = settings.DESKTOP_NOTIFICATIONS_ENABLED
        settings.DESKTOP_NOTIFICATIONS_ENABLED = True

    def tearDown(self):
        settings.DESKTOP_NOTIFICATIONS_ENABLED = self.original_flag
        self.toaster_patcher.stop()

    @patch('interfaces.notifications.Toast')
    def test_notification_disabled(self, MockToast):
        settings.DESKTOP_NOTIFICATIONS_ENABLED = False
        self.manager.notify_response_completed("Task", "Result")

        self.mock_toaster.show_toast.assert_not_called()

    @patch('interfaces.notifications.Toast')
    def test_notification_skipped_if_foreground(self, MockToast):
        # is_focused=True -> skip
        self.manager.notify_response_completed("Task", "Result", is_focused=True)

        self.mock_toaster.show_toast.assert_not_called()

    @patch('interfaces.notifications.Toast')
    def test_notification_shown_if_background(self, MockToast):
        # is_focused=False -> notify
        self.manager.notify_response_completed("Test message", "Test result", is_focused=False)

        self.mock_toaster.show_toast.assert_called_once()
        toast_instance = MockToast.return_value
        self.assertEqual(toast_instance.text_fields[0], "✓ Echo")
        self.assertEqual(toast_instance.text_fields[1], "Test message")

    @patch('interfaces.notifications.Toast')
    def test_notification_truncation(self, MockToast):
        long_message = "A" * 100
        long_result = "B" * 200

        self.manager.notify_response_completed(long_message, long_result, is_focused=False)

        self.mock_toaster.show_toast.assert_called_once()
        toast_instance = MockToast.return_value

        title = toast_instance.text_fields[0]
        preview = toast_instance.text_fields[1]

        self.assertEqual(title, "✓ Echo")
        self.assertTrue(preview.endswith("..."))
        self.assertEqual(len(preview), 60 + 3) # 60 chars + "..."

    @patch('interfaces.notifications.Toast')
    def test_background_task_toast_uses_mockable_native_boundary(self, MockToast):
        self.manager.notify_task_update("Task completed: EchoTest.txt", is_focused=False)

        self.mock_toaster.show_toast.assert_called_once_with(MockToast.return_value)
        self.assertEqual(
            MockToast.return_value.text_fields,
            ["Echo", "Task completed: EchoTest.txt"],
        )

if __name__ == '__main__':
    unittest.main()
