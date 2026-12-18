# Cognitive Engine V1.1 investigation

## What the first live block establishes

The operator reported one 49-request block with Qwen3.5 9B Q4_K_M, 8,192 context, thinking off, Ollama 0.40.23 and a Windows RTX 5080. A completed request may contain a wrong answer. These 47 completions do not establish accuracy. The original JSON was unavailable for this analysis. The historical runner saves free text only for conversational review, so it would not identify the exact constrained answers even with all rows.

| Arm | Completed | Reported observation |
| --- | ---: | --- |
| Bare | 6/7 | One unsuccessful turn |
| PRIME | 7/7 | No reviewed correction |
| Memory | 6/7 | Explicit recall missed |
| Adaptive | 7/7 | Unnecessary project-state lookup in chat |
| Planning | 7/7 | Unnecessary project-state lookup in chat |
| Procedures | 7/7 | Passed the verified multistep task |
| Full | 7/7 | Explicit recall missed. Lookup and calculation ran, but strict multistep failed |

The missing Memory turn could be the recall turn or a different task. Previously, unsuccessful rows had no correctness scores. Do not turn an unscored attempt into an observed wrong answer. The [Windows protocol](qualification.md) describes the matched rerun and separate human review.

## Where a turn can fail

### Reviewed knowledge

[The fixture](../benchmarks/cognitive_cases.py) proposes and explicitly approves the earlier selection and a correction for the same account and project. The knowledge snapshot resolves the supersession. PRIME selects the confirmed record, serializes it as untrusted data with source and supersession metadata, and attaches retained sources to the response. The host checks freshness before release. The recall evaluator requires the current source and a constrained answer. A missing source, stale value, abstention or parenthetical citation fails.

On `2907233`, replaying the historical question with a scripted reader showed the current correction alone in both prompts. The host estimated input bounds of 2,781 and 2,887 against a 6,144 limit. These are conservative bounds, not server token counts. There was no evidence of truncation or a persistent storage failure in this replay. The previous instructions asked for tool evidence and citations even on a no-tools, answer-only turn. Deep guidance could also ask for more evidence while a confirmed correction was already present.

The revised instructions distinguish confirmed, inferred and missing information, honor constrained answers with separate source metadata, and ask Deep to check available evidence. Review, ranking and the strict recall grader remain in place. The new trace reports whether the expected confirmed correction reached the actual prompt, whether the source survived, and whether the expected phrase appeared. A phrase alone earns no credit. The [regressions](../tests/test_recall_reliability.py) cover a second domain, durable approval, an inferred decoy and revocation during inference. The historical model response remains unknown.

### Verified arithmetic and synthesis

The [tool gateway](../src/violett/prime/builtins.py) verifies the calculation independently. [Answer checks](../src/violett/prime/evidence.py) also require grounded operands before release. Tool names alone cannot establish successful retrieval, argument order, the operation, source attribution or the final answer. The workflow requires an ordered search, optional read and calculation in separate rounds with the exact operands, no invalid calls and the expected source. The benchmark now checks the source in the retrieved receipt as well.

The isolated historical prompt was identical for Adaptive, Planning and Full in the replay. All selected Deep. Procedures used Thoughtful. Its reviewed multiplication method applies to the orders task and was absent from the throughput task in all four arms. One Procedures success cannot establish a method advantage.

On the original host, a bare percentage could pass host validation even when the user requested direction. A correct value such as `25.0% increase` can also miss the historical output format. The updated host explains the units after a verified percentage receipt and checks explicit direction requests, including zero, common negations and citation-only evidence. Existing repair limits apply. A failed correction cannot authorize a new action. The strict historical answer still requires `25% increase` with its existing punctuation and citation options.

In a four-arm scripted replay a compliant answer passed 4/4 on both versions. When the first answer omitted direction, the three Deep arms used the scripted correction and the fixed Thoughtful arm blocked without repair. All four still failed the strict grader for the extra decimal. This demonstrates separable failure modes. It cannot identify which one occurred on the original PC.

### Attention

Previously every non-Instant conversational turn could receive pending work and a project-state tool. For unscoped controller-backed answers, PRIME now checks the request and recent same-revision thread for evidence that work status would help. It omits the pending-work read and the project-state tool otherwise. The tool menu and definitions agree, and the decision persists across a pause. Explicit tools, named projects, grants, approval and the legacy arms retain their existing behavior. An attempted unavailable call is denied. English intent and direction cues can miss unusual wording or overselect ambiguous language.

## Matched offline evidence

These are deterministic controls using Python 3.11 and synthetic providers. The two historical schedules used seed 313, two blocks each and identical prompts, disposable account fixtures and budgets. The [eager provider](../tests/test_qualification_v11.py) requests project state whenever advertised on the two conversational turns. The other controls replay independent answer and status scenarios.

| Check | Main `2907233` | V1.1 |
| --- | ---: | ---: |
| Completed turns on the two-block schedule | 98/98 | 98/98 |
| Chat board calls across the four controller arms | 16/16 turns | 0/16 turns |
| Chat board calls across PRIME and Memory | 8/8 turns | 8/8 turns |
| Correct sourced recall across Memory and Full | 4/4 | 4/4 |
| Verified, strictly correct multistep across host arms | 12/12 | 12/12 |
| [Separate direct-chat controls](../tests/test_direct_attention.py) with board dispatch | 6/6 | 0/6 |
| Genuine work-status controls with verified dispatch | 6/6 | 6/6 |
| [Synthesis scenarios](../tests/test_synthesis_reliability.py) meeting expected acceptance, repair or rejection | 5/15 | 15/15 |

The 15 scenarios include deliberately unsupported claims. Passing a rejection test means the host refused the answer. These counts measure enforcement, not model skill. The held-out injected schedule also completed two blocks of 63 requests and exported 28 intact conversations for review. No reviewer ratings, live quality gains, latency gains or hardware savings have been inferred from those fixtures.
