"""Offline policy, packaging, checkout and lifecycle. Never execute a fixture checkout."""

import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from textwrap import dedent
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
with patch.object(sys, "path", [str(HERE), str(ROOT), str(ROOT / "services/lab-agent"), *sys.path]):
    import releases as r
    import slots
    import supervise as sv
    from lab_agent import Agent, Config, Server
    from lab_agent.management import Management
    from state import Slot, State

    from scripts import lab_agent_release as package


class Signed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.private = Ed25519PrivateKey.generate()
        self.pin = self.private.public_key().public_bytes_raw().hex()
        self.now = int(time.time())
        self.data = b"artifact"

    def release(self, **edits):
        fields = {
            **r.IDENTITY,
            "commit": "a" * 40,
            "size": len(self.data),
            "sha256": r.digest(self.data),
            "version": "1.0.0",
            "min_mac": "0.4.0",
            "issued": self.now,
            "expires": self.now + 600,
            "notes": "Fixes",
            "lock_sha256": "1" * 64,
            "project_sha256": "2" * 64,
            **edits,
        }
        raw = json.dumps(fields).encode()
        return r.verify(self.pin, raw, self.private.sign(raw))


class ChannelTests(Signed):
    def test_wrong_key_mutation_size_and_expiration(self):
        signed = self.release()
        for key, raw, signature in (
            ("", signed.raw, signed.signature),
            ("0" * 64, signed.raw, signed.signature),
            ("f" * 64, signed.raw, signed.signature),
            (self.pin, signed.raw + b" ", signed.signature),
            (self.pin, signed.raw, signed.signature[:-1]),
        ):
            with self.assertRaises(r.Refused):
                r.verify(key, raw, signature)
        for payload in (b"tampered", self.data + b"x", self.data[:-1]):
            with self.assertRaises(r.Refused):
                signed.verify_bundle(payload)
        with self.assertRaisesRegex(r.Refused, "expired"):
            self.release(expires=self.now - 1, issued=self.now - 500).fresh()
        with self.assertRaisesRegex(r.Refused, "expired"):
            self.release(issued=self.now + 300).fresh()

    def test_even_a_valid_signature_cannot_extend_authority(self):
        for bad in (
            {"url": "file:///"},
            {"ref": "refs/pull/1/head"},
            {"command": "x"},
            {"channel": "dev"},
            {"protocol": True},
            {"journal": 2},
            {"schema": 1.0},
            {"size": r.LIMIT + 1},
            {"version": "1.2.3-rc"},
            {"min_mac": "v1"},
            {"commit": "../"},
            {"notes": "\u202e"},
            {"python": "3.14"},
            {"expires": self.now + 31 * 86400},
            {"lock_sha256": "A" * 64},
        ):
            with self.subTest(bad=bad), self.assertRaises(r.Refused):
                self.release(**bad)
        raw = self.release().raw.replace(b"{", b'{"commit":"duplicate",')
        with self.assertRaises(r.Refused):
            r.verify(self.pin, raw, self.private.sign(raw))

    def test_fixed_immutable_discovery_never_uses_latest_or_branch_urls(self):
        release = self.release(version="1.10.0")
        tag = "lab-agent-v1.10.0"
        entry = {
            "immutable": True,
            "draft": False,
            "prerelease": False,
            "published_at": "2026-10-01",
            "tag_name": tag,
            "target_commitish": release.fields["commit"],
            "assets": [
                {"name": name, "browser_download_url": r.asset(tag, name), "state": "uploaded"}
                for name in (r.MANIFEST, r.SIGNATURE, r.BUNDLE)
            ],
        }
        responses = {
            r.asset(tag, r.MANIFEST): release.raw,
            r.asset(tag, r.SIGNATURE): release.signature,
            r.asset(tag, r.BUNDLE): self.data,
        }

        def feed(*entries):
            responses[r.INDEX] = json.dumps(entries).encode()
            return r.discover(self.pin)

        with patch.object(r, "get", side_effect=lambda url, limit: responses[url]):
            self.assertIsNone(
                feed(
                    {**entry, "draft": True},
                    {**entry, "prerelease": True},
                    {**entry, "tag_name": "refs/pull/8/head"},
                    {**entry, "tag_name": "lab-v9.0.0"},
                )
            )
            found = feed(entry, {**entry, "tag_name": "lab-agent-v1.9.0"})
            self.assertEqual(found.offer["id"], release.id)
            self.assertEqual(r.download(found), self.data)
            for bad in (
                {"assets": []},
                {"immutable": False},
                {"target_commitish": "main"},
                {"tag_name": "lab-agent-v1.9.0", "assets": entry["assets"]},
            ):
                with self.assertRaises(r.Refused):
                    feed({**entry, **bad})
            entry["assets"][0]["browser_download_url"] = "https://example.invalid/pr"
            with self.assertRaises(r.Refused):
                feed(entry)

    def test_bounded_transfer_and_redirect_policy(self):
        def response(code, data, **headers):
            stream = io.BytesIO(data)
            stream.status = code
            stream.getheader = headers.get
            stream.chunked = False
            return stream

        origin = r.asset("lab-agent-v1.0.0", r.MANIFEST)
        with patch.object(r.http.client, "HTTPSConnection") as connect:
            replies = connect.return_value.getresponse
            for target in (
                "http://github.com",
                "https://github.com/u",
                "https://127.0.0.1/",
                "https://release-assets.githubusercontent.com@evil.invalid/file",
            ):
                replies.return_value = response(302, b"", Location=target)
                with self.assertRaisesRegex(r.Refused, "bad_origin"):
                    r.get(origin, 4)
            replies.return_value = response(200, b"12345")
            with self.assertRaisesRegex(r.Refused, "bad_size"):
                r.get(origin, 4)
            replies.side_effect = [
                response(
                    302, b"", Location="https://release-assets.githubusercontent.com/file?sig=test"
                ),
                response(200, b"1234"),
            ]
            self.assertEqual(r.get(origin, 4), b"1234")

    def test_unsafe_tree_entries(self):
        def record(path, mode=b"100644"):
            return mode + b" blob " + b"a" * 40 + b" 2\t" + path + b"\0"

        for path in (
            b"../outside",
            b"AUX.py",
            b"foo /x",
            b".git/hooks",
            b"test:stream",
            b"C:\\test",
            b"foo~1",
            b"runtime/local",
            b"/abs",
        ):
            with self.assertRaises(r.Refused):
                slots.files(record(path))
        for item in (
            record(b"__pycache__/code.pyc"),
            record(b"link", b"120000"),
            record(b"sub", b"160000"),
            record(b"case/F") + record(b"Case/f"),
        ):
            with self.assertRaises(r.Refused):
                slots.files(item)

    def test_real_release_producer_to_verifier_and_clean_slot(self):
        repo = self.tmp / "controller"
        repo.mkdir()
        git = Path(shutil.which("git")).resolve()

        def run(*args):
            return slots.command(git, repo, *args)

        run("init", "--template=", "--object-format=sha1")
        for path, data in {
            "services/lab-supervisor/public-key.hex": self.pin.encode(),
            "services/lab-agent/agent.py": b"# inert fixture\n",
            "services/lab-agent/release.json": b'{"notes":"Test","version":"1.0.0","min_mac":"0.4.0"}',
            "uv.lock": b"lock\n",
            "pyproject.toml": b"project\n",
        }.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_bytes(data)
        run("add", ".")
        run(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "Fixture",
        )
        sha = run("rev-parse", "HEAD").strip().decode()
        key, info = package.source(repo, sha)
        out = self.tmp / "assets"
        package.package(repo, out, info, self.now)
        raw = (out / r.MANIFEST).read_bytes()
        release = r.verify(key, raw, self.private.sign(raw))
        bundle = (out / r.BUNDLE).read_bytes()
        store = slots.Slots(self.tmp, repo, git)
        with self.assertRaisesRegex(r.Refused, "artifact_mismatch"):
            store.stage(release, bundle[:-1])
        with (
            closing(State(":memory:", self.pin)) as state,
            patch.object(r, "discover", return_value=release) as discovery,
            patch.object(r, "download", return_value=bundle),
        ):
            service = sv.Supervisor(store, state)
            with self.assertRaisesRegex(r.Refused, "controller_mismatch"):
                service.install("main")
            extra = repo / "extra.py"
            extra.write_bytes(b"# untracked")
            with self.assertRaisesRegex(r.Refused, "controller_mismatch"):
                service.install(sha)
            extra.unlink()
            discovery.assert_not_called()
            service.install(sha)
            with self.assertRaisesRegex(r.Refused, "already_installed"):
                service.install(sha)
            name = state.recover().name
        path = store.verify(name, release)
        self.assertFalse(slots.command(git, path, "status", "--porcelain"))
        cache = path / "services/lab-agent/__pycache__/agent.pyc"
        cache.parent.mkdir()
        cache.write_bytes(b"injected")
        with self.assertRaisesRegex(r.Refused, "checkout_changed"):
            store.verify(name, release)
        cache.unlink()
        (path / "services/lab-agent/agent.py").write_bytes(b"altered")
        with self.assertRaisesRegex(r.Refused, "checkout_changed"):
            store.verify(name, release)
        (repo / "uv.lock").write_bytes(b"new lock\n")
        with self.assertRaisesRegex(r.Refused, "runtime_update_required"):
            store.stage(release, bundle)

    def test_drive_and_reparse_guards(self):
        kernel = Mock()
        kernel.GetDriveTypeW.return_value = 4  # mapped network drive
        with self.assertRaisesRegex(r.Refused, "private_ntfs_required"):
            sv.check_volume(self.tmp, kernel)
        kernel.GetDriveTypeW.return_value = 3

        def filesystem(*args):
            args[-2].value = "NTFS"
            return True

        kernel.GetVolumeInformationW.side_effect = filesystem
        sv.check_volume(self.tmp, kernel)
        with (
            patch.object(Path, "lstat", return_value=Mock(st_mode=0, st_file_attributes=1024)),
            self.assertRaisesRegex(r.Refused, "unsafe_path"),
        ):
            slots.local(self.tmp)


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = directory / "journal.sqlite3"

    def test_first_read_recovers_interrupted_agent_write(self):
        with closing(Agent(self.path, Config("a" * 40, "c" * 64))) as agent:
            token = agent.pair({"code": agent.begin_pair()})
            owner = agent.owner
        # Spill uncommitted pages, then exit only the disposable writer without
        # closing SQLite. This leaves a genuine hot journal on the test database.
        program = dedent('''
            import os, sqlite3, sys
            db = sqlite3.connect(sys.argv[1])
            db.executescript("""
                PRAGMA journal_mode=DELETE;
                PRAGMA synchronous=FULL;
                PRAGMA cache_size=2;
                PRAGMA cache_spill=ON;
                BEGIN IMMEDIATE;
                DELETE FROM pairing;
                CREATE TABLE spill(payload BLOB);
            """)
            db.executemany("INSERT INTO spill VALUES (zeroblob(4096))", [()] * 64)
            os._exit(0)
        ''')
        subprocess.run(
            [sys.executable, "-I", "-B", "-c", program, str(self.path)],
            cwd=self.path.parent,
            env=slots.environment(Path(sys.executable)),
            stdin=subprocess.DEVNULL,
            timeout=15,
            check=True,
        )
        sidecar = self.path.with_name(self.path.name + "-journal")
        self.assertTrue(sidecar.is_file())
        with (
            closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db,
            self.assertRaises(sqlite3.OperationalError),
        ):
            db.execute("PRAGMA user_version").fetchone()
        sv.check_paired_journal(self.path)
        self.assertFalse(sidecar.exists())
        with closing(Agent(self.path, Config("a" * 40, "c" * 64))) as agent:
            self.assertEqual(agent.owner, owner)
            agent.authenticate("Bearer " + token)
            self.assertFalse(
                agent.db.execute("SELECT 1 FROM sqlite_schema WHERE name='spill'").fetchone()
            )

    def test_recovery_never_creates_or_replaces_an_unpaired_journal(self):
        with self.assertRaises(sqlite3.OperationalError):
            sv.check_paired_journal(self.path)
        self.assertFalse(self.path.exists())
        with closing(Agent(self.path, Config("a" * 40, "c" * 64))):
            pass
        before = self.path.read_bytes()
        with self.assertRaisesRegex(r.Refused, "paired_journal_required"):
            sv.check_paired_journal(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_recovery_rejects_reparse_points_before_opening_sqlite(self):
        real_stat = Path.lstat
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = self.path.with_name(self.path.name + suffix)

            def lstat(path, target=sidecar):
                if path == target:
                    return Mock(st_mode=0, st_file_attributes=1024)
                return real_stat(path)

            with (
                self.subTest(suffix=suffix),
                patch.object(Path, "lstat", lstat),
                patch.object(sqlite3, "connect") as connect,
                self.assertRaisesRegex(r.Refused, "unsafe_path"),
            ):
                sv.check_paired_journal(self.path)
            connect.assert_not_called()


class ActivationTests(Signed):
    def setUp(self):
        super().setUp()
        self.current = self.release()
        self.new = self.release(version="1.1.0", commit="b" * 40)
        self.path = self.tmp / "activation.sqlite3"
        self.state = self.enterContext(closing(State(self.path, self.pin)))
        self.good = Slot("1" * 16, self.current)
        self.trial = Slot("2" * 16, self.new)
        self.state.install(self.good)
        self.disk = Mock()
        self.disk.stage.return_value = self.trial.name
        self.service = sv.Supervisor(self.disk, self.state)
        self.feed = self.enterContext(patch.object(r, "discover", return_value=self.new))
        self.download = self.enterContext(patch.object(r, "download", return_value=self.data))
        self.approval = {"event": "approve", "id": self.new.id, "mac": "0.4.0"}
        self.proof = {
            "event": "handshake",
            "challenge": "1" * 32,
            "version": "1.1.0",
            "protocol": 1,
            "commit": "b" * 40,
            "mac": "0.4.0",
        }
        self.ready = {"event": "ready", "challenge": "1" * 32}

    def test_interrupted_trial_restores_prior_without_lowering_high_water(self):
        self.state.begin(self.trial)
        with closing(State(self.path, self.pin)) as restarted:
            self.assertEqual(restarted.recover(), self.good)
            self.assertEqual(restarted.channel()[3], "interrupted")
            self.assertIsNone(restarted.load("trial"))
            self.assertFalse(restarted.consider(self.new))
            for forbidden in (
                self.current,
                self.release(version="1.0.9"),
                self.release(version="1.1.0", notes="different"),
            ):
                with self.assertRaises(r.Refused):
                    restarted.consider(forbidden)
            higher = self.release(version="1.1.1")
            self.assertTrue(restarted.consider(higher))
            self.assertEqual(restarted.recover(), self.good)
            with self.assertRaises(r.Refused):
                restarted.consider(self.new)
            self.assertEqual(
                restarted.db.execute("SELECT operation FROM audit ORDER BY rowid").fetchall(),
                [("initial_install",), ("approved",), ("rollback",)],
            )

    def test_expiration_applies_to_installation_not_last_good_on_reboot(self):
        with patch.object(r.time, "time", return_value=self.now + 601):
            self.assertEqual(self.state.recover(), self.good)
            with self.assertRaisesRegex(r.Refused, "expired"):
                self.state.begin(self.trial)

    def test_automatic_discovery_never_installs_and_rechecks_on_approval(self):
        self.service.child = old = Mock()
        self.service.poll()
        old.report.assert_called_with(sv.status("available", release=self.new))
        self.download.assert_not_called()
        self.service.approve({**self.approval, "url": "untrusted"})
        self.service.approve({**self.approval, "mac": "0.2.0"})
        self.feed.return_value = self.release(version="1.2.0")
        self.service.approve(self.approval)
        self.download.assert_not_called()
        self.disk.stage.assert_not_called()
        old.close.assert_not_called()
        old.report.assert_called_with(sv.status("error", "stale_offer"), reset=True)
        self.assertEqual(self.state.recover(), self.good)

    def test_offline_feed_and_staging_failure_keep_serving(self):
        self.service.child = old = Mock()
        self.feed.side_effect = OSError()
        self.service.poll()
        old.report.assert_called_with(sv.status("error", "update_failed"))
        self.feed.side_effect = None
        self.service.poll()
        self.disk.stage.side_effect = r.Refused("storage_limit")
        self.service.approve(self.approval)
        old.report.assert_called_with(sv.status("error", "storage_limit"), reset=True)
        old.close.assert_not_called()
        self.assertEqual(self.state.recover(), self.good)

    def test_missing_mac_exit_or_wrong_handshake_rolls_back_automatically(self):
        for failure, events, clock in (
            ("handshake_timeout", [None], [0, 1, 125]),
            ("handshake_mismatch", [{**self.proof, "commit": "d" * 40}], [0, 1]),
            ("handshake_mismatch", [{**self.proof, "mac": "1.5.1"}], [0, 1]),
            (
                "agent_restarted",
                [self.proof, {**self.proof, "challenge": "2" * 32}],
                [0, 1, 1, 2, 6],
            ),
            (
                "agent_exited",
                [self.proof, self.proof, r.Refused("agent_exited")],
                [0, 1, 1, 2, 6, 7, 8],
            ),
        ):
            with self.subTest(failure=failure), closing(State(":memory:", self.pin)) as db:
                db.install(self.good)
                service = sv.Supervisor(self.disk, db)
                service.child = old = Mock()
                service.poll()
                candidate, restored = Mock(), Mock()
                candidate.next.side_effect = events
                with (
                    patch.object(sv, "Child", side_effect=[candidate, restored]) as launch,
                    patch.object(sv.time, "monotonic", side_effect=clock),
                ):
                    service.approve(self.approval)
                old.close.assert_called_once()
                candidate.close.assert_called_once()
                self.assertIs(service.child, restored)
                launch.assert_called_with(
                    self.disk, self.good, sv.status("rolled_back", failure), None
                )
                self.assertEqual(db.recover(), self.good)
                self.assertFalse(db.consider(self.new))

    def test_success_commits_after_health_and_recovers_dropped_final_notification(self):
        self.service.child = old = Mock()
        self.service.poll()
        candidate, reopened = Mock(), Mock()
        candidate.next.side_effect = [self.proof, self.proof, self.ready]
        candidate.report.side_effect = BrokenPipeError()
        with (
            patch.object(sv, "Child", side_effect=[candidate, reopened]) as launch,
            patch.object(sv.time, "monotonic", side_effect=[0, 1, 1, 2, 6, 7, 8]),
        ):
            self.service.approve(self.approval)
        old.close.assert_called_once()
        candidate.send.assert_called_once_with({"prepare": True})
        launch.assert_called_with(self.disk, self.trial, sv.status("idle"), None)
        self.assertEqual(self.state.recover(), self.trial)
        self.assertIsNone(self.state.load("trial"))
        self.assertFalse(self.state.consider(self.new))

    def test_agent_restart_keeps_owner_model_and_completed_journal(self):
        path = self.tmp / "journal.sqlite3"
        config = Config("a" * 40, "c" * 64)

        def runner(*_):
            return {"tests": 1, "outcome": "OK", "exit_code": 0, "platform": "win32"}

        with closing(Agent(path, config, runner)) as old:
            token = old.pair({"code": old.begin_pair()})
            old.start(
                {
                    "id": "1" * 32,
                    "settings": {
                        "suite": "compatibility",
                        "context": 8192,
                        "seed": 313,
                        "repeats": 1,
                        "model": config.model,
                        "configuration": "baseline",
                    },
                }
            )
            old.worker.join(2)
            history = old.events("1" * 32, 0)
            owner = old.owner
        for commit in ("b" * 40, "a" * 40):
            with closing(Agent(path, Config(commit, config.digest, config.model))) as agent:
                agent.authenticate("Bearer " + token)
                self.assertEqual((agent.owner, agent.health()["digest"]), (owner, config.digest))
                self.assertEqual(agent.events("1" * 32, 0), history)
                self.assertEqual(agent.health()["latest"]["status"], "succeeded")
                managed = Management(
                    agent,
                    {
                        "version": "1.0.0",
                        "min_mac": "0.4.0",
                        "supervisor_version": "1.0.0",
                        "status": sv.status("verifying"),
                    },
                    lambda _: None,
                )
                self.assertFalse(managed.can_run())
                managed.exchange({**managed.identity, "mac": "0.4.0"}, approve=False)
                self.assertFalse(managed.can_run())
                managed.update(sv.status("idle"))
                self.assertTrue(managed.can_run())

    def test_exclusive_listener_survives_child_replacement(self):
        with (
            socket.socket() as listener,
            closing(Agent(":memory:", Config("a" * 40, "d" * 64))) as agent,
        ):
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            address = listener.getsockname()
            for _ in range(2):
                shared = (
                    socket.fromshare(listener.share(os.getpid()))
                    if os.name == "nt"
                    else listener.dup()
                )
                with (
                    Server(agent, port=address[1], listener=shared) as server,
                    socket.create_connection(address, timeout=3) as client,
                ):
                    client.sendall(b"GET /v1/health HTTP/1.0\r\n\r\n")
                    server.handle_request()
                    self.assertIn(b"403", client.recv(1024))
                with socket.socket() as other, self.assertRaises(OSError):
                    other.bind(address)
