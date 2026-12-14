# VIOLETT 2.0 — Architecture

**Voices In Our Lives Echo Through Time**

## Objective

Develop a self-hosted, multi-user personal AI assistant accessible from Windows, macOS, mobile devices, and future wearables.

## Core principles

- One shared VIOLETT codebase.
- One shared Windows GPU inference server.
- One independent VIOLETT Prime environment per user.
- Strict separation of personal memories, conversations, files, and credentials.
- Persistent server operation independent of development tools.
- Secure device access and authenticated sessions.
- VIOLETT Genesis remains isolated from production Prime.
- Personal data is never committed to GitHub.

## System components

- **VIOLETT Host:** Windows server and service manager.
- **VIOLETT Core:** Shared inference, model orchestration, and system capabilities.
- **VIOLETT Prime:** Personalized assistant environment for each authenticated user.
- **VIOLETT Genesis:** Experimental research and development system.
- **VIOLETT Client:** Responsive interface for desktop, mobile, and future devices.

## Development workflow

GitHub → Development → Automated Testing → Staging → Approved Release → Windows Host

## Initial release requirements

1. Two authenticated user accounts.
2. Separate private memory and conversation storage.
3. One shared local GPU inference engine.
4. Working Windows and Mac clients.
5. Persistent Windows server.
6. Functional voice and streaming text interface.
7. Automated cross-user privacy tests.
8. Backup and rollback procedures.

## Security policy

No passwords, API keys, private user data, Obsidian vaults, or personal documents may be committed to the repository.

Application permissions must be enforced by the backend, not just by the user interface.
