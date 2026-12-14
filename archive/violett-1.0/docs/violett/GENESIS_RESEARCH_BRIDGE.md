# Asking VIOLETT about Genesis

Ask “What did you discover overnight?” to hear what a campaign measured. “How much have you improved?” compares the strongest measured challenger with Prime’s retrieval baseline on fictional notes. “Why did Genesis variant 12 fail?” looks up that variant’s own measurements. “What is Genesis planning next?” describes the highest eligible objective. These requests use trusted local records. They work independently of a cloud provider.

## Reporting a problem

Say “Report to Genesis: outdated information” or “Tell Genesis you chose the wrong model.” The dispatcher converts reviewed phrasing into a category inside Prime. Genesis receives a category and a deduplication identifier. Multiple independent occurrences accumulate as evidence for the same objective. An operator report remains an unverified report until a test reproduces it.

| Opportunity | Available evidence |
|---|---|
| Explicit research request | “Investigate your memory retrieval weakness.” |
| Repeated production failure | “Report to Genesis: a production failure.” Repeated reports accumulate. |
| Incorrect memory retrieval | “Report to Genesis: incorrect memory retrieval.” An unsuccessful vault lookup independently records the absence of a match. |
| Outdated information | “Report to Genesis: outdated information.” |
| Excessive latency | “Report to Genesis: excessive latency.” A measured browser playback delay exceeding two seconds can also record a symptom. |
| Incorrect model routing | “Report to Genesis: incorrect model routing.” |
| Missing capability | “Report to Genesis: a missing capability.” |
| Repeated manual workflow | “Report to Genesis: a repeated manual workflow.” |
| Tool reliability | “Report to Genesis: a tool failed.” A failed web lookup can also record a symptom. |
| Content-free runtime telemetry | A memory miss, vault miss, web exception, browser playback delay or flagged reply supplies one category from a paired local session. |

The detailed personal feedback record belongs to Learning. Genesis receives only the occurrence of a flag. The research ledger holds public task descriptions, aggregated signals, engineering measurements and links to fictional development experiments. Holdout answers stay in the independent evaluator.

## Queuing and running research

“Prioritize voice responsiveness” records a human priority. “Develop better desktop capabilities” records an objective for future benchmark development. Only note retrieval and abstention currently have reviewed, runnable protocols. The ranked queue distinguishes these from objectives awaiting benchmark design.

“Run intensive local research tonight” grants a window for up to three local campaigns over eight hours. The planner balances human direction, supporting evidence, estimated usefulness and cost against available capacity. It selects each eligible objective once per window, respects Prime’s resource policies, and releases compute when an objective lacks new evidence. A restart reconciles a reserved job with its unique campaign key. “Pause this research campaign,” “resume this research campaign,” and “stop this research campaign” also control future admissions for the window. An emergency stop requires an explicit local rearm.

Research mutations require a paired loopback browser. Spoken mutations also require verification against an enrolled speaker for that turn. A paired typed request uses the normal prompt entry point. Experimental programs receive synthetic work only. Research, budget, staging approval and production release have separate authority.

## Reading evidence

Ask “Give me a Genesis briefing since my last visit.” An authenticated conversational briefing advances the visit cursor. Dashboard polling leaves it alone. The supervisor supports rolling overnight, daily and weekly windows, all-time reports and individual campaigns. A report includes up to the latest 30 matching campaigns and states when details are truncated. Each independent comparison checks both confirmation and holdout results for the same frozen program and suite. A validated finding and an approved staging package each carry their own evidence. Rehearsals have a separate label.

The existing local dashboard can query these paths.

| Method and route | Result |
|---|---|
| GET /api/genesis/briefing?period=overnight | Measurements, progress, resource use, priorities, blockers and signed staging status |
| GET /api/genesis/briefing?campaign_id=17 | Campaign-specific summary |
| GET /api/genesis/opportunities | Ranked catalog, supporting records, eligibility and current authorization window |
| GET /api/genesis/compute/history?limit=120 | Recent content-free compute observations |
| POST /api/genesis/opportunities | Paired submission of one reviewed objective or issue category plus an event UUID |
| POST /api/genesis/window | Paired bounded grant with mode, seconds and campaign count |
| POST /api/genesis/control | Paired controls. A start accepts a seed and a reviewed objective identifier. |

## Repeating the fixture checks

From the staged checkout, run the following with the project’s Python interpreter.

~~~powershell
python -B -m tools.genesis_regression tests/test_genesis_research_bridge.py tests/test_genesis_evidence_export.py
python -B -m tools.genesis_feedback_check --output state/genesis/overnight-evidence/feedback-loop.json
~~~

The second command exercises three disposable two-campaign windows. It retains exact source hashes, lineage, independent panel counts, operator reports, authorization checks and privacy assertions in one receipt. The runs use restricted local CPU workers and curated reference implementations. The GPU and the production service are outside this check.

## Preserving verified development evidence

Run the export after the operator has recorded the final hardware and recovery measurements. Supply the credential-free staging root containing the science ledger and a **new** output directory immediately under its state/overnight-evidence folder or the local Violett/evidence directory.

~~~powershell
python -B -m tools.genesis_evidence_export --staging-root $Stage --output "$Stage/state/overnight-evidence/verified-export"
~~~

The tool reads a consistent SQLite backup, reconstructs the exact Git identities of reviewed worker programs, checks frozen evaluator sources and verifies the public release projection and each signed package. The export contains a portable scientific SQLite database, a Git bundle, evaluator archives, dated Markdown and a SHA-256 manifest. Scores describe their synthetic workload. Operating secrets, personal source and private notes stay on their originating host. A later build with a different scientific source fingerprint must use the matching reviewed exporter for historical campaigns.
