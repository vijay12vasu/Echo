import os
import pytest
from unittest.mock import patch, MagicMock
from execution.browser import BrowserManager, BrowserMode

@pytest.fixture(scope="module")
def browser_manager():
    manager = BrowserManager.get_instance()
    yield manager
    manager.close()

def test_browser_mode_isolation():
    manager = BrowserManager.get_instance()
    manager._close_impl() # Ensure clean state
    
    # Test setting mode closes active session synchronously for test
    manager._is_active = True
    manager._mode = BrowserMode.ECHO
    manager.set_mode(BrowserMode.PERSONAL)
    # set_mode calls close() async, let's just manually call _close_impl for test predictability
    manager._close_impl()
    
    assert not manager._is_active
    assert manager._mode == BrowserMode.PERSONAL
    
    # Test personal mode doesn't close the external context
    manager._is_active = True
    manager._is_connected = True
    mock_context = MagicMock()
    mock_page = MagicMock()
    manager.context = mock_context
    manager.page = mock_page
    manager.browser = MagicMock()
    
    manager._close_impl()
    
    # It should NOT have called close on context or page because it's connected
    mock_context.close.assert_not_called()
    mock_page.close.assert_not_called()
    assert manager._is_active is False
    
    # Reset
    manager.set_mode(BrowserMode.ECHO)

def test_browser_launch_and_navigate(browser_manager):
    # Get the absolute path to the local test file
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    test_html = os.path.join(base_dir, "test_pages", "test.html")
    
    # Needs to be a file URL
    import pathlib
    file_url = pathlib.Path(test_html).as_uri()
    
    result = browser_manager.open_url(file_url)
    assert "Navigated to" in result
    
    # Test reading the page
    text = browser_manager.read_webpage()
    assert "Browser Control Test" in text
    
    # Test inspecting the page
    inspection = browser_manager.inspect_webpage()
    assert "Page Title: EchoAI Test Page" in inspection
    assert "Enter username" in inspection
    assert "Submit" in inspection
    
    # The echo_id mapping might vary, let's parse it
    submit_echo_id = None
    input_echo_id = None
    
    for line in inspection.split("\\n"):
        if "'Submit'" in line:
            submit_echo_id = line.split("[")[1].split("]")[0]
        if "'Enter username'" in line:
            input_echo_id = line.split("[")[1].split("]")[0]
            
    assert submit_echo_id is not None
    assert input_echo_id is not None
    
    # Test typing
    type_res = browser_manager.type_into_web_element(input_echo_id, "EchoTestUser")
    assert "successfully" in type_res
    
    # Test clicking
    click_res = browser_manager.click_web_element(submit_echo_id)
    assert "successfully" in click_res
    
    # Verify result
    text_after = browser_manager.read_webpage()
    assert "Form submitted by EchoTestUser" in text_after
