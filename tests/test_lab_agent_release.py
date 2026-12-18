"""No service, account or real signing key. Temporary history and in-memory GitHub only."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import lab_agent_release as release

VERSION = "1.0.0"
TAG = "lab-agent-v" + VERSION
NOW = 1_800_000_000
SETTINGS = {"version": VERSION, "min_mac": "0.4.0", "notes": "First line.\nAnother line."}


def context(sha):
    return {
        "GITHUB_ACTOR_ID": "1",
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_REPOSITORY": release.REPO,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REF_PROTECTED": "true",
        "GITHUB_SHA": sha,
        "GITHUB_WORKFLOW_SHA": sha,
        "APPROVED_SHA": sha,
    }


class FakeGitHub:
    def __init__(self, sha):
        self.sha = sha
        self.branch = "main"
        self.reviewer = 2
        self.protection = True
        self.tags = []
        self.history = []
        self.writes = []
        self.bad_upload = False
        self.immutable = True

    def __call__(self, path, method="GET", body=None):
        if method != "GET":
            self.writes.append((method, path))
        if path == "/branches/main":
            return {"protected": True, "commit": {"sha": self.sha}}
        if path == "/environments/lab-agent-release":
            return {
                "name": "lab-agent-release",
                "id": 3,
                "deployment_branch_policy": {"custom_branch_policies": True},
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "reviewers": [2],
                        "prevent_self_review": self.protection,
                    }
                ],
            }
        if path == "/environments/lab-agent-release/deployment-branch-policies":
            return {"total_count": 1, "branch_policies": [{"name": self.branch, "type": "branch"}]}
        if path == "/actions/runs/123/approvals":
            return [
                {
                    "state": "approved",
                    "user": {"id": self.reviewer},
                    "environments": [{"id": 3}],
                }
            ]
        if path == "/git/matching-refs/tags/" + TAG:
            return self.tags
        if path == "/releases?per_page=100&page=1":
            return self.history
        if (
            path == "/git/refs"
            and method == "POST"
            and body == {"ref": "refs/tags/" + TAG, "sha": self.sha}
            and not self.tags
        ):
            self.tags.append(body)
            return {}
        if path == "/git/ref/tags/" + TAG:
            return {"object": {"sha": self.tags[0]["sha"]}}
        if path == "/releases" and method == "POST" and body["make_latest"] == "false":
            self.record = {**body, "assets": [], "id": 4}
            return self.record
        if path.startswith("/releases/4/assets?name=") and method == "POST":
            name = path.split("=")[1]
            base_url = f"https://github.com/{release.REPO}/releases/download"
            digest = "sha256:" + hashlib.sha256(body).hexdigest()
            self.record["assets"].append(
                {
                    "name": name,
                    "size": len(body),
                    "state": "uploaded",
                    "digest": "broken" if self.bad_upload else digest,
                    "browser_download_url": f"{base_url}/{TAG}/{name}",
                }
            )
            return {}
        if path == "/releases/4":
            if method == "GET":
                return self.record
            if method == "PATCH" and body == {"draft": False, "make_latest": "false"}:
                self.record.update(body, immutable=self.immutable, published_at="2027-01-15")
                return self.record
        raise AssertionError(f"Unexpected {method} request to {path}")


class PolicyTests(unittest.TestCase):
    def test_manual_protected_main_and_independent_approval(self):
        sha = "a" * 40
        api = FakeGitHub(sha)
        fields = context(sha)
        release.check_context(fields, api)
        release.authorize(fields, api)
        for change in (
            {"GITHUB_EVENT_NAME": "push"},
            {"GITHUB_REF": "refs/tags/" + TAG},
            {"GITHUB_REF_PROTECTED": "false"},
            {"APPROVED_SHA": sha[:8]},
            {"GITHUB_WORKFLOW_SHA": "f" * 40},
            {"GITHUB_RUN_ATTEMPT": "2"},
        ):
            with self.assertRaises(ValueError):
                release.check_context({**fields, **change}, api)
        for field, value in (("reviewer", 1), ("branch", "*"), ("protection", False)):
            api = FakeGitHub(sha)
            setattr(api, field, value)
            with self.assertRaises(ValueError):
                release.authorize(fields, api)

    def test_new_stable_agent_tags_only(self):
        api = FakeGitHub("a" * 40)
        api.history = [{"tag_name": "lab-v99.0.0"}]
        self.assertEqual(release.check_version(SETTINGS, api), TAG)
        for value in ("01.0.0", "1.2", "1.2.3-beta", "1.2.3+build", "1.0.100000", "1.0.٣"):
            with self.assertRaises(ValueError):
                release.version(value)
        for tag in (TAG, "lab-agent-v1.2.0"):
            api.history = [{"tag_name": tag, "draft": tag == TAG, "prerelease": False}]
            with self.assertRaises(ValueError):
                release.check_version(SETTINGS, api)
        api.history = []
        api.tags = [{"ref": "refs/tags/" + TAG}]
        with self.assertRaises(ValueError):
            release.check_version(SETTINGS, api)
        self.assertFalse(api.writes)

    def test_workflow_isolation(self):
        path = release.ROOT / ".github/workflows/lab-agent-release.yml"
        text = path.read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"^  (\w+):$", text.split("permissions:")[0], re.MULTILINE),
            ["workflow_dispatch"],
        )
        for action in re.findall(r"uses: (\S+)", text):
            self.assertRegex(action, r"^actions/[\w-]+@[a-f0-9]{40}$")
        read, remainder = text.split("\n  sign:\n")
        signing, publishing = remainder.split("\n  publish:\n")
        self.assertNotIn("secrets.", read + publishing)
        self.assertNotIn("contents: write", read + signing)
        self.assertIn("contents: write", publishing)
        self.assertIn("environment: lab-agent-release", signing)
        self.assertIn("fetch-depth: 0", signing)
        self.assertLess(signing.index("release.py prepare"), signing.index("secrets."))
        self.assertLess(signing.index("release.py verify"), signing.index("upload-artifact"))
        self.assertNotIn("lab-macos-release", text)


class SignedBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "posix" or not shutil.which("git"):
            raise unittest.SkipTest("The signing workflow uses POSIX Git and OpenSSL 3")
        for exe in (shutil.which("openssl"), "/opt/homebrew/opt/openssl@3/bin/openssl"):
            if not exe or not Path(exe).is_file():
                continue
            if release.run([exe, "version"]).startswith(b"OpenSSL 3."):
                cls.openssl = exe
                break
        else:
            raise unittest.SkipTest("OpenSSL 3 is unavailable")
        cls.private = release.run(
            [
                cls.openssl,
                "genpkey",
                "-algorithm",
                "ED25519",
                "-aes-256-cbc",
                "-pass",
                "pass:disposable-fixture",
            ]
        )
        public = release.run(
            [
                cls.openssl,
                "pkey",
                "-pubout",
                "-outform",
                "DER",
                "-passin",
                "pass:disposable-fixture",
            ],
            data=cls.private,
        )
        cls.key = public[len(release.SPKI) :].hex()

    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.output = temp / "repo", temp / "signed"
        self.root.mkdir()
        release.git(self.root, "init", "--template=", "--object-format=sha1")
        (self.root / "uv.lock").write_bytes(b"lock\n")
        self.commit()
        release.git(self.root, "tag", "unrelated")
        self.key_path = self.root / "services/lab-supervisor/public-key.hex"
        self.config = self.root / "services/lab-agent/release.json"
        for path in (self.key_path, self.config):
            path.parent.mkdir(parents=True)
        self.key_path.write_bytes(self.key.encode())
        self.config.write_bytes(json.dumps(SETTINGS).encode())
        (self.root / "pyproject.toml").write_bytes(b"project\n")
        self.commit()
        self.sha = release.git(self.root, "rev-parse", "HEAD").decode().strip()
        self.api = FakeGitHub(self.sha)
        key, self.info = release.source(self.root, self.sha)
        self.assertEqual(key, self.key)

    def commit(self):
        release.git(self.root, "add", ".")
        release.git(
            self.root,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "fixture",
        )

    def prepare(self):
        release.package(self.root, self.output, self.info, NOW)
        release.sign(self.output, self.private.decode(), "disposable-fixture", self.openssl)

    def publish(self):
        release.publish(context(self.sha), self.api, self.root, self.output, NOW, self.openssl)

    def test_bundle_contains_exact_head_and_complete_history(self):
        release.git(self.root, "checkout", "--detach", self.sha)
        (self.root / "uv.lock").write_bytes(b"working tree change")
        self.prepare()
        files = release.verify(self.output, self.key, self.info, NOW, self.openssl)
        parsed = json.loads(files[release.MANIFEST])
        self.assertEqual(
            set(parsed),
            {
                "product",
                "channel",
                "platform",
                "schema",
                "version",
                "protocol",
                "journal",
                "python",
                "min_mac",
                "supervisor",
                "commit",
                "size",
                "sha256",
                "lock_sha256",
                "project_sha256",
                "issued",
                "expires",
                "notes",
            },
        )
        self.assertEqual(parsed["lock_sha256"], hashlib.sha256(b"lock\n").hexdigest())
        self.assertEqual(parsed["project_sha256"], hashlib.sha256(b"project\n").hexdigest())
        self.assertEqual(parsed["expires"] - parsed["issued"], 30 * 86400)
        self.assertEqual(parsed["commit"], self.sha)
        self.assertEqual(len(files[release.SIGNATURE]), 64)
        bundle = str(self.output / release.BUNDLE)
        self.assertEqual(
            release.git(self.root, "bundle", "list-heads", bundle), f"{self.sha} HEAD\n".encode()
        )
        self.publish()
        self.assertTrue(self.api.record["immutable"])
        self.assertEqual(self.api.record["make_latest"], "false")
        self.assertEqual(self.api.record["target_commitish"], self.sha)
        self.assertEqual(len(self.api.record["assets"]), 3)

    def test_invalid_notes_and_unconfigured_key(self):
        self.config.write_bytes(b'{"version":"1.0.1",' + json.dumps(SETTINGS).encode()[1:])
        self.commit()
        sha = release.git(self.root, "rev-parse", "HEAD").decode().strip()
        with self.assertRaisesRegex(ValueError, "Duplicate field"):
            release.source(self.root, sha)
        for notes in (" ", "\t", "two\u202elines", "é" * 1025):
            self.config.write_bytes(json.dumps({**SETTINGS, "notes": notes}).encode())
            self.commit()
            sha = release.git(self.root, "rev-parse", "HEAD").decode().strip()
            with self.assertRaisesRegex(ValueError, "notes"):
                release.source(self.root, sha)
        self.key_path.write_bytes(b"")
        self.commit()
        sha = release.git(self.root, "rev-parse", "HEAD").decode().strip()
        with self.assertRaisesRegex(ValueError, "Pin a reviewed"):
            release.source(self.root, sha)

    def test_extra_refs_thin_history_and_corrupt_pack(self):
        for name, refs in (("all", ("--all",)), ("thin", ("HEAD^..HEAD",))):
            path = self.root.parent / name
            release.git(self.root, "bundle", "create", "--version=2", str(path), *refs)
            with self.assertRaises(ValueError):
                release.checked_bundle(path, self.sha)
        path = self.root.parent / "broken"
        path.write_bytes(f"# v2 git bundle\n{self.sha} HEAD\n\nPACK".encode())
        with self.assertRaises(ValueError):
            release.checked_bundle(path, self.sha)

    def test_tampering_expiry_or_wrong_signer_cannot_publish(self):
        self.prepare()
        for now, key in ((NOW - 1, self.key), (NOW + release.LIFETIME, self.key), (NOW, "e" * 64)):
            with self.assertRaises(ValueError):
                release.verify(self.output, key, self.info, now, self.openssl)
        for name in release.ASSETS:
            file = self.output / name
            body = file.read_bytes()
            file.write_bytes(body[:-1] + bytes([body[-1] ^ 1]))
            with self.assertRaises(ValueError):
                self.publish()
            file.write_bytes(body)
        self.assertEqual(self.api.writes, [])

    def test_bad_upload_stays_draft(self):
        self.prepare()
        self.api.bad_upload = True
        with self.assertRaisesRegex(ValueError, "upload mismatch"):
            self.publish()
        self.assertTrue(self.api.record["draft"])

    def test_nonimmutable_publication_warns_maintainer(self):
        self.prepare()
        self.api.immutable = False
        with self.assertRaisesRegex(ValueError, "immutability"):
            self.publish()
