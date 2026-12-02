"""
tests/unit/test_brain_initialization_presence.py

Regression test for Brain and PresenceEngine initialization:
1. Verifies Brain initializes without AttributeError (PresenceEngine has no get_instance).
2. Verifies Brain(presence_engine=...) accepts an injected PresenceEngine instance.
3. Verifies Brain defaults to PresenceEngine() singleton when none is passed.
4. Verifies proactive_engine receives the exact same PresenceEngine instance.
"""

import unittest
from unittest.mock import patch, MagicMock

from brain.presence.engine import PresenceEngine


class TestBrainInitializationPresence(unittest.TestCase):

    def setUp(self):
        PresenceEngine.reset_instance()

    def tearDown(self):
        PresenceEngine.reset_instance()

    @patch("brain.chrome.ipc_server.ChromeIPCServer")
    def test_brain_init_default_presence_engine(self, mock_chrome):
        """Brain() should initialize cleanly with default PresenceEngine singleton."""
        mock_chrome_inst = MagicMock()
        mock_chrome.return_value = mock_chrome_inst

        from brain.brain import Brain
        brain = Brain()

        self.assertIsNotNone(brain.proactive_engine)
        self.assertIsNotNone(brain.proactive_engine.presence_engine)
        self.assertIsInstance(brain.proactive_engine.presence_engine, PresenceEngine)
        
        # Shutdown cleanly
        brain.running = False

    @patch("brain.chrome.ipc_server.ChromeIPCServer")
    def test_brain_init_injected_presence_engine(self, mock_chrome):
        """Brain(presence_engine=...) should use the injected instance."""
        mock_chrome_inst = MagicMock()
        mock_chrome.return_value = mock_chrome_inst

        custom_presence = PresenceEngine()
        from brain.brain import Brain
        brain = Brain(presence_engine=custom_presence)

        self.assertIs(brain.proactive_engine.presence_engine, custom_presence)
        
        # Shutdown cleanly
        brain.running = False

    @patch("brain.chrome.ipc_server.ChromeIPCServer")
    def test_qt_app_lifecycle_presence_sharing(self, mock_chrome):
        """Simulate qt_app lifecycle: presence created first, passed to Brain."""
        mock_chrome_inst = MagicMock()
        mock_chrome.return_value = mock_chrome_inst

        presence = PresenceEngine()
        from brain.brain import Brain
        brain = Brain(presence_engine=presence)

        # ProactiveConversationEngine has the exact same presence object
        self.assertIs(brain.proactive_engine.presence_engine, presence)

        brain.running = False


if __name__ == "__main__":
    unittest.main()
