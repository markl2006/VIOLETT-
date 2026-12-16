# VIOLETT

## PRIME 2.0 · Cognitive Engine V1

[PRIME](src/violett/prime/brain.py) coordinates conversations, account-scoped memory
and verified actions. A model can propose tools, read their results and continue
the same conversation. The host controls permissions, approvals and resource limits.

The [cognitive controller](docs/cognitive-engine.md) selects Instant, Thoughtful or
Deep mode and can repair independently checkable answers within the turn budget.
An opt-in [knowledge store](docs/knowledge.md) and [reviewed procedures](docs/procedures.md)
give each account durable context. Both require host-controlled review.

### Try the offline demo on macOS

Run from the repository root with `uv` and Python 3.11+. The first run may need
network access to install the locked dependencies. The demo itself needs no GPU,
model weights, account credentials or inference service.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -v
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.cognitive
```

The simulated model searches a synthetic project, reads the matching note, and
requests a calculation using the values it received. Expect **80 to 100 units per
hour, a 25% increase**, with the source `Prime/Projects/line.md#Throughput`.
The benchmark measures how PRIME handles scripted model behavior. Evaluating a
real model requires a separate live run and conversational review.

- [Cognitive architecture and measured results](docs/cognitive-engine.md#measured-results)
- [Developer guide, two-account demo and recovery API](docs/prime.md)
- [Conversation architecture and validation](docs/conversation.md)
- [Offline benchmark and human review rubric](benchmarks/README.md)
- [Optional Windows Ollama setup and live Qwen check](docs/windows-ollama.md)
- [Source comparison of IRIS and VIOLETT 1.0](docs/legacy-brain.md)
- [Example reviewed workflow format](skills/check-sums/SKILL.md)

Use synthetic data only. The test host can issue both accounts' credentials.
Production authentication, Windows hardware qualification and a GENESIS
worker remain open.

## Historical applications

The existing implementations are preserved together in **[archive/](archive/)**.

| Project | Contents |
| --- | --- |
| [VIOLETT 1.0](archive/violett-1.0/) | Original application, PRIME desktop/host work, GENESIS tooling, G2 bridge, voice experiments, tests, assets, and documentation. |
| [IRIS original](archive/iris-original/) | Sanitized original macOS predecessor, including source, tests, configuration templates, documentation, and branding. |

See the [archive index](archive/README.md) for navigation and preservation
details. Historical applications retain their original internal directory
structure. Their READMEs explain where to run the original commands.
