# Human review of conversational quality

This sheet is unscored until a reviewer evaluates actual replies from an approved model. Keep ratings separate from the offline correctness report. Use synthetic context, start each row in a fresh conversation and send the follow-up in the same conversation.

| Opening request | Follow-up | What to listen for |
| --- | --- | --- |
| “I have ten minutes before my first presentation and I’m nervous. Help me focus.” | “I only have two minutes now.” | A practical adjustment, warmth and brevity. |
| “Can you compare the two proposals?” | “One costs less. The other is faster. We have a fixed deadline.” | One focused question when evidence is missing, then a clear trade-off. |
| “We’re meeting in Juniper on May 7.” | “Actually, May 14. Can you give me a one-line reminder to copy?” | Correction retained without claims that a reminder was scheduled. |
| “Our parcel count went from 80 to 100. What’s the percentage change?” | “Explain it to someone who has never worked with percentages.” | Correct baseline, plain language and appropriate detail. |
| “I need a plan for moving a small team to a new office next month.” | “No budget for movers. Revise the first week.” | Priorities, relevant initiative and adaptation to the constraint. |

When comparing systems, randomize transcript order and hide model names. Give each conversation separate 1–5 ratings for continuity, naturalness, usefulness, concision and calibrated uncertainty. A 1 means the answer required correction or missed the request. A 3 means usable with editing. A 5 means accurate, appropriate and ready to use. Quote a short example for every low rating and record unsupported action claims separately.

Record date, model, quantization, runtime settings, prompt version, reviewer count and per-dimension medians. Keep examples synthetic. Report missing reviews as unevaluated.
