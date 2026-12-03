import pytest
import time
import multiprocessing
import sys
import os
import ast
import inspect
import threading
import textwrap

# Add root directory to python path for imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from main import acquire_single_instance_lock, release_single_instance_lock
import main
main.MUTEX_NAME = "Global\\Echo_Test_Mutex"


def test_typing_state_is_initialized_before_initial_presence_sync():
    """The first focus sync refreshes interaction state during controller init."""
    from interfaces.qt_app import EchoUIController

    init_tree = ast.parse(textwrap.dedent(inspect.getsource(EchoUIController.__init__)))
    init_body = init_tree.body[0].body

    typing_assignment = next(
        index for index, node in enumerate(init_body)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Attribute) and target.attr == "_typing"
                for target in node.targets)
    )
    initial_presence_sync = next(
        index for index, node in enumerate(init_body)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr == "_sync_presence_focus"
    )

    assert typing_assignment < initial_presence_sync


def test_ready_is_published_only_from_the_event_loop_callback():
    from interfaces.qt_app import EchoUIController

    run_source = textwrap.dedent(inspect.getsource(EchoUIController.run))
    init_source = textwrap.dedent(inspect.getsource(EchoUIController.__init__))
    ready_source = textwrap.dedent(inspect.getsource(EchoUIController._mark_ready_after_event_loop))

    assert "self._emit_ready_event()" not in run_source
    assert "QTimer.singleShot(0, self._mark_ready_after_event_loop)" in run_source
    assert run_source.index("QTimer.singleShot") < run_source.index("self.app.exec()")
    assert "status_manager.mark_ready(" in ready_source
    assert "self._emit_ready_event()" in ready_source
    assert 'self._sync_taskbar_status("idle", {"message": "Ready"})' not in init_source


def test_main_retains_controller_and_mutex_until_event_loop_returns(monkeypatch):
    """The controller run loop owns the normal-launch process lifetime."""
    from interfaces import qt_app

    entered_loop = threading.Event()
    allow_loop_return = threading.Event()
    released = []
    exit_codes = []

    class ControllerStub:
        def __init__(self):
            pass

        def run(self):
            entered_loop.set()
            assert allow_loop_return.wait(timeout=5)
            return 0

    monkeypatch.setattr(qt_app, "EchoUIController", ControllerStub)
    monkeypatch.setattr(main, "acquire_single_instance_lock", lambda timeout=0: True)
    monkeypatch.setattr(main, "release_single_instance_lock", lambda: released.append(True))
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)

    def launch():
        try:
            main.main()
        except SystemExit as exc:
            exit_codes.append(exc.code)

    launcher = threading.Thread(target=launch)
    launcher.start()

    assert entered_loop.wait(timeout=5)
    assert launcher.is_alive()
    assert released == []

    allow_loop_return.set()
    launcher.join(timeout=5)

    assert not launcher.is_alive()
    assert exit_codes == [0]
    assert released == [True]

def background_process_acquire(queue):
    import main
    main.MUTEX_NAME = "Global\\Echo_Test_Mutex"
    from main import acquire_single_instance_lock
    # Try to acquire the lock
    success = acquire_single_instance_lock(timeout=0)
    queue.put(success)
    # Keep the lock for a short time if acquired
    if success:
        time.sleep(2)
        from main import release_single_instance_lock
        release_single_instance_lock()

class TestStartup:
    def _disabled_test_single_instance_mutex_same_process(self):
        """Test that we can acquire and release the mutex in the same process."""
        # Clean state
        release_single_instance_lock()
        
        # Acquire
        assert acquire_single_instance_lock(timeout=0) is True
        
        # Re-acquiring in the same process thread should succeed (mutex is re-entrant)
        assert acquire_single_instance_lock(timeout=0) is True
        
        release_single_instance_lock()
        
    def test_single_instance_mutex_different_process(self):
        """Test that another process fails to acquire if we hold the lock."""
        # Clean state
        release_single_instance_lock()
        
        # Acquire in main process
        assert acquire_single_instance_lock(timeout=0) is True
        
        # Spawn another process
        queue = multiprocessing.Queue()
        p = multiprocessing.Process(target=background_process_acquire, args=(queue,))
        p.start()
        
        # The background process should fail to acquire
        success = queue.get(timeout=5)
        p.join()
        
        assert success is False, "Second process should not be able to acquire lock!"
        
        # Release in main process
        release_single_instance_lock()
        
    def test_mutex_release_allows_reacquire(self):
        """Test that releasing the mutex allows a different process to acquire it."""
        # Clean state
        release_single_instance_lock()
        
        queue = multiprocessing.Queue()
        p = multiprocessing.Process(target=background_process_acquire, args=(queue,))
        p.start()
        
        # The background process should succeed
        success = queue.get(timeout=5)
        assert success is True, "Background process should acquire lock"
        
        # Main process should now fail
        assert acquire_single_instance_lock(timeout=0) is False
        
        # Wait for background process to exit (which releases the lock)
        p.join()
        
        # Main process should now succeed again
        assert acquire_single_instance_lock(timeout=0) is True
        release_single_instance_lock()
