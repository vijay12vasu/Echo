# Echo intent and context audit

Audit date: 2026-10-09. Workspace: `D:/PROJECTS###/echo_structure/echo`.

## Observed request path

`ChatWindow.submit_message` emits `message_sent`; `EchoUIController.handle_user_message` submits a worker to the scheduler; the worker calls `Brain.think`. Qt responses/status are returned through `BrainBridge` queued signals. No UI widget call is needed for intent classification.

## Root cause of the unrelated-task response

There are two independent gaps in the current path:

1. `Brain.think` only diverts a small exact allowlist through `is_fast_conversation` (greetings/acknowledgments). “im bored” is not on that list, so it proceeds through observation, context assembly, and model generation.
2. `ContextAnalyzer.analyze` defaults ordinary messages to `CONVERSATIONAL`, and its task-context condition includes `CONVERSATIONAL`. It therefore adds the latest active `TaskMemory.get_summary()` to an otherwise unrelated casual message. It also loads recent conversation for all intents except `INDEPENDENT_REQUEST`. `PersonalityEngine.get_guidance` then encourages reference resolution from available task/state context. This makes stale task context available to the generated answer and can cause Echo to revive it.

Pending confirmation handling is also unsafe for ordinary new messages: `Brain.think` consumes a pending ToolExecutor action, confirms exact affirmatives, but treats every other message as cancellation (`clear_active_task`/`orchestrator.cancel`) and clears `_pending_action`. This does not execute on “im bored”, but it destroys or cancels state that should remain pending. `Brain.check_for_unfinished_tasks` can synthesize “Would you like me to resume?” from interrupted task memory, but a repository search found no automatic call site; it is not the observed `Brain.think` entry path.

## Existing components and boundaries

- `ExecutiveGate` estimates action complexity; it is not a conversation-intent classifier.
- `AIRouter.is_fast_conversation` handles only exact greetings/acknowledgments. The existing `brain.local_ai.LocalIntentClassifier` handles tool-specific deterministic intents, not the requested conversation categories.
- `AgentOrchestrator` pauses consequential steps in `WAITING_CONFIRMATION`, and `ToolExecutor` remains the execution/permission authority. These safeguards must remain authoritative.
- `TaskMemory` bounds completed history to 50 entries but `get_summary()` selects the latest active task without checking whether the current message refers to it.
- `ConversationMemory` bounds recent exchanges to 20 and tool results expire; `ContextAnalyzer.build_history_context` nonetheless includes recent exchanges for a generic conversation.
- `ProfileExtractor` is heuristic-gated but may invoke an AI extraction call. `ProfileMemory` stores an unbounded plain key/value mapping without timestamps, source, confidence, expiry, or sensitivity filtering. It is not sufficient for bounded explicit-only preferences as written.
- `IdentityMemory` persists `IdentityModel`; it is not a preference store and should not be expanded into one without need.
- The Qt controller schedules `Brain.think` off the GUI thread and `BrainBridge` uses queued Qt signals for UI updates. New intent/memory logic belongs in the worker pipeline and needs no direct widget access.
- Existing online/offline and Phi/Qwen routing lives in `AIRouter`; intent classification must not change its provider/model selection.

## Planned minimal correction

Add a deterministic intent result before pending-action/recovery/context handling. Obvious chat, emotion, factual-question, advice, action, continuation, confirmation, and cancellation inputs will be classified without an additional model call. Casual/general/advice intents will get a short response prompt with only relevant recent conversational context and explicit preferences; unrelated pending actions remain pending. Only explicit, unambiguous confirmation or cancellation will affect a specific pending action. Task and file-result context will be selected only for a credible continuation/reference, with ambiguity leading to clarification.

Preference persistence will reuse `ProfileMemory`, with a bounded, timestamped record shape that distinguishes explicit statements from lower-confidence inferences, rejects sensitive/secret values, consolidates matching keys, and supports update/forget. Model-generated guesses will not be stored as confirmed preferences. Emotion labels will be tentative per-message guidance only and will not be persisted.

No routing, model architecture, ToolExecutor policy, proactive policy, or progress milestone change is in scope.
