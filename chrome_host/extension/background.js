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

async function getTargetTabId(reqTabId) {
    if (reqTabId) return reqTabId;
    let tabs = await chrome.tabs.query({active: true, currentWindow: true});
    if (tabs.length > 0) return tabs[0].id;
    tabs = await chrome.tabs.query({active: true});
    if (tabs.length > 0) return tabs[0].id;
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
            let tabs = await chrome.tabs.query({active: true, currentWindow: true});
            if (tabs.length > 0) {
                let tab = tabs[0];
                sendResponse(req, true, {url: tab.url, title: tab.title, id: tab.id});
            } else {
                sendResponse(req, true, null);
            }
        } 
        else if (action === "navigate") {
            if (!args.url) throw new Error("Missing url");
            let tabId = await getTargetTabId(args.tab_id);
            let tab = await chrome.tabs.update(tabId, {url: args.url});
            sendResponse(req, true, {url: tab.url, title: tab.title, id: tab.id});
        }
        else if (action === "new_tab") {
            if (!args.url) throw new Error("Missing url");
            let tab = await chrome.tabs.create({url: args.url});
            sendResponse(req, true, {url: tab.url, title: tab.title, id: tab.id});
        }
        else if (action === "close_tab") {
            let tabId = await getTargetTabId(args.tab_id);
            await chrome.tabs.remove(tabId);
            sendResponse(req, true, {id: tabId});
        }
        else if (action === "list_tabs") {
            let tabs = await chrome.tabs.query({});
            let result = tabs.map(t => ({id: t.id, url: t.url, title: t.title, active: t.active}));
            sendResponse(req, true, result);
        }
        else if (action === "activate_tab") {
            if (!args.tab_id) throw new Error("Missing tab_id");
            let tab = await chrome.tabs.update(args.tab_id, {active: true});
            if (tab.windowId) {
                await chrome.windows.update(tab.windowId, {focused: true});
            }
            sendResponse(req, true, {url: tab.url, title: tab.title, id: tab.id});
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
