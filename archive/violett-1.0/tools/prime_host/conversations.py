"""Back up Prime web conversations and rehearse restoration in a separate directory."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from violett.prime_history import ConversationHistory


DATABASE_NAME = "conversations.sqlite3"
REQUIRED_TABLES = {"conversations", "turns"}
ALLOWED_TABLES = REQUIRED_TABLES | {"failed_attempts"}


def require_conversations(db: sqlite3.Connection):
    objects = set(db.execute("""
        SELECT type, name FROM sqlite_schema
        WHERE type IN ('table', 'trigger', 'view') AND substr(name, 1, 7) <> 'sqlite_'
    """))
    tables = {name for kind, name in objects if kind == "table"}
    if not REQUIRED_TABLES <= tables <= ALLOWED_TABLES or len(objects) != len(tables):
        raise ValueError("Select a database with the Prime conversation schema.")


def validate_snapshot(db: sqlite3.Connection):
    require_conversations(db)
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite quick_check failed.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("The conversation database has invalid references.")
    return {
        "quick_check": "ok",
        "conversations": db.execute("SELECT count(*) FROM conversations").fetchone()[0],
        "turns": db.execute("SELECT count(*) FROM turns").fetchone()[0],
    }


def snapshot(source: Path, output_root: Path, *, rehearse_restore=False):
    source = source.resolve(strict=True)
    deadline = time.monotonic() + 120

    def check_progress(status, remaining, total):
        if status != sqlite3.SQLITE_DONE and time.monotonic() >= deadline:
            raise TimeoutError("SQLite backup timed out. Retry when Prime is idle.")

    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=3.0)) as original:
        original.execute("PRAGMA trusted_schema = OFF")
        require_conversations(original)
        output_root.mkdir(parents=True, exist_ok=True)
        prefix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-")
        output = Path(tempfile.mkdtemp(prefix=prefix, dir=output_root.resolve()))
        temporary = output / "conversations.partial"
        try:
            with closing(sqlite3.connect(temporary)) as copy:
                original.backup(copy, pages=128, progress=check_progress, sleep=0.05)
                copy.execute("PRAGMA trusted_schema = OFF")
                report = validate_snapshot(copy)
            if rehearse_restore:
                # Apply the same interrupted-turn recovery as Prime at startup.
                ConversationHistory(temporary).initialize()
                with closing(sqlite3.connect(temporary)) as staged:
                    report = validate_snapshot(staged)
            with closing(sqlite3.connect(temporary)) as copy:
                if copy.execute("PRAGMA journal_mode = DELETE").fetchone() != ("delete",):
                    raise ValueError("SQLite could not finalize the backup as a standalone file.")
            destination = temporary.rename(output / DATABASE_NAME)
            return {"file": str(destination), **report}
        except BaseException:
            for suffix in ("", "-journal", "-wal", "-shm"):
                temporary.with_name(temporary.name + suffix).unlink(missing_ok=True)
            output.rmdir()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="Capture an online conversation snapshot.")
    backup.add_argument("--state-dir", type=Path, help="Override the installed Prime data directory.")
    restore = commands.add_parser("verify-restore", help="Restore a snapshot into isolated local staging.")
    restore.add_argument("backup_file", type=Path)
    args = parser.parse_args()
    local_app_data = os.getenv("LOCALAPPDATA")
    if not local_app_data:
        parser.exit(1, "Run this tool under the Windows account that owns Prime.\n")
    owner_dir = Path(local_app_data) / "Violett" / "PrimeHost"
    try:
        if args.command == "backup":
            configured = os.getenv("VIOLETT_PRIME_STATE_DIR")
            state_dir = args.state_dir or (Path(configured) if configured else owner_dir / "data")
            report = snapshot(state_dir / DATABASE_NAME, owner_dir / "backups")
        else:
            report = snapshot(args.backup_file, owner_dir / "restore-checks", rehearse_restore=True)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Conversation {args.command} failed: {error}\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
