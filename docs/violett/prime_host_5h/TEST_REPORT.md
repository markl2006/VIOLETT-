# Prime commissioning test report

November 26, 2026 · Windows 11 Pro · NVIDIA GeForce RTX 5080

PASS means the named operation was executed and observed. A fixture may exercise real transport or inference with a synthetic prompt or utterance. Such results are identified below. A blocked test needs owner access, credentials, hardware, or an authorization step.

## Acceptance results

| Status | Scenario | Observed result |
| --- | --- | --- |
| PASS | Existing Prime baseline | The original FastAPI health and typed routes returned HTTP 200. The existing Qwen model ran one native local inference call on the RTX 5080 with the legacy service lifespan bypassed for Genesis isolation. [Baseline](BASELINE.md) |
| PASS | Installed independent Windows startup | Windows Task Scheduler started the new Prime-only server from the Prime-owned Python runtime. The live listener was exactly `127.0.0.1:8765`. Process, Qwen, GPU, memory, ASR, and TTS all reported ready. Manager, shortcut, and log files are installed. |
| PASS | Model single-instance lease | With the installed Windows host alive, a second standalone process attempted to acquire the Windows model lease. The lease rejected it before it could initialize a model. |
| PASS | Crash recovery of the application process | Forced termination of server PID 9664 returned exit `0xFFFFFFFF`. Supervisor PID 37948 stayed running and returned liveness with server PID 41288 about four seconds after the unexpected exit was logged. |
| PASS | Crash recovery of the Windows task supervisor | The first on-demand kill exposed that native Task Scheduler retries did not run. Added a one-minute Task Scheduler trigger with overlap prevention. A second forced supervisor kill removed its server via the Windows job object. Task Scheduler launched a new supervisor and server, returning liveness after 41.524 s and inference readiness after 45.348 s. |
| PASS | Graceful stop, manual start, and real browser reconnect | Manager Stop took PID 33724 down with exit 0 and removed the listener. Open Edge showed the host offline without clearing the visible reply. Manager Start launched PID 17192. The browser recovered and reload showed the same, single user prompt and assistant reply. |
| PASS | Host reinstall without data loss | The manager removed the new task. The primary conversation database hash, logs and runtime were retained. Running Install recreated the task and the Desktop shortcut, and the reinstalled host loaded the preserved four-message fixture, including the cancelled turn. |
| PASS | Private local data directory | With the host stopped, both new SQLite stores were moved to the owner's LocalAppData profile. Their SHA-256 hashes matched before and after the move. Windows ACL inspection found only the owner, Administrators, and System on the new storage. |
| PASS | Live stream and actual cancellation | The real installed API streamed 53 response deltas for a general-knowledge prompt. A second authenticated session cancelled an in-flight long answer, and the persisted status became `cancelled`. Replaying the original request ID gave the existing answer and kept two stored messages. A mismatched request ID replay returned 409. |
| PASS | Same-host multi-client isolation | Two separate authenticated HTTP sessions shared history. Concurrent RTX requests in separate chats produced separate persisted results with 35 and 29 deltas. Cross-origin enrollment returned 403 and unauthenticated history returned 401. |
| PASS | Responsive real browser UI | The final Edge run rendered a real prism answer over 55 updates and persisted a single user turn and assistant reply over reload. Viewports 1440 × 900 and 390 × 844 had no horizontal overflow. The waveform stayed beside VIOLETT. Edge reported the manifest installable with an incognito-context limitation. A separate Markdown fixture confirmed heading, emphasis, code, and table rendering and inert raw HTML. |
| PASS | Real local speech engines | Kokoro synthesized a 24 kHz mono WAV. The probe resampled the generated test utterance to 16 kHz and sent it into the same authenticated Windows Whisper endpoint used by the browser. Whisper recognized the expected phrase. This did not use a live human utterance. |
| PASS | Windows browser microphone permission and audio graph | Edge opened a live, unmuted hardware track from HyperX QuadCast 2. The permission probe stopped it without retaining a recording. Real Kokoro audio decoded and played into the Web Audio graph, measured waveform samples changed, and stop returned the waveform to idle. Audible output was not independently witnessed. |
| PASS | Browser voice round-trip with test audio | A labeled SAPI-generated WAV passed through the browser audio worklet to the actual Windows Whisper, Qwen and Kokoro engines. Edge automatically started the response in its Web Audio graph. This used generated speech rather than a live person speaking into the microphone. |
| INCONCLUSIVE | Windows acoustic speaker-to-microphone test | Windows Core Audio reported the default Realtek speakers and HyperX QuadCast 2 microphone active and unmuted. Windows WASAPI accepted a 1.741 s Kokoro utterance on the Realtek output and captured 2.270 s on the HyperX input, with no reported driver errors. Maximum waveform correlation was 0.019 with a microphone peak of 0.0019 on a 0–1 scale. The recording did not meet the match threshold, so no microphone data was sent to ASR or written to disk. This confirms endpoint access and playback submission. Physically audible playback and human speech remain owner acceptance checks. |
| PASS | TLS and session rules on real sockets | The local TLS test validated a trusted test certificate and hostname, private route rejection, seven-day secure cookies, short-lived one-use pairing, two devices, cross-origin rejection, revocation, and session persistence. Serve-style identity headers were set by the fixture on Windows loopback. |
| PASS | Real RTX Qwen and paired sessions behind local HTTPS | The full Prime app generated 38 Qwen deltas through a real HTTPS proxy with a temporary, client-trusted certificate. First delta 586 ms, total 1,416 ms. Separate Windows and HTTPS sessions saw the same ordered history. Revocation blocked the next HTTPS request with 401. |
| PASS | Existing memory and permission boundary through HTTPS | A paired TLS session saved a synthetic fact in the isolated Prime vault. A fresh Windows conversation recalled it. A draft preview produced no file. Missing authentication and a wrong Origin denied approval. The explicit authenticated approval wrote the exact approved content and one success audit entry in the isolated vault. |
| PASS | Tailscale installer readiness | Downloaded the official Windows x64 1.104.7 MSI. The computed SHA-256 matched the publisher's release checksum, and Windows reported a valid Authenticode signature for Tailscale Inc. The file is staged under the Prime owner's local profile. |
| BLOCKED | Real Tailscale Serve provisioning and Mac E2E | Tailscale CLI, service, adapter, and authenticated tailnet were unavailable on Windows. The current account did not have an elevated token, and no Mac client was accessible. No HTTPS tailnet URL exists yet. [Exact setup and Mac acceptance](CONNECT_MAC.md) |
| NOT RUN | Authorized Windows cold boot | No system reboot was performed. The configured task starts at owner sign-in. [Owner acceptance steps](HOST_SETUP_WINDOWS.md#cold-boot-and-sleep-acceptance) |
| NOT RUN | Paid provider or audible live-speech acceptance | Claude opt-in and paid voice backends were left idle. Actual owner-spoken browser text and audible output should be confirmed on Windows or Mac. |
| PASS | Focused source regression suite | The standalone Python interpreter reported 660 passed, one opt-in TLS check skipped, one redundant independent model-load test deselected, and one existing Torch deprecation warning. The suite covered the new gateway and persistence, original Iris/Prime behavior, continuity, archive, model variants and capability grounding. |

## Windows follow-up

| Status | Scenario | Observed result |
| --- | --- | --- |
| PASS | Real SSE disconnect and reattachment | Closed the client socket after five GPU deltas. The same request ID replayed 62 total deltas with one native model admission and one stored user turn. |
| PASS | Real process crash during generation and in-place retry | Terminated the verified Windows Prime child after four RTX deltas. In the final run, the same supervisor restored GPU readiness in 8.687 s. The earlier completed pair and all four delivered deltas survived. The interrupted reply retained 29 characters and was marked failed. Explicit attempt 2 kept the same message IDs and streamed 320 deltas. Replaying attempt 2 performed no additional inference. |
| PASS | Existing chat migration | The old four-message receipt matched the same IDs, text, role, and status after the additive retry schema upgrade and live restart. |
| PASS | Browser interruptions and early Stop | An isolated Edge fixture exercised lost acceptance, repeated Enter using the same request, an explicit in-place attempt 2, and pressing Stop before server acceptance. The deferred cancellation waited for the acceptance event. A reload kept one user message. This fixture controls network responses. The real inference and crash evidence is recorded above. |
| PASS | Live Windows regression after enabling durable deltas | The installed host streamed 53 Qwen deltas, reattached to a separate SSE request after five deltas, persisted cancellation, answered separate simultaneous chats, and synthesized and transcribed the 1.227 s test utterance. The final listener remained `127.0.0.1:8765`. |
| PASS | Windows startup and local request handling regressions | Five isolated manager cases included a real interprocess Windows lock check. Injected first-load failures exercised bounded dependency warmup retries. The local ASGI tests converted a disconnected upload to 400 and prevented a session revoked during upload from committing a vault approval. The authorized owner could still approve the fixture. |
| PASS | Online snapshot and offline restore rehearsal | Took a private online snapshot of the real browser history before migration. The backup retained its SHA-256 after the new tool restored 17 conversations and 19 turns into a separate owner-profile directory and passed SQLite integrity and foreign-key checks. The live database and device sessions were outside the restore rehearsal. |
| DEFERRED | Owner-spoken voice and audible playback | Software speech inference, the physical browser microphone track, and the Windows output stream retain the results above. The owner chose to do the live listening and spoken test later. |

## Windows GPU control

- A live Edge click on **Pause GPU** during a Qwen response stopped the attempt and preserved the two rendered characters and the previous conversation. The same host PID stayed online and CPU Kokoro replay started in 873 ms. The browser reached **GPU paused** in 3.405 s.
- Windows dedicated GPU memory for that same Prime process dropped from 5,431.6 MiB to 261.5 MiB, freeing approximately **5.05 GiB**. Three one-second Windows GPU engine samples for the paused Prime process returned 0%.
- A controlled host restart retained the paused setting, warmed CPU speech, and produced no Windows GPU-memory counter instance for the new Prime PID. Clicking **Resume GPU** in Edge restored full readiness in 8.548 s on that same PID. A real Qwen reply followed. Final Prime readiness was active.
- The targeted Python suite returned 21 passed. The isolated Edge fixture covered the local-only control, transitions, retry, narrow viewport, draft/history retention, and replay while paused. [Active UI](evidence/windows-gpu-active.png) · [Paused UI](evidence/windows-gpu-paused.png)

## Performance

Single measured samples reflect the shared desktop GPU and distinct baseline/probe prompts.

| Measurement | Value |
| --- | ---: |
| Legacy original typed route first native delta and total | 4.777 s / 4.963 s |
| Hosted Qwen first HTTP delta and total | 0.781 s / 1.748 s |
| Final hosted Qwen smoke after durable stream writes | 0.138 s / 0.595 s for first delta / total |
| Five sequential real Qwen turns in the Windows follow-up | Median 3.035 s to first delta and 5.012 s total. Ranges 0.122–5.561 s and 1.531–8.828 s, respectively. |
| Durable writer transaction time on an isolated Windows SQLite test | 0.278 ms median and 0.353 ms p95 for 400 updates |
| Local TLS proxy first delta and total | 0.586 s / 1.416 s |
| First visible text and total in the final Edge run | 0.687 s / 1.578 s |
| Local TTS request and ASR request, 1.227 s generated utterance | 0.220 s / 0.772 s |
| Browser playback onset after sending test speech | 2.783 s, excluding recording duration |
| Managed restart to liveness and then all services ready | 15.599 s / 28.462 s from restart submission |
| Child crash to liveness and inference readiness | 5.970 s / 9.723 s in the final lifecycle run |
| Crash during real RTX streaming to restored GPU readiness | 8.687 s in the final durability run |
| Supervisor crash to liveness and inference readiness | 41.524 s / 45.348 s in the final lifecycle run |
| Graceful stop from manager | 2.892 s and process exit 0 in the final lifecycle run |
| Idle server working set / private commit | 4,463 MiB / 10,140 MiB |
| Idle supervisor working set / private commit | 23 MiB / 14 MiB |
| Idle server CPU time over a five-second interval | 0.02 s, approximately 0.4% of one logical CPU |
| Dedicated GPU memory attributed to the Prime server by Windows | 5,656 MiB |

The RTX 5080 card had 16,303 MiB total. NVIDIA reported 13,836 MiB used and 98% device-wide activity at one shared-desktop sample that included other Windows applications. Windows WDDM provides process attribution for GPU memory through Windows GPU counters. The 98% card-wide sample is not a Prime utilization measurement.

## Repeat the checks

From the repository in Windows PowerShell:

```powershell
$primePython = Join-Path $env:LOCALAPPDATA 'Violett\PrimeHost\runtime\python.exe'
$receipt = Join-Path $env:LOCALAPPDATA 'Violett\PrimeHost\commission-restart-fixture.json'
& '.\VIOLETT Host Manager.cmd' Status
& $primePython tools/prime_host/commission.py --voice --receipt $receipt
& '.\VIOLETT Host Manager.cmd' Restart
& $primePython tools/prime_host/commission.py --resume $receipt
& $primePython -m pytest -q tests/test_prime_access.py tests/test_prime_history.py
node tools/verify_prime_browser.cjs
Get-NetTCPConnection -State Listen -LocalPort 8765 | Select-Object LocalAddress, LocalPort, OwningProcess
```

To reproduce forced child and supervisor recovery in a maintenance window, use:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\tools\prime_host\verify_lifecycle.ps1 -ExerciseSupervisorCrash
```

To repeat the real forced exit during a synthetic response, wait for your current conversations to finish. The probe waits for the installed supervisor to recover and then retries the interrupted turn once.

```powershell
& $primePython tools/prime_host/commission.py --inflight-crash
node tests/prime_browser_recovery.cjs
& $primePython -m pytest -q tests/test_prime_history.py tests/test_prime_host_backup.py tests/test_prime_retry_api.py tests/test_prime_warmup.py tests/test_prime_local_admission.py tests/test_prime_access.py
```

The local Python follow-up returned 25 passed and one opt-in HTTPS test skipped. See the [Windows backup guide](HOST_SETUP_WINDOWS.md#back-up-browser-conversations) to rehearse a restore without changing live history.

To reproduce the isolated HTTPS, Qwen, memory, and draft tests, first stop the production host. The fixture refuses to run alongside a live Prime listener.

```powershell
& '.\VIOLETT Host Manager.cmd' Stop
$env:VIOLETT_PRIME_GPU_TLS_TEST = '1'
try {
    & $primePython -m pytest -q -s tests/test_prime_access.py -k live_prime_gpu_through_loopback_tls
} finally {
    Remove-Item Env:\VIOLETT_PRIME_GPU_TLS_TEST -ErrorAction SilentlyContinue
    & '.\VIOLETT Host Manager.cmd' Start
}
```

The isolated run returned one passed and twelve deselected in 9.22 s. The TLS client and both app sessions used this Windows PC. Tailscale and Mac verification require the [Mac acceptance procedure](CONNECT_MAC.md).

The final production run was restored after the isolated test. It ran again with the private profile databases and returned the exact four-message restart receipt. The final browser smoke also obtained a fresh GPU-backed response. The default access and history suite returned `14 passed, 1 skipped`; the separately run live-GPU TLS case is the optional skip.

The real HTTP probe saves plainly named commissioning conversations. The restart receipt contains only generated probe conversation records. Logs contain host lifecycle, readiness and failure classes.

Browser evidence: [Windows desktop](evidence/windows-web-desktop.png) and [compact viewport](evidence/windows-web-mobile-390x844.png).
