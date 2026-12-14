# VIOLETT 1.0 — historical implementation

This folder preserves the former repository-root application and its
supporting work. Its source, tests, scripts, configuration templates, assets,
and internal directory structure are unchanged. The former landing-page
README is retained as [README.original.md](README.original.md).

The [archive index](../README.md) links the application, PRIME desktop/host
work, GENESIS tools, G2 bridge, experiments, tests, and documentation.

## Working directory

Run original commands from **this directory**, rather than the repository
root, so relative imports, configuration, assets, and runtime paths resolve
as they did before the archive move:

```sh
cd archive/violett-1.0
python3 -m pip install -r requirements.txt -r requirements-dev.txt
python3 -m pytest
```

Use an isolated environment and your own local configuration for deliberate
execution. The original entry points include `main.py`, `violett_server.py`,
`run_voice.py`, daemon scripts, and Windows launchers; their platform and
optional dependency requirements are preserved. Historical absolute machine
paths in old scripts or operating notes still need local configuration.

The original `pytest.ini` and a copy of the original `.gitignore` stay with
the project. Private runtime files, secrets, model weights, and dependencies
remain excluded. This is archival organization; VIOLETT 2.0 development has
not started here.
