"""Offline private Mac release tests. Git objects, assets and the GitHub API are fixtures."""

import base64
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import lab_private_release as lab

SHA = "a" * 40
VERSION = "0.5.0"
TAG = "lab-private-v" + VERSION
STAMP = "2026-12-18T10:20:30Z"
ENV = {
    "GITHUB_ACTOR_ID": "1",
    "GITHUB_RUN_ID": "42",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REPOSITORY": "markl2006/VIOLETT-",
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_REF_PROTECTED": "true",
    "GITHUB_SHA": SHA,
    "GITHUB_WORKFLOW_SHA": SHA,
    "APPROVED_SHA": SHA,
}
N = lab.NATIVE
KEY = base64.b64encode(b"untrusted comment: fixture\n" + base64.b64encode(b"Ed" + b"x" * 40))
UPDATER = {"pubkey": "", "requireSignedVersion": True, "allowDowngrades": False}
CONFIG = {
    "identifier": "com.violett.lab",
    "productName": "VIOLETT Lab",
    "version": VERSION,
    "build": {"frontendDist": "../dist"},
    "plugins": {"updater": UPDATER},
}


def fixture():
    return {
        lab.NOTES: b"Private update.\n",
        lab.LAB + "package.json": b'{"name":"violett-lab","version":"0.5.0"}',
        lab.LAB + "package-lock.json": b'{"version":"0.5.0","packages":{"":{"version":"0.5.0"}}}',
        N + "Cargo.toml": (
            b'[package]\nname="violett-lab"\nversion="0.5.0"\n[features]\nprivate-updates=[]\n'
        ),
        N + "Cargo.lock": b'[[package]]\nname="violett-lab"\nversion="0.5.0"\n',
        N + "build.rs": b"// build",
        N + "src/main.rs": b"// main",
        N + "src/module/file.rs": b"// nested",
        N + "icons/icon.png": b"\x89PNG\r\n\x1a\n",
        N + "icons/icon.icns": b"icns",
        **{p: b"# permissions" for p in lab.PERMISSIONS},
        N + "tauri.conf.json": json.dumps(CONFIG).encode(),
        N + "private-updater.pub": KEY + b"\n",
        lab.BENCHMARKS: b"{}",
        N + "examples/tool.rs": b"excluded",
        N + "src/payload.sh": b"excluded",
        N + "target/release/violett-lab": b"excluded",
    }


def source(blobs, modes=None, head=SHA):
    objects = {hashlib.sha256(data).hexdigest()[:40]: data for data in blobs.values()}
    entries = []
    for name, data in blobs.items():
        mode = (modes or {}).get(name, "100644")
        oid = hashlib.sha256(data).hexdigest()[:40]
        entries.append(f"{mode} blob {oid} {len(data)}\t{name}\0".encode())

    def git(root, *args):
        if args == ("rev-parse", "HEAD"):
            return head.encode()
        if args[:4] == ("ls-tree", "-rlz", SHA, "--"):
            return b"".join(entries)
        if args[:2] == ("cat-file", "blob"):
            return objects[args[2]]
        raise AssertionError(args)

    with patch.object(lab, "git", git):
        return lab.source(None, SHA)


class GitHub:
    def __init__(self):
        self.reviewer = 2
        self.branch = "main"
        self.environment = 3
        self.main = SHA
        self.tags = []
        self.history = []
        self.bad_upload = False
        self.immutable = True
        self.writes = []

    def __call__(self, path, method="GET", body=None):
        if method != "GET":
            self.writes.append((method, path))
        if path == "/branches/main":
            return {"protected": True, "commit": {"sha": self.main}}
        if path == "/environments/lab-private-release":
            return {
                "name": "lab-private-release",
                "id": 3,
                "deployment_branch_policy": {"custom_branch_policies": True},
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "reviewers": [2],
                        "prevent_self_review": True,
                    }
                ],
            }
        if path == "/environments/lab-private-release/deployment-branch-policies":
            return {"total_count": 1, "branch_policies": [{"type": "branch", "name": self.branch}]}
        if path == "/actions/runs/42/approvals":
            return [
                {
                    "state": "approved",
                    "user": {"id": self.reviewer},
                    "environments": [{"id": self.environment}],
                }
            ]
        if path == "/git/matching-refs/tags/" + TAG:
            return self.tags
        if path == "/releases?per_page=100&page=1":
            return self.history
        if (
            path == "/git/refs"
            and method == "POST"
            and body == {"ref": "refs/tags/" + TAG, "sha": SHA}
            and not self.tags
        ):
            self.tags.append(body)
            return {}
        if path == "/git/ref/tags/" + TAG:
            return {"object": {"sha": self.tags[0]["sha"]}}
        if path == "/releases" and method == "POST" and body["make_latest"] == "false":
            self.release = {**body, "id": 4, "assets": []}
            return self.release
        if path.startswith("/releases/4/assets?name=") and method == "POST":
            name = path.split("=")[1]
            digest = "sha256:" + hashlib.sha256(body).hexdigest()
            self.release["assets"].append(
                {
                    "name": name,
                    "size": len(body),
                    "state": "uploaded",
                    "digest": "bad" if self.bad_upload else digest,
                    "browser_download_url": f"{lab.DOWNLOAD}/download/{TAG}/{name}",
                }
            )
            return {}
        if path == "/releases/4":
            if method == "GET":
                return self.release
            if method == "PATCH" and body == {"draft": False, "make_latest": "false"}:
                self.release.update(body, immutable=self.immutable, published_at=STAMP)
                return self.release
        raise AssertionError(f"Unexpected {method} {path}")


class PrivateReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dist = self.temp / "dist"
        self.assets = self.dist / "assets"
        self.assets.mkdir(parents=True)
        (self.dist / "index.html").write_bytes(b"<html></html>")
        (self.assets / "index-ab_cd.js").write_bytes(b"// compiled")
        (self.assets / "index-x.css").write_bytes(b"/* styles */")
        self.release, self.blobs = source(fixture())
        self.expected = lab.contents(self.blobs, self.dist)
        self.signed = self.temp / "signed"
        lab.package(self.signed, self.expected)
        archive = (self.signed / lab.ARCHIVE).read_bytes()
        (self.signed / (lab.ARCHIVE + ".sig")).write_bytes(b"fixture")
        data = lab.metadata(self.release, archive, b"fixture", STAMP)
        (self.signed / lab.METADATA).write_bytes(data)
        (self.signed / (lab.METADATA + ".sig")).write_bytes(b"fixture")
        self.api = GitHub()

    def publish(self, **changes):
        lab.publish(self.release, self.signed, self.expected, {**ENV, **changes}, self.api)

    def test_exact_paths_modes_and_metadata(self):
        files = lab.assets(self.signed, self.release, self.expected)
        data = json.loads(files[lab.METADATA])
        self.assertEqual(
            set(data),
            {
                "version",
                "notes",
                "pub_date",
                "commit",
                "agent_protocol",
                "landscape",
                "sha256",
                "size",
                "platforms",
            },
        )
        self.assertEqual(data["commit"], SHA)
        self.assertEqual(data["sha256"], hashlib.sha256(files[lab.ARCHIVE]).hexdigest())
        platform = {
            "url": f"{lab.DOWNLOAD}/download/{TAG}/VIOLETT-Lab-source.tar.gz",
            "signature": "fixture",
        }
        self.assertEqual(data["platforms"], {"darwin-aarch64": platform, "darwin-x86_64": platform})
        with tarfile.open(fileobj=io.BytesIO(files[lab.ARCHIVE]), mode="r:gz") as archive:
            expected = lab.FIXED | {
                N + "src/module/file.rs",
                N + "permissions/history.toml",
                lab.DIST + "index.html",
                lab.DIST + "assets/index-ab_cd.js",
                lab.DIST + "assets/index-x.css",
            }
            self.assertEqual(archive.getnames(), sorted(expected))
            for entry in archive:
                self.assertTrue(entry.isfile() and entry.mode == 0o644)
                self.assertFalse(entry.linkname or entry.pax_headers or entry.mtime or entry.uid)
                if entry.name in self.blobs:
                    self.assertEqual(archive.extractfile(entry).read(), self.blobs[entry.name])

    def test_source_requires_private_pin_versions_and_approved_git_blobs(self):
        for field, value in (
            ("private-updater.pub", b""),
            ("private-updater.pub", b"bogus"),
            ("Cargo.lock", b'[[package]]\nname="violett-lab"\nversion="9.0.0"'),
            ("permissions/unreviewed.toml", b"# new permissions"),
            (
                "tauri.conf.json",
                json.dumps(
                    {
                        **CONFIG,
                        "plugins": {"updater": {**UPDATER, "pubkey": KEY.decode()}},
                    }
                ).encode(),
            ),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                source({**fixture(), N + field: value})
        with self.assertRaises(ValueError):
            source(fixture(), head="b" * 40)
        with self.assertRaises(ValueError):
            lab.check_identity(self.release, {"LAB_PRIVATE_UPDATER_PUBLIC_KEY": "wrong"})
        for mode in ("120000", "100755", "160000"):
            with self.assertRaises(ValueError):
                source(fixture(), {N + "src/main.rs": mode})
        for name in ("../escape", ".hidden", "bad\\path", "x..y", "tést", "a" * 235):
            with self.subTest(name=name), self.assertRaises(ValueError):
                source({**fixture(), N + "src/" + name + ".rs": b"malformed"})
        missing = fixture()
        del missing[lab.BENCHMARKS]
        with self.assertRaises(ValueError):
            source(missing)

    def test_reject_unexpected_assets_links_and_substitutions(self):
        digest = hashlib.sha256(self.expected).hexdigest()
        self.assertEqual(lab.checked_contents(self.blobs, self.dist, digest), self.expected)
        for name, body in (
            ("index.js.map", b"map"),
            (".secret.js", b"secret"),
            ("helper.sh", b"shell"),
            ("bad.js", b"#!shell"),
            ("bad.css", b"\0"),
        ):
            path = self.assets / name
            path.write_bytes(body)
            with self.subTest(name=name), self.assertRaises(ValueError):
                lab.contents(self.blobs, self.dist)
            path.unlink()
        (self.dist / "index.html").write_bytes(b"<html>substituted</html>")
        with self.assertRaisesRegex(ValueError, "content changed"):
            lab.checked_contents(self.blobs, self.dist, digest)
        with self.assertRaises(ValueError):
            lab.contents({**self.blobs, N + "src/MAIN.rs": b"case collision"}, self.dist)
        if os.name == "posix":
            (self.assets / "extra.js").symlink_to(self.dist / "index.html")
            with self.assertRaises(ValueError):
                lab.frontend(self.dist)

    def test_bound_compressed_expanded_and_individual_sizes(self):
        for constant in ("LIMIT", "MEMBER", "TOTAL", "COUNT"):
            with (
                self.subTest(constant=constant),
                patch.object(lab, constant, 1),
                self.assertRaises(ValueError),
            ):
                lab.package(self.temp / "small", lab.contents(self.blobs, self.dist))

    def test_tampering_and_trailing_members_block_publication(self):
        for name in (lab.METADATA, lab.ARCHIVE + ".sig", lab.ARCHIVE):
            path = self.signed / name
            data = path.read_bytes()
            path.write_bytes(data + (gzip.compress(b"x") if name == lab.ARCHIVE else b"changed"))
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.publish()
            path.write_bytes(data)
        (self.signed / "unrelated").write_bytes(b"extra")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.api.writes, [])

    def test_dispatch_and_review_are_independent_and_bound_to_main(self):
        for change in (
            {"GITHUB_REF": "refs/tags/" + TAG},
            {"GITHUB_REF_PROTECTED": "false"},
            {"GITHUB_RUN_ATTEMPT": "2"},
            {"GITHUB_EVENT_NAME": "push"},
            {"APPROVED_SHA": SHA[:7]},
            {"GITHUB_WORKFLOW_SHA": "b" * 40},
        ):
            with self.assertRaises(ValueError):
                self.publish(**change)
        for field, value in (
            ("reviewer", 1),
            ("branch", "*"),
            ("environment", 4),
            ("main", "c" * 40),
        ):
            self.api = GitHub()
            setattr(self.api, field, value)
            with self.assertRaises(ValueError):
                self.publish()
            self.assertFalse(self.api.writes)

    def test_private_versions_and_tags_increase_independently(self):
        self.api.history = [{"tag_name": name} for name in ("lab-v9.0.0", "lab-agent-v9.0.0")]
        lab.check_version(self.release, self.api)
        for tag in (TAG, "lab-private-v1.0.0"):
            self.api.history = [{"tag_name": tag, "draft": tag == TAG, "prerelease": False}]
            with self.assertRaises(ValueError):
                self.publish()
        self.api.history = []
        self.api.tags = [{"ref": "refs/tags/" + TAG}]
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.api.writes)

    def test_publish_verified_new_draft_without_becoming_latest(self):
        self.publish()
        self.assertTrue(self.api.release["immutable"])
        self.assertEqual(self.api.release["make_latest"], "false")
        self.assertEqual(self.api.release["target_commitish"], SHA)
        self.assertEqual(self.api.release["tag_name"], TAG)
        self.assertEqual({item["name"] for item in self.api.release["assets"]}, set(lab.ASSETS))

    def test_workflow_commands_use_same_build_and_reject_a_replaced_artifact(self):
        root = self.temp / "checkout"
        runner = self.temp / "runner"
        runner.mkdir()
        output = runner / "outputs"
        shutil.copytree(self.dist, root / lab.DIST)
        shutil.copytree(self.dist, runner / "frontend")
        env = {
            **ENV,
            "RUNNER_TEMP": str(runner),
            "GITHUB_OUTPUT": str(output),
            "LAB_PRIVATE_UPDATER_PUBLIC_KEY": KEY.decode(),
        }
        with (
            patch.object(lab, "ROOT", root),
            patch.object(lab, "source", return_value=(self.release, self.blobs)),
            patch.object(lab, "github", self.api),
            patch.object(lab.os, "environ", env),
        ):
            lab.main("preflight")
            lab.main("frontend")
            env["EXPECTED_DIGEST"] = output.read_text().strip().removeprefix("digest=")
            lab.main("prepare")
            self.assertIn("version=" + VERSION, output.read_text().splitlines())
            signed = runner / "signed"
            (signed / (lab.ARCHIVE + ".sig")).write_bytes(b"archive signature fixture")
            lab.main("metadata")
            (signed / (lab.METADATA + ".sig")).write_bytes(b"metadata signature fixture")
            lab.main("verify")
            (runner / "frontend/index.html").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "content changed"):
                lab.main("publish")
            self.assertFalse(self.api.writes)

    def test_failed_upload_remains_draft_and_mutable_publication_is_flagged(self):
        self.api.bad_upload = True
        with self.assertRaisesRegex(ValueError, "upload mismatch"):
            self.publish()
        self.assertTrue(self.api.release["draft"])
        self.api = GitHub()
        self.api.immutable = False
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.publish()

    def test_workflow_isolation(self):
        text = (lab.ROOT / ".github/workflows/lab-private-release.yml").read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"^  (\w+):$", text.split("permissions:")[0], re.MULTILINE),
            ["workflow_dispatch"],
        )
        for action in re.findall(r"uses: (\S+)", text):
            self.assertRegex(action, r"^actions/[\w-]+@[a-f0-9]{40}$")
        build, sign, verify, publish = re.split(
            r"^  (?:sign|verify|publish):$", text, flags=re.MULTILINE
        )
        self.assertNotIn("secrets.", build + verify + publish)
        self.assertNotIn("contents: write", build + sign + verify)
        self.assertNotRegex(text, r"APPLE_|lab-macos-release|lab-agent-release|lab_release_macos")
        self.assertIn("environment: lab-private-release", sign)
        self.assertIn("npm ci --ignore-scripts", sign)
        self.assertLess(sign.index("release.py prepare"), sign.index("secrets."))
        self.assertEqual(sign.count('signer sign --app-version "$VERSION"'), 2)
        self.assertIn("--features private-updates --example verify-private", verify)
        self.assertIn('"$GITHUB_SHA" --build-local', verify)
        self.assertIn("needs: [build, sign, verify]", publish)
        self.assertIn("contents: write", publish)
        for job in (sign, verify, publish):
            self.assertIn("artifact-ids: " + "$" + "{{ needs.build.outputs.artifact }}", job)
            self.assertIn("needs.build.outputs.digest", job)
            self.assertEqual(job.count("digest-mismatch: error"), job.count("download-artifact@"))
