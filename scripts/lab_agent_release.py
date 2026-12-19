"""Package and publish a reviewed Windows Lab agent without installing its dependencies."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    # Python -I excludes the working directory. Import only the reviewed repository helper.
    sys.path.insert(0, str(ROOT))

from scripts.lab_release import LIMIT, REPO, bounded, check_context, github, require

ENVIRONMENT = "lab-agent-release"
PREFIX = "lab-agent-v"
BUNDLE = "agent.bundle"
MANIFEST = "lab-agent.json"
SIGNATURE = MANIFEST + ".sig"
ASSETS = (BUNDLE, MANIFEST, SIGNATURE)
LIFETIME = 30 * 86400
# RFC 8410 Ed25519 SubjectPublicKeyInfo prefix for a raw 32-byte public key.
SPKI = bytes.fromhex("302a300506032b6570032100")


def run(args, *, cwd=None, data=None, extra=None):
    # Keep the workflow token, signing key, Git overrides and global config out of child processes.
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(
        args,
        cwd=cwd,
        env={**env, **(extra or {})},
        input=data or b"",
        capture_output=True,
        check=False,
        timeout=180,
    )
    require(result.returncode == 0, f"Release check failed in {args[0]} {args[1]}")
    return result.stdout


def git(root, *args):
    return run(
        [
            "git",
            "--no-replace-objects",
            "-c",
            "core.fsmonitor=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            *args,
        ],
        cwd=root,
    )


def version(value):
    part = r"(?:0|[1-9][0-9]{0,4})"
    require(
        type(value) is str and re.fullmatch(rf"{part}\.{part}\.{part}", value),
        "Expected a stable numeric agent version",
    )
    return tuple(map(int, value.split(".")))


def source(root, sha):
    require(
        re.fullmatch("[0-9a-f]{40}", sha)
        and git(root, "rev-parse", "HEAD").strip() == sha.encode(),
        "The checkout differs from the reviewed SHA",
    )

    def blob(path):
        return git(root, "cat-file", "blob", f"{sha}:{path}")

    key = blob("services/lab-supervisor/public-key.hex").decode("ascii").removesuffix("\n")
    require(
        re.fullmatch("[0-9a-f]{64}", key) and key != "0" * 64,
        "Pin a reviewed 32-byte agent key first",
    )

    def unique(pairs):
        obj = dict(pairs)
        require(len(pairs) == len(obj), "Duplicate field in agent release configuration")
        return obj

    info = json.loads(blob("services/lab-agent/release.json"), object_pairs_hook=unique)
    require(
        type(info) is dict
        and set(info) == {"version", "min_mac", "notes"}
        and version(info["min_mac"]) >= (0, 4, 0),
        "Unexpected agent release configuration",
    )
    version(info["version"])
    notes = info["notes"]
    require(
        type(notes) is str
        and notes.strip()
        and len(notes.encode()) <= 2048
        and all(c == "\n" or c.isprintable() for c in notes),
        "Use short plain-text agent release notes",
    )
    return key, {
        **info,
        "product": "violett-lab-agent",
        "channel": "stable",
        "platform": "windows-x86_64",
        "schema": 1,
        "protocol": 1,
        "journal": 1,
        "python": "3.11",
        "supervisor": 1,
        "commit": sha,
        "lock_sha256": hashlib.sha256(blob("uv.lock")).hexdigest(),
        "project_sha256": hashlib.sha256(blob("pyproject.toml")).hexdigest(),
    }


def checked_bundle(path, sha):
    data = bounded(path, LIMIT)
    header = f"# v2 git bundle\n{sha} HEAD\n\nPACK".encode()
    require(data.startswith(header), "Expected only the approved HEAD without prerequisites")
    # A verification repository with no objects prevents local history masking incomplete bundles.
    with tempfile.TemporaryDirectory() as temp:
        git(temp, "init", "--bare", "--object-format=sha1", "--template=")
        git(temp, "bundle", "verify", str(path))
        git(temp, "bundle", "unbundle", str(path))
        extra = git(temp, "fsck", "--strict", "--full", "--unreachable", sha)
        require(not extra, "Unexpected objects outside the approved history")
    return data


def manifest(info, bundle, issued):
    require(type(issued) is int and issued > 0, "Invalid release timestamp")
    payload = {
        **info,
        "issued": issued,
        "expires": issued + LIFETIME,
        "sha256": hashlib.sha256(bundle).hexdigest(),
        "size": len(bundle),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def package(root, folder, info, now):
    require(
        git(root, "rev-parse", "--is-shallow-repository").strip() == b"false",
        "A complete checkout is required",
    )
    folder.mkdir(mode=0o700)
    bundle = folder / BUNDLE
    git(root, "bundle", "create", "--version=2", str(bundle), "HEAD")
    data = checked_bundle(bundle, info["commit"])
    (folder / MANIFEST).write_bytes(manifest(info, data, now))


def sign(folder, pem, password, openssl="openssl"):
    require(
        pem.startswith("-----BEGIN ENCRYPTED PRIVATE KEY-----") and password,
        "An encrypted agent signing key and password are required",
    )
    # Only OpenSSL receives the PEM on stdin. Neither secret is a command-line argument.
    signature = run(
        [
            openssl,
            "pkeyutl",
            "-sign",
            "-rawin",
            "-in",
            str(folder / MANIFEST),
            "-inkey",
            "/dev/stdin",
            "-passin",
            "env:LAB_AGENT_SIGNING_PASSWORD",
        ],
        data=pem.encode(),
        extra={"LAB_AGENT_SIGNING_PASSWORD": password},
    )
    require(len(signature) == 64, "Expected a raw Ed25519 signature")
    with (folder / SIGNATURE).open("xb") as output:
        output.write(signature)


def verify(folder, key, info, now, openssl="openssl"):
    require({p.name for p in folder.iterdir()} == set(ASSETS), "Unexpected agent asset set")
    data = bounded(folder / MANIFEST, 8192)
    signature = bounded(folder / SIGNATURE, 64)
    require(len(signature) == 64, "Invalid signature size")
    run(
        [
            openssl,
            "pkeyutl",
            "-verify",
            "-rawin",
            "-pubin",
            "-keyform",
            "DER",
            "-inkey",
            "/dev/stdin",
            "-in",
            str(folder / MANIFEST),
            "-sigfile",
            str(folder / SIGNATURE),
        ],
        data=SPKI + bytes.fromhex(key),
    )
    issued = json.loads(data)["issued"]
    require(
        type(issued) is int and issued <= now < issued + LIFETIME,
        "Agent release is expired or dated in the future",
    )
    bundle = checked_bundle(folder / BUNDLE, info["commit"])
    require(
        data == manifest(info, bundle, issued), "Signed release differs from the approved source"
    )
    return {BUNDLE: bundle, MANIFEST: data, SIGNATURE: signature}


def authorize(env, api):
    path = "/environments/" + ENVIRONMENT
    gate = api(path)
    require(
        gate["name"] == ENVIRONMENT
        and any(
            r["type"] == "required_reviewers"
            and r["prevent_self_review"] is True
            and r["reviewers"]
            for r in gate["protection_rules"]
        )
        and gate["deployment_branch_policy"]["custom_branch_policies"] is True,
        "Configure independent agent release reviewers",
    )
    policies = api(path + "/deployment-branch-policies")
    require(
        policies["total_count"] == 1
        and [(r["name"], r.get("type", "branch")) for r in policies["branch_policies"]]
        == [("main", "branch")],
        "Only main can release the agent",
    )
    run_id = env["GITHUB_RUN_ID"]
    require(run_id.isdecimal() and env["GITHUB_ACTOR_ID"].isdecimal(), "Invalid run identity")
    reviews = api(f"/actions/runs/{run_id}/approvals")
    require(
        any(
            r["state"] == "approved"
            and r["user"]["id"] > 0
            and str(r["user"]["id"]) != env["GITHUB_ACTOR_ID"]
            and any(e["id"] == gate["id"] for e in r["environments"])
            for r in reviews
        ),
        "Missing independent approval for this agent release",
    )


def check_version(info, api):
    current = version(info["version"])
    tag = PREFIX + info["version"]
    matches = api("/git/matching-refs/tags/" + tag)
    require(all(ref["ref"] != "refs/tags/" + tag for ref in matches), "Tag already exists")
    page = 1
    while True:
        entries = api(f"/releases?per_page=100&page={page}")
        for release in entries:
            name = release["tag_name"]
            if name.startswith(PREFIX):
                require(name != tag, "Agent release or draft already exists")
                if not release["draft"] and not release["prerelease"]:
                    require(version(name[len(PREFIX) :]) < current, "Agent version must increase")
        if len(entries) < 100:
            return tag
        page += 1


def publish(env, api, root, folder, now, openssl="openssl"):
    sha = check_context(env, api)
    authorize(env, api)
    key, info = source(root, sha)
    files = verify(folder, key, info, now, openssl)
    tag = check_version(info, api)
    # Reserve a new tag atomically. Never replace a tag, reuse a draft or overwrite assets.
    api("/git/refs", "POST", {"ref": "refs/tags/" + tag, "sha": sha})
    draft = api(
        "/releases",
        "POST",
        {
            "name": "Windows Lab Agent " + info["version"],
            "tag_name": tag,
            "target_commitish": sha,
            "body": info["notes"],
            "prerelease": False,
            "draft": True,
            "make_latest": "false",
        },
    )

    def reviewed(record):
        return (
            record["tag_name"] == tag
            and record["target_commitish"] == sha
            and record["prerelease"] is False
            and record["id"] == draft["id"]
        )

    require(
        reviewed(draft)
        and type(draft["id"]) is int
        and draft["id"] > 0
        and draft["draft"] is True
        and not draft["assets"],
        "Unexpected GitHub draft",
    )
    path = f"/releases/{draft['id']}"
    for name, data in files.items():
        api(path + "/assets?name=" + name, "POST", data)

    def verified(record, draft):
        require(
            reviewed(record)
            and record["draft"] is draft
            and len(record["assets"]) == len(files)
            and {asset["name"] for asset in record["assets"]} == set(files),
            "Release changed during upload",
        )
        for asset in record["assets"]:
            name = asset["name"]
            data = files[name]
            url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
            require(
                asset["state"] == "uploaded"
                and asset["size"] == len(data)
                and asset["digest"] == "sha256:" + hashlib.sha256(data).hexdigest()
                and (draft or asset["browser_download_url"] == url),
                "Agent upload mismatch",
            )

    verified(api(path), draft=True)
    require(api("/git/ref/tags/" + tag)["object"]["sha"] == sha, "Agent tag changed")
    check_context(env, api)
    api(path, "PATCH", {"draft": False, "make_latest": "false"})
    result = api(path)
    verified(result, draft=False)
    require(
        result["immutable"] is True and result["published_at"],
        "Inspect the published agent release and repository immutability settings",
    )


def main(command):
    folder = Path(os.environ["RUNNER_TEMP"]) / "agent-release"
    if command == "sign":
        sign(
            folder,
            os.environ.pop("LAB_AGENT_SIGNING_KEY"),
            os.environ.pop("LAB_AGENT_SIGNING_PASSWORD"),
        )
        return
    now = int(time.time())
    if command == "publish":
        publish(os.environ, github, ROOT, folder, now)
        return
    if command == "verify":
        key, info = source(ROOT, os.environ["GITHUB_SHA"])
        verify(folder, key, info, now)
        return
    require(command in ("preflight", "prepare"), "Unknown agent release operation")
    key, info = source(ROOT, check_context(os.environ, github))
    check_version(info, github)
    if command == "prepare":
        authorize(os.environ, github)
        require(os.environ["LAB_AGENT_PUBLIC_KEY"] == key, "Agent verification key mismatch")
        package(ROOT, folder, info, now)


if __name__ == "__main__":
    main(sys.argv[1])
