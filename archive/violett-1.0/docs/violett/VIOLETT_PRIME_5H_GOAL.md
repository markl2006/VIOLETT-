# VIOLETT Prime — Five-Hour Host, Multi-Device, and UI Commissioning Directive

## Codex Goal

/goal Turn the existing, functioning VIOLETT Prime repository into a reliably hostable Windows-PC assistant with a persistent Windows-managed backend, a working real-data minimalist web UI, and secure Mac-to-PC access through the same server and RTX GPU. Prove as much as possible with executed tests, logs, browser evidence, and restart recovery; preserve current Prime behavior, personal data, and Genesis isolation. Continue implementing and testing within a five-hour wall-clock work budget or until the verified acceptance criteria are met. If blocked by missing hardware, administrator approval, Tailscale login, Mac access, or permissions, finish all unblocked work and report the exact blocked test without pretending it passed.

## Operating context and nonnegotiable constraints

- This repository already contains a functioning VIOLETT Prime. Improve and deploy what exists; DO NOT create a parallel replacement assistant or discard working models, memory, tools, or voice systems.
- Prime is the real daily assistant. Genesis is an independent R&D system and Staging is the evaluation/release boundary. Do not edit, restart, deploy, or promote Genesis/Staging during this campaign. Preserve Prime's interactive GPU priority and never assume that GPU work can be preempted instantly.
- Windows PC is the authoritative host and runs the existing local Qwen model on its NVIDIA RTX 5080 (verify the actual configured model and hardware). Windows hosts inference, orchestration, voice, memory, and conversation history. The Mac is a thin client, not a second GPU host.
- No avatar, orb, mini-avatar, celestial character, 3D renderer, fake character widget, or repeated assistant portrait. The UI is a clean, quiet, responsive conversation application. The ONLY presence graphic is a restrained, real-state-driven waveform fixed directly beside the VIOLETT name; never move it with messages.
- Do not replace real endpoints with mock data, simulated responses, fabricated activity indicators, or placeholder inference. Keep real streaming, real microphone handling, and real backend state.
- No public internet exposure, no router port forwarding, no Tailscale Funnel, no disabling OS security or globally permissive CORS. Keep backend bound to 127.0.0.1 by default; make Mac access private through Tailscale Serve HTTPS with narrowly scoped authorization.
- Treat Tailscale membership as one access layer, not the only access control. Provide an authenticated app session/device registration/revocation mechanism appropriate to the existing stack. Do not put long-lived API keys in browser bundles or logs.
- Do not spend money, create paid services, rotate or copy private credentials, delete production memories, reset databases, force reboot, change global firewall rules, change Windows power policy, or expose services beyond the tailnet without express owner approval. Existing credentials must stay in their approved storage.
- You may implement and test a VIOLETT-specific local Windows service, including an installation command if administrator rights and consent already exist. Prefer explicit opt-in for privileged persistent OS configuration. If installation needs a manual elevation or user login, leave a reliable installer and exact owner instructions, while continuing other tasks.
- Preserve backup and rollback. Avoid destructive schema migrations; take a non-secret backup where safe and create a tested restoration path.
- Avoid unnecessary dependencies, rewrites, grand architecture changes, and unfocused optimization. Prefer incremental compatibility adapters around the existing system.
- Do not claim you ran the Mac test unless a Mac client really accessed the Windows host. Distinguish local tests, remote automated tests, and manual owner acceptance.

## First 30 minutes — real repo inspection and baseline

1. Read AGENTS.md, relevant README/config, previous deployment notes, Prime/Genesis specs, app entry points, existing service scripts, and tests. Identify the actual backend, inference provider, ASR, TTS, conversation storage, web UI framework, API streaming transport, active ports, and GPU resource orchestration. Never assume the port is 8766; it is only a prior example.
2. Save `docs/violett/prime_host_5h/BASELINE.md` describing verified commands, startup dependencies, known issues, available tools, and existing health results. Record git status and commit/backup state; do not overwrite uncommitted work. Establish a reversible branch/worktree where possible.
3. Run the existing app and a minimal smoke test before changing it. Measure local first-token response and one text exchange if practical. Check whether Genesis is currently active without disrupting it.
4. Maintain `docs/violett/prime_host_5h/PROGRESS.md`, with timestamp, checkpoint, files changed, command/test, result, and next action. Update after each meaningful milestone.

## Milestone P0 (highest priority) — durable Windows host

- Reuse the working backend executable/process and config. Build a single, documented production launch path that does not depend on Codex, an editor terminal, or a development watcher. Lock paths, working directory, environment loading, model directory, required startup ordering, and graceful shutdown. Never start two competing Qwen instances by accident.
- Choose a supported Windows process manager. Prefer a tested Windows Service Wrapper (WinSW) service plus a small host-management UI or launcher. If Windows service context breaks the existing GPU/model runtime, document evidence and provide a reliable Task Scheduler at-startup/at-logon fallback appropriate to actual runtime constraints. Clarify if a fallback requires Windows sign-in; do not call that boot-time headless hosting.
- Implement start / stop / restart / status controls (command line is mandatory; lightweight Windows `.exe` management launcher or shortcuts are desirable). The backend stays alive when the manager window closes. Include a local-only health endpoint and readiness checks distinguishing `process alive`, `model loaded`, `inference ready`, `voice ready`, `memory ready`, and `GPU unavailable`.
- Enable controlled restart on crash, bounded retry/backoff, PID/single-instance coordination, graceful shutdown, rotating sanitized logs, and Windows event/service troubleshooting. Do not include secrets or raw private transcripts in diagnostic logs.
- Create an installation/uninstallation script, readable configuration sample, Windows shortcuts or executable build if feasible, and `HOST_SETUP_WINDOWS.md`. If building `.exe` is blocked, prioritize a working Windows service and callable controls, then report exact packaging steps.
- Verify repeated clean startup, 1 text generation after start, process-kill restart/recovery, stop/restart, and client reconnect. Test restart after a cold boot only if a reboot is explicitly authorized; otherwise provide an owner-run cold-boot acceptance checklist.

## Milestone P1 — secure Mac and other-device reachability

- Keep Prime listening on loopback. Configure or provide explicit opt-in steps/scripts for Tailscale on the Windows host and Mac. Use Tailscale Serve `--bg` as a private HTTPS reverse proxy to the verified local service port. Do not enable Funnel, public IP binding, or broad firewall ingress.
- Provide a stable tailnet HTTPS URL if actually configured, otherwise describe how to obtain it from `tailscale serve status`. Support direct same-origin web/UI/API routing; avoid CORS complexity by serving UI and API on the same origin where practical.
- Preserve session authentication and add device identity/names, sign-out/revocation, and bounded session lifetimes or equivalent. Validate Origin, WebSocket upgrade/session boundaries where relevant. Avoid storing credentials in localStorage where a safer existing session mechanism is available.
- Make the remote Mac browser/PWA use the Windows-hosted inference and conversation database. Clearly show server/client connectivity, backend state, and active device while allowing multiple authenticated devices. No duplicate independent memory stores.
- If real Mac is available via connected test setup, exercise connection both on home LAN and across networks. If not, perform local HTTPS reverse-proxy/browser tests or equivalent and leave a tiny Mac acceptance procedure that can be executed by the owner. Explicitly mark any untested step.

## Milestone P2 — Prime conversational UI refresh (no character)

- Use the EXISTING frontend/framework. Build a responsive dark minimalist design, beautifully typeset, subtle charcoal/violet accents, calm spacing, quick navigation, no unnecessary panels. Desktop centered conversation + optional collapsible history; compact mobile/Mac layout.
- Header label `VIOLETT`; immediately to its right a slim waveform driven by actual client/audio/back-end state. Clearly differentiate idle/listening/thinking/speaking/offline through restrained amplitude/color/motion. Waveform must not wander with messages. Avoid decorative artificial audio levels.
- Real chat history/new conversation/switch conversation. Distinguish user and assistant messages without assistant face icon. Markdown, code, and long responses should render correctly. Stream tokens incrementally using existing SSE/WebSocket transport, with cursor/typing feel rather than delayed whole-message display.
- Proper stop/cancel that really aborts server work where supported, request timeouts, reconnect/retry, visible errors, empty state, copy text, replay last speech, autoscroll that respects user scrolling, keyboard shortcuts (Enter send, Shift+Enter newline), accessible focus and labels, and persistence across reload.
- Voice workflow: microphone permission on Mac and Windows browser; record/stream audio from client to Windows; existing ASR and TTS operate on the Windows host; response audio plays on originating device. Include explicit push-to-talk or mic toggle, interruption/barge-in where supported, playback failure handling, and waveform tied to real activity.
- Keep local/remote device states honest; never say `local GPU` on the Mac if computation is actually remote. Do not silently synthesize data to fill gaps.
- Installable PWA if low-risk within the existing stack: web manifest, HTTPS compatibility, app-like standalone mode, robust cache versioning (do not cache private API responses), and working client updates.
- Use visual/browser regression tests and real API fixtures. If browser automation is available, capture actual screenshots and record viewport sizes. Do not claim a polished UI without checking live output.

## Milestone P3 — correctness, regression, and performance

- Write reproducible tests covering: backend readiness, real prompt/answer, stream events, cancellation, history persistence, origin/auth rejection, offline/reconnect behavior, two device session behavior, Mac client workflow (when available), audio permissions, speech round trip, controlled service restart, crash recovery, and clean shutdown.
- Validate no data loss/duplication when refreshing, reconnecting, or switching devices. Maintain server-side authoritative conversation IDs and ordered message events; isolate partial/in-flight responses.
- Measure first-token latency, end-to-end text latency, voice initiation time (where executable), CPU/RAM, VRAM, and idle overhead before/after if feasible. Prime must retain interactive priority over Genesis; don't alter experimental compute scheduler without approval. If contention exists, record it and implement only safe Prime-side mitigation.
- Test multiple clients without double-running the model, hanging a model lock forever, or cross-mixing conversations.
- Check Windows sleep/hibernation consequences and document a user-authorized always-on setup. Don't change owner power settings automatically.
- Test with realistic secrets handling and negative auth checks. Protect the full assistant, especially memory and tool execution endpoints. Remote tool actions must respect the same approval policy as local Prime.

## Five-hour execution strategy (indicative, not mandatory strict time boxes)

- 0:00–0:30 audit repo, baseline, establish branch and smoke tests.
- 0:30–2:00 make Windows durable host functional and tested.
- 2:00–3:00 implement private HTTPS Tailscale access, sessions, and Mac browser pathway.
- 3:00–4:10 replace mock UI elements with real streaming interface, waveform, voice pipeline and responsive behavior.
- 4:10–4:40 regression, resilience, and performance tests.
- 4:40–5:00 packaging, clear operator docs, user handoff, known blockers, and rollback.

Reprioritize dynamically: P0 and basic Mac text access outrank visual polish. If at the time limit, stop cleanly, leave the repo runnable, and accurately label every unfinished test. Do not prematurely stop merely because a test passed once. Conversely, if every criterion passes early, do not invent unrelated features to fill time.

## Evidence-based completion contract

Goal is COMPLETE only if these are actually verified:

[ ] Existing Prime remains functional; one real local Qwen-backed text exchange works on the PC.
[ ] There is a reliable non-Codex production startup mechanism with documented start/stop/restart/status.
[ ] The host runs independently of the terminal or host-manager window, and crash recovery has been exercised.
[ ] An actual chat UI connects to the actual server, streams a real answer, and remembers conversation history across refresh.
[ ] At least one cross-device access path is established or provisioned; if a Mac cannot be accessed, do NOT mark Mac E2E verified. Instead label Mac test BLOCKED and provide an exact acceptance script.
[ ] Network exposure is private and HTTPS-protected; no public ports, no Funnel, no unsafe unauthenticated remote data access.
[ ] Real voice path has been tested where hardware/browser permissions allow; otherwise visibly marked incomplete.
[ ] UI has NO character, orb, or assistant avatar, and waveform stays next to `VIOLETT`.
[ ] Startup, logs, recovery, backend status, and owner-run onboarding steps are documented.
[ ] A realistic test report differentiates PASS, FAIL, NOT RUN, and BLOCKED with evidence.
[ ] Genesis and Staging remain untouched; existing Prime data and reversible rollback are preserved.

Partial success is not full success. If some acceptance criteria depend on unavailable Mac, admin privileges, user sign-in, or permission, report honest partial completion rather than declaring Goal complete.

## Final artifacts

Create these under `docs/violett/prime_host_5h/` (or a clearly linked equivalent if repository conventions require):

- `BASELINE.md` — discovered system facts and before metrics.
- `PROGRESS.md` — timestamped checkpoint log.
- `HOST_SETUP_WINDOWS.md` — install, start, stop, recovery, removal, and everyday use.
- `CONNECT_MAC.md` — Tailscale setup, auth/pairing, PWA, and detailed real-device acceptance procedure.
- `TEST_REPORT.md` — exact commands, test output, screenshots/links, benchmarks, PASS/FAIL/NOT RUN/BLOCKED.
- `MORNING_HANDOFF.md` — what's actually running, verified URLs, how to launch without Codex, remaining work, rollbacks.

Prefer a human-readable launcher `VIOLETT Host Manager` with running status, Open Prime, Restart, View Logs, and Copy Remote URL if production host architecture permits. The service must not depend on this launcher window being open.

Final status message must distinguish: implemented, tested, locally working, remotely verified, and blocked. Do not claim a real Mac test if one wasn't run.
