// ==WindhawkMod==
// @id              echoai-taskbar-status
// @name            Echo Taskbar Status
// @description     Shows Echo status on the Windows taskbar progress bar
// @version         1.0.0
// @author          Echo
// @include         explorer.exe
// @architecture    x86-64
// ==/WindhawkMod==

// ==WindhawkModReadme==
/*
# Echo Taskbar Status

This optional progress-bar mod polls Echo's structured endpoint at
`http://127.0.0.1:8765/status` and maps the presence state to Windows taskbar
progress. It parses the JSON and does not render the response body as text.

For a Windhawk Web Content Item or other consumer that displays the HTTP
response body directly, use `http://127.0.0.1:8765/display-status`. That
endpoint returns only a short plain-text label. Pointing a body-rendering item
at `/status` displays the structured JSON by design. If the status server is
unavailable, configure that text item to show `Echo • Status unavailable` if
the item supports a fallback value. The progress-bar mod clears its stale
progress indication when Echo cannot be reached.

## State Mapping

| Echo State | Taskbar Appearance |
|---|---|
| idle | No progress bar |
| thinking | Pulsing green (indeterminate) |
| working | Pulsing green (indeterminate) |
| waiting | Yellow bar (paused, full) |
| recovering | Yellow bar (paused, half) |
| completed | Green bar (full) |
| attention | Red bar (full) |

## Requirements

- Echo must be running with the status server enabled
- The Echo window must be visible in the taskbar

## Notes

- This mod is OPTIONAL. Echo also has a built-in ITaskbarList3 bridge
  that provides the same functionality without Windhawk.
- All data from the endpoint is treated as untrusted.
- Connection failures are handled silently with exponential backoff.
*/
// ==/WindhawkModReadme==

// ==WindhawkModSettings==
/*
- PollingIntervalMs: 2000
  $name: Polling Interval (ms)
  $description: How often to check EchoAI status
- ConnectTimeoutMs: 500
  $name: Connection Timeout (ms)
  $description: Maximum time to wait for connection
- ReadTimeoutMs: 1000
  $name: Read Timeout (ms)
  $description: Maximum time to wait for response
*/
// ==/WindhawkModSettings==

/*
 * IMPORTANT: This file is provided as source reference only.
 * To use it, paste it into the Windhawk mod editor (Windhawk UI -> New Mod)
 * and compile it from there. Windhawk handles compilation and injection
 * into explorer.exe automatically.
 *
 * SECURITY WARNING: This mod runs inside explorer.exe.
 * A crash here will restart the Windows shell.
 * All error handling is defensive. No unsafe string operations.
 *
 * STATUS: UNVERIFIED — This mod source has not been compiled or loaded.
 * It is provided for manual installation and testing.
 */

#include <windhawk_utils.h>
#include <windows.h>
#include <wininet.h>
#include <shobjidl.h>
#include <string>

#pragma comment(lib, "wininet.lib")

// Settings
struct {
    int pollingIntervalMs;
    int connectTimeoutMs;
    int readTimeoutMs;
} g_settings;

// Global state
static ITaskbarList3* g_pTaskbar = nullptr;
static HWND g_echoHwnd = nullptr;
static HANDLE g_hThread = nullptr;
static volatile bool g_running = false;
static int g_backoffMs = 2000;
static const int MAX_BACKOFF_MS = 30000;
static int g_consecutiveFailures = 0;
static std::string g_lastDisplayStatus = "Echo Offline";

struct FetchResult {
    bool connected;
    bool ok200;
    std::string body;
};

// JSON parsing helpers (minimal, no external deps)
static std::string extractJsonField(const std::string& json, const char* field) {
    std::string key = "\"";
    key += field;
    key += "\"";
    
    size_t pos = json.find(key);
    if (pos == std::string::npos) return "";
    
    pos = json.find(':', pos + key.length());
    if (pos == std::string::npos) return "";
    pos++;
    
    // Skip whitespace
    while (pos < json.length() && (json[pos] == ' ' || json[pos] == '\t')) pos++;
    
    if (pos >= json.length()) return "";
    
    if (json[pos] == '"') {
        // String value
        pos++;
        size_t end = json.find('"', pos);
        if (end == std::string::npos) return "";
        return json.substr(pos, end - pos);
    } else {
        // Non-string value (number, bool, null)
        size_t end = json.find_first_of(",}", pos);
        if (end == std::string::npos) end = json.length();
        std::string val = json.substr(pos, end - pos);
        // Trim whitespace
        while (!val.empty() && (val.back() == ' ' || val.back() == '\t' || val.back() == '\n' || val.back() == '\r'))
            val.pop_back();
        return val;
    }
}

// Find the EchoAI window
static BOOL CALLBACK FindEchoWindow(HWND hwnd, LPARAM lParam) {
    char title[256] = {0};
    GetWindowTextA(hwnd, title, sizeof(title) - 1);
    
    // Look for Echo's chat window
    if (strstr(title, "Echo") != nullptr) {
        DWORD pid = 0;
        GetWindowThreadProcessId(hwnd, &pid);
        
        // Verify it's a real top-level window with a taskbar button
        LONG style = GetWindowLong(hwnd, GWL_STYLE);
        LONG exStyle = GetWindowLong(hwnd, GWL_EXSTYLE);
        
        if ((style & WS_VISIBLE) && !(exStyle & WS_EX_TOOLWINDOW)) {
            *(HWND*)lParam = hwnd;
            return FALSE; // Stop enumeration
        }
    }
    return TRUE;
}

// Map Echo state string to TBPF flags
static int MapStateToTBPF(const std::string& state) {
    if (state == "idle" || state == "listening") return TBPF_NOPROGRESS;
    if (state == "thinking" || state == "working" || state == "background") return TBPF_INDETERMINATE;
    if (state == "waiting" || state == "paused" || state == "recovering") return TBPF_PAUSED;
    if (state == "completed") return TBPF_NORMAL;
    if (state == "attention") return TBPF_ERROR;
    // Unknown state: clear progress (safe default)
    return TBPF_NOPROGRESS;
}

// Fetch status from Echo's local endpoint
static FetchResult FetchStatus(int connectTimeoutMs, int readTimeoutMs) {
    FetchResult res{false, false, ""};
    HINTERNET hSession = InternetOpenA(
        "Echo-Windhawk/1.0",
        INTERNET_OPEN_TYPE_DIRECT,
        nullptr, nullptr, 0
    );
    if (!hSession) return res;

    // Set timeouts
    InternetSetOptionA(hSession, INTERNET_OPTION_CONNECT_TIMEOUT, &connectTimeoutMs, sizeof(int));
    InternetSetOptionA(hSession, INTERNET_OPTION_RECEIVE_TIMEOUT, &readTimeoutMs, sizeof(int));

    HINTERNET hUrl = InternetOpenUrlA(
        hSession,
        "http://127.0.0.1:8765/status",
        nullptr, 0,
        INTERNET_FLAG_NO_CACHE_WRITE | INTERNET_FLAG_RELOAD,
        0
    );

    if (hUrl) {
        res.connected = true;
        DWORD statusCode = 0;
        DWORD statusSize = sizeof(statusCode);
        if (HttpQueryInfoA(
                hUrl,
                HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER,
                &statusCode,
                &statusSize,
                nullptr) && statusCode == 200) {
            res.ok200 = true;
            char buffer[4096]; // Bounded read buffer
            DWORD bytesRead = 0;
            DWORD totalRead = 0;
            const DWORD MAX_READ = 8192; // Safety limit

            while (InternetReadFile(hUrl, buffer, sizeof(buffer) - 1, &bytesRead) && bytesRead > 0) {
                totalRead += bytesRead;
                if (totalRead > MAX_READ) break; // Reject oversized responses
                buffer[bytesRead] = '\0';
                res.body += buffer;
            }
        }
        InternetCloseHandle(hUrl);
    }

    InternetCloseHandle(hSession);
    return res;
}

static void MarkEchoOffline(HWND hwnd) {
    g_lastDisplayStatus = "Echo Offline";
    if (g_pTaskbar && hwnd && IsWindow(hwnd)) {
        g_pTaskbar->SetProgressState(hwnd, TBPF_NOPROGRESS);
    }
}

// Worker thread
static DWORD WINAPI StatusPollerThread(LPVOID) {
    while (g_running) {
        // Find Echo window if we don't have one or it was destroyed
        if (!g_echoHwnd || !IsWindow(g_echoHwnd)) {
            g_echoHwnd = nullptr;
            EnumWindows(FindEchoWindow, (LPARAM)&g_echoHwnd);
        }

        FetchResult fetched = FetchStatus(g_settings.connectTimeoutMs, g_settings.readTimeoutMs);
        std::string state = (fetched.ok200 && !fetched.body.empty())
            ? extractJsonField(fetched.body, "presence_state")
            : "";

        if (fetched.ok200 && !state.empty() && state.length() < 64) {
            g_consecutiveFailures = 0;
            std::string message = extractJsonField(fetched.body, "message");
            g_lastDisplayStatus = message.empty() ? ("Echo " + state) : ("Echo " + message);

            if (g_echoHwnd && IsWindow(g_echoHwnd) && g_pTaskbar) {
                int tbpf = MapStateToTBPF(state);
                g_pTaskbar->SetProgressState(g_echoHwnd, (TBPFLAG)tbpf);

                // Set progress value for states that need it
                if (tbpf == TBPF_NORMAL || tbpf == TBPF_PAUSED || tbpf == TBPF_ERROR) {
                    if (state == "completed" || state == "waiting" || state == "attention") {
                        g_pTaskbar->SetProgressValue(g_echoHwnd, 100, 100);
                    } else if (state == "recovering" || state == "paused") {
                        g_pTaskbar->SetProgressValue(g_echoHwnd, 50, 100);
                    }
                }
            }

            // Reset backoff immediately when Echo comes back online
            g_backoffMs = g_settings.pollingIntervalMs;
        } else {
            g_consecutiveFailures++;
            // Switch immediately to "Echo Offline" on connection refused, or after 2 consecutive failures
            if (!fetched.connected || g_consecutiveFailures >= 2) {
                MarkEchoOffline(g_echoHwnd);
            }
            g_backoffMs = min(g_backoffMs * 2, MAX_BACKOFF_MS);
        }

        Sleep(g_backoffMs);
    }

    return 0;
}

// Load settings from Windhawk
static void LoadSettings() {
    g_settings.pollingIntervalMs = Wh_GetIntSetting(L"PollingIntervalMs");
    if (g_settings.pollingIntervalMs < 500) g_settings.pollingIntervalMs = 2000;
    
    g_settings.connectTimeoutMs = Wh_GetIntSetting(L"ConnectTimeoutMs");
    if (g_settings.connectTimeoutMs < 100) g_settings.connectTimeoutMs = 500;
    
    g_settings.readTimeoutMs = Wh_GetIntSetting(L"ReadTimeoutMs");
    if (g_settings.readTimeoutMs < 100) g_settings.readTimeoutMs = 1000;
    
    g_backoffMs = g_settings.pollingIntervalMs;
}

// Windhawk entry points
BOOL Wh_ModInit() {
    Wh_Log(L"EchoAI Taskbar Status mod initializing");
    
    LoadSettings();
    
    // Initialize COM and create ITaskbarList3
    HRESULT hr = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) {
        Wh_Log(L"CoInitializeEx failed");
        return FALSE;
    }
    
    hr = CoCreateInstance(
        CLSID_TaskbarList, nullptr, CLSCTX_INPROC_SERVER,
        IID_ITaskbarList3, (void**)&g_pTaskbar
    );
    
    if (FAILED(hr) || !g_pTaskbar) {
        Wh_Log(L"Failed to create ITaskbarList3");
        return FALSE;
    }
    
    g_pTaskbar->HrInit();
    
    // Start polling thread
    g_running = true;
    g_hThread = CreateThread(nullptr, 0, StatusPollerThread, nullptr, 0, nullptr);
    
    if (!g_hThread) {
        Wh_Log(L"Failed to create polling thread");
        g_pTaskbar->Release();
        g_pTaskbar = nullptr;
        return FALSE;
    }
    
    Wh_Log(L"EchoAI Taskbar Status mod initialized successfully");
    return TRUE;
}

void Wh_ModUninit() {
    Wh_Log(L"EchoAI Taskbar Status mod uninitializing");
    
    g_running = false;
    
    if (g_hThread) {
        WaitForSingleObject(g_hThread, 5000);
        CloseHandle(g_hThread);
        g_hThread = nullptr;
    }
    
    // Clear taskbar state before exit
    if (g_pTaskbar && g_echoHwnd && IsWindow(g_echoHwnd)) {
        g_pTaskbar->SetProgressState(g_echoHwnd, TBPF_NOPROGRESS);
    }
    
    if (g_pTaskbar) {
        g_pTaskbar->Release();
        g_pTaskbar = nullptr;
    }
    
    g_echoHwnd = nullptr;
}

void Wh_ModSettingsChanged() {
    LoadSettings();
    Wh_Log(L"EchoAI Taskbar Status settings reloaded");
}
