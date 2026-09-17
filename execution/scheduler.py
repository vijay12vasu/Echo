import threading
import queue
import time
import traceback
from enum import IntEnum

class Priority(IntEnum):
    CRITICAL = 0    # Cancellation, immediate UI feedback
    HIGH = 1        # User Chat, fast local commands
    NORMAL = 2      # Autonomous Task steps
    LOW = 3         # Background tasks (indexing, proactive checks)

class WorkerPool:
    """
    A bounded priority-based worker pool.
    Ensures that Echo does not spawn unlimited threads.
    Prioritizes Chat and Cancellation over background tasks.
    """
    def __init__(self, max_workers=5):
        self.max_workers = max_workers
        self.queue = queue.PriorityQueue()
        self.workers = []
        self._shutdown = threading.Event()
        self.active_tasks = 0
        self.lock = threading.Lock()
        
        for i in range(max_workers):
            t = threading.Thread(target=self._worker_loop, name=f"EchoWorker-{i}", daemon=True)
            t.start()
            self.workers.append(t)
            
    def _worker_loop(self):
        while not self._shutdown.is_set():
            try:
                # Timeout allows the thread to periodically check for shutdown
                priority, task_id, func, args, kwargs, result_event, result_holder = self.queue.get(timeout=0.5)
                
                with self.lock:
                    self.active_tasks += 1
                
                try:
                    res = func(*args, **kwargs)
                    result_holder["result"] = res
                except Exception as e:
                    print(f"Worker crashed during task execution: {e}")
                    traceback.print_exc()
                    result_holder["error"] = e
                finally:
                    result_event.set()
                    self.queue.task_done()
                    with self.lock:
                        self.active_tasks -= 1
                        
            except queue.Empty:
                continue
            except Exception as e:
                # Catch-all to ensure one failed worker doesn't bring down the pool
                print(f"Worker critical error: {e}")

    def submit(self, priority: Priority, func, *args, **kwargs):
        """
        Submits a task to the pool and returns a tuple (Event, dict).
        Wait on Event.wait(), then retrieve the result from dict["result"].
        """
        result_event = threading.Event()
        result_holder = {}
        # task_id ensures stable sorting in PriorityQueue if priorities are equal
        task_id = time.time_ns() 
        self.queue.put((priority, task_id, func, args, kwargs, result_event, result_holder))
        return result_event, result_holder
        
    def shutdown(self):
        self._shutdown.set()
        for w in self.workers:
            w.join(timeout=2.0)

# Global singleton
scheduler = WorkerPool(max_workers=5)
