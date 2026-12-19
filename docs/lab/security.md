# Lab security boundaries

## Software updates

Both Mac channels require native confirmation, a pinned key, signed metadata
and Tauri verification of the versioned package. The [Developer ID updater](updates.md#trust-and-data-boundaries)
also requires matching Apple team identities. The [private channel](private-updates.md)
trusts its own reviewed publisher, the local compiler and cached dependencies.
It compiles the signed sources offline, signs only its own new output and
requests normal Launch Services assessment. A local signature does not
establish publisher identity. No branch, PR, test plan, agent or renderer
can supply a Mac update. A compromised signer or local toolchain can affect
all data available to the user. Keep release review and key custody separate.

**Update Everything** binds one native confirmation to a short-lived Mac
selection and the authenticated Windows offer. A Windows trial needs matching
health proofs. A Mac restart needs a fresh idle check. The update receipt
under the application data directory contains version, phase, optional
device name, Agent version and SHA, and a random launch identifier. It
cannot replay consent. Dismiss it after checking both versions.

The [Windows supervisor](windows-agent-updates.md) trusts a different pinned
Ed25519 key, an immutable stable GitHub release and the account's existing
approval. The authenticated Mac can approve a specific pending manifest ID
after a native confirmation. A stolen bearer could also approve an offered
release. Revoke compromised pairings immediately. No request selects a
source, signing key, destination, installer command or Windows runtime.
The public index and asset requests expose the PC's IP and client name to
GitHub. They carry no pairing information. Discovery and approval are
independent of the Development view.

Signed agent code is trusted code running as the same dedicated standard
user. The process boundary and Job Objects control lifecycle and resources.
They do not sandbox a hostile release or protect against a compromised
signer or local account. Protect the controller, dependencies, slots,
anti-replay database, clock and account with the same care as the journal.
Freeze distribution and stop the supervisor if any trust anchor is suspect.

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

The main Lab window can initiate discovery through two fixed-purpose native
commands. Opening Development makes no GitHub request. Choosing **Load
from GitHub** contacts the public GitHub REST API. The public client is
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
  diagnostic before qualification or Landscape. The [supervisor](../../services/lab-agent/lab_agent/supervisor.py)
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
