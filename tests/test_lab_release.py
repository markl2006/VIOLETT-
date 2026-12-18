"""Offline release policy tests. All GitHub calls use an in-memory double."""

import hashlib
import json
import plistlib
import re
import tarfile
import tempfile
import unittest
from pathlib import Path

from scripts import lab_release as lab

SHA = "b" * 40
SOURCE = lab.Release("0.3.0", "Short public notes.", "placeholder")
STAMP = "2026-01-02T03:04:05Z"
CONTEXT = {
    "GITHUB_ACTOR_ID": "123",
    "GITHUB_RUN_ID": "42",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REPOSITORY": lab.REPO,
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_REF_PROTECTED": "true",
    "GITHUB_SHA": SHA,
    "GITHUB_WORKFLOW_SHA": SHA,
    "APPROVED_SHA": SHA,
}


class GitHub:
    def __init__(self):
        self.head = SHA
        self.tag = None
        self.prior = []
        self.rules = [{"type": "required_reviewers", "prevent_self_review": True, "reviewers": [1]}]
        self.branches = [{"name": "main", "type": "branch"}]
        self.reviews = [{"state": "approved", "user": {"id": 321}, "environments": [{"id": 10}]}]
        self.writes = []
        self.corrupt = False
        self.draft = {
            "draft": True, "prerelease": False, "id": 7, "tag_name": SOURCE.tag, "assets": []
        }

    def __call__(self, path, method="GET", data=None):
        if method != "GET":
            self.writes.append((method, path))
        if path == "/branches/main":
            return {"protected": True, "commit": {"sha": self.head}}
        if path == "/environments/" + lab.ENVIRONMENT:
            return {
                "id": 10, "name": lab.ENVIRONMENT, "protection_rules": self.rules,
                "deployment_branch_policy": {"custom_branch_policies": True},
            }
        if path.endswith("/deployment-branch-policies"):
            return {"total_count": len(self.branches), "branch_policies": self.branches}
        if path == "/actions/runs/42/approvals":
            return self.reviews
        if path == "/releases?per_page=100&page=1":
            return self.prior
        if path == "/git/refs" and method == "POST":
            if self.tag:
                raise ValueError("Ref already exists")
            self.tag = data["sha"]
            return {}
        if path == "/git/ref/tags/lab-v0.3.0":
            return {"object": {"sha": self.tag}}
        if path == "/releases" and method == "POST" and data["draft"]:
            return self.draft
        if path.startswith("/releases/7/assets?name=") and method == "POST":
            digest = hashlib.sha256(data).hexdigest()
            self.draft["assets"].append({
                "name": path.split("=")[1], "size": len(data), "state": "uploaded",
                "digest": "wrong" if self.corrupt else "sha256:" + digest,
            })
            return {}
        if path == "/releases/7":
            if method == "PATCH" and data == {"draft": False, "make_latest": "true"}:
                self.draft["draft"] = False
            return self.draft
        if path == "/releases/latest" and not self.draft["draft"]:
            return self.draft
        raise AssertionError(f"Unexpected request {method} {path}")


class ReleasePolicy(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.api = GitHub()
        self.metadata = lab.metadata(SOURCE, SHA, b"app", b"signature", STAMP)
        for name, body in zip(lab.ASSETS, (b"app", b"signature", self.metadata, b"detached")):
            (self.folder / name).write_bytes(body)

    def test_only_exact_reviewed_main_on_first_manual_dispatch(self):
        self.assertEqual(lab.check_context(CONTEXT, self.api), SHA)
        for field, value in (
            ("GITHUB_EVENT_NAME", "pull_request_target"),
            ("GITHUB_REPOSITORY", "fork/VIOLETT-"),
            ("GITHUB_REF", "refs/tags/lab-v0.3.0"),
            ("GITHUB_REF_PROTECTED", "false"),
            ("GITHUB_RUN_ATTEMPT", "2"),
            ("GITHUB_WORKFLOW_SHA", "c" * 40),
            ("APPROVED_SHA", "b" * 7),
            ("APPROVED_SHA", SHA.upper()),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                lab.publish(SOURCE, self.folder, {**CONTEXT, field: value}, self.api)
        self.api.head = "d" * 40
        with self.assertRaises(ValueError):
            lab.publish(SOURCE, self.folder, CONTEXT, self.api)
        self.assertEqual(self.api.writes, [])

    def test_missing_bypassed_or_self_review_cannot_authorize(self):
        for change in (
            lambda a: a.rules.clear(),
            lambda a: a.rules[0].update(prevent_self_review=False),
            lambda a: a.rules[0]["reviewers"].clear(),
            lambda a: a.branches[0].update(type="tag"),
            lambda a: a.branches.append({"name": "*"}),
            lambda a: a.reviews.clear(),
            lambda a: a.reviews[0].update(state="rejected"),
            lambda a: a.reviews[0].update(user={"id": 123}),
            lambda a: a.reviews[0].update(environments=[{"id": 11}]),
        ):
            api = GitHub()
            change(api)
            with self.assertRaises(ValueError):
                lab.publish(SOURCE, self.folder, CONTEXT, api)
            self.assertEqual(api.writes, [])

    def test_reject_missing_key_and_inconsistent_version(self):
        native = self.folder / "src-tauri"
        native.mkdir()
        for path in (
            "package.json", "package-lock.json", "src-tauri/Cargo.toml",
            "src-tauri/Cargo.lock", "src-tauri/tauri.conf.json",
        ):
            (self.folder / path).write_bytes((lab.LAB / path).read_bytes())
        config = native / "tauri.conf.json"
        data = json.loads(config.read_bytes())
        data["plugins"]["updater"]["pubkey"] = ""
        config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "public updater key"):
            lab.source(self.folder)
        data["version"] = "99.1.0"
        config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "versions disagree"):
            lab.source(self.folder)

    def test_wrong_protected_key_or_team(self):
        names = {"LAB_UPDATER_PUBLIC_KEY": SOURCE.key, "APPLE_TEAM_ID": "123456789A"}
        lab.check_identity(SOURCE, names)
        for field in names:
            with self.assertRaises(ValueError):
                lab.check_identity(SOURCE, {**names, field: "different"})

    def test_notes(self):
        notes = self.folder / "notes.md"
        notes.write_bytes(b" first\r\nsecond\n")
        self.assertEqual(lab.release_notes(notes), "first\nsecond")
        for value in ("  ", "a\x00b", "a\rb", "\u202ehello", "\u2066hello", "é" * 4097):
            notes.write_bytes(value.encode())
            with self.assertRaises(ValueError):
                lab.release_notes(notes)

    def test_metadata_and_asset_binding(self):
        row = json.loads(self.metadata)
        self.assertEqual(row["size"], 3)
        self.assertEqual(row["sha256"], hashlib.sha256(b"app").hexdigest())
        self.assertEqual(row["commit"], SHA)
        self.assertEqual(set(row["platforms"]), {"darwin-aarch64", "darwin-x86_64"})
        for platform in row["platforms"].values():
            self.assertEqual(platform["signature"], "signature")
            self.assertEqual(platform["url"], f"{lab.DOWNLOAD}/download/lab-v0.3.0/{lab.ARCHIVE}")
        for name in lab.ASSETS:
            file = self.folder / name
            original = file.read_bytes()
            file.write_bytes(b"corrupt" if name != lab.METADATA + ".sig" else b"x" * 4097)
            with self.assertRaises(ValueError):
                lab.publish(SOURCE, self.folder, CONTEXT, self.api)
            file.write_bytes(original)
        (self.folder / "unexpected").touch()
        with self.assertRaises(ValueError):
            lab.publish(SOURCE, self.folder, CONTEXT, self.api)
        self.assertFalse(self.api.writes)

    def test_no_release_replacement_or_downgrade(self):
        for name in (SOURCE.tag, "lab-v0.10.0"):
            self.api.prior = [{"tag_name": name, "draft": name == SOURCE.tag}]
            with self.assertRaises(ValueError):
                lab.publish(SOURCE, self.folder, CONTEXT, self.api)
        self.assertFalse(self.api.writes)
        self.api.prior = []
        self.api.tag = SHA
        with self.assertRaisesRegex(ValueError, "Ref already exists"):
            lab.publish(SOURCE, self.folder, CONTEXT, self.api)
        self.assertEqual(self.api.writes, [("POST", "/git/refs")])

    def test_mismatched_uploaded_digest_leaves_unpublished_draft(self):
        self.api.corrupt = True
        with self.assertRaisesRegex(ValueError, "asset mismatch"):
            lab.publish(SOURCE, self.folder, CONTEXT, self.api)
        self.assertTrue(self.api.draft["draft"])
        self.assertNotIn(("PATCH", "/releases/7"), self.api.writes)

    def test_main_change_during_upload_does_not_publish(self):
        def move(path, *args):
            result = self.api(path, *args)
            if "assets?name=" in path:
                self.api.head = "e" * 40
            return result

        with self.assertRaisesRegex(ValueError, "Main changed"):
            lab.publish(SOURCE, self.folder, CONTEXT, move)
        self.assertTrue(self.api.draft["draft"])
        self.assertNotIn(("PATCH", "/releases/7"), self.api.writes)

    def test_exact_four_assets_publish_as_latest_only_after_upload(self):
        lab.publish(SOURCE, self.folder, CONTEXT, self.api)
        self.assertEqual(self.api.tag, SHA)
        self.assertEqual(self.api.writes, [
            ("POST", "/git/refs"), ("POST", "/releases"),
            *(("POST", "/releases/7/assets?name=" + name) for name in lab.ASSETS),
            ("PATCH", "/releases/7"),
        ])


class Packaging(unittest.TestCase):
    def test_archive_round_trip_preserves_permissions_and_version(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bundle = root / lab.APP
        exe = bundle / "Contents/MacOS/violett-lab"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"inert fixture")
        exe.chmod(0o755)
        (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "com.violett.lab", "CFBundleExecutable": exe.name,
            "CFBundleShortVersionString": SOURCE.version, "CFBundlePackageType": "APPL",
        }))
        archive = root / lab.ARCHIVE
        lab.pack(bundle, archive, SOURCE.version)
        lab.unpack(archive, root / "stage", SOURCE.version)
        self.assertEqual((root / "stage" / exe.relative_to(root)).read_bytes(), exe.read_bytes())
        with self.assertRaises(ValueError):
            lab.unpack(archive, root / "wrong", "1.0.0")

    def test_no_escape_or_links_during_staging(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for i, (path, kind) in enumerate((
            ("outside", tarfile.REGTYPE),
            (lab.APP + "/Contents/../../../outside", tarfile.REGTYPE),
            (lab.APP + "/Contents/alias", tarfile.SYMTYPE),
            (lab.APP + "/Contents/hard", tarfile.LNKTYPE),
            (lab.APP + "/Contents/fifo", tarfile.FIFOTYPE),
        )):
            archive = root / f"{i}.tar.gz"
            with tarfile.open(archive, "x:gz") as tar:
                info = tarfile.TarInfo(path)
                info.type = kind
                tar.addfile(info)
            with self.assertRaisesRegex(ValueError, "Unsafe bundle member"):
                lab.unpack(archive, root / str(i), SOURCE.version)
        self.assertFalse((root / "outside").exists())

    def test_manual_workflow_pins_and_scopes_secrets(self):
        path = lab.LAB.parents[1] / ".github/workflows/lab-release.yml"
        workflow = path.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^  (\w+):$", workflow.split("permissions:")[0], re.M),
                         ["workflow_dispatch"])
        for action in re.findall(r"uses: (\S+)", workflow):
            self.assertRegex(action, r"^actions/[\w-]+@[a-f0-9]{40}$")
        build, rest = workflow.split("\n  sign:\n")
        sign, rest = rest.split("\n  verify:\n")
        verify, publish = rest.split("\n  publish:\n")
        self.assertNotIn("secrets.", build + verify + publish)
        self.assertNotIn("contents: write", build + sign + verify)
        self.assertIn("contents: write", publish)
        self.assertIn("environment: lab-macos-release", sign)
        self.assertLess(sign.index("lab_release.py authorize"), sign.index("secrets."))
        self.assertLess(sign.index("notarize"), sign.index("lab_release.py archive"))
        self.assertEqual(sign.count("sign --app-version"), 2)
        self.assertIn("cargo run --locked --example verify-release", verify)
