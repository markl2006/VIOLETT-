# VIOLETT Lab manual build and cleanup report

**19 December 2026** · [Original main](https://github.com/markl2006/VIOLETT-/commit/d07128c5e65d281bc44ef0d987bf5f2c7666da98) · [Cleanup implementation](https://github.com/markl2006/VIOLETT-/commit/8bfe8cad092e92f5455b6bf0dd8045adb79cfd26)

The Mac app and Windows Test Agent now run from a reviewed local checkout.
Use the [Mac instructions](../lab/setup-macos.md), [Windows instructions](../lab/setup-windows.md)
and [developer tests](../lab/testing.md). Existing users should start with
[Mac data preservation](../lab/setup-macos.md#existing-installations) and
[existing Windows pairings](../lab/setup-windows.md#existing-pairings).
Only follow installation steps when ready to change a machine.

## What changed

The cleanup uses the merged main tree as its starting point. A file-level
comparison with [pre-updater Phase D](https://github.com/markl2006/VIOLETT-/commit/e730804e2c5a3b63eb1762dadcffa3047e78fc49)
confirmed that the cleanup deleted no file from that earlier tree. The implementation
removed 54 files introduced for release distribution.

- Removed the Mac updater plugin and its dependencies, permissions, native commands,
  signing and verification helpers, package staging, source builder, restart and recovery code.
- Removed the independent Windows update service, managed launch mode, release
  manifest, key pins, update routes, approval handshake, staged slots and rollback.
- Removed update navigation, offers, confirmation dialogs, notifications, polling,
  progress state, restart coordination and associated styles, fixtures and tests.
- Removed all three publishing workflows, release scripts, notes, signing and release
  guides. Lab CI still tests the desktop app and Agent. The Windows job checks the
  manual PowerShell examples without executing them. PRIME CI is unchanged.
- Retained the original benchmark [worker supervisor](../../services/lab-agent/lab_agent/supervisor.py)
  for approved checkout checks, Windows Job limits, deadlines and cancellation.
  The bounded Tailscale lookup and stale-connection and double-submit protections remain.

The app keeps version 0.5.0, identifier `com.violett.lab`, the same archive implementation
and Keychain service `com.violett.lab.agent.v1`. The Agent keeps the Lab v1 protocol,
private Tailscale Serve mapping, owner, model approval format and journal schema.
The dashboard, live inspector, experiments, history, comparisons, Development, Intelligence
Landscape and Phase D benchmark data remain. No changes were made to benchmark sources,
PRIME, GENESIS, Ollama or GPU telemetry code. No replacement updater was introduced.

## Evidence and limits

| Local check | Result |
| --- | --- |
| Python discovery | 426 passed, two Windows-only skips |
| React and TypeScript | 80 tests in nine files passed, type check and Vite build passed |
| Rust | 30 passed including the Python loopback contract and public GitHub metadata smoke test. Formatting, locked checks and Clippy passed. |
| Mac bundles | Built local arm64 and universal arm64/x86_64 apps without distribution signing. The documented build rejected a mismatched revision and built the reviewed checkout. Checked Info.plist and both universal slices for the original Keychain identifier, retained commands and absence of update commands. |
| Data and authentication | A disposable journal created by the prior manual Agent reopened with the same client token, results and ordered events on the cleaned Agent. Unauthenticated health failed and retired routes returned 404. Archive tests reopened stored results, comparisons and annotations. |

These checks did not open the user's real archive, Keychain or Windows journal.
No installed app, running Agent, live Tailscale session, model, or signing directory
was changed. After an approved manual build, verify the same account, prior history,
private connection and approved model. A new Windows checkout SHA requires fresh
local checkout approval with the original model tag and digest. Start with `serve`
on a paired machine. Re-pairing creates a different owner. Run a fresh diagnostic
before qualification or Landscape on the new revision. Physical acceptance on the
paired machines and Intel runtime testing remain separate.

## GitHub administrator checklist

Snapshot taken before merge. No GitHub settings, secrets, releases, deployments,
runs, artifacts, tags or rules were deleted. The names below come from the
removed workflow definitions. No secret values were queried.

1. **Workflows.** Until this PR reaches the default branch, go to
   [Actions](https://github.com/markl2006/VIOLETT-/actions), select each of the
   following three workflows, then **… → Disable workflow** if still active.
   This stops manual dispatch while the old files remain on main. Leave
   **VIOLETT Lab** and **PRIME** enabled. After review and merge, confirm only
   the three publishing files disappeared from `.github/workflows`.
   [GitHub workflow controls](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)
   - **VIOLETT Lab signed Mac release** (`lab-release.yml`)
   - **VIOLETT Lab private Mac source release** (`lab-private-release.yml`)
   - **VIOLETT Windows Lab Agent release** (`lab-agent-release.yml`)
2. **Artifacts.** Of 46 artifacts listed, one matched an updater workflow.
   [Run 50537722496](https://github.com/markl2006/VIOLETT-/actions/runs/50537722496)
   built `private-frontend` (artifact `17329148055`), failed in signing and skipped
   verification and publication. Let it expire on 20 December 2026 at 20:46 UTC,
   or use **Summary → Artifacts → trash icon** next to that item only.
   The associated environment deployment record `8693596935` was inactive.
   The other two release workflows had zero runs. Leave Windows test logs and
   general CI artifacts alone. If additional runs appear, check only these release
   workflows for `unsigned-lab`, `signed-lab`, `private-frontend`,
   `signed-private-source` or `signed-windows-agent`.
   [GitHub artifact removal](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/remove-workflow-artifacts)
3. **Releases.** The connected repository listing returned zero releases or
   drafts. No matching Git tags were found. With write access, double-check
   [Releases](https://github.com/markl2006/VIOLETT-/releases) for a **Draft**
   tied to these workflows. Only for a confirmed abandoned draft, use its
   trash icon and **Delete this release**. Leave all published releases and
   unrelated tags intact. [GitHub release controls](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
4. **Environments.** The GitHub environment list was empty and each name in
   the table below returned 404. In [Settings → Environments](https://github.com/markl2006/VIOLETT-/settings/environments)
   skip missing entries. If one remains, confirm it is exclusive to Lab publishing
   and no jobs are waiting. Use the trash icon beside that environment and
   **I understand, delete this environment**. This removes its protections
   and secrets. Keep any shared environment and its protections.
   [GitHub environment deletion](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
5. **Credentials.** Check **Settings → Secrets and variables → Actions**,
   both **Secrets** and **Variables**, for repository-level duplicates. In
   retained environments check the corresponding environment lists. Match by
   name and workflow ownership only. Delete individual entries only if exclusively
   used by the retired publisher. Keep shared Apple identities and unrelated
   credentials. Never reveal, edit or copy secret contents for this check.
6. **Rules.** GitHub listed no rulesets and reported `main` unprotected.
   Check [Settings → Rules → Rulesets](https://github.com/markl2006/VIOLETT-/settings/rules)
   for rules targeting only `lab-v*`, `lab-private-v*`, `lab-agent-v*` or obsolete
   publishing checks. Open a confirmed release-only ruleset and select
   **… → Delete ruleset**. For a shared rule, preserve the rule and remove
   only a demonstrably obsolete required check. Check **Settings → Branches**
   for classic protections as well. Keep general main protection, review
   requirements, CI checks and repository-wide release policies intact.
   [GitHub ruleset controls](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/managing-rulesets-for-a-repository)

| Former environment | Variable names | Secret names |
| --- | --- | --- |
| `lab-private-release` | `LAB_PRIVATE_UPDATER_PUBLIC_KEY` | `LAB_PRIVATE_SIGNING_KEY`, `LAB_PRIVATE_SIGNING_PASSWORD` |
| `lab-agent-release` | `LAB_AGENT_PUBLIC_KEY` | `LAB_AGENT_SIGNING_KEY`, `LAB_AGENT_SIGNING_PASSWORD` |
| `lab-macos-release` | `LAB_UPDATER_PUBLIC_KEY`, `APPLE_TEAM_ID` | `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` |

## Retiring local signing folders

The manual build and manual Agent have no dependency on these locations.
Historical branches may still refer to them. Retire the publishers first.
Confirm privately that no other application needs these keys, certificate
backups or identities. Leave any shared or uncertain directory in place.

- `~/violett-private-mac-signing/`
- `~/violett-agent-signing/`
- `~/.config/violett-lab-signing/`

On the Mac, use Finder **Go → Go to Folder** (⇧⌘G) to open the **parent**
(`~` for the first two and `~/.config` for the third). Select just the named
folder, check its location and choose **File → Move to Trash**. Do not open
files or use a wildcard. After verifying the manual builds and deciding
permanent removal is appropriate, Control-click just those folders in Trash
and choose **Delete Immediately** for each. This does not remove independent
backups or revoke shared certificates. Leave the Lab Keychain item, application
support, Windows approval and journal, and all project checkouts intact.
[Apple Finder guidance](https://support.apple.com/guide/mac-help/delete-files-and-folders-on-mac-mchlp1093/mac)
