"""Shared pytest configuration for Echo desktop tests."""

import sys
import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session", autouse=True)
def ensure_qapplication():
    """Ensure a QApplication exists before any QCoreApplication-only test runs."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app
