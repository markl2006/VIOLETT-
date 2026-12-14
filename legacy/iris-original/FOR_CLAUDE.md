# For Claude — sanitized historical macOS environment reference

Preserved operating notes with example paths. Personal machine paths and
calendar-sync setup have been generalized for this source archive. Embedded
plist examples are templates, not installed launch agents. See MIGRATION.md
for the archive audit and current reproducibility limitations.

Last verified: 2026-08-03

---

## Paths

| Thing | Path |
|---|---|
| Project root | `/Users/your-user/iris` |
| Python binary | `/usr/bin/python3` (a shim that dispatches to the Xcode Command Line Tools build) |
| Obsidian vault | `~/path/to/your-vault` (set via `IRIS_VAULT_PATH` in `.env`) |
| Vault fence | `info.md` excluded by default; more via `.irisignore` at the vault root |
| launchd agent | `~/Library/LaunchAgents/com.mark.iris.check.plist` |

The project used to live at `/Users/your-user/Documents/IRIS`. It moved. Old
`iris_check_error.log` entries referencing that path are from before the
move and are resolved — don't re-diagnose them.

## Folders in the project root

`iris_sessions/`, `iris_file_backups/`, `iris_memory_backups/`, and
`.pytest_cache/`.

`IRIS_LOGS/` was a leftover, resolved 2026-08-03 and safe to delete. It
held an empty `iris_check.log` and an `iris_check_error.log` containing
only the five pre-move failures against `/Users/your-user/Documents/IRIS`. An
earlier plist pointed its log paths there; the current one writes to the
project root. If it reappears, something re-pointed the plist — check
`StandardOutPath` before assuming it's meaningful.

**One log location only.** Two candidate destinations is how the folder
became a mystery in the first place. Logs live at the project root
because that's where the working plist points and where the confirmed
successful run landed.

Note these append forever — launchd never truncates. At a 30-minute
interval that's ~48 lines a day. Not urgent, but it isn't self-limiting
either.

## Environment facts worth not re-deriving

- Calendar access uses Calendar.app through AppleScript. Sync providers
  and query latency depend on the local machine; personal sync setup
  has been omitted from this archive.
- `launchctl list | grep iris` output format: `PID  last-exit-status  label`.
  A `-` in the first column is normal for a periodic job between runs.
  The middle column is the one to actually read.
- launchd appends to `StandardOutPath` rather than truncating, so line
  count in `iris_check.log` is a run counter.

---

## `com.mark.iris.check.plist` — sanitized template

Lives in the project root and gets copied to `~/Library/LaunchAgents/`.
This is the version *with* the `WorkingDirectory` fix from commit #26.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.mark.iris.check</string>

    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>/Users/your-user/iris/main.py</string>
        <string>--check</string>
    </array>

    <key>WorkingDirectory</key>
    <string>/Users/your-user/iris</string>

    <key>StartInterval</key>
    <integer>1800</integer>

    <key>RunAtLoad</key>
    <false/>

    <key>StandardOutPath</key>
    <string>/Users/your-user/iris/iris_check.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/your-user/iris/iris_check_error.log</string>
</dict>
</plist>
```

### The third agent

`com.mark.iris.think.plist` (hourly, `--think`) installs identically.
All three are independent — loading one implies nothing about the others.

### Reinstalling it

```
cp com.mark.iris.check.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.mark.iris.check.plist 2>/dev/null
launchctl load ~/Library/LaunchAgents/com.mark.iris.check.plist
launchctl list | grep iris
```

The `unload` first matters — `load` on an already-loaded job is a no-op,
so editing the plist without unloading means the old version keeps
running and you debug a file that isn't in use.

---

## `com.mark.iris.learn.plist` — sanitized template

Nightly learning pass. Same `WorkingDirectory` requirement as the check
job, different schedule shape (`StartCalendarInterval`, not
`StartInterval`) and its own log files.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.mark.iris.learn</string>

    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>/Users/your-user/iris/main.py</string>
        <string>--learn</string>
    </array>

    <key>WorkingDirectory</key>
    <string>/Users/your-user/iris</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>3</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>ProcessType</key>
    <string>Background</string>
    <key>Nice</key>
    <integer>5</integer>

    <key>StandardOutPath</key>
    <string>/Users/your-user/iris/iris_learn.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/your-user/iris/iris_learn_error.log</string>
</dict>
</plist>
```

Install identically to the check job, substituting the label. Both must
be loaded independently; neither implies the other.

### Verifying it actually fires

`launchctl list` proves it's loaded, not that it's cycling. For that,
either wait past one interval and check that `iris_check.log` gained a
line, or run `launchctl print gui/$(id -u)/com.mark.iris.check` for a run
counter.

---

## `.env` — keys only, never values

```
ANTHROPIC_API_KEY=...
IRIS_VAULT_PATH=...
```

Never ask for the key's value and never write it into any file here.
