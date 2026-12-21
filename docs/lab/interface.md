# Using VIOLETT Lab

Choose **Simple** or **Advanced** at the upper right. Lab starts in Simple
and remembers your explicit choice on this Mac. Links to deeper tools open
Advanced for the session. Switching preserves the current engineering view,
test configuration, active Windows job and deployment. **⌘/** lists shortcuts.

## Simple

- **Dashboard** shows the running Mac and Windows revisions alongside the
  latest check of GitHub `main`. Expand the short revisions to see full SHAs
  and the last check time. Lab checks on load and after updates. Use **Check
  again** to refresh. A green badge requires all three revisions to match.
  For a manual Mac build, Lab also checks whether its source checkout has
  advanced since the app was built. Managed builds may have no local checkout.
  The badge compares revisions against the deployment target. It cannot
  establish branch ancestry from SHAs alone or confirm that CI passed.
  **Update Everything** rechecks the target and asks for native confirmation.
  See [deployment recovery](architecture.md#deployment-recovery).
- **Windows workstation** uses the existing authenticated health responses.
  Observed time is receipt on the Mac. After 12 seconds without a fresh
  response, or on disconnect, Lab hides the readings. GPU and CPU usage
  include other processes. VRAM and RAM show used and total GiB. Ollama
  reports model residency and placement. Inference activity requires a
  current generation event from the Lab run. **Workstation details** opens
  Tests. **Monitor run** opens Live inspector.
- **Results** works offline. Filter by suite or search names, notes and
  revisions. Select a completed live qualification for its summary, then
  **Open run** for task-level evidence. Other rows open detailed results
  directly. Use the download icon to export a run. **Test reports** reopens
  [six-stage reports](test-report.md), including partial groups.
- **Development** shows the full revisions and the workstation. Choose
  **Branches, PRs & checks** for the public GitHub browser.

## Reading the dashboard

**Run Tests & Report** runs the existing six stages. **Latest evaluation**
shows the most recent completed Windows baseline or held-out qualification
by run time. A completed schedule can include failures. The desktop validates
the archive and checks its identity against the run and index.

| Evidence | Interpretation |
| --- | --- |
| Live qualification | Full and Bare have different tools, memory and grading criteria. Read the counts separately. |
| Windows compatibility | Software tests and offline simulations. Synthetic providers give no measurement of Qwen performance. |
| Hardware diagnostic | Live checks of the approved environment and model. |
| IFEval and MMLU-Pro smoke | Four public questions per arm. Full dataset runs are disabled. |
| Imported or injected | Recorded imports and synthetic examples stay outside Latest evaluation. |

**Passed / graded** counts automatically graded, successful turns. Runtime
success uses all attempts. Medians use available elapsed times and decode
rates on successful turns. A dash means no measurement. **Method & provenance**
shows the model, digest, prompt hash, revision and comparison evidence.

The summary checks one previous completed candidate with the same suite,
model, digest and repeat count. It withholds changes when the existing Compare
checks find missing or differing controls. Full pass changes use jointly graded
turns. Runtime failures and grading regressions cover all configurations.

## Advanced

**Workspace** contains the detailed Dashboard, History for annotations,
imports (⌘O) and exports, and Development. **Evaluation** groups Tests,
Live inspector and Task inspector. **Analysis** groups Experiments, Compare
and Intelligence Landscape for component analysis, paired runs and benchmark
provenance. Archived hardware readings describe their recorded run.

Press **⌘K** to search views, suites, experiment metadata, model versions,
commits, notes and hardware. Task IDs, traces and failure categories initially
cover the selected report and available timeline. Choose **Search more reports**
to read up to three additional validated archives at a time. Search stays local.
Prompt and response text and individual Windows compatibility test names are
outside its scope. Use **↑ / ↓** to move, **Return** to open and **Esc** to close.
