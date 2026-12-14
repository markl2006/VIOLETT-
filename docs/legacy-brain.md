# What PRIME inherits

This comparison follows the archived Python call paths at `6fb795e`. It is a source review. The legacy applications, model endpoints and hardware were not exercised.

## IRIS

The terminal and live voice paths converge in [`main.py`](../archive/iris-original/main.py#L5460).

| Verified behavior | What to keep or change |
| --- | --- |
| `process_turn` calls a fast Claude classifier with a standard-tier fallback. [`ask_iris`](../archive/iris-original/main.py#L5330) streams Claude replies, feeds tool results back and escalates fast interactive turns after three tool rounds. Deep planning is a prompt instruction. | Keep one turn path for text and voice. Make plan limits enforceable. IRIS has no local reasoning provider or fixed tool-round ceiling. |
| [`build_system_prompt`](../archive/iris-original/main.py#L3332) combines spoken style, a personal profile, playbook, facts, vault notes, investigation state and summaries. `compact_conversation_if_needed` avoids orphaned tool results. | Keep conversational brevity and whole exchanges. Separate personality from user data and impose a context budget. |
| [`revise_memory`](../archive/iris-original/main.py#L2957) replaces an unambiguous match. Source tags distinguish told, observed and inferred facts. `search_vault` and `search_sessions` query separate sources. `record_decision` stores criteria and reasoning alongside the choice. | Preserve corrections, provenance, goals and decision rationale across turns. Make precedence explicit in retrieval. |
| `confirm_action` gates shell commands and arbitrary writes. [`available_tools` and `run_tool`](../archive/iris-original/main.py#L3545) both restrict unattended work. Learning and thinking passes check spending. Unattended lessons start pending, while interactive lessons go live immediately. | Keep independent enforcement and review. A command can return a timeout string and still be logged as completed. Verify outcomes and keep new learning pending. |

## VIOLETT 1.0

[`main.py`](../archive/violett-1.0/main.py#L5530) retains the IRIS loop. Browser PRIME takes a different path through [`PrimeRuntime._generate`](../archive/violett-1.0/violett/prime_runtime.py) and [`LocalS2SSession._execute_cognitive_turn`](../archive/violett-1.0/violett/local_s2s_engine.py#L1212).

| Verified behavior | What to keep or change |
| --- | --- |
| The runtime emits deltas, sources, action previews and final status. [`ConversationHistory`](../archive/violett-1.0/violett/prime_history.py) persists deltas, marks interrupted streams failed on startup and supports retry. | Preserve recoverable checkpoints. Device pairing alone cannot isolate two accounts. The turns table's `user_id` identifies a message, and conversation queries lack an owner filter. |
| Direct handlers cover vault lookup, source follow-ups and draft approval. [`resolve_draft`](../archive/violett-1.0/violett/voice_actions.py) rechecks expiry and destination. [`conversation_prompt`](../archive/violett-1.0/violett/reply_policy.py) combines conversational rules and available capabilities. | Preserve scoped approvals, source evidence and honest capability descriptions. Remove hardcoded identity and separate speech, command handling and inference. |
| The session uses [`unified_memory`](../archive/violett-1.0/memory/unified_memory.py#L527) to revise the last recalled fact and filters retired wording out of earlier exchanges. | Keep superseded information out of context even when it survives in a transcript. |
| `get_llama` loads a configured GGUF, local Qwen or a bundled Llama fallback. With cloud enabled, the [router](../archive/violett-1.0/violett/model_router.py) uses task cues and recent history to select Claude assistance. The session excludes private reply pairs and avoids switching providers after partial output. | Keep explicit cloud controls and the output reservation in [`fit_local_turn`](../archive/violett-1.0/violett/conversation_budget.py). Isolate tokenizer and hardware dependencies behind provider interfaces. |

## Where GENESIS stops

The [hub](../archive/violett-1.0/violett_server.py#L70) starts a separate GENESIS service. [`run_next`](../archive/violett-1.0/violett/genesis/campaign.py#L277) leases retrieval experiments, checks budgets, yields to foreground demand and records independent evaluation results. The [design proposal](../archive/violett-1.0/docs/violett/GENESIS_SPEC.md) describes broader development and release workflows. These paths establish neither general conversational delegation nor automatic production approval.

PRIME 2.0 needs a scoped job handoff, acceptance evidence, cancellation and durable pending states. Reuse the algorithms and invariants above selectively. Importing the archives would reintroduce shared state, duplicate turn loops and machine-specific dependencies.
