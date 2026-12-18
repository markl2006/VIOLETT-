# Windows compatibility and offline qualification

Use Python 3.11, uv and a private checkout on a local NTFS drive. Run from ordinary PowerShell at the checkout root. The first sync may need network access to fetch the locked Python dependencies.

```powershell
uv sync --frozen --python 3.11
if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
uv run --offline --frozen --python 3.11 python scripts/windows_tests.py
if ($LASTEXITCODE -ne 0) { throw 'Inspect the full unittest log and JSON summary' }
```

The [launcher](../scripts/windows_tests.py) runs `python -m unittest discover -s tests -v` with the selected interpreter. It prints the output and writes combined UTF-8 stdout and stderr to `runtime/windows-tests/<UTC-run-id>/unittest.log`. The adjacent `summary.json` includes interpreter, platform, time, counts, outcome and exit codes. A crash, empty discovery or missing success summary fails the run. Logs can contain machine paths. Keep local results private and out of Git.

## What broke on the PC

The original 3.11 run against PR 8 reported 295 results in 68.745 seconds, with 93 errors, 56 failures and six skips. The benchmark module failed on import, so one loader error replaced its five tests. That explains the difference from 299 previously discovered tests.

| Cause | Errors | Failures | Evidence and correction |
| --- | ---: | ---: | --- |
| POSIX-only vault open | 69 | 0 | Accessing `os.O_DIRECTORY` failed before reading any notes. `O_NOFOLLOW` and descriptor-relative APIs also need a native equivalent. |
| Effects of that fault | 17 | 56 | Nine timeouts, four tool errors, three missing-list-element errors and one terminal task resume error. The same injected fault reproduced every failed assertion. |
| Unprivileged link creation | 3 | 0 | WinError 1314 interrupted security fixtures. Real junctions and file aliases now exercise them with ordinary privileges. |
| Evaluation digest | 3 | 0 | Reproducing a CRLF checkout changed the pinned label digest. Only a uniform CRLF conversion is reversed before verifying the original SHA-256. |
| Unix benchmark import | 1 | 0 | The unconditional `resource` import stopped discovery. Process memory is now measured through the host API. |

In a disposable copy of `4893449`, making the vault's directory flag unavailable in both the parent and spawned Python processes reproduced **142 of the 149** unsuccessful outcomes. The targeted working-vault control passed 116 tests. This isolates the common fault independently of the Windows rerun.

A retrieval failure can end a turn before the provider or tool signals readiness. A cancellation test then waits for an event that never occurs. The child used to simulate a crash during approval had already reached `failed`, so recovery correctly rejected the resume. Other helpers failed before recording the expected receipts. The fix leaves terminal states, cancellation, revocation, approval matching, time budgets and replay rules intact. The original crash, ownership, stale-source and tool assertions remain in full discovery.

## Filesystem boundary

- [Windows vault reads](../src/violett/prime/windows_vault.py) start at a configured fixed drive. The host opens each single component relative to its live parent with [NtCreateFile](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/nf-ntifs-ntcreatefile) and `FILE_OPEN_REPARSE_POINT`. It rejects all reparse tags, streams, traversal, malformed names and non-disk objects. UNC, device and drive-relative roots are outside this profile.
- The adapter compares [volume and file IDs](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info) to detect aliased or nested accounts. It rechecks the account and existing `vault/Prime` directories before each enumeration. Reinitialize the adapter after an authorized replacement of those directories. Note edits do not require a restart.
- Parent handles stay live without delete sharing. [Directory entries](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_names_information) supply candidate names only. Opened handles determine type, link count and byte bounds. A single-link Markdown file must be at most 64 KiB. The reader denies writer and delete sharing, reads from the validated handle and checks length and metadata again. Access or sharing errors abort the read. Source checks reopen and hash bytes even when file size and timestamp are unchanged. [POSIX reads](../src/violett/prime/posix_vault.py) retain directory descriptors and no-follow opens.
- [Link fixtures](../tests/link_fixtures.py) create real directory junctions on Windows. A file symlink uses a real hard link fallback only for WinError 1314. Other setup errors fail. [Substitution tests](../tests/test_vault_handles.py) exercise swaps during enumeration, a pinned parent, ordinary directory replacement, forced privilege denial, reparse metadata, Unicode and paged enumeration. No elevated shell or Developer Mode is required.
- Private store setup, SQLite sidecars, locks, snapshots and experiment exports also reject redirects and linked files. The writable stores still require trusted host-owned parent directories, OS access controls and a quiescent restore. SQLite opens by pathname. The vault reader cannot protect against an administrator, an adversary able to rewrite both users' files directly, or a malicious filesystem. No claim is made for network drives, synchronized placeholders or production multi-user deployment.

## Evaluation and release evidence

The [evaluation fixture](../benchmarks/retrieval_fixture.py) retains its original digest and split membership. Mixed line endings, content and whitespace changes still fail. [Git attributes](../.gitattributes) pin LF for the corpus and fingerprinted code. Experiment recording fails on unreadable source directories. [Resource reporting](../benchmarks/resources.py) uses peak working set in MiB on Windows and peak RSS on Linux and macOS. An unavailable measurement is explicit. Neither counter measures GPU memory.

The [first native 3.11 rerun](https://github.com/markl2006/VIOLETT-/actions/runs/50215627764/job/154870536349) at `1e3363a` used CPython 3.11.9. It discovered 322 tests in 621.649 seconds. **317 passed, five skipped, zero failures and zero errors.** This included the previously failing cancellation and recovery paths. All 27 scripted conversation cases passed, with a process peak working set of 28.96 MiB. All 12 restart cycles and six traced cycles passed. Timings and memory reflect the hosted runner.

Subsequent tests add ordinary directory replacement, demo writes, incomplete source manifests and forced WinError 1314 coverage. The [PR checks and regression results](https://github.com/markl2006/VIOLETT-/pull/9) identify the final tested revision. The [workflow](../.github/workflows/prime.yml) runs full discovery on Windows 3.11 and 3.15 independently. Each job retains its summary and verbose log for seven days, including failed runs. It also runs the two offline demos, scripted conversation benchmark, lifecycle replay, 12 restart cycles and a six-cycle trace. Linux and macOS keep their complete suites and confined worker experiments.

The old experiment registry test skipped when symlink creation failed. It now exercises a real file alias on every run. The remaining five Windows exclusions require the macOS or Linux worker sandbox. They cover two autonomous demos, two sandbox tests and one real-worker family test. Windows still checks that unsupported investigations are denied. There is no native Windows sandbox and no permission to run generated code.

**Migration decision.** Keep CPython 3.11 as the qualification baseline. Test the [3.15 stable line](https://www.python.org/downloads/release/python-3153/) in parallel using the same frozen lock and unchanged acceptance criteria. Recheck on the target PC, including the installed driver and Ollama combination, before changing the baseline. A passing hosted run establishes offline software compatibility only. Follow the [post-merge PC update and first live diagnostic](windows-ollama.md) for the separate hardware decision. No CI job downloads model weights or changes Windows services.
