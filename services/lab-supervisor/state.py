"""Crash-safe activation journal separate from the Windows run and pairing database."""

import sqlite3
import time
from dataclasses import dataclass

from releases import Release, check, verify, version


@dataclass(frozen=True)
class Slot:
    name: str
    release: Release


class State:
    def __init__(self, path, public_key):
        self.key = public_key
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA trusted_schema=OFF;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS slots (
              role TEXT PRIMARY KEY CHECK(role IN ('good','trial')),
              name TEXT UNIQUE NOT NULL, manifest BLOB NOT NULL, signature BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS channel (
              id INTEGER PRIMARY KEY CHECK(id=1), highest TEXT NOT NULL, digest TEXT NOT NULL,
              attempted TEXT NOT NULL, notice TEXT
            );
            CREATE TABLE IF NOT EXISTS audit (
              utc INTEGER NOT NULL, operation TEXT NOT NULL, slot TEXT NOT NULL,
              version TEXT NOT NULL, release TEXT NOT NULL, reason TEXT
            );
        """)
        check(self.db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "state_error")

    def close(self):
        self.db.close()

    def _log(self, event, slot, reason=None):
        release = slot.release
        self.db.execute(
            "INSERT INTO audit VALUES (?,?,?,?,?,?)",
            (
                int(time.time()),
                event,
                slot.name,
                release.fields["version"],
                release.id,
                reason,
            ),
        )

    def _add(self, role, slot):
        self.db.execute(
            "INSERT INTO slots VALUES (?,?,?,?)",
            (role, slot.name, slot.release.raw, slot.release.signature),
        )

    def load(self, role):
        row = self.db.execute(
            "SELECT name, manifest, signature FROM slots WHERE role=?", (role,)
        ).fetchone()
        return Slot(row[0], verify(self.key, row[1], row[2])) if row else None

    def install(self, slot):
        slot.release.fresh()
        number = slot.release.fields["version"]
        with self.db:
            self.db.execute(
                "INSERT INTO channel VALUES (1,?,?,?,NULL)", (number, slot.release.id, number)
            )
            self._add("good", slot)
            self._log("initial_install", slot)

    def channel(self):
        data = self.db.execute("SELECT highest, digest, attempted, notice FROM channel").fetchone()
        check(data and version(data[0]) >= version(data[2]), "state_error")
        return data

    def consider(self, release):
        highest, identity, attempted, _ = self.channel()
        target = release.fields["version"]
        check(version(target) >= version(highest), "downgrade_blocked")
        if target == highest:
            check(identity == release.id, "release_changed")
        if version(target) <= version(attempted):
            return False
        release.fresh()
        with self.db:
            self.db.execute("UPDATE channel SET highest=?, digest=?", (target, release.id))
        return True

    def begin(self, slot):
        check(self.consider(slot.release), "downgrade_blocked")
        with self.db:
            self._add("trial", slot)
            self.db.execute("UPDATE channel SET attempted=?", (slot.release.fields["version"],))
            self._log("approved", slot)

    def commit(self):
        trial = self.load("trial")
        check(trial, "state_error")
        with self.db:
            self.db.execute("DELETE FROM slots WHERE role='good'")
            self.db.execute("UPDATE slots SET role='good' WHERE role='trial'")
            self.db.execute("UPDATE channel SET notice=NULL")
            self._log("healthy", trial)

    def recover(self, reason="interrupted"):
        good = self.load("good")
        check(good, "install_required")
        trial = self.load("trial")
        _, _, attempted, _ = self.channel()
        if trial:
            check(
                attempted == trial.release.fields["version"]
                and version(attempted) > version(good.release.fields["version"]),
                "state_error",
            )
            with self.db:
                self.db.execute("DELETE FROM slots WHERE role='trial'")
                self.db.execute("UPDATE channel SET notice=?", (reason,))
                self._log("rollback", trial, reason)
        return good
