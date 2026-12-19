# VIOLETT Lab manual build and cleanup report

**19 December 2026** · [Original merge](https://github.com/markl2006/VIOLETT-/pull/18) · [Removal merged in #19](https://github.com/markl2006/VIOLETT-/pull/19) · [Manual build verification](https://github.com/markl2006/VIOLETT-/commit/782629ce0ede92a14fea928eed7fada64d2b2d1e)

The Mac app and Windows Test Agent now run from a reviewed local checkout.
Use the [Mac instructions](../lab/setup-macos.md), [Windows instructions](../lab/setup-windows.md)
and [developer tests](../lab/testing.md). Existing users should start with
[Mac data preservation](../lab/setup-macos.md#existing-installations) and
[existing Windows pairings](../lab/setup-windows.md#existing-pairings).
Only follow installation steps when ready to change a machine.

## What changed

The audit traced `codex/lab-signed-updates` (`8c00f94`) through
`codex/lab-private-updates` (`0aaec40`) to the merge on `main` (`d07128c`).
Comparing that tree with [pre-updater Phase D](https://github.com/markl2006/VIOLETT-/commit/e730804e2c5a3b63eb1762dadcffa3047e78fc49)
identified 54 new files. [PR #19](https://github.com/markl2006/VIOLETT-/pull/19)
removed exactly those files and kept every Phase D file. The follow-up
started from the merged tree at `9ddaeb1`. No branch was reverted or deleted.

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

The follow-up removed the private builder's unused Cargo feature alias.
Tauri still embeds the frontend in the local app. Lab now waits for the saved
pairing check before it displays **Not paired** or starts device discovery.
The manual setup guides cover switching launchers and stop multi-step build
or approval commands when a check fails.

The app keeps version 0.5.0, identifier `com.violett.lab`, the same archive implementation
and Keychain service `com.violett.lab.agent.v1`. The Agent keeps the Lab v1 protocol,
private Tailscale Serve mapping, owner, model approval format and journal schema.
The dashboard, live inspector, experiments, history, comparisons, Development, Intelligence
Landscape and Phase D benchmark data remain. No changes were made to benchmark sources,
PRIME, GENESIS, Ollama or GPU telemetry code. No replacement updater was introduced.

## Evidence and limits

| Local check | Result |
| --- | --- |
| Python 3.11 discovery on macOS | 426 passed. The two Windows-only worker tests require Windows CI. |
| React and TypeScript | 81 tests in nine files passed, including delayed pairing lookup. Type checking and Vite build passed. |
| Rust | 30 passed including the Python loopback contract, archive reopen, annotations, comparison fixtures and the public GitHub metadata check. Formatting, locked checks and Clippy with warnings denied passed. |
| Local macOS build | Built the arm64 app from `782629c` with the documented unsigned command. Verified Info.plist, executable, embedded assets, Tauri's own custom protocol, the original Keychain identifier and retained commands. |
| Phase D | The catalog matched the checked-in fixture. Each scripted smoke preset produced 91 events and eight rows with the expected manifest. The synthetic longitudinal run completed. |
| Windows Agent protocol | Used a disposable journal from each of `e730804` and `d07128c`. Both reopened with the original client token and owner. Each retained all five runs, 907 ordered events and results. Missing authentication and missing Serve identity were rejected. Retired routes returned 404. |

**Existing Windows installations.** The ordinary v1 Agent remains compatible.
In a separate test the obsolete managed launcher reported a healthy connection
but declined a new run because it expected an extra handshake. Starting the
manual Agent with the same journal let the existing client complete a diagnostic.
See [switching launchers](../lab/setup-windows.md#existing-pairings). Keep the
same Windows profile and Serve route. Use `serve` for an existing pairing.
A new checkout SHA requires local approval with the original model tag and
digest, then a fresh diagnostic before qualification or Landscape.

The checks used disposable data. They did not open the user's real archive,
Keychain, Windows journal or signing folders. No installed app, running Agent,
live Tailscale session or model was changed. Confirm live history, Keychain
access, the paired PC and GPU on the [physical machines](../lab/testing.md#real-mac-and-rtx-5080-acceptance)
when ready to change installations. Intel runtime testing remains separate.
The [earlier audit](https://github.com/markl2006/VIOLETT-/blob/581d2cffe70238b948a3b9767c76d75e79705801/docs/development/LAB_CLEANUP.md)
records the previous universal build check.

## GitHub administrator checklist

The post-merge check found **one unexpired updater artifact**. No settings,
releases, runs, deployments, tags or artifacts were changed. The table below
lists former workflow inputs by name. Secret values were never requested.

1. **Actions.** [Workflows on main](https://github.com/markl2006/VIOLETT-/tree/main/.github/workflows)
   and the Actions listing contain only **VIOLETT Lab** and **PRIME**. Leave
   both enabled. The three files below are already gone. Historical runs
   can remain visible. There is no publishing workflow left to disable.
   - **VIOLETT Lab signed Mac release** (`lab-release.yml`)
   - **VIOLETT Lab private Mac source release** (`lab-private-release.yml`)
   - **VIOLETT Windows Lab Agent release** (`lab-agent-release.yml`)
2. **Artifact.** In [run 50537722496](https://github.com/markl2006/VIOLETT-/actions/runs/50537722496),
   open **Summary → Artifacts**. Let `private-frontend` (ID `17329148055`)
   expire on **20 December 2026 at 20:46 UTC**, or click the trash icon
   beside just that item. Skip this step if it is gone. The build succeeded,
   signing failed and verification and publication were skipped. Deployment
   `8693596935` is inactive. No other publisher ran. No `unsigned-lab`,
   `signed-lab`, `signed-private-source` or `signed-windows-agent` artifacts
   were listed. Keep the Windows test logs and unrelated artifacts.
   [GitHub artifact controls](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/remove-workflow-artifacts)
3. **Releases and tags.** The connected repository listing returned no releases
   or drafts. The only Git tag was `v1.0-legacy`. Keep it. In
   [Releases](https://github.com/markl2006/VIOLETT-/releases), check for a **Draft** matching a tag
   and asset family below. For a confirmed abandoned draft only, use the
   trash icon and **Delete this release**. Keep published releases intact.
   [GitHub release controls](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
   - `lab-v*` · `VIOLETT-Lab.app.tar.gz`, `lab-macos.json` and their `.sig` files
   - `lab-private-v*` · `VIOLETT-Lab-source.tar.gz`, `lab-private.json` and their `.sig` files
   - `lab-agent-v*` · `agent.bundle`, `lab-agent.json`, `lab-agent.json.sig`
4. **Environments.** GitHub’s API listed zero environments and returned 404
   for all three names below. In [Settings → Environments](https://github.com/markl2006/VIOLETT-/settings/environments),
   skip missing entries. If one reappears, verify that it belongs only to
   Lab publishing and no job is waiting. The old environments used approval
   and deployment restrictions for `main`. For a dedicated obsolete environment,
   click its trash icon and **I understand, delete this environment**. This
   removes its secrets and protection rules. Preserve shared environments.
   [GitHub environment controls](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
5. **Secrets and variables.** Under **Settings → Secrets and variables → Actions**,
   check [Secrets](https://github.com/markl2006/VIOLETT-/settings/secrets/actions) and
   [Variables](https://github.com/markl2006/VIOLETT-/settings/variables/actions) for repository-level
   copies. These were not inspected. Check any retained environment's lists
   too. Compare names only. Use the trash icon and confirm deletion only for
   a confirmed publisher-only entry. Keep shared Apple identities and unrelated
   credentials. Do not reveal, edit or copy any secret contents.
   [GitHub Actions secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)
6. **Branch and tag rules.** The repository listed no rulesets. In
   [Settings → Rules → Rulesets](https://github.com/markl2006/VIOLETT-/settings/rules) inspect both
   branch and tag targets for the three patterns above or checks dedicated
   to the retired publishers. For an exclusively obsolete ruleset, open its
   name and choose **… → Delete ruleset**. Check
   [Settings → Branches](https://github.com/markl2006/VIOLETT-/settings/branches) for classic branch
   rules. Preserve general `main` protections, shared rules, reviews, unrelated
   checks and repository-wide policies. A publisher environment's deployment
   restriction on `main` is separate from branch protection.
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
