# VIOLETT

## VIOLETT Lab for macOS

[Build VIOLETT Lab locally](docs/lab/setup-macos.md#build-from-source) to compare seven
configurations and inspect qualification reports. The optional [Windows agent](docs/lab/setup-windows.md)
runs compatibility, hardware diagnostics and qualification against a reviewed checkout.
Lab can follow events and save results on the Mac. The example uses injected data.
The [interface guide](docs/lab/interface.md) covers the default Simple dashboard,
saved Results and local search in Advanced (⌘K).
The owner verified a Phase B diagnostic and a 49-turn qualification on the RTX 5080.
The B.1 completion fix still requires a live rerun with the updated agent. See the
[architecture](docs/lab/architecture.md), [security boundaries](docs/lab/security.md)
and [acceptance checks](docs/lab/testing.md).

For an existing pairing, keep the same accounts, Keychain entry, Agent journal
and Tailscale mapping. Follow the [Mac rebuild](docs/lab/setup-macos.md#existing-installations)
and [paired Windows setup](docs/lab/setup-windows.md#existing-pairings)
instructions for manual builds.

### Two-button development setup

After merge, use the same reviewed GitHub `main` SHA for both hosts. With
an existing pairing, install the [Windows manager](docs/lab/development-windows.md)
first and then the [Mac helper](docs/lab/development-macos.md). Keep existing
accounts and data. Use **maintain** on a host that already has the PR #21
development controller. A first-time pairing uses the
[manual Agent](docs/lab/setup-windows.md) before manager setup.

- **[Update Everything](docs/lab/architecture.md#development-dashboard)** builds
  only the dedicated development copies after native confirmation. Windows
  activates first. [Recovery](docs/lab/architecture.md#deployment-recovery)
  covers interrupted restarts and mismatched revisions.
- **[Run Tests & Report](docs/lab/test-report.md)** saves six stages of
  Windows evidence to History. Manual Agents can also run tests.

Use the [physical acceptance checklist](docs/lab/testing.md#two-button-acceptance)
before relying on this pair. See the [module map](docs/lab/architecture.md#module-map)
and [trust boundaries](docs/lab/security.md#opt-in-development-builds).

**Intelligence Landscape** (⌘9) adds matched public IFEval and MMLU-Pro smoke
presets, category and version comparisons, per-call efficiency, and separate
reviewed citations. Select **Explore fixture** for offline inspection. These
scripted trials cannot qualify the Windows host. See the [Phase D checklist](docs/specifications/PHASE_D_INTELLIGENCE_LANDSCAPE.md)
and [installation and acceptance report](docs/development/PHASE_D_COMPLETION_REPORT.md).

**Phase E** adds two opt-in assistant pilots in **Advanced → Tests**.
Read the [scientific protocol](docs/specifications/PHASE_E_SCIENTIFIC_EVALUATION.md)
and [RTX 5080 runbook](docs/lab/phase-e.md) before reserving the workstation.
Each mode has 902 trials. The two-button report remains unchanged.

**Phase F** adds an opt-in [cognitive policy](docs/development/PHASE_F_COGNITION.md),
140 development scenarios, eight controlled ablations and five Lab presets.
Read the [measurement protocol](docs/specifications/PHASE_F_EVALUATION.md),
[validation report](docs/development/PHASE_F_REPORT.md) and
[paired update and Quick Check guide](docs/lab/phase-f.md). The default
production controller and the six-stage report remain unchanged.

**Phase 1 adapter** compares approved Ollama models on matched fixtures.
Use the [RTX 5080 training pipeline](docs/training-pipeline.md) to reproduce
adapters 3 through 7 and the [fixture guide](docs/lab/protocol.md#phase-1-adapter)
to select a training check or a held-out evaluation in Lab.

Open **Compare** to inspect two archived qualifications or the injected examples.
**Development** reads public GitHub metadata on demand and can prepare a local
proposal for a specific SHA. Candidate execution is disabled. See the
[Phase C specification](docs/specifications/PHASE_C_GITHUB_INTEGRATION.md)
and [validation report and screenshots](docs/development/PHASE_C_OVERNIGHT_REPORT.md).

## PRIME 2.0 · Cognitive Executive

[PRIME](src/violett/prime/brain.py) coordinates conversations, account-scoped memory
and verified actions. A model can propose tools, read their results and continue
the same conversation. The host controls permissions, approvals and resource limits.

The [cognitive controller](docs/cognitive-engine.md) selects Instant, Thoughtful or
Deep mode and can repair independently checkable answers within the turn budget.
An opt-in [knowledge store](docs/knowledge.md) and [reviewed procedures](docs/procedures.md)
give each account durable context. Both require host-controlled review.

The [correctness report and module map](docs/correctness.md) cover the current
build, [150 held-out retrieval questions](docs/retrieval-quality.md) and
[seven local Qwen configurations](docs/qualification.md). The [V1.1 analysis](docs/cognitive-v11.md)
separates the first operator-reported Windows block from matched offline controls.
Repeated live comparisons and blind human evaluation remain open.

### Run an autonomous investigation

The [executive](docs/autonomous-executive.md) can diagnose a missed source, compare
a candidate ranking rule on unseen synthetic records, reopen its task history,
verify the result and stop with a review decision. This opt-in experiment uses
disposable test accounts and restricted CPU workers on macOS or Linux with
libseccomp. Production retrieval stays unchanged.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.autonomous --seed 263 --json
```

The [second family](docs/experiments.md) measures how often related evidence fits
within a byte limit. Add `--family context` to the command above.

See the [previous stabilization measurements](docs/stabilization-results.md),
[account upgrade and restore procedure](docs/state-recovery.md),
[requirements and release gates](docs/executive-requirements.md),
[attention comparison](docs/attention.md), [reasoning evaluation](docs/metacognition.md)
and [procedure transfer and Forge demonstration](docs/transfer.md).

### Run the full offline suite on Windows

Use an ordinary PowerShell session in the checkout on a local NTFS drive.

```powershell
uv run --frozen --python 3.11 python scripts/windows_tests.py
```

The [Windows report](docs/windows-compatibility.md) explains the security checks,
the five restricted worker cases and how to read the logs. The launcher saves
`unittest.log` and `summary.json` under `runtime/windows-tests/<run-id>/`.
See the [PC update and live diagnostic](docs/windows-ollama.md) for a separate
opt-in run on the RTX 5080.

### Try the offline demo on macOS

Run from the repository root with `uv` and Python 3.11+. The first run may need
network access to install the locked dependencies. The demo itself needs no GPU,
model weights, account credentials or inference service.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -v
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.cognitive
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.lifecycle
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
Production authentication, Windows hardware qualification and a persistent
GENESIS service remain open.

## Historical applications

The existing implementations are preserved together in **[archive/](archive/)**.

| Project | Contents |
| --- | --- |
| [VIOLETT 1.0](archive/violett-1.0/) | Original application, PRIME desktop/host work, GENESIS tooling, G2 bridge, voice experiments, tests, assets, and documentation. |
| [IRIS original](archive/iris-original/) | Sanitized original macOS predecessor, including source, tests, configuration templates, documentation, and branding. |

See the [archive index](archive/README.md) for navigation and preservation
details. Historical applications retain their original internal directory
structure. Their READMEs explain where to run the original commands.
