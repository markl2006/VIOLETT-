---
name: check-sums
description: Check two examples of integer addition through PRIME's verified calculator.
---

# Check sums

This generic example belongs to the project. A host can activate a reviewed
version independently for each account. Run `/skill check-sums` as a task.
It takes no parameters and returns two verified decimal strings in order.

## Workflow

```json
{
  "version": "1.0.0",
  "intent": "task",
  "calls": [
    {"name": "add", "arguments": {"a": 7, "b": 5}},
    {"name": "add", "arguments": {"a": -4, "b": 4}}
  ]
}
```

## Review

- The account needs an observe grant for `add`. No files, external services,
  dependencies or scripts are required.
- Expect `12` and `0`. Denying `add` should prevent either call from running.
  A failed verification or timeout must leave the task unfinished.
- Version 1.0.0 introduced two synthetic cases for the PRIME test suite.
  Pin the reviewed file's SHA-256 digest outside this package. Replacing the
  file requires a new review and updating the host's approved version.
