# Publish a signed Windows Lab Agent

The [release workflow](../../.github/workflows/lab-agent-release.yml) creates a
public, stable update for the Windows supervisor. Publication grants no authority
to update a PC. Installation requires the supervisor's own verification and
approval path. The [Mac channel](updates.md) retains the repository's Latest
release. Agent tags use `lab-agent-vX.Y.Z` and both GitHub release requests set
`make_latest` to `"false"`.

An empty [public key](../../services/lab-supervisor/public-key.hex) disables
release signing and update verification. Keep the existing installation until
the trust setup and end-to-end Windows acceptance are complete.

## Establish trust once

1. Use a dedicated, trusted signing account with OpenSSL 3 and Python 3.11 or
   later. Keep the encrypted Windows signing key and its password in separate
   protected backups. Use a distinct key for this product. Keep all private
   material outside the repository, PC installation, chat and logs.
2. In a private POSIX terminal, run this block once. Set a strong single-line
   password when prompted. The new directory must be absent. Only the public
   value and its fingerprint are printed.

```sh
(
  set -eu
  umask 077
  mkdir "$HOME/violett-agent-signing"
  cd "$HOME/violett-agent-signing"
  openssl genpkey -algorithm ED25519 -aes-256-cbc -out agent.pem
  openssl pkey -in agent.pem -pubout -outform DER -out agent-public.der
  python3 -I - <<'PY'
from hashlib import sha256
from pathlib import Path

der = Path("agent-public.der").read_bytes()
if len(der) != 44 or not der.startswith(bytes.fromhex("302a300506032b6570032100")):
    raise SystemExit("Unexpected public key format")
raw = der[-32:]
Path("public-key.hex").write_text(raw.hex() + "\n", encoding="ascii")
print("Public key", raw.hex())
print("Signer SHA-256", sha256(raw).hexdigest())
PY
)
```

3. Independently compare the SHA-256 of the 32 raw public bytes through an
   authenticated channel. Review the 64 lowercase hex digits in
   `services/lab-supervisor/public-key.hex` before committing. Pin that same
   public value in the separately provisioned Windows supervisor. A release
   cannot change that trust anchor. If compromise is suspected, suspend
   releases, revoke signing access and provision a reviewed replacement
   anchor locally before resuming.
4. On GitHub, protect `main` and require review for releases, workflows and
   dependencies. Enable [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)
   before dispatch. Verify the setting as an administrator. The
   [settings endpoint](https://docs.github.com/en/rest/repos/repos#check-if-immutable-releases-are-enabled-for-a-repository)
   requires admin read access. The workflow deliberately uses lower privileges
   and checks the published release's `immutable` flag afterward. The Windows
   supervisor rejects a mutable release. The repository index and release
   downloads must be publicly readable without credentials.
5. Configure the `lab-agent-release` GitHub environment with selected deployment
   branches limited to the single branch `main`, no tags, required reviewers,
   self-review prevention and administrator bypass disabled. The signing job
   checks the environment rules and an independent [run approval](https://docs.github.com/en/rest/actions/workflow-runs#get-the-review-history-for-a-workflow-run).
   Put these values only in this environment.

| Kind | Name | Contents |
| --- | --- | --- |
| Variable | `LAB_AGENT_PUBLIC_KEY` | The same 64 lowercase hex digits without a trailing newline |
| Secret | `LAB_AGENT_SIGNING_KEY` | The complete encrypted PKCS#8 PEM from `agent.pem`, including its header and footer |
| Secret | `LAB_AGENT_SIGNING_PASSWORD` | The password for that PEM |

## Review and publish

1. Review [release.json](../../services/lab-agent/release.json) for the new
   stable version, minimum Mac version `0.4.0` and nonempty, printable notes up
   to 2,048 UTF-8 bytes. LF line breaks are allowed. Each numeric version
   component has one to five digits and no leading zeros. Use a higher version
   than all earlier stable agent releases. Review the exact source, dependencies,
   CI results and **all history reachable from that commit** for public distribution.
   A [Git bundle](https://git-scm.com/docs/git-bundle) includes prior revisions
   and deleted files. Stop if distribution of any reachable content is unsuitable.
2. Once the approved commit is the tip of protected `main`, choose **Actions →
   VIOLETT Windows Lab Agent release → Run workflow**, select `main`, and enter
   its reviewed full lowercase SHA as `approved_sha`. An independent reviewer
   should verify that same SHA, environment rules, pinned key, immutable-release
   setting and version before approving the signing job. Reruns are refused.
3. The [helper](../../scripts/lab_agent_release.py) reads the release inputs and
   dependency hashes from committed Git blobs. It produces exactly these assets.

| Asset | Contents |
| --- | --- |
| `agent.bundle` | Git bundle v2, sole ref `HEAD` at the reviewed commit, full history without prerequisites, at most 128 MiB |
| `lab-agent.json` | Signed UTF-8 metadata for Windows x86-64, Python 3.11, protocol, journal, supervisor and schema v1. Includes release notes, versions, commit, archive size and SHA-256, SHA-256 of the root `uv.lock` and `pyproject.toml`, issue and expiry times in Unix seconds |
| `lab-agent.json.sig` | Raw 64-byte Ed25519 signature over the exact JSON bytes using [OpenSSL pkeyutl](https://docs.openssl.org/3.0/man1/openssl-pkeyutl/) with `-rawin` |

4. The workflow tests the bundle in an empty repository and verifies the
   signature before upload. A fresh publish job repeats validation against
   the reviewed SHA and key. Only this job has repository write access. It
   reserves a new tag, creates a new draft and checks all three uploaded
   sizes and digests plus the tag and current main SHA before publishing.
   No bundled code runs during this process.
5. Inspect the published tag, target SHA, immutable status and three assets,
   and confirm that the Mac feed still points to the intended Mac release.
   The offer expires 30 days after signing. To offer the agent again after
   expiry, review and sign a new version. Expiry alone leaves already
   installed code in place.

A failed upload can leave a reserved tag or unpublished draft. A final check
can fail after publication. Inspect GitHub before acting. Preserve evidence,
resolve the cause and use a new reviewed version. The workflow never overwrites
assets, moves tags or publishes an existing draft.

## Offline release tests

From the reviewed repository root run

```sh
python3 -B -m unittest discover -s tests -p 'test_lab_agent_release.py' -v
```

The tests use a fake GitHub API, disposable Git history and a temporary
in-memory signing identity. Signature and bundle tests require POSIX Git and
OpenSSL 3. The policy checks also run on Windows. A successful test run says
nothing about GitHub environment configuration or physical PC acceptance.
