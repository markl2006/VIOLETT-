# VIOLETT Prime for Windows

Open **VIOLETT Prime** from the Windows Start menu. The installed desktop window opens the existing Prime dashboard, voice controls and assistant state on this PC. It uses a dedicated Edge profile, so Windows or Edge may ask for microphone permission the first time you use voice.

Prime listens on `127.0.0.1:8766`. The desktop window is the client. The **VIOLETT Prime Uptime** scheduled task runs independently and checks the current Prime instance every minute. It is installed for the current Windows user, starts after sign-in, and asks Windows to stay awake on AC power while Prime is healthy. Monitor status is stored locally in `%LOCALAPPDATA%\Violett\PrimeDesktop\Uptime\status.json`. Screen sleep can continue normally. Shutdown, manual sleep and sign-out interrupt the current setup.

## Installation and local controls

- The installer and source are in `desktop/`. Build with `desktop/Build-Installer.ps1` on Windows using the bundled .NET Framework compiler and Windows Installer. The MSI registers a per-user Start Menu shortcut to the dedicated window.
- Set up the separate monitor with `uptime/Install-PrimeUptime.ps1`. Use `-Operation Status` to read its latest snapshot. Use `-Operation Remove` to unregister the monitor-only task. The Windows **Installed apps** list manages the desktop MSI. The app's dedicated browser profile is kept across reinstalls.
- The connection is local to this PC. The install uses the existing listener and local voice stack. The monitor sends a small health request and stores the resulting classification.

## Recovery readiness

The running Prime deployment used a top-level `violett/` package. The original checkout now holds those modules under `docs/violett/`. The existing command fails to resolve the package in a fresh process. Adding `docs` to the Python search path shifts the code’s derived model and state root to `docs`, so it would make Prime read different state.

The available module bytes match all 52 reviewed Prime source entries and the aggregate fingerprint of the 23-file deployed candidate. A copy restored to the original module layout in the isolated development workspace served the dashboard and health route with synthetic state. The pinned recovery launcher holds an exclusive loopback listener before importing Prime. A real socket test with an occupied fixture port confirmed that the would-be recovery process exited before importing or initializing the fixture application. Sixteen uptime tests passed.

The current host task is installed in monitor-only mode. Live recovery depends on authorization to restore the verified package layout and to use the approved live startup configuration. The current running process was left in place. Recovery probes and simulated launches run on isolated fixtures. The app installer is not a reboot or failover test.
