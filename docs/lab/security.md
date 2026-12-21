# Lab security boundaries

## Opt-in development builds

The approval boundary is the owner's native confirmation of the current
`markl2006/VIOLETT-` main SHA. Review the source and locked dependencies
first. GitHub branch membership alone gives no assurance about reviews or CI.
Builds execute code with the user's permissions. Use private development
accounts without access to production PRIME data or deployment credentials.

Starting the Windows manager gives the existing paired credential permission
to request a build of the current GitHub main commit. The Windows service
independently checks the exact SHA. Anyone with the paired identity and
bearer can also request this operation directly. Keep Tailscale Serve
private, restrict access to the paired device, and stop the manager when
unused. The manual Agent leaves these routes disabled.

The native client chooses the fixed repository and main SHA. Each host
checks a clean checkout and the compatibility contract before executing
project or dependency installers. Git redirects and inherited signing,
proxy and Python overrides are excluded from the managed build commands.
Local receipts detect unexpected replacement or interrupted writes. An
attacker with write access to the same account could change both a file
and its receipt. Locked dependencies still execute third-party scripts.
Review changes to lockfiles, build scripts and controllers as executable
code. Trust in GitHub, HTTPS, local developer tools and their caches remains
necessary. Avoid sharing this account with production workloads.

## Local report reader

The macOS account owner controls Lab and chooses a qualification JSON in a native
file dialog. Use synthetic benchmark data only. The file can contain model output.
Treat all imported content as untrusted text. Render it without HTML, scripts, remote
resources, links or command interpretation. Constrain input size and shape before
archiving. Keep only known report fields. Never reconstruct prompts, private reasoning,
retrieved records or answer keys from the current checkout.

Keep the archive in the user's Lab application data directory, separate from PRIME.
The webview has no general filesystem, shell, SQL or network API. Import is local and
does not authenticate the origin or truth of a report. Protect the macOS account and
its backups as you would the original reports.

## Public GitHub metadata

Loading the Development card, requesting a refresh or finishing an update
reads the current `main` SHA through the fixed `github_main` command. The
read-only `development_checkout` command checks local Git history at the
build's source directory when it still exists. Neither command accepts
arguments or sets a deployment target. In Advanced,
**Load from GitHub** and selecting a revision use the repository and revision
commands. All three read the public GitHub REST API. The public client is
separate from private pairing. It uses only GET with a fixed origin and repo,
without authentication, cookies, environment proxies, redirects or retries.
It projects bounded display fields and discards URLs, PR bodies, patches and
check output. GitHub still sees the public requests and their source IP.
Metadata is untrusted and gives no local checkout or code-review assurance.

The webview may display a plan after review of the candidate and baseline.
This review controls local presentation only. There is no execution endpoint
for this plan. Never route it into the paired run protocol.

## Paired operation

- Trust the signed-in Mac user, the dedicated non-elevated Windows login, the
  Windows host, its administrator, installed Tailscale clients, local Git and
  Python environment, NVIDIA driver and loopback Ollama. The agent has no
  isolation against a malicious local user that can alter those components.
  Keep production PRIME accounts, models with private prompts, credentials and
  automation privileges out of this account. Use private NTFS storage and protect
  device backups. A clean checkout check cannot attest dependencies or defend
  against a concurrent local attacker.
- Use only [private HTTPS Serve](https://tailscale.com/kb/1312/serve) on the
  workstation, with tailnet access restricted to the approved Mac. No Funnel or
  public ingress. Tailscale terminates TLS and proxies to Windows loopback.
  The origin refuses browser Origin headers and requires an identity header from
  Serve. This is a deployment check. A local process could forge the header.
  The application still authenticates every request after pairing. A malicious
  program controlling the loopback port could impersonate the service, so use a
  trusted PC and disable forwarding when retiring it.
- The operator selects the expected device name and enters a code generated on
  that PC. One 48-bit random code expires after five minutes, five attempts or one
  success. A fresh 256-bit bearer is returned once over HTTPS. Windows keeps only
  its SHA-256 verifier and a random owner ID. Keychain stores the credential,
  full DNS name and stable Tailscale node ID. The code briefly passes through
  the pairing form. The long-lived credential stays in Rust. A stolen bearer
  grants that owner's access until revoked. **Forget** clears the Mac copy only.
  Revoke on Windows, then pair again. A fresh owner has no access to earlier
  Windows artifacts. Already archived Mac copies remain readable.
- The client only selects discovered Windows nodes in the Tailscale IPv4 range.
  It matches both saved identity fields, pins the current destination address
  per request and requires a trusted HTTPS certificate for that device name.
  There are no redirects, environment proxies or fallback addresses. Node
  replacement or rename requires explicit pairing. The renderer can request a
  predefined operation but has no shell, SQL, network or arbitrary path API.
- The [agent](../../services/lab-agent/lab_agent/agent.py) checks closed settings,
  owner, one concurrent run, model approval and a prior successful matching
  diagnostic before qualification or Landscape. The [benchmark worker supervisor](../../services/lab-agent/lab_agent/supervisor.py)
  verifies a clean checkout against the approved SHA before and after execution.
  An isolated Python worker joins a Windows Job Object before benchmark imports.
  Limits cover 32 processes, 4 GiB committed job memory and 15 minutes for
  diagnostics, 30 minutes for compatibility, 90 minutes for either standardized
  smoke preset or four hours for qualification.
  A cancellation closes the job. The separate Ollama service and GPU allocation
  are outside that job. The UI never treats cancellation as proof of GPU release.
- Only reviewed synthetic fixtures and pinned public smoke samples run. Private reasoning, raw provider frames,
  reviewer keys, production stores, Windows logs and exception messages stay out
  of the protocol. See [telemetry](telemetry.md) for disclosure limits. Treat
  approved visible model text as untrusted. Use the packaged build for pairing.
  Local code changes and a development server are part of the trust boundary.

## Archive and input limits

- The native picker returns a single selection to Rust. The renderer cannot submit
  paths. The reader uses a bounded read of a regular file, rejects final symlinks
  and accepts UTF-8 with or without a BOM. The limit is 8 MiB.
- The [import schema](../../apps/lab/src-tauri/src/report.rs) projects known fields
  before storage or IPC. It validates trial bounds, unique observations, counters,
  visible review text, aggregate score counts and successful-turn medians. Unknown
  trace fields are discarded. Arbitrary prose can still contain sensitive information.
  Import only your own approved reports.
- The [archive](../../apps/lab/src-tauri/src/archive.rs) stores version 1 JSON in
  `~/Library/Application Support/com.violett.lab/history.sqlite3` with a private
  directory (0700) and database (0600). IDs are SHA-256 of the normalized JSON.
  The hash detects changes relative to the ID. It does not establish who ran a test.
  There is no application-level encryption or account separation within one macOS
  login. Removing a report leaves the original file and any backups untouched.
- The development server is loopback-only. Use the packaged build with private data.
  Remote archives are version 2 in the same private database. The Mac checks
  sequence, size, event shape, restricted fields and version before accepting
  remote evidence. The remote artifact includes timeline and report. Editing
  local notes does not change the content hash. Hashes detect accidental changes,
  not a malicious local writer.
- The agent stores a private Windows journal and sanitized results. They are
  retained until local cleanup. Monitor free disk space. A stopped run can leave
  temporary synthetic files behind. Local removal does not delete Windows data.
  Export creates a new private JSON file without overwriting existing files.
  Only qualification report JSON is importable. Exported JSON does not carry
  authenticated provenance back into the reader.
