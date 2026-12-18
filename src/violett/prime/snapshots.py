"""Offline, two-owner snapshots. Never restore into a live or existing directory."""

import json
import re
import shutil
import sqlite3
import stat
from collections.abc import Mapping
from contextlib import ExitStack, closing
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .planning import Route
from .storage import (
    VERSION,
    check_directory,
    check_file,
    check_identity,
    connect,
    exclusive,
    private_directory,
)
from .types import Status, UserContext
from .work import TERMINAL, Event, SQLiteWorkStore

_STORES = {
    "prime.sqlite3": "work",
    "knowledge.sqlite3": "knowledge",
    "procedures.sqlite3": "procedures",
}


def _accounts(roots: Mapping[str, Path]) -> None:
    if len(roots) != 2 or any(not re.fullmatch("[a-z0-9_-]{1,64}", uid) for uid in roots):
        raise ValueError("Expected two distinct owners")
    a, b = roots.values()
    if a.resolve().is_relative_to(b.resolve()) or b.resolve().is_relative_to(a.resolve()):
        raise ValueError("Overlapping account roots")


def _tree(directory: Path) -> dict[str, str]:
    """Hash paths relative to a private root. Fail on links, devices or unreadable entries."""
    check_directory(directory)
    found = {}
    for entry in directory.iterdir():
        if stat.S_ISDIR(entry.lstat().st_mode):
            found[entry.name + "/"] = "directory"
            for key, value in _tree(entry).items():
                found[entry.name + "/" + key] = value
        else:
            if not check_file(entry):
                raise ValueError("Snapshot entry disappeared")
            with entry.open("rb") as stream:
                found[entry.name] = file_digest(stream, "sha256").hexdigest()
    return found


def _validate(db: sqlite3.Connection, uid: str, kind: str) -> None:
    if db.execute("PRAGMA user_version").fetchone() != (VERSION,):
        raise ValueError("Open the account with the matching runtime before backup")
    if kind == "knowledge":
        if db.execute("SELECT uid FROM owner").fetchone() != (uid,):
            raise ValueError("Owner mismatch")
    else:
        check_identity(db, uid, kind)
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Store integrity failure")


def _new_target(path: Path, roots: Mapping[str, Path]) -> None:
    try:
        path.lstat()  # Even dangling links and junctions occupy the destination.
    except FileNotFoundError:
        if not any(path.resolve().is_relative_to(r.resolve()) for r in roots.values()):
            private_directory(path.parent, create=True)
            return
    raise ValueError("Use a new private directory outside the source")


def backup(roots: Mapping[str, Path], destination: Path) -> str:
    """Quiesce host and editors first. Retain the returned digest apart from the copy."""
    for root in roots.values():
        private_directory(root)
    _accounts(roots)
    _new_target(destination, roots)
    with TemporaryDirectory(dir=destination.parent) as tmp, ExitStack() as locks:
        stage = Path(tmp) / "snapshot"
        data = stage / "accounts"
        stage.mkdir(mode=0o700)
        for uid, root in sorted(roots.items()):
            locks.enter_context(exclusive(root / "db"))
        # Take all database write locks before copying any member. The backup API
        # uses separate read connections so it also sees committed WAL pages.
        stores = []
        vaults = {}
        for uid, root in sorted(roots.items()):
            vaults[uid] = _tree(root / "vault")
            if "Prime/" not in vaults[uid]:
                raise ValueError("Missing Prime directory")
            for name, kind in _STORES.items():
                path = root / "db" / name
                if not check_file(path):
                    if name == "prime.sqlite3":
                        raise ValueError("Missing database")
                    continue
                db = locks.enter_context(closing(connect(path)))
                db.execute("BEGIN IMMEDIATE")
                _validate(db, uid, kind)
                stores.append((uid, path))
        for uid, path in stores:
            target = data / uid / "db" / path.name
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(connect(path)) as reader, closing(sqlite3.connect(target)) as copy:
                reader.backup(copy)
        for uid, root in roots.items():
            source = root / "vault"
            target = data / uid / "vault"
            shutil.copytree(source, target, symlinks=True)
            if _tree(source) != vaults[uid] or _tree(target) != vaults[uid]:
                raise ValueError("Vault changed during backup")
        payload = json.dumps(
            {"version": 1, "owners": sorted(roots), "files": _tree(data)}, sort_keys=True
        ).encode()
        (stage / "manifest.json").write_bytes(payload)
        stage.rename(destination)
        return sha256(payload).hexdigest()


def _quarantine(roots: Mapping[str, Path]) -> None:
    """A backup cannot establish what happened after its cutoff. Never replay pending work."""
    store = SQLiteWorkStore(roots)
    for uid in roots:
        user = UserContext(uid, "offline-restore")
        for job in store.board(user):
            if job.plan.route is Route.INVESTIGATION:
                events = store.events(user, job.id)
                if job.status not in TERMINAL:
                    job.status = Status.CANCELLED
                    job.reply = "Restored. A new investigation needs approval."
                    store.append_revision(
                        job,
                        Event(
                            job.id,
                            "cancelled",
                            {
                                "version": 1,
                                "revision": len(events) + 1,
                                "data": json.dumps({"stop": "restored", "review": "archived"}),
                            },
                        ),
                        len(events),
                    )
                continue
            if job.status not in TERMINAL:
                if job.status is Status.DELEGATED:
                    job.in_flight = "forge"
                job.status = Status.BLOCKED
                job.approval_id = job.preview = ""
                job.approval_expires = 0
                job.reply = "Restored. Reconcile external receipts before issuing any new request."
                store.save(job, Event(job.id, "restore_blocked", {}))


def restore(
    source: Path, destination: Path, *, expected_digest: str, accounts: tuple[str, str]
) -> None:
    """Restore to new, quarantined roots only. The caller supplies trusted owner IDs and digest."""
    _accounts({uid: destination / uid for uid in accounts})
    private_directory(source)
    _new_target(destination, {"snapshot": source})
    manifest = source / "manifest.json"
    check_file(manifest)
    payload = manifest.read_bytes()
    if sha256(payload).hexdigest() != expected_digest:
        raise ValueError("Manifest digest mismatch")
    spec = json.loads(payload)
    if spec["version"] != 1 or spec["owners"] != sorted(accounts):
        raise ValueError("Incompatible snapshot")
    data = source / "accounts"
    if _tree(data) != spec["files"]:
        raise ValueError("Snapshot content mismatch")
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "accounts"
        shutil.copytree(data, stage, symlinks=True)
        stage.chmod(0o700)
        if _tree(stage) != spec["files"]:
            raise ValueError("Snapshot changed during restore")
        roots = {uid: stage / uid for uid in accounts}
        for uid, root in roots.items():
            root.chmod(0o700)
            (root / "db").chmod(0o700)
            for name, kind in _STORES.items():
                path = root / "db" / name
                if check_file(path):
                    with closing(connect(path)) as db:
                        _validate(db, uid, kind)
                elif name == "prime.sqlite3":
                    raise ValueError("Missing work board")
        _quarantine(roots)
        stage.rename(destination)
