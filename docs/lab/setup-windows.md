# Windows and the offline reader

Phase A needs no Windows installation. The desktop shows a disconnected agent.
No listener, credentials, models, firewall changes or Tailscale changes are required.

Use an existing private JSON file produced by
[`benchmarks.qualification`](../../benchmarks/qualification.py). The
[Windows qualification guide](../qualification.md) describes the opt-in benchmark,
its diagnostic prerequisites, synthetic accounts and UTF-8 output. If you already
have a file, keep the original private and choose a local copy with **Import JSON**
on the Mac. Diagnostic JSON and `scripts/windows_tests.py` summaries have different
schemas and are rejected by this reader.

An injected report exercises the reader without contacting Windows. A live report
records an earlier run. Neither establishes a current connection or verifies the
workstation's present state. The agent, pairing, cancellation and remote smoke test
belong to a separate phase. See [security](security.md).
