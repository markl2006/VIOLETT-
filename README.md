# VIOLETT

## PRIME 2.0 developer preview

[PRIME](src/violett/prime/brain.py) coordinates an authenticated request, account-local
notes, bounded inference, verified tools and recoverable work. The terminal demo uses
two synthetic accounts and a deterministic mock. It runs offline on macOS with
Python 3.11 or later and needs no packages, GPU, credentials or model weights.

From the repository root, run the demo and tests with these commands.

```sh
PYTHONPATH=src python3.11 -m violett.prime
PYTHONPATH=src python3.11 -m unittest discover -s tests -v
```

The same Atlas question should yield **green** for the first fixture and **blue** for
the second. Both independently verify that 7 + 5 equals 12. The mock exercises
control flow and makes no autonomous reasoning claims.

- [How PRIME works, including the module map, recovery and integration guide](docs/prime.md)
- [Source comparison of IRIS and VIOLETT 1.0](docs/legacy-brain.md)
- [Example reviewed workflow format](skills/check-sums/SKILL.md)

Use synthetic data only. The local test host can issue both test credentials.
Production authentication, Windows inference and a GENESIS worker remain future work.

## Historical applications

The existing implementations are preserved together in **[archive/](archive/)**.

| Project | Contents |
| --- | --- |
| [VIOLETT 1.0](archive/violett-1.0/) | Original application, PRIME desktop/host work, GENESIS tooling, G2 bridge, voice experiments, tests, assets, and documentation. |
| [IRIS original](archive/iris-original/) | Sanitized original macOS predecessor, including source, tests, configuration templates, documentation, and branding. |

See the [archive index](archive/README.md) for navigation and preservation
details. Historical applications retain their original internal directory
structure; their READMEs explain where to run the original commands.
