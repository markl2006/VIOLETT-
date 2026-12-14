# IRIS original — macOS source archive

IRIS was the terminal personal assistant that preceded VIOLETT. This is a
sanitized snapshot of its original macOS implementation, preserved for review
and comparison. It is not integrated into the current VIOLETT application.

`main.py` (self-version commit #76) and `test_main.py` preserve the original
implementation, with identifying examples generalized in text only. The
original project README is preserved as
[README.original.md](README.original.md); see [MIGRATION.md](MIGRATION.md) for
provenance, exclusions, sanitization, and verification results.

## Contents and architecture

- `main.py`: one-module assistant, 51 tools, Claude model routing, streaming,
  permission tiers, memory/vault integration, web and file tools, reminders,
  goals, learning/thinking passes, and optional voice input/output.
- `test_main.py`: 521 regression test functions with temporary-file fixtures
  and mocked external services.
- `ARCHITECTURE.md`, `STATE.md`, `ROADMAP.md`, `BUILD_SPEC_64-67.md`,
  `FOR_CLAUDE.md`: historical design and operating notes.
- `requirements*.txt`, `.env.example`, `.gitignore`: original setup files.
- `com.mark.iris.*.plist`: sanitized launchd templates with placeholder paths.
- `iris_branding/irisbrandingv1/`: standard-library logo generator, SVGs, and
  HTML contact sheet.

## Original launch methods

Use a separate working copy and launch from its project directory: IRIS reads
`.env` and stores its runtime data relative to the current working directory.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
cp .env.example .env
# Edit your local .env with your own credentials and optional vault path.
python3 main.py
python3 main.py --voice
python3 main.py --version
```

The Python dependency is `anthropic`; tests additionally require `pytest`.
Python 3.9.6 was used for archive validation. macOS integrations use Calendar
and AppleScript, notifications, `say`, `afplay`, and other system utilities.
Microphone input additionally needs `ffmpeg`; ElevenLabs voice input/output
needs your own `IRIS_ELEVENLABS_API_KEY` and `IRIS_ELEVENLABS_VOICE_ID` settings.

The original background entry points were `--check` (calendar notifications,
every 30 minutes), `--think` (every 10 minutes), and `--learn` (03:00 daily).
The plist files are reference templates: replace their paths with your own
absolute paths and Python interpreter before any deliberate installation.
The migration did not install, load, or change any launch agent.

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest test_main.py -v
```

Run tests from a clean copy without a real `.env` or private runtime data.
API calls, voice services, and macOS integrations require separate live
verification; historical model identifiers, pricing, and unpinned dependencies
are preserved and may no longer reproduce the original service behavior.
