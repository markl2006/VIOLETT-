# Connect a Mac to VIOLETT Prime

The Mac uses a browser. The Windows PC runs Prime, holds the shared conversation history, and runs inference, speech recognition, and voice synthesis. Prime listens on IPv4 loopback. Tailscale Serve terminates HTTPS inside the tailnet, and each browser needs its own Prime pairing code. Remote access starts disabled.

## Prepare Windows

1. Install and start the Prime host using [Windows host setup](HOST_SETUP_WINDOWS.md). Check the local URL in Host Manager and open it on Windows. Sign in using the local Windows button.
2. Install Tailscale on Windows and sign in using your own tailnet account. Approve installation only when Windows shows the official Tailscale publisher. Install Tailscale on the Mac and sign in with the **same owner identity**. Keep the Mac user-owned and untagged so Serve can supply its identity header. [Windows installation](https://tailscale.com/docs/install/windows), [macOS installation](https://tailscale.com/docs/install/mac), [Serve identity headers](https://tailscale.com/docs/features/tailscale-serve#identity-headers).
3. Keep the tailnet grant for this endpoint scoped to the owner account and this Windows node on `tcp:443`. On an existing shared tailnet, have the tailnet administrator check that the effective grants permit only the intended access. The Prime gateway also checks the owner identity on every remote request. [Tailscale access controls](https://tailscale.com/docs/features/access-control).

On this commissioning PC, the official Windows x64 MSI is staged at `%LOCALAPPDATA%\Violett\PrimeHost\onboarding\tailscale-setup-1.104.7-amd64.msi`. Its SHA-256 matched the release checksum and Windows validated the Authenticode signature for **Tailscale Inc.** Double-click the MSI, approve the Windows elevation prompt, and sign in from the Tailscale tray icon. The host remains loopback-only until you complete the private proxy setup below. [Official stable packages](https://dl.tailscale.com/stable/), [Windows MSI instructions](https://tailscale.com/docs/install/windows/msi).

Open PowerShell on Windows. Set `$primePort` to the port shown by Host Manager (the default is `8765`). `serve status` and `funnel status` are read-only checks. If port `443` already serves something on this Windows node, stop setup before replacing that configuration.

```powershell
$primePort = 8765
$tsCommand = Get-Command tailscale.exe -ErrorAction SilentlyContinue
$ts = if ($tsCommand) { $tsCommand.Source } else { Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe' }
if (-not (Test-Path -LiteralPath $ts)) { throw 'Install Tailscale on Windows first.' }
$tailnet = & $ts status --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $tailnet.BackendState -ne 'Running') { throw 'Sign in to Tailscale on Windows first.' }
$dnsName = ([string]$tailnet.Self.DNSName).TrimEnd('.').ToLowerInvariant()
$owner = $tailnet.User.PSObject.Properties[[string]$tailnet.Self.UserID]
$ownerLogin = $owner.Value.LoginName
if ($dnsName -notlike '*.ts.net' -or -not $ownerLogin) { throw 'The Windows node needs a tailnet DNS name and user identity.' }
$primeOrigin = "https://$dnsName"
& $ts serve status
& $ts funnel status
Invoke-RestMethod "http://127.0.0.1:$primePort/health/live"
```

In the Prime repository on the regular Windows **Prime owner** account, enable the application gateway with the verified origin and owner login. The manager restarts Prime if it was already running. The configured origin has no final `/` and omits `:443`.

```powershell
& '.\VIOLETT Host Manager.cmd' ConfigureRemote -Origin $primeOrigin -Login $ownerLogin
& '.\VIOLETT Host Manager.cmd' Status
```

In an Administrator PowerShell on the same Windows PC, set `$ts` and `$primePort` as above and enable the private mapping. If prompted, review and approve the Tailscale HTTPS/MagicDNS setup in the browser before retrying the command. The machine's tailnet DNS name may appear in public certificate transparency records. That record contains the name. The HTTPS endpoint is reachable through the tailnet grant. [Enable Tailscale HTTPS](https://tailscale.com/docs/how-to/set-up-https-certificates).

```powershell
& $ts serve --bg --https=443 "http://127.0.0.1:$primePort"
& $ts serve status
& $ts funnel status
```

Confirm that Serve shows the HTTPS URL as available **within your tailnet** and that Prime is proxied to `http://127.0.0.1:<primePort>`. Confirm that port `443` has no Funnel exposure before pairing. The `--bg` mapping persists across Tailscale restarts. Windows still needs the Prime host and its model running. For a Prime logon task, keep the owner signed in. [Serve CLI and restart behavior](https://tailscale.com/docs/reference/tailscale-cli/serve).

## Pair and test from the Mac

1. With Tailscale connected on the Mac, open the verified `https://…ts.net` URL. The browser should accept the TLS certificate and show the Prime pairing form. In a fresh browser profile, trying to read chat before pairing should return HTTP `401`.
2. On the Windows Prime page, open **Devices**, create a pairing code, and enter it on the Mac with a recognizable name such as `Mark’s Mac`. Each code works once within five minutes. Creating a new code invalidates the previous unused code. The browser keeps its seven-day session in a Secure, HttpOnly, host-only cookie.
3. Send a harmless prompt from the Mac and watch the answer arrive incrementally. Refresh the Mac page. Open the same conversation from Windows. Both devices should show the same ordered user and assistant messages after refresh. Confirm the Mac status identifies the Windows host as the inference server.
4. Send a longer prompt and choose **Stop** while it is streaming. Reload and confirm the interruption is shown without a duplicate user message. Send another prompt, briefly disconnect the Mac from Tailscale, then reconnect and reopen the same conversation. Confirm the browser reports its connectivity and the server history remains consistent. Repeat the text test with the Mac on a different network or a phone hotspot.
5. Grant the microphone permission in the Mac browser if macOS prompts. Start recording, speak a short sentence, and stop recording. Verify recognized text, a real streamed reply, and sound from the Mac. Test replay and stop playback, then deny permission in the browser and confirm the voice control reports the error while typing still works.
6. From Windows **Devices**, revoke the Mac. Refresh the Mac and confirm chat access requires a fresh pairing code. Pair again, then sign out from the Mac and confirm a reload stays signed out. To install the browser app, use the install control offered by your browser, or Safari’s **Add to Dock** if available. The app still needs access to the Windows server for chat and voice.

From the Mac, this smoke check requires no session cookie and uses normal TLS certificate validation. Replace the example value with the URL from `tailscale serve status`.

```bash
prime='https://windows.example.ts.net'
curl --fail --max-time 10 --silent --show-error "$prime/api/prime/session"
test "$(curl --max-time 10 --silent --show-error -o /dev/null -w '%{http_code}' "$prime/api/prime/conversations")" = 401
test "$(curl --max-time 10 --silent --show-error -o /dev/null -w '%{http_code}' "$prime/health/live")" = 404
```

For the reachability check, disconnect Tailscale on the Mac while keeping the LAN connected. The same URL should stop serving the Prime app. On Windows, confirm the Prime port still listens only on `127.0.0.1`.

```powershell
Get-NetTCPConnection -State Listen -LocalPort $primePort | Select-Object LocalAddress,LocalPort
```

## Disable access or troubleshoot

- For a lost device, revoke its session in the Windows Devices view and remove that device from the tailnet when appropriate. The Windows loopback sign-in is the local management path, so keep Windows user access limited to trusted users.
- For an unreachable URL, check Windows Prime readiness, `tailscale serve status`, and whether the Mac is signed in and sees the Windows node. For a VIOLETT HTTP `403`, check the exact HTTPS origin, the Mac Tailscale user, and whether the Mac is user-owned. For HTTP `401` after a successful HTTPS connection, pair the browser again or confirm that its app session is still active.
- To roll back remote access, use `& '.\VIOLETT Host Manager.cmd' DisableRemote` from the Prime owner shell. It clears the application's remote settings. In Administrator PowerShell, remove the mapping you configured with `& $ts serve --bg --https=443 off`. Check `& $ts serve status`. This leaves the local Prime installation and chat history in place. [Disable Serve](https://tailscale.com/docs/reference/tailscale-cli/serve).

## Commissioning evidence

**PASS on Windows** for local TLS termination and hostname/certificate validation through a real loopback reverse proxy, unauthenticated rejection, secure cookie handling, pairing, two independently authenticated device sessions, revocation, restart persistence, and origin rejection. Run `python -m pytest -q tests/test_prime_access.py` using the Prime runtime. The HTTPS test uses a temporary certificate trusted by the test client alone and controlled Serve-style headers.

**PASS for the full local GPU path through HTTPS.** The isolated Prime app streamed 38 deltas from `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` on the RTX 5080. The first delta arrived in 586 ms and the response finished in 1,416 ms. Both authenticated sessions read the same two messages. The paired session saved a fact that a fresh Windows conversation recalled. An isolated vault draft reached disk only after the paired device approved it. Revocation returned HTTP `401` on the next chat request from that device.

To repeat the GPU test, stop the scheduled Prime host first to free the GPU. This starts the production app on temporary loopback ports with its own vault and chat database. Restart the scheduled host after the test if it was running.

```powershell
$primePython = Join-Path $env:LOCALAPPDATA 'Violett\PrimeHost\runtime\python.exe'
$env:VIOLETT_PRIME_GPU_TLS_TEST = '1'
try { & $primePython -m pytest -q -s tests/test_prime_access.py -k live_prime_gpu_through_loopback_tls }
finally { Remove-Item Env:\VIOLETT_PRIME_GPU_TLS_TEST }
```

**BLOCKED for real Tailscale Serve and Mac end-to-end verification.** The commissioning Windows session found no Tailscale executable, Windows service, or network adapter. No authenticated tailnet or Mac client was available. The owner must install Tailscale with Windows elevation, sign in on both devices, enable the private mapping, and execute the Mac procedure above. Record the observed Mac browser, network, streaming and history behavior, voice result, and revocation result in the commissioning test report.
