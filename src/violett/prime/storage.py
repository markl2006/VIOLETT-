"""Shared SQLite file checks and nonblocking, local host coordination."""

import os
import sqlite3
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

VERSION = 1


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def check_directory(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _reparse(info):
        raise ValueError("Invalid private directory")


def private_directory(path: Path, *, create: bool = False) -> None:
    """Check a configured boundary before using it or creating any children.

    On Windows a junction can redirect an otherwise ordinary descendant, so
    inspect each component from the volume root before descending. POSIX hosts
    can have system-managed aliases above the configured root (e.g. /var).
    """
    if sys.platform == "win32":
        path = path.absolute()
        for parent in reversed(path.parents):
            _prepare(parent, create)
    _prepare(path, create)


def _prepare(directory: Path, create: bool) -> None:
    try:
        check_directory(directory)
    except FileNotFoundError:
        if not create or directory == directory.parent:
            raise
        _prepare(directory.parent, True)
        directory.mkdir(mode=0o700, exist_ok=True)
        check_directory(directory)


def check_file(path: Path) -> bool:
    """True for a single private regular file, False for an absent entry."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or _reparse(info):
        raise ValueError("Expected a private regular file")
    return True


def validate_path(path: Path) -> None:
    private_directory(path.parent.parent)
    check_directory(path.parent)
    check_file(path)
    for suffix in ("-journal", "-wal", "-shm"):
        check_file(Path(str(path) + suffix))


def connect(path: Path, *, timeout: float = 0.2) -> sqlite3.Connection:
    validate_path(path)
    db = sqlite3.connect(path, timeout=timeout)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] not in (0, VERSION):
            raise ValueError("Unsupported database version")
        return db
    except BaseException:
        db.close()
        raise


def bind(db: sqlite3.Connection, uid: str, kind: str) -> None:
    """Adopt an existing database only when every persisted owner agrees."""
    db.execute("BEGIN IMMEDIATE")
    if kind in ("work", "procedures"):
        tables = ("jobs", "events") if kind == "work" else ("versions", "uses")
        if any(
            db.execute(f"SELECT 1 FROM {t} WHERE uid IS NOT ? LIMIT 1", (uid,)).fetchone()
            for t in tables
        ):
            raise ValueError("Unexpected account data")
    db.execute(
        "CREATE TABLE IF NOT EXISTS store_identity (singleton INTEGER PRIMARY KEY CHECK(singleton=1), kind TEXT NOT NULL, uid TEXT NOT NULL)"
    )
    db.execute("INSERT OR IGNORE INTO store_identity VALUES (1,?,?)", (kind, uid))
    check_identity(db, uid, kind)
    db.execute(f"PRAGMA user_version={VERSION}")


def check_identity(db: sqlite3.Connection, uid: str, kind: str) -> None:
    row = db.execute("SELECT kind,uid FROM store_identity WHERE singleton=1").fetchone()
    if not row or tuple(row) != (kind, uid):
        raise ValueError("Unexpected store identity")


@contextmanager
def exclusive(directory: Path) -> Generator[None, None, None]:
    """Hold the OS lock until the last active operation finishes or the process exits."""
    private_directory(directory.parent)
    check_directory(directory)
    path = directory / ".prime.lock"
    check_file(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if sys.platform == "win32":
            import msvcrt

            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BlockingIOError("Account already in use") from exc
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)
