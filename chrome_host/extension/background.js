let port = null;

function connect() {
    console.log("Connecting to Native Messaging Host...");
    port = chrome.runtime.connectNative('com.echo.chrome.host');
    
    port.onMessage.addListener((msg) => {
        console.log("Received message:", msg);
        
        // Ignore internal or unauthenticated messages
        if (msg.status === "authenticated") {
            console.log("Native host authenticated.");
            return;
        }
        
        if (msg.type === "browser.request") {
            handleRequest(msg);
        }
    });
    
    port.onDisconnect.addListener(() => {
        console.log("Disconnected. Reconnecting in 5s...");
        port = null;
        setTimeout(connect, 5000);
    });
}

function isRestrictedUrl(url) {
    if (!url || typeof url !== "string") return true;
    const low = url.trim().toLowerCase();
    return (
        low.startsWith("chrome://") ||
        low.startsWith("edge://") ||
        low.startsWith("chrome-extension://") ||
        low.startsWith("file://") ||
        low.startsWith("about:") ||
        low.startsWith("devtools://") ||
        low.startsWith("view-source:")
    );
}

function isAllowedNavUrl(url) {
    if (!url || typeof url !== "string") return false;
    try {
        const parsed = new URL(url.trim());
        return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (_err) {
        return false;
    }
}

async function getActiveTab() {
    let tabs = await chrome.tabs.query({active: true, currentWindow: true});
    if (tabs.length > 0) return tabs[0];
    tabs = await chrome.tabs.query({active: true});
    if (tabs.length > 0) return tabs[0];
    return null;
}

async function getTargetTabId(reqTabId) {
    if (reqTabId) return reqTabId;
    let tab = await getActiveTab();
    if (tab && tab.id !== undefined) return tab.id;
    throw new Error("No active tab found");
}

function sendResponse(req, ok, result, error) {
    let response = {
        type: "browser.response",
        request_id: req.request_id,
        ok: ok,
        result: result,
        error: error || null
    };
    if (port) {
        port.postMessage(response);
    }
}

async function handleRequest(req) {
    try {
        let action = req.action;
        let args = req.payload || {};
        
        if (action === "get_state") {
            let tab = await getActiveTab();
            if (tab) {
                sendResponse(req, true, {
                    id: tab.id,
                    index: tab.index,
                    title: tab.title,
                    url: tab.url,
                    active: tab.active,
                    windowId: tab.windowId
                });
            } else {
                sendResponse(req, true, null);
            }
        }
        else if (action === "navigate") {
            if (!args.url || !isAllowedNavUrl(args.url)) throw new Error("Only http:// and https:// URLs are allowed");
            let tabId = await getTargetTabId(args.tab_id);
            let tab = await chrome.tabs.update(tabId, {url: args.url});
            sendResponse(req, true, {id: tab.id, index: tab.index, title: tab.title, url: tab.url, active: tab.active, windowId: tab.windowId});
        }
        else if (action === "new_tab" || action === "open_tab") {
            if (!args.url || !isAllowedNavUrl(args.url)) throw new Error("Only http:// and https:// URLs are allowed");
            let tab = await chrome.tabs.create({url: args.url});
            sendResponse(req, true, {id: tab.id, index: tab.index, title: tab.title, url: tab.url, active: tab.active, windowId: tab.windowId});
        }
        else if (action === "close_tab") {
            let targetTabId = args.tab_id || null;
            if (!targetTabId && args.query) {
                const q = String(args.query).trim().toLowerCase();
                const allTabs = await chrome.tabs.query({});
                const matches = allTabs.filter(t =>
                    (t.title || "").toLowerCase().includes(q) ||
                    (t.url || "").toLowerCase().includes(q)
                );
                if (matches.length === 0) {
                    throw new Error("No Chrome tab matched: " + args.query);
                }
                if (matches.length > 1) {
                    throw new Error("Multiple Chrome tabs matched '" + args.query + "'. Specify the tab more precisely.");
                }
                targetTabId = matches[0].id;
            }
            if (!targetTabId) {
                targetTabId = await getTargetTabId(null);
            }
            let targetTab = await chrome.tabs.get(targetTabId);
            await chrome.tabs.remove(targetTabId);
            sendResponse(req, true, {id: targetTabId, title: targetTab.title, url: targetTab.url});
        }
        else if (action === "list_tabs") {
            let tabs = await chrome.tabs.query({});
            let result = tabs.map(t => ({
                id: t.id,
                index: t.index,
                title: t.title,
                url: t.url,
                active: t.active,
                windowId: t.windowId
            }));
            sendResponse(req, true, result);
        }
        else if (action === "activate_tab" || action === "switch_tab") {
            let targetTabId = args.tab_id || null;
            if (!targetTabId && args.query) {
                const q = String(args.query).trim().toLowerCase();
                const allTabs = await chrome.tabs.query({});
                const matches = allTabs.filter(t =>
                    (t.title || "").toLowerCase().includes(q) ||
                    (t.url || "").toLowerCase().includes(q)
                );
                if (matches.length === 0) {
                    throw new Error("No Chrome tab matched: " + args.query);
                }
                targetTabId = matches[0].id;
            }
            if (!targetTabId) throw new Error("Missing tab_id or query");
            let tab = await chrome.tabs.update(targetTabId, {active: true});
            if (tab.windowId) {
                await chrome.windows.update(tab.windowId, {focused: true});
            }
            sendResponse(req, true, {
                id: tab.id,
                index: tab.index,
                title: tab.title,
                url: tab.url,
                active: true,
                windowId: tab.windowId
            });
        }
        else if (action === "get_active_tab_content") {
            let tab = null;
            if (args.tab_id) {
                tab = await chrome.tabs.get(args.tab_id);
            } else {
                tab = await getActiveTab();
            }
            if (!tab || tab.id === undefined) {
                throw new Error("No active Chrome tab found");
            }
            if (isRestrictedUrl(tab.url)) {
                throw new Error("Cannot read restricted page: " + (tab.url || "unknown"));
            }
            let results = await chrome.scripting.executeScript({
                target: {tabId: tab.id},
                func: () => {
                    const secretValues = Array.from(
                        document.querySelectorAll('input[type="password"], input[type="hidden"]')
                    )
                        .map(el => (el.value || "").trim())
                        .filter(v => v.length >= 3);
                    let raw = document.body ? (document.body.innerText || document.body.textContent || "") : "";
                    for (const sec of secretValues) {
                        if (sec) raw = raw.split(sec).join("[REDACTED]");
                    }
                    raw = raw.replace(/\r\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
                    if (raw.length > 12000) {
                        raw = raw.slice(0, 12000);
                    }
                    return {
                        title: document.title || "",
                        url: window.location.href || "",
                        text: raw
                    };
                }
            });
            const page = (results && results[0] && results[0].result) || {};
            sendResponse(req, true, {
                id: tab.id,
                title: page.title || tab.title || "",
                url: page.url || tab.url || "",
                text: page.text || ""
            });
        }
        else if (action === "inspect_webpage") {
            let tabId = await getTargetTabId(args.tab_id);
            let results = await chrome.scripting.executeScript({
                target: {tabId: tabId},
                func: () => {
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
                        if (tagName === 'input') type = 'input-' + (el.type || 'text');
                        else if (el.getAttribute('role')) type = el.getAttribute('role');
                        
                        let text = getVisibleText(el).trim().substring(0, 50);
                        if (!text && el.placeholder) text = el.placeholder;
                        if (!text && el.value) text = el.value;
                        if (!text && el.ariaLabel) text = el.ariaLabel;
                        if (!text && el.title) text = el.title;
                        
                        if (tagName !== 'h1' && tagName !== 'h2' && !text) return; 
                        
                        const echoId = 'echo-' + index++;
                        el.setAttribute('data-echo-id', echoId);
                        
                        elements.push({
                            echo_id: echoId,
                            type: type,
                            text: text.replace(/\n/g, ' ').trim(),
                            enabled: !el.disabled
                        });
                    });
                    
                    return {
                        title: document.title,
                        url: window.location.href,
                        elements: elements
                    };
                }
            });
            sendResponse(req, true, results[0].result);
        }
        else if (action === "click") {
            let tabId = await getTargetTabId(args.tab_id);
            if (!args.echo_id) throw new Error("Missing echo_id");
            let results = await chrome.scripting.executeScript({
                target: {tabId: tabId},
                func: (echoId) => {
                    let el = document.querySelector(`[data-echo-id='${echoId}']`);
                    if (!el) return {success: false, error: "Element not found"};
                    el.click();
                    return {success: true, url: window.location.href};
                },
                args: [args.echo_id]
            });
            sendResponse(req, true, results[0].result);
        }
        else if (action === "type") {
            let tabId = await getTargetTabId(args.tab_id);
            if (!args.echo_id || args.text === undefined) throw new Error("Missing echo_id or text");
            let results = await chrome.scripting.executeScript({
                target: {tabId: tabId},
                func: (echoId, text) => {
                    let el = document.querySelector(`[data-echo-id='${echoId}']`);
                    if (!el) return {success: false, error: "Element not found"};
                    el.focus();
                    el.value = text;
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return {success: true};
                },
                args: [args.echo_id, args.text]
            });
            sendResponse(req, true, results[0].result);
        }
        else if (action === "read_webpage") {
            let tabId = await getTargetTabId(args.tab_id);
            let results = await chrome.scripting.executeScript({
                target: {tabId: tabId},
                func: () => {
                    let text = document.body.innerText;
                    return text.substring(0, 4000) + (text.length > 4000 ? "..." : "");
                }
            });
            sendResponse(req, true, results[0].result);
        }
        else if (action === "scroll_webpage") {
            let tabId = await getTargetTabId(args.tab_id);
            let results = await chrome.scripting.executeScript({
                target: {tabId: tabId},
                func: (dir, amount) => {
                    window.scrollBy(0, dir === 'up' ? -amount : amount);
                    return {success: true};
                },
                args: [args.direction || 'down', args.amount || 500]
            });
            sendResponse(req, true, results[0].result);
        }
        else if (action === "go_back") {
            let tabId = await getTargetTabId(args.tab_id);
            await chrome.scripting.executeScript({
                target: {tabId: tabId},
                func: () => window.history.back()
            });
            sendResponse(req, true, {success: true});
        }
        else {
            sendResponse(req, false, null, "Unknown action: " + action);
        }
    } catch (e) {
        sendResponse(req, false, null, e.message);
    }
}

connect();
