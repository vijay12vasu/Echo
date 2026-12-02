# Echo Awareness and Proactive Intelligence Audit

Date: 2026-10-04

This audit records the implementation baseline before code changes for the awareness and proactive-delivery work. The official Echo milestone remains 39%.

## Existing systems

| Area | Current implementation | Observed gap |
|---|---|---|
| Event intake | `brain/presence/event_bus.py` synchronously publishes typed events, deduplicates, and coalesces progress. Orchestrator lifecycle events include task/run identifiers. | The bus does not know whether a user is typing, busy, available, or presenting. |
| Event classification | `brain/presence/proactive_policy.py` deterministically maps event types to a priority, fixed message, and explicit `requires_user_input` state. | Before the correction, the priority path conflated important information with a need to open chat. |
| Presentation | `brain/presence/engine.py` updates presence state and uses the central interaction policy. | Delivery must depend on whether Echo needs a user answer. Information alone must never open chat. |
| Brain and task results | `brain/brain.py`, the router, `WorkerPool`/scheduler, orchestrator, and task manager already own request execution and background lifecycle. The orchestrator emits one terminal lifecycle event and saves successful task results to existing conversation/result memory. | Keep task execution and result generation untouched. The new layer only chooses whether and when to present the existing result summary. |
| Chat and Qt bridge | `interfaces/qt_app.py` already routes worker-originated status/proactive/toast activation via queued Qt signals. `qt_chat.py` provides the existing chat window and `append_message`. | No user-typing signal or GUI-thread delivery path exists for a normal proactive assistant bubble. `request_chat_show` intentionally does not restore/foreground an already-visible window. |
| User activity | `brain/perception/input_activity.py` reads Windows system-wide idle time with one cheap `GetLastInputInfo` call; the observer also consumes it. | The proactive engine does not use the signal. It fails safe to active (0 seconds) when the Windows API is unavailable. |
| System monitoring | `brain/presence/system_monitor.py` polls local battery/storage thresholds every five minutes and emits transition-only events. | It is a useful event source; delivery should be selected centrally and repeated low-priority changes suppressed. |
| Connectivity | `brain/ai/router.py` samples `_has_internet()` on a dedicated background loop every three seconds and emits only state transitions. Its value is already cached; local routing does not wait for it. | Network events should be silent unless tied to an active internet-dependent task. The proactive feature should not add any connectivity probe. |
| Reminders | `execution/reminders.py` has a bounded-by-file persistent list and a 10-second watcher. The UI callback publishes `reminder_due` to the same presence bus. | Reminder events lack stable IDs/explicit urgency; the watcher is already integrated and must not gain another notification path. |
| Event/task history | `brain/memory/event_memory.py` stores bounded, expiring proactive-event records with IDs; task memory stores task outcomes and IDs. Toast activation already resolves through these stores. | This is sufficient for notification history and activation; new monitoring history must remain bounded and expiring. |
| Conversation history | `brain/memory/conversation_memory.py` keeps the last 20 exchanges and archives them to the existing knowledge base. | No explicit-intention extraction/store exists. General conversation history is not an appropriate substitute for a small opt-in-pattern intention ledger. |
| Taskbar/status | Existing `StatusManager`, taskbar bridge, and status server report task/presence state and confirmation state. | They are status surfaces, not user attention/typing state; do not overload the taskbar contract for chat delivery. |
| Windows notifications | `interfaces/notifications.py` creates task notifications with event/task IDs and dispatches activation through the existing queued bridge. | Preserve its click path; route only policy-approved TOAST modes to it. A toast activation never confirms a task. |
| Hotkey/single instance | `interfaces/hotkeys.py` emits a queued Qt toggle signal; `main.py` sets the Echo AppUserModelID and single-instance mutex. | Reuse the same chat window/controller; no second process/window path is introduced. |
| Worker pool/background tasks | The existing scheduler and task manager own worker execution, confirmation, cancellation, and progress. | Do not add workers or duplicate task state. Event callbacks can originate off-thread, so chat delivery must always emit the existing Qt bridge signal. |

## Reuse, modification, and new components

### Reuse

- `PresenceEventBus` and orchestrator lifecycle events for task completion/failure/confirmation.
- Existing cached window-focus state plus the cheap OS idle-time API for interaction state.
- Existing `ProactiveSystemMonitor`, router connectivity transitions, reminder callback, event memory, and task memory.
- Existing `BrainBridge` queued-signal pattern and the current Echo chat window for GUI-safe delivery.

### Modify

- `interaction_policy.py` now produces one deterministic decision: SILENT, NOTIFICATION, CHAT_REQUIRED, or CHAT_REQUIRED_AND_NOTIFICATION. It scores event importance, urgency, relevance, actionability, attention cost, recent interaction, duplicates, cooldown, and explicit user-input need.
- Extend `PresenceEngine` to keep thread-safe user-interaction state, suppress repeats, queue deferred items with a cap/expiry, flush a relevant item when Echo becomes available, and use separate chat/toast callbacks.
- Extend `qt_chat.py`/`qt_app.py` to publish typing and availability and to marshal normal proactive assistant messages through a queued signal before showing/appending to the existing chat.
- Keep task, reminder, network, battery, storage, and critical-warning sources on the existing event bus; adjust only their central delivery policy.

### Genuinely new

- A bounded, expiring deferred-event queue so events are retained while the user is busy without accumulating an unbounded backlog.
- A small bounded, expiring intention-memory store for explicit user commitments only, using deterministic extraction and no inference from unrelated activity.

## Interaction score thresholds

The policy uses a small integer rubric. Importance is 0–5 from the existing event class; urgency is 0, 3, or 5; relevance is 0–4; actionability is 0 or 2. Busy/typing/presentation interaction costs subtract 3, recent active typing/busy state subtracts 2, a duplicate subtracts 5, and an active cooldown subtracts 4. Important monitoring information needs a post-penalty score of at least 6 for NOTIFICATION; task completion, failure, cancellation, and due reminders are user-visible notification types. User-input requests route to CHAT_REQUIRED when Echo is focused and not typing; when Echo is unavailable, they route to CHAT_REQUIRED_AND_NOTIFICATION, which shows only a toast until clicked. Information never opens chat. Routine network changes, progress, ordinary battery changes, and unclassified low-value events remain SILENT. Explicit input requirements take precedence over low importance; duplicate and cooldown suppression still apply.

The GUI considers the user available after two minutes without system input; recent input is BUSY. Echo typing takes precedence, Echo focus is CHAT_ACTIVE, and a fullscreen foreground window remains FULLSCREEN. This grace period reduces interruptions during normal pauses while reading or coding.

## Constraints and verification

- No model, browser, filesystem-wide, screenshot, or network activity is required to decide delivery.
- GUI changes must only execute from queued Qt signals on the GUI thread.
- Preserve the existing task toast activation and event/task lookup path.
- Add focused deterministic policy, queue, memory, event-source, and Qt-thread-safety tests; run relevant tests, `compileall` on changed Python files, and `git diff --check`.
- Do not modify unrelated features or the official milestone. Stop after automated validation and request exactly five manual checks as specified by the project brief.
