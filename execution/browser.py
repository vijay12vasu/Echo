import threading
import json
import time
import concurrent.futures
from typing import Optional, Dict, Any, List
from playwright.sync_api import sync_playwright, Page, Browser, BrowserContext

class BrowserMode:
    ECHO = "echo"
    PERSONAL = "personal"

class BrowserManager:
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._is_active = False
        self._mode = BrowserMode.ECHO
        self._is_connected = False  # True if connected via CDP
        
        self._last_active_time = time.time()
        self._idle_timeout_seconds = 300  # 5 minutes
        self._monitor_thread = None
        self._stop_monitor = threading.Event()
        
        # Playwright strictly requires all operations to occur on the thread that created it.
        # We use a single-worker executor to guarantee thread affinity.
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)

    @classmethod
    def get_instance(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = BrowserManager()
            return cls._instance

    def set_mode(self, mode: str):
        """Switch between Echo and Personal browser. Closes existing session if mode changes."""
        if self._mode != mode:
            if self._is_active:
                self.close()
            self._mode = mode

    def _start_idle_monitor(self):
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        
        self._stop_monitor.clear()
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def _monitor_loop(self):
        while not self._stop_monitor.is_set():
            time.sleep(2)
            with self._lock:
                if self._is_active and (time.time() - self._last_active_time > self._idle_timeout_seconds):
                    print("[BrowserManager] Closing browser due to inactivity.")
                    self.close()

    def _update_activity(self):
        with self._lock:
            self._last_active_time = time.time()

    def _run_in_thread(self, func, *args, **kwargs):
        """Runs a function in the dedicated Playwright thread to prevent greenlet errors."""
        self._update_activity()
        future = self._executor.submit(func, *args, **kwargs)
        return future.result()

    def ensure_browser(self):
        return self._run_in_thread(self._ensure_browser_impl)

    def _ensure_browser_impl(self):
        if self._is_active and self.page and not self.page.is_closed():
            return

        print(f"[BrowserManager] Starting browser (mode: {self._mode})...")
        try:
            if not self.playwright:
                self.playwright = sync_playwright().start()
                
            if not self.browser:
                if self._mode == BrowserMode.PERSONAL:
                    import urllib.request
                    cdp_available = False
                    try:
                        urllib.request.urlopen("http://localhost:9222/json/version", timeout=1.0)
                        cdp_available = True
                    except Exception:
                        pass
                        
                    if not cdp_available:
                        # Fail gracefully if the user intended personal browser but Chrome isn't running with CDP
                        raise RuntimeError(
                            "Cannot connect to Personal Browser. Chrome is not running with remote debugging enabled. "
                            "Please start Chrome with '--remote-debugging-port=9222'."
                        )
                        
                    try:
                        self.browser = self.playwright.chromium.connect_over_cdp("http://localhost:9222")
                        self._is_connected = True
                    except Exception as e:
                        raise RuntimeError(f"Failed to connect to Personal Browser: {e}")
                else:
                    self.browser = self.playwright.chromium.launch(headless=False)
                    self._is_connected = False
                
                
            if not self.context:
                if self._is_connected:
                    # In CDP mode, we use the existing default context
                    self.context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
                else:
                    self.context = self.browser.new_context(
                        viewport={'width': 1280, 'height': 800},
                        accept_downloads=True
                    )
                
            if not self.page or self.page.is_closed():
                if self._is_connected and self.context.pages:
                    # Prefer existing active page for personal mode
                    self.page = self.context.pages[0]
                else:
                    self.page = self.context.new_page()

            self._is_active = True
            self._start_idle_monitor()
        except Exception as e:
            print(f"[BrowserManager] Failed to start browser: {e}")
            raise

    def close(self):
        # We don't use _run_in_thread here to avoid circular locks if called internally, 
        # but we must submit to executor if we are outside the thread.
        self._executor.submit(self._close_impl)
        
    def _close_impl(self):
        if self.page and not self._is_connected:
            # Only close the page if we own it
            try:
                self.page.close()
            except Exception:
                pass
        self.page = None
        
        if self.context and not self._is_connected:
            try:
                self.context.close()
            except Exception:
                pass
        self.context = None
        
        if self.browser:
            try:
                self.browser.close()
            except Exception:
                pass
        self.browser = None
        
        if self.playwright:
            try:
                self.playwright.stop()
            except Exception:
                pass
        self.playwright = None
        
        self._is_active = False
        self._is_connected = False
        self._stop_monitor.set()

    def open_url(self, url: str) -> str:
        return self._run_in_thread(self._open_url_impl, url)

    def _open_url_impl(self, url: str) -> str:
        self._ensure_browser_impl()
        if not url.startswith("http") and not url.startswith("file://"):
            url = "https://" + url
            
        try:
            response = self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return f"Navigated to {self.page.url}. Status: {response.status if response else 'Unknown'}"
        except Exception as e:
            return f"Failed to navigate to {url}: {e}"

    def inspect_webpage(self) -> str:
        return self._run_in_thread(self._inspect_webpage_impl)

    def _inspect_webpage_impl(self) -> str:
        self._ensure_browser_impl()
        
        js_script = """
        () => {
            function getVisibleText(element) {
                return element.innerText || element.textContent || '';
            }
            
            function isVisible(el) {
                if (!el.getBoundingClientRect) return false;
                const style = window.getComputedStyle(el);
                return style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0' &&
                       el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0;
            }

            const elements = [];
            let index = 0;
            
            const selectors = 'button, a, input, select, textarea, [role="button"], [role="link"], h1, h2';
            
            document.querySelectorAll(selectors).forEach(el => {
                if (!isVisible(el)) return;
                
                const tagName = el.tagName.toLowerCase();
                let type = tagName;
                if (tagName === 'input') {
                    type = 'input-' + (el.type || 'text');
                } else if (el.getAttribute('role')) {
                    type = el.getAttribute('role');
                }
                
                let text = getVisibleText(el).trim().substring(0, 50);
                if (!text && el.placeholder) text = el.placeholder;
                if (!text && el.value) text = el.value;
                if (!text && el.ariaLabel) text = el.ariaLabel;
                if (!text && el.title) text = el.title;
                
                if (tagName !== 'h1' && tagName !== 'h2' && !text) {
                     return; 
                }
                
                const echoId = 'echo-' + index++;
                el.setAttribute('data-echo-id', echoId);
                
                elements.push({
                    echo_id: echoId,
                    type: type,
                    text: text.replace(/\\n/g, ' ').trim(),
                    enabled: !el.disabled
                });
            });
            
            return {
                title: document.title,
                url: window.location.href,
                elements: elements
            };
        }
        """
        try:
            data = self.page.evaluate(js_script)
            
            lines = [f"Page Title: {data['title']}", f"URL: {data['url']}", "Interactive Elements:"]
            for el in data['elements']:
                state = "" if el['enabled'] else " (disabled)"
                lines.append(f"[{el['echo_id']}] {el['type']} '{el['text']}'{state}")
                
            return "\\n".join(lines)
        except Exception as e:
            return f"Failed to inspect page: {e}"

    def click_web_element(self, echo_id: str) -> str:
        return self._run_in_thread(self._click_web_element_impl, echo_id)

    def _click_web_element_impl(self, echo_id: str) -> str:
        self._ensure_browser_impl()
        try:
            selector = f"[data-echo-id='{echo_id}']"
            # Wait for element briefly. If missing, guide LLM to recover.
            try:
                self.page.wait_for_selector(selector, state="visible", timeout=3000)
            except Exception:
                return f"Failed to find element {echo_id}. The page may have changed or the element was removed. Please run `inspect_webpage` again to get updated element IDs."
            
            old_url = self.page.url
            # Add force=False so it respects overlays, preventing fake clicks on covered elements
            self.page.click(selector, timeout=5000, force=False)
            
            # Wait a moment for dynamic single-page-app changes
            self.page.wait_for_timeout(1000) 
            
            new_url = self.page.url
            if old_url != new_url:
                return f"Clicked element {echo_id}. Page navigated to {new_url}."
            return f"Clicked element {echo_id} successfully. Verify the expected change occurred by reading the page state."
        except Exception as e:
            return f"Failed to click element {echo_id}: {e}. Ensure the element is interactive and not covered."

    def type_into_web_element(self, echo_id: str, text: str) -> str:
        return self._run_in_thread(self._type_into_web_element_impl, echo_id, text)

    def _type_into_web_element_impl(self, echo_id: str, text: str) -> str:
        self._ensure_browser_impl()
        try:
            selector = f"[data-echo-id='{echo_id}']"
            try:
                self.page.wait_for_selector(selector, state="visible", timeout=3000)
            except Exception:
                return f"Failed to find element {echo_id}. The page may have changed. Please run `inspect_webpage` to refresh element IDs."
            
            # Clear existing text first, then fill
            self.page.fill(selector, text, timeout=5000)
            self.page.wait_for_timeout(500)
            return f"Typed text into element {echo_id} successfully. Verify the input was accepted."
        except Exception as e:
            return f"Failed to type into element {echo_id}: {e}"

    def read_webpage(self) -> str:
        return self._run_in_thread(self._read_webpage_impl)

    def _read_webpage_impl(self) -> str:
        self._ensure_browser_impl()
        try:
            text = self.page.evaluate("document.body.innerText")
            return text[:4000] + ("..." if len(text) > 4000 else "")
        except Exception as e:
            return f"Failed to read webpage: {e}"

    def scroll_webpage(self, direction: str, amount: int = 500) -> str:
        return self._run_in_thread(self._scroll_webpage_impl, direction, amount)

    def _scroll_webpage_impl(self, direction: str, amount: int = 500) -> str:
        self._ensure_browser_impl()
        try:
            if direction == "down":
                self.page.mouse.wheel(0, amount)
            elif direction == "up":
                self.page.mouse.wheel(0, -amount)
            else:
                return "Direction must be 'up' or 'down'."
                
            self.page.wait_for_timeout(500)
            return f"Scrolled {direction} by {amount}px."
        except Exception as e:
            return f"Failed to scroll: {e}"

    def go_back(self) -> str:
        return self._run_in_thread(self._go_back_impl)

    def _go_back_impl(self) -> str:
        self._ensure_browser_impl()
        try:
            self.page.go_back(timeout=10000)
            return f"Went back. Current URL: {self.page.url}"
        except Exception as e:
            return f"Failed to go back: {e}"

    def search_web(self, query: str) -> str:
        return self._run_in_thread(self._search_web_impl, query)

    def _search_web_impl(self, query: str) -> str:
        import urllib.parse
        self._ensure_browser_impl()
        url = f"https://duckduckgo.com/?q={urllib.parse.quote(query)}"
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return f"Searched for '{query}'. Current URL: {self.page.url}"
        except Exception as e:
            return f"Failed to search web: {e}"

# Wrapper functions for the tool registry
def open_url(url: str) -> str:
    """Opens a URL in the browser."""
    return BrowserManager.get_instance().open_url(url)

def inspect_webpage() -> str:
    """Returns a semantic summary of the current webpage."""
    return BrowserManager.get_instance().inspect_webpage()

def click_web_element(echo_id: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Clicks a web element identified by its echo_id."""
    return BrowserManager.get_instance().click_web_element(echo_id)

def type_into_web_element(echo_id: str, text: str, is_consequential_action: bool = False, bypass_confirmation: bool = False) -> str:
    """Types text into a web element identified by its echo_id."""
    return BrowserManager.get_instance().type_into_web_element(echo_id, text)

def read_webpage() -> str:
    """Reads the visible text of the current webpage."""
    return BrowserManager.get_instance().read_webpage()

def scroll_webpage(direction: str) -> str:
    """Scrolls the current webpage 'up' or 'down'."""
    return BrowserManager.get_instance().scroll_webpage(direction)

def go_back() -> str:
    """Navigates back in browser history."""
    return BrowserManager.get_instance().go_back()

def search_web(query: str) -> str:
    """Searches the web using a search engine and returns the resulting page."""
    return BrowserManager.get_instance().search_web(query)
