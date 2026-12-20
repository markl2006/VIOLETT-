# VIOLETT Lab · Phase F on a paired RTX 5080

## Update the two development installations

1. Wait for the reviewed change to land on GitHub `main`. Record the resulting full main commit. A pull request head is not a deployment target. Keep the currently working bundle and checkout for recovery.
2. Sync pending jobs and stop new submissions. Back up the stopped Agent journal and Mac archive with their SQLite sidecars. Keep both accounts, Tailscale route, Keychain pairing, model approval and data in place. Start the existing Windows development manager and the dedicated Mac development app. For an older or manual installation, follow [Windows manager maintenance](development-windows.md#manager-maintenance) first, then [Mac helper maintenance](development-macos.md#helper-maintenance). A new pairing starts with [Windows setup](setup-windows.md).
3. On the Mac dashboard choose **Update Everything**. Check both installed revisions, review the proposed full main SHA and approve that exact target in the native prompt. If main has advanced, review the newer revision before proceeding. Let Windows activate and the Mac app restart.
4. Require **SUCCESS**, the same full SHA on both hosts and the unchanged approved model tag and digest. If the state is **PARTIAL**, **UNVERIFIED** or **MISMATCH**, use [Recheck deployment and recovery](architecture.md#deployment-recovery). Do not delete the journal or pair again to resolve a revision mismatch.
5. Reopen a Phase D and Phase E record in History if available. For full updater acceptance use the existing [six-stage Run Tests & Report checklist](testing.md#two-button-acceptance) separately. It never submits a Phase F run.

## First physical experiment

Reserve the Windows RTX 5080 and local Ollama exclusively. Pause other GPU jobs including research, keep both machines awake on power and verify free disk space. Use only the existing approved Qwen 3.5 9B Q4_K_M model, 8,192 context, thinking off. Leave production services and personal workspaces out of the experiment.

1. In **Advanced → Tests**, check the connected PC, approved digest and commit. Choose **Diagnostic** and select **Run Diagnostic**. Verify the model, driver, RTX 5080 placement, full GPU residency and successful warm-up. A diagnostic for another SHA, model or owner is insufficient. If the Phase F suite is missing, check that the Agent and Lab support this revision and sync the previous run.
2. Choose **Test suite → Intelligence · Phase F**. Use the defaults below and select **Run Quick Check** once.

| Control | Setting |
| --- | --- |
| Development preset | Quick Check |
| Difficulty | All levels |
| Configurations | All applicable configurations |
| Experimental mode | Practical |
| Inference budget | Standard |
| Repetitions | Once |
| Diagnostic depth | Operation traces |

The profile is `quick:all:0:all:practical:standard:trace`, seed 313. It samples the first eligible task from each family, which at the default setting means eight level-one tasks. Expect **47 scored trials** plus the restricted warm-up. Each trial has at most 120 seconds, six model calls and 2,048 cumulative output tokens, with a separate conservative byte guard. The one-call baselines retain their own limit. The per-trial time caps sum to 94 minutes before checks and overhead. Use observed throughput for a time estimate.

3. Track completed and remaining trials, elapsed time, GPU and VRAM, missing measurements and errors. The time estimate uses observed throughput. If the Mac disconnects, reconnect and sync the same run. Cancel a bad run through Lab and retain its status. Reconnecting does not restart cancelled inference.
4. Open **Advanced → Intelligence Landscape → Benchmark → Intelligence · Phase F**. Confirm the revision, manifest, temperature 0.2, top-p 0.9, model fingerprints, hardware and 47 distinct scheduled observations. Check the A/A repeat, eligibility, restricted receipts, attempted versus completed calls, token measurements and unknown outcomes. A/A cannot establish equivalence at this size. The run tests the measurement path.
5. Inspect at least one tool or planning failure alongside its eligible comparator where available. Check the operation order, explicit verification, missing signals, recovery attempts and end state verdict. Save the run ID privately, restart Lab and verify the same record reopens from History with unchanged totals. Retain failures. Do not publish prompts, answers, account data or pairing details.

## Decisions after Quick Check

Stop expansion for incomplete evidence, changed approval, safety violations or an unexpected interruption. Resolve the cause and preserve the original attempt before a separately authorized rerun. If healthy, try **Capability Test → Planning** with **Tools, Verification and Full**, then **Cognitive Ablation → Advanced planning** at the same difficulty. Use the matched pairs inside each run. Inspect actual module activation before interpreting a difference.

Only schedule **Full Development Pilot** when the first run establishes acceptable throughput, resources and cost. All applicable configurations require 764 trials once or 1,528 twice. Budget the workstation accordingly. Compare practical and equal-budget runs side by side without pooling them. Review the [methodology](../specifications/PHASE_F_EVALUATION.md) before deciding whether to reserve independent validation. No Lab control starts a final study.
