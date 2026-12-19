"""Publish a reviewed source update for the private Mac build. Never install or run it."""

import base64
import gzip
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tomllib
import unicodedata
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts.lab_release import DOWNLOAD, STABLE, STAMP, bounded, check_context, github, require

ENVIRONMENT = "lab-private-release"
PREFIX = "lab-private-v"
ARCHIVE = "VIOLETT-Lab-source.tar.gz"
METADATA = "lab-private.json"
ASSETS = (ARCHIVE, ARCHIVE + ".sig", METADATA, METADATA + ".sig")
LIMIT = 32 << 20
TOTAL = 64 << 20
MEMBER = 16 << 20
COUNT = 512
LAB = "apps/lab/"
NATIVE = LAB + "src-tauri/"
DIST = LAB + "dist/"
NOTES = LAB + "RELEASE_NOTES.md"
BENCHMARKS = "benchmarks/standardized/manifests.json"
INPUTS = {NOTES, LAB + "package.json", LAB + "package-lock.json"}
PERMISSIONS = {
    NATIVE + "permissions/" + name + ".toml"
    for name in ("agent", "github", "history", "references", "updates")
}
FIXED = (
    {
        NATIVE + name
        for name in (
            "Cargo.toml",
            "Cargo.lock",
            "build.rs",
            "private-updater.pub",
            "tauri.conf.json",
            "src/main.rs",
            "icons/icon.png",
            "icons/icon.icns",
        )
    }
    | {BENCHMARKS}
    | PERMISSIONS
)


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    key: str
    sha: str

    @property
    def tag(self):
        return PREFIX + self.version


def public_bytes(key):
    require(type(key) is str and 0 < len(key) <= 4096, "Pin a private updater key first")
    lines = base64.b64decode(key, validate=True).splitlines()
    require(len(lines) == 2 and lines[0].startswith(b"untrusted comment: "), "Invalid public key")
    raw = base64.b64decode(lines[1], validate=True)
    require(len(raw) == 42 and raw.startswith(b"Ed") and any(raw[-32:]), "Invalid public key")
    return raw[-32:]


def release_info(blobs, sha):
    config = json.loads(blobs[NATIVE + "tauri.conf.json"])
    version = config["version"]
    package = json.loads(blobs[LAB + "package.json"])
    lock = json.loads(blobs[LAB + "package-lock.json"])
    rust = tomllib.loads(blobs[NATIVE + "Cargo.toml"].decode())
    crates = tomllib.loads(blobs[NATIVE + "Cargo.lock"].decode())["package"]
    require(
        re.fullmatch(STABLE, version)
        and version == package["version"] == lock["version"] == lock["packages"][""]["version"]
        and version == rust["package"]["version"]
        and [c["version"] for c in crates if c["name"] == "violett-lab"] == [version]
        and rust["package"]["name"] == package["name"] == "violett-lab"
        and "private-updates" in rust["features"]
        and config["identifier"] == "com.violett.lab"
        and config["productName"] == "VIOLETT Lab"
        and config["build"]["frontendDist"] == "../dist",
        "Check Lab identity, frontend path and all versions",
    )
    key = blobs[NATIVE + "private-updater.pub"].decode("ascii").removesuffix("\n")
    raw = public_bytes(key)
    policy = config["plugins"]["updater"]
    require(
        policy["requireSignedVersion"] is True and policy["allowDowngrades"] is False,
        "Unexpected updater security policy",
    )
    public = policy["pubkey"]
    require(public == "" or raw != public_bytes(public), "Use a separate private signing key")
    notes = blobs[NOTES].decode().replace("\r\n", "\n")
    require(
        len(blobs[NOTES]) <= 8192
        and notes.strip()
        and all(c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf") for c in notes),
        "Check the release notes",
    )
    return Release(version, notes.strip(), key, sha)


def safe_name(name):
    return (
        len(name) <= 240
        and ".." not in name
        and all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", part) for part in name.split("/"))
    )


def git(root, *args):
    # Only Git plumbing, with no inherited token, Git overrides or credential helpers.
    return subprocess.run(
        ["git", "--no-replace-objects", *args],
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=60,
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        },
    ).stdout


def source_path(name):
    return name in FIXED or (
        name.startswith(NATIVE)
        and re.fullmatch(r"src/.+\.rs|permissions/[^/]+\.toml", name[len(NATIVE) :])
    )


def source(root, sha):
    """Use only reviewed Git blobs, without checkout filters or working tree contents."""
    require(
        re.fullmatch("[0-9a-f]{40}", sha)
        and git(root, "rev-parse", "HEAD").strip() == sha.encode(),
        "Expected the exact approved commit",
    )
    listing = git(root, "ls-tree", "-rlz", sha, "--", NATIVE, BENCHMARKS, *sorted(INPUTS))
    blobs = {}
    total = 0
    for record in listing.rstrip(b"\0").split(b"\0"):
        fields, path = record.split(b"\t", 1)
        name = path.decode()
        if name not in INPUTS and not source_path(name):
            continue
        mode, kind, oid, size = fields.split()
        if name == NATIVE + "private-updater.pub":
            require(size != b"0", "Pin a private updater key first")
        require(
            safe_name(name)
            and mode == b"100644"
            and kind == b"blob"
            and len(blobs) < COUNT + len(INPUTS)
            and 0 < int(size) <= MEMBER,
            "Unexpected source path, mode or size",
        )
        total += int(size)
        require(total <= TOTAL, "Source files exceed the limit")
        body = git(root, "cat-file", "blob", oid.decode("ascii"))
        require(len(body) == int(size), "Truncated Git blob")
        if name.endswith(".icns"):
            require(body.startswith(b"icns"), "Expected an ICNS icon")
        elif name.endswith(".png"):
            require(body.startswith(b"\x89PNG\r\n\x1a\n"), "Expected a PNG icon")
        else:
            require("\0" not in body.decode(), "Invalid source text")
        blobs[name] = body
    require(FIXED | INPUTS <= blobs.keys(), "Missing required Lab source files")
    require(
        {p for p in blobs if p.startswith(NATIVE + "permissions/")} == PERMISSIONS,
        "Unexpected IPC permissions",
    )
    release = release_info(blobs, sha)
    return release, {name: body for name, body in blobs.items() if name not in INPUTS}


def frontend(dist):
    """Check before upload and after download. No extraction of caller-provided tar paths."""
    assets = dist / "assets"
    require(
        dist.is_dir()
        and not dist.is_symlink()
        and assets.is_dir()
        and not assets.is_symlink()
        and {p.name for p in dist.iterdir()} == {"index.html", "assets"},
        "Unexpected frontend root",
    )
    files = {}
    total = 0
    for path in (dist / "index.html", *assets.iterdir()):
        name = path.relative_to(dist).as_posix()
        info = path.lstat()
        require(
            safe_name(DIST + name)
            and (name == "index.html" or name.endswith((".js", ".css")))
            and stat.S_ISREG(info.st_mode)
            and not info.st_mode & 0o111
            and info.st_nlink == 1
            and 0 < info.st_size <= MEMBER
            and len(files) < COUNT,
            "Unsafe frontend file",
        )
        total += info.st_size
        require(total <= TOTAL, "Frontend exceeds the limit")
        body = bounded(path, MEMBER)
        require("\0" not in body.decode() and not body.startswith(b"#!"), "Invalid static asset")
        files[DIST + name] = body
    for suffix in (".js", ".css"):
        require(any(p.endswith(suffix) for p in files), "Missing compiled frontend assets")
    return files


def contents(source_files, dist):
    # Reconstruct the same canonical USTAR in each job, including every header and padding byte.
    require(
        FIXED <= source_files.keys() and all(safe_name(p) and source_path(p) for p in source_files),
        "Unexpected source path",
    )
    files = {**source_files, **frontend(dist)}
    require(
        len(files) <= COUNT
        and len({p.lower() for p in files}) == len(files)
        and sum(map(len, files.values())) <= TOTAL,
        "Too many files, duplicate paths or excessive expanded size",
    )
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.mode = 0o644
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return stream.getvalue()


def checked_contents(source_files, dist, digest):
    expected = contents(source_files, dist)
    require(hashlib.sha256(expected).hexdigest() == digest, "Frontend or source content changed")
    return expected


def package(folder, expected):
    data = gzip.compress(expected, mtime=0)
    require(len(data) <= LIMIT, "Compressed source exceeds 32 MiB")
    folder.mkdir(mode=0o700)
    with (folder / ARCHIVE).open("xb") as output:
        output.write(data)


def metadata(release, archive, signature, stamp):
    require(datetime.strptime(stamp, STAMP).strftime(STAMP) == stamp, "Invalid UTC date")
    require(0 < len(archive) <= LIMIT and 0 < len(signature) <= 4096, "Invalid asset size")
    platform = {
        "url": f"{DOWNLOAD}/download/{release.tag}/{ARCHIVE}",
        "signature": signature.decode("ascii").strip(),
    }
    data = {
        "version": release.version,
        "notes": release.notes,
        "pub_date": stamp,
        "commit": release.sha,
        "agent_protocol": 1,
        "landscape": 1,
        "sha256": hashlib.sha256(archive).hexdigest(),
        "size": len(archive),
        "platforms": dict.fromkeys(("darwin-aarch64", "darwin-x86_64"), platform),
    }
    encoded = json.dumps(data, ensure_ascii=False, indent=2).encode() + b"\n"
    require(len(encoded) <= 32768, "Private metadata exceeds 32 KiB")
    return encoded


def assets(folder, release, expected):
    # The macOS Rust verifier separately authenticates both detached signatures.
    require({p.name for p in folder.iterdir()} == set(ASSETS), "Wrong private release assets")
    files = {
        name: bounded(folder / name, size)
        for name, size in zip(ASSETS, (LIMIT, 4096, 32768, 4096), strict=True)
    }
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    require(
        decoder.decompress(files[ARCHIVE], len(expected) + 1) == expected
        and decoder.eof
        and not decoder.unused_data,
        "Source archive differs from reviewed files",
    )
    stamp = json.loads(files[METADATA])["pub_date"]
    require(
        files[METADATA] == metadata(release, files[ARCHIVE], files[ARCHIVE + ".sig"], stamp),
        "Private metadata mismatch",
    )
    return files


def authorize(env, api):
    path = "/environments/" + ENVIRONMENT
    gate = api(path)
    require(
        gate["name"] == ENVIRONMENT
        and gate["deployment_branch_policy"]["custom_branch_policies"] is True
        and any(
            r["type"] == "required_reviewers"
            and r["prevent_self_review"] is True
            and r["reviewers"]
            for r in gate["protection_rules"]
        ),
        "Require independent private release reviewers",
    )
    rules = api(path + "/deployment-branch-policies")
    require(
        rules["total_count"] == 1
        and [(r["name"], r.get("type", "branch")) for r in rules["branch_policies"]]
        == [("main", "branch")],
        "Allow private releases only from main",
    )
    run = env["GITHUB_RUN_ID"]
    require(run.isdecimal() and env["GITHUB_ACTOR_ID"].isdecimal(), "Invalid workflow run")
    reviews = api(f"/actions/runs/{run}/approvals")
    require(
        any(
            r["state"] == "approved"
            and r["user"]["id"] > 0
            and str(r["user"]["id"]) != env["GITHUB_ACTOR_ID"]
            and any(e["id"] == gate["id"] for e in r["environments"])
            for r in reviews
        ),
        "Missing independent approval for this run",
    )


def check_identity(release, env):
    require(env["LAB_PRIVATE_UPDATER_PUBLIC_KEY"] == release.key, "Private key mismatch")


def check_version(release, api):
    matches = api("/git/matching-refs/tags/" + release.tag)
    require(all(r["ref"] != "refs/tags/" + release.tag for r in matches), "Existing private tag")
    current = tuple(map(int, release.version.split(".")))
    page = 1
    while True:
        entries = api(f"/releases?per_page=100&page={page}")
        for entry in entries:
            tag = entry["tag_name"]
            if tag.startswith(PREFIX):
                require(tag != release.tag, "Existing private release or draft")
                if not entry["draft"] and not entry["prerelease"]:
                    version = tag[len(PREFIX) :]
                    require(
                        re.fullmatch(STABLE, version)
                        and tuple(map(int, version.split("."))) < current,
                        "Private version must increase",
                    )
        if len(entries) < 100:
            return
        page += 1


def publish(release, folder, expected, env, api):
    require(check_context(env, api) == release.sha, "Wrong private release commit")
    authorize(env, api)
    files = assets(folder, release, expected)
    check_version(release, api)
    tag = release.tag
    api("/git/refs", "POST", {"ref": "refs/tags/" + tag, "sha": release.sha})
    draft = api(
        "/releases",
        "POST",
        {
            "tag_name": tag,
            "name": f"VIOLETT Lab private source {release.version}",
            "target_commitish": release.sha,
            "body": release.notes,
            "draft": True,
            "prerelease": False,
            "make_latest": "false",
        },
    )

    def identity(record):
        return (
            record["id"] == draft["id"]
            and record["tag_name"] == tag
            and record["target_commitish"] == release.sha
            and record["prerelease"] is False
        )

    require(
        identity(draft)
        and type(draft["id"]) is int
        and draft["id"] > 0
        and draft["draft"] is True
        and not draft["assets"],
        "Unexpected private draft",
    )
    path = f"/releases/{draft['id']}"
    for name, body in files.items():
        api(f"{path}/assets?name={name}", "POST", body)

    def verified(record, staged):
        require(
            identity(record)
            and record["draft"] is staged
            and len(record["assets"]) == len(files)
            and {a["name"] for a in record["assets"]} == set(files),
            "Unexpected private release",
        )
        for asset in record["assets"]:
            name = asset["name"]
            body = files[name]
            url = f"{DOWNLOAD}/download/{tag}/{name}"
            require(
                asset["state"] == "uploaded"
                and asset["size"] == len(body)
                and asset["digest"] == "sha256:" + hashlib.sha256(body).hexdigest()
                and (staged or asset["browser_download_url"] == url),
                "Private asset upload mismatch",
            )

    verified(api(path), staged=True)
    require(api("/git/ref/tags/" + tag)["object"]["sha"] == release.sha, "Private tag changed")
    check_context(env, api)
    api(path, "PATCH", {"draft": False, "make_latest": "false"})
    result = api(path)
    verified(result, staged=False)
    require(
        result["immutable"] is True and result["published_at"],
        "Inspect publication and enable immutable releases",
    )


def output(name, value):
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        print(f"{name}={value}", file=stream)


def main(command):
    env = os.environ
    temp = Path(env["RUNNER_TEMP"])
    signed = temp / "signed"
    release, files = source(ROOT, env["GITHUB_SHA"])
    if command in ("preflight", "prepare"):
        check_context(env, github)
        check_version(release, github)
        if command == "preflight":
            return
        authorize(env, github)
        check_identity(release, env)
    if command == "frontend":
        data = contents(files, ROOT / DIST)
        output("digest", hashlib.sha256(data).hexdigest())
    elif command == "metadata":
        data = metadata(
            release,
            bounded(signed / ARCHIVE, LIMIT),
            bounded(signed / (ARCHIVE + ".sig"), 4096),
            datetime.now(UTC).strftime(STAMP),
        )
        with (signed / METADATA).open("xb") as stream:
            stream.write(data)
    else:
        expected = checked_contents(files, temp / "frontend", env["EXPECTED_DIGEST"])
        if command == "prepare":
            package(signed, expected)
            output("version", release.version)
        elif command == "verify":
            assets(signed, release, expected)
        elif command == "publish":
            publish(release, signed, expected, env, github)
        else:
            raise ValueError("Unknown private release operation")


if __name__ == "__main__":
    main(sys.argv[1])
