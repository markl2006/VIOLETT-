# Lab security boundaries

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

## Future remote execution gate

Pair only over the private tailnet using authenticated encrypted transport with
OS-protected credentials and explicit revocation. No public listeners or Funnel.
Use a dedicated least-privilege Windows identity without production secrets or PRIME
data access. Allowlist actions and validate parameters, immutable revisions and
resource budgets on the agent. Isolate untrusted checkouts. Do not give candidate
code deployment permissions, production credentials or the ability to install models.
Cancel bounded work safely. Authorize every run, event and artifact by owner and
redact at the producer before persistence or streaming. Keep held-out keys separate.
Testing, updating a reviewed checkout and deployment are distinct decisions.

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
  No pairing secrets or production credentials are required in this phase.
