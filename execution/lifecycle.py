"""
execution/lifecycle.py

Manages the lifecycle of the Echo application, including safe restart handoff.
"""

import os
import sys
import time
import uuid
import subprocess

from config.constants import DATABASE_DIR

class LifecycleManager:
    
    def __init__(self, orchestrator=None):
        self.orchestrator = orchestrator
        
    def restart_echo(self) -> str:
        """
        Safely restarts Echo via the handoff protocol:
        1. Request active task cancellation (with timeout).
        2. Launch replacement process.
        3. Wait for replacement to signal readiness.
        4. Exit to release single-instance lock.
        """
        
        import logging
        import logging.handlers
        
        # Setup basic logging for lifecycle to file
        log_file = os.path.join(DATABASE_DIR, "lifecycle.log")
        logger = logging.getLogger("lifecycle")
        logger.setLevel(logging.DEBUG)
        if not logger.handlers:
            fh = logging.FileHandler(log_file)
            fh.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
            logger.addHandler(fh)
            
        logger.info("--- RESTART ECHO INITIATED ---")
        
        # 1. Cancel active task if any
        if self.orchestrator and self.orchestrator.has_active_run():
            logger.info("Cancelling active task for restart...")
            self.orchestrator.cancel()
            
            # Wait for safe cancellation boundary (up to 10 seconds)
            wait_time = 0
            while self.orchestrator.has_active_run() and wait_time < 10.0:
                time.sleep(0.5)
                wait_time += 0.5
                
            if self.orchestrator.has_active_run():
                logger.warning("Task did not safely cancel in time. Proceeding with restart anyway.")
            else:
                logger.info("Task successfully cancelled.")
        
        # 2. Launch replacement process
        secret_token = str(uuid.uuid4())
        
        # We must use the same executable that launched us
        executable = sys.executable
        main_script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
        
        logger.info(f"Launching replacement process: {executable} {main_script} with PID {os.getpid()}")
        try:
            # CREATE_NEW_PROCESS_GROUP = 0x00000200
            subprocess.Popen(
                [executable, main_script, "--replacement-for", str(os.getpid()), "--secret", secret_token],
                creationflags=0x00000200
            )
            logger.info("Replacement process launched successfully.")
        except Exception as e:
            logger.error(f"Failed to launch replacement process: {e}")
            return f"Restart failed: Could not launch replacement process: {e}"
            
        # 3. Wait for replacement to signal readiness
        handoff_file = os.path.join(DATABASE_DIR, f"handoff_{secret_token}.ready")
        
        logger.info("Waiting for replacement Echo to initialize...")
        wait_time = 0
        while wait_time < 15.0:
            if os.path.exists(handoff_file):
                logger.info("Replacement Echo is ready. Exiting old process NOW.")
                # The single-instance lock will be released on process exit,
                # allowing the new instance to acquire it and proceed.
                try:
                    os.remove(handoff_file)
                except Exception as e:
                    logger.warning(f"Could not remove handoff file: {e}")
                    pass
                
                # IMPORTANT: sys.exit(0) only exits the current thread!
                # Since this is called from a background thread in router.py, 
                # we must use os._exit(0) to kill the entire old process.
                logger.info("Calling os._exit(0) to terminate the entire process.")
                os._exit(0)
                
            time.sleep(0.5)
            wait_time += 0.5
            
        # 4. If we reach here, replacement failed or timed out
        logger.error("Restart failed: Replacement process did not signal readiness in time.")
        return "Restart failed: Replacement process did not signal readiness in time."
