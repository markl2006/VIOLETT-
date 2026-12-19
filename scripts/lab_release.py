"""Release policy, packaging and GitHub publication for the manual Mac workflow."""

import base64
import hashlib
import http.client
import json
import os
import plistlib
import re
import shutil
import sys
import tarfile
import tomllib
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

REPO = "markl2006/VIOLETT-"
ENVIRONMENT = "lab-macos-release"
LAB = Path(__file__).resolve().parents[1] / "apps/lab"
APP = "VIOLETT Lab.app"
ARCHIVE = "VIOLETT-Lab.app.tar.gz"
METADATA = "lab-macos.json"
ASSETS = (ARCHIVE, ARCHIVE + ".sig", METADATA, METADATA + ".sig")
LIMIT = 128 << 20
VERSION = r"(?:0|[1-9][0-9]{0,8})"
STABLE = rf"{VERSION}\.{VERSION}\.{VERSION}"
DOWNLOAD = f"https://github.com/{REPO}/releases"
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def bounded(path, limit):
    require(path.is_file() and not path.is_symlink(), "Missing or linked release file")
    require(0 < path.stat().st_size <= limit, "Invalid release file size")
    return path.read_bytes()


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    key: str

    @property
    def tag(self):
        return "lab-v" + self.version


def source(lab=LAB):
    native = lab / "src-tauri"
    config = json.loads((native / "tauri.conf.json").read_bytes())
    version = config["version"]
    require(re.fullmatch(STABLE, version), "A stable numeric version is required")
    package = json.loads((lab / "package.json").read_bytes())
    lock = json.loads((lab / "package-lock.json").read_bytes())
    rust = tomllib.loads((native / "Cargo.toml").read_text(encoding="utf-8"))
    crates = tomllib.loads((native / "Cargo.lock").read_text(encoding="utf-8"))["package"]
    require(
        version == package["version"] == lock["version"] == lock["packages"][""]["version"]
        and rust["package"]["version"] == version
        and [c["version"] for c in crates if c["name"] == "violett-lab"] == [version],
        "Release versions disagree",
    )
    policy = config["plugins"]["updater"]
    key = policy["pubkey"]
    require(
        config["identifier"] == "com.violett.lab" and config["productName"] + ".app" == APP
        and policy["requireSignedVersion"] is True and policy["allowDowngrades"] is False
        and policy["endpoints"] == [f"{DOWNLOAD}/latest/download/{METADATA}"],
        "Unexpected updater policy",
    )
    require(key and len(key) <= 4096, "Configure the reviewed public updater key first")
    lines = base64.b64decode(key, validate=True).splitlines()
    require(len(lines) == 2 and lines[0].startswith(b"untrusted comment: "), "Invalid key")
    raw = base64.b64decode(lines[1], validate=True)
    require(len(raw) == 42 and raw.startswith(b"Ed"), "Invalid updater public key")

    return Release(version, release_notes(lab / "RELEASE_NOTES.md"), key)


def release_notes(path):
    notes = bounded(path, 8192).decode("utf-8").replace("\r\n", "\n")
    require(
        notes.strip() and all(
            c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf") for c in notes
        ),
        "Review the plain release notes",
    )
    return notes.strip()


def github(path, method="GET", data=None):
    """Fixed origins only. Never forward bearer tokens through redirects."""
    upload = isinstance(data, bytes)
    body = data if upload or data is None else json.dumps(data).encode()
    host = "uploads.github.com" if upload else "api.github.com"
    conn = http.client.HTTPSConnection(host, timeout=180)
    try:
        conn.request(method, "/repos/" + REPO + path, body, {
            "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/octet-stream" if upload else "application/json",
            "User-Agent": "violett-lab-release",
            "X-GitHub-Api-Version": "2026-03-10",
        })
        result = conn.getresponse()
        require(result.status in (200, 201), f"GitHub rejected {method} {path} ({result.status})")
        return json.loads(result.read(16 << 20))
    finally:
        conn.close()


def check_context(env, api):
    sha = env["GITHUB_SHA"]
    require(
        env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_EVENT_NAME"] == "workflow_dispatch"
        and env["GITHUB_REF"] == "refs/heads/main" and env["GITHUB_REF_PROTECTED"] == "true"
        and env["GITHUB_RUN_ATTEMPT"] == "1"
        and re.fullmatch("[0-9a-f]{40}", sha) and env["APPROVED_SHA"] == sha
        and env["GITHUB_WORKFLOW_SHA"] == sha,
        "Dispatch once from protected main at the approved full SHA",
    )
    branch = api("/branches/main")
    require(branch["protected"] is True and branch["commit"]["sha"] == sha, "Main changed")
    return sha


def authorize(env, api):
    path = "/environments/" + ENVIRONMENT
    environment = api(path)
    require(
        environment["name"] == ENVIRONMENT
        and any(
            rule["type"] == "required_reviewers" and rule["prevent_self_review"] is True
            and rule["reviewers"] for rule in environment["protection_rules"]
        )
        and environment["deployment_branch_policy"]["custom_branch_policies"] is True,
        "Configure independent reviewers and a main-only environment",
    )
    rules = api(path + "/deployment-branch-policies")
    require(
        rules["total_count"] == 1
        and [(r["name"], r.get("type", "branch")) for r in rules["branch_policies"]]
        == [("main", "branch")],
        "Only main can release",
    )
    run = env["GITHUB_RUN_ID"]
    require(run.isdecimal() and env["GITHUB_ACTOR_ID"].isdecimal(), "Invalid workflow run")
    reviews = api(f"/actions/runs/{run}/approvals")
    require(any(
        review["state"] == "approved"
        and review["user"]["id"] > 0
        and str(review["user"]["id"]) != env["GITHUB_ACTOR_ID"]
        and any(e["id"] == environment["id"] for e in review["environments"])
        for review in reviews
    ), "Missing independent approval for this run")


def check_identity(release, env):
    require(env["LAB_UPDATER_PUBLIC_KEY"] == release.key, "Updater key mismatch")
    require(re.fullmatch("[A-Z0-9]{10}", env["APPLE_TEAM_ID"]), "Missing Apple team")


def check_version(release, api):
    # The publishing token can also see existing drafts.
    version = tuple(map(int, release.version.split(".")))
    page = 1
    while True:
        entries = api(f"/releases?per_page=100&page={page}")
        for entry in entries:
            tag = entry["tag_name"]
            require(tag != release.tag, "A release or draft already exists")
            if not entry["draft"] and re.fullmatch("lab-v" + STABLE, tag):
                require(
                    tuple(map(int, tag[5:].split("."))) < version,
                    "A newer or equal Lab release already exists",
                )
        if len(entries) < 100:
            return
        page += 1


def check_bundle(bundle, version):
    info = plistlib.loads(bounded(bundle / "Contents/Info.plist", 128 << 10))
    binary = bundle / "Contents/MacOS/violett-lab"
    require(
        info["CFBundleIdentifier"] == "com.violett.lab"
        and info["CFBundlePackageType"] == "APPL"
        and info["CFBundleExecutable"] == binary.name
        and info["CFBundleShortVersionString"] == version
        and binary.is_file() and not binary.is_symlink() and os.access(binary, os.X_OK),
        "Unexpected application identity or version",
    )


def pack(bundle, path, version):
    check_bundle(bundle, version)
    with tarfile.open(path, "x:gz", format=tarfile.USTAR_FORMAT) as tar:
        # Do not include AppleDouble files, extended headers or runner account names.
        for item in [bundle, *sorted(bundle.rglob("*"))]:
            require(not item.is_symlink() and (item.is_file() or item.is_dir()), "Linked bundle")
            entry = tar.gettarinfo(str(item), str(Path(APP) / item.relative_to(bundle)))
            require(entry.isdir() or entry.isfile(), "Unsupported member")
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = ""
            if entry.isdir():
                tar.addfile(entry)
            else:
                with item.open("rb") as stream:
                    tar.addfile(entry, stream)
    require(path.stat().st_size <= LIMIT, "Archive exceeds 128 MiB")


def unpack(path, parent, version):
    """Materialize only regular bundle files in a new directory. Never execute them."""
    require(0 < path.stat().st_size <= LIMIT and not path.is_symlink(), "Invalid bundle size")
    parent.mkdir(mode=0o700)
    total = 0
    with tarfile.open(path, "r|gz") as tar:
        for index, entry in enumerate(tar):
            parts = entry.name.split("/")
            total += entry.size
            require(
                index < 1024 and 0 <= entry.size and total <= 512 << 20
                and parts[0] == APP and (len(parts) == 1 or parts[1] == "Contents")
                and all(p not in ("", ".", "..") and not p.startswith("._") for p in parts)
                and "\\" not in entry.name and ":" not in entry.name
                and (entry.isdir() or entry.type == tarfile.REGTYPE)
                and not entry.pax_headers and not entry.linkname,
                "Unsafe bundle member",
            )
            item = parent.joinpath(*parts)
            if entry.isdir():
                item.mkdir()
            else:
                with item.open("xb") as output:
                    shutil.copyfileobj(tar.extractfile(entry), output)
                item.chmod(0o755 if entry.mode & 0o111 else 0o644)
    check_bundle(parent / APP, version)


def metadata(release, sha, archive, signature, stamp):
    require(re.fullmatch("[0-9a-f]{40}", sha), "Invalid commit")
    require(datetime.strptime(stamp, STAMP).strftime(STAMP) == stamp, "Invalid UTC date")
    require(0 < len(archive) <= LIMIT and 0 < len(signature) <= 4096, "Asset out of bounds")
    platform = {
        "url": f"{DOWNLOAD}/download/{release.tag}/{ARCHIVE}",
        "signature": signature.decode("ascii").strip(),
    }
    result = {
        "version": release.version,
        "notes": release.notes,
        "pub_date": stamp,
        "commit": sha,
        "agent_protocol": 1,
        "landscape": 1,
        "sha256": hashlib.sha256(archive).hexdigest(),
        "size": len(archive),
        "platforms": dict.fromkeys(("darwin-aarch64", "darwin-x86_64"), platform),
    }
    encoded = json.dumps(result, ensure_ascii=False, indent=2).encode() + b"\n"
    require(len(encoded) <= 32768, "Metadata exceeds 32 KiB")
    return encoded


def assets(directory, release, sha):
    # The isolated Rust verifier separately checks both cryptographic signatures.
    require({f.name for f in directory.iterdir()} == set(ASSETS), "Wrong release asset set")
    files = {
        name: bounded(directory / name, size)
        for name, size in zip(ASSETS, (LIMIT, 4096, 32768, 4096), strict=True)
    }
    stamp = json.loads(files[METADATA])["pub_date"]
    expected = metadata(release, sha, files[ARCHIVE], files[ARCHIVE + ".sig"], stamp)
    require(expected == files[METADATA], "Metadata mismatch")
    return files


def publish(release, directory, env, api):
    """Reserve a new tag, upload to a new draft and publish only after reconciliation."""
    sha = check_context(env, api)
    authorize(env, api)
    files = assets(directory, release, sha)
    check_version(release, api)
    ref = "tags/" + release.tag
    # Create only. Existing tags are never moved, reused or deleted.
    api("/git/refs", "POST", {"ref": "refs/" + ref, "sha": sha})
    draft = api("/releases", "POST", {
        "tag_name": release.tag, "name": f"VIOLETT Lab {release.version}",
        "target_commitish": sha, "body": release.notes, "draft": True, "prerelease": False,
    })
    require(
        draft["draft"] is True and draft["tag_name"] == release.tag and not draft["assets"]
        and type(draft["id"]) is int and draft["id"] > 0, "Invalid release draft",
    )
    path = f"/releases/{draft['id']}"
    for name, body in files.items():
        api(f"{path}/assets?name={name}", "POST", body)

    staged = api(path)
    require(
        staged["draft"] is True and staged["prerelease"] is False
        and staged["tag_name"] == release.tag and len(staged["assets"]) == len(files)
        and {a["name"] for a in staged["assets"]} == set(files), "Unexpected draft",
    )
    for asset in staged["assets"]:
        body = files[asset["name"]]
        require(
            asset["state"] == "uploaded" and asset["size"] == len(body)
            and asset["digest"] == "sha256:" + hashlib.sha256(body).hexdigest(),
            "Uploaded asset mismatch",
        )
    require(api("/git/ref/" + ref)["object"]["sha"] == sha, "Tag changed")
    check_context(env, api)
    final = api(path, "PATCH", {"draft": False, "make_latest": "true"})
    require(
        final["draft"] is False and api("/releases/latest")["id"] == draft["id"],
        "Confirm publication manually",
    )


def main(command):
    env = os.environ
    release = source()
    temp = Path(env["RUNNER_TEMP"])
    signed = temp / "signed"
    app = temp / "stage" / APP
    sha = env["GITHUB_SHA"]
    if command in ("preflight", "authorize"):
        check_context(env, github)
        check_version(release, github)
        if command == "authorize":
            authorize(env, github)
            check_identity(release, env)
            with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
                print("version=" + release.version, file=output)
                print("team=" + env["APPLE_TEAM_ID"], file=output)
    elif command == "build-archive":
        bundle = LAB / "src-tauri/target/universal-apple-darwin/release/bundle/macos" / APP
        pack(bundle, temp / "unsigned.tar.gz", release.version)
    elif command == "stage":
        unpack(temp / "incoming/unsigned.tar.gz", app.parent, release.version)
    elif command == "archive":
        signed.mkdir()
        pack(app, signed / ARCHIVE, release.version)
    elif command == "metadata":
        data = metadata(
            release, sha, bounded(signed / ARCHIVE, LIMIT),
            bounded(signed / (ARCHIVE + ".sig"), 4096), datetime.now(UTC).strftime(STAMP),
        )
        with (signed / METADATA).open("xb") as output:
            output.write(data)
    elif command == "verify":
        assets(signed, release, sha)
        unpack(signed / ARCHIVE, app.parent, release.version)
    elif command == "publish":
        publish(release, signed, env, github)
    else:
        raise ValueError("Unknown release operation")


if __name__ == "__main__":
    main(sys.argv[1])
