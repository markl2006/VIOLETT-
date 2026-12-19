"""Materialize a single signed commit into a fresh, private slot. No fetch or installer."""

import os
import re
import secrets
import shutil
import stat
import subprocess
from hashlib import sha1
from pathlib import Path

from releases import Refused, check, digest, hex_id, parse


def local(path):
    """Reject even an intermediate junction, mount point or symlink."""
    check(path.is_absolute() and not str(path).startswith("\\\\"), "unsafe_path")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        check(
            not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "unsafe_path",
        )
    return path


def environment(git):
    names = {
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "USERPROFILE",
        "APPDATA",
        "PROGRAMDATA",
        "PROGRAMW6432",
        "SYSTEMDRIVE",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "COMSPEC",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    path = str(git.parent)
    if os.name == "nt":
        path += os.pathsep + str(Path(env["SYSTEMROOT"]) / "System32")
    return dict(
        env,
        PATH=path,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_REPLACE_OBJECTS="1",
    )


def command(git, cwd, *args):
    try:
        return subprocess.check_output(
            [
                str(git),
                "--no-optional-locks",
                "--no-replace-objects",
                "-c",
                "core.fsmonitor=false",
                "-c",
                f"core.hooksPath={os.devnull}",
                "-c",
                "core.protectNTFS=true",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.symlinks=false",
                "-c",
                "submodule.recurse=false",
                *args,
            ],
            cwd=cwd,
            env=environment(git),
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
        )
    except (OSError, subprocess.SubprocessError):
        raise Refused("invalid_bundle") from None


def files(tree):
    result = {}
    names = {}
    size = 0
    for item in tree.rstrip(b"\0").split(b"\0"):
        header, raw = item.split(b"\t", 1)
        mode, kind, oid, length = header.split()
        check(mode == b"100644" and kind == b"blob" and length.isdigit(), "unsafe_tree")
        size += int(length)
        check(size <= 512 << 20 and len(result) < 10000, "tree_limit")
        check(re.fullmatch(rb"[A-Za-z0-9_./ -]{1,180}", raw), "unsafe_path")
        name = raw.decode("ascii")
        check(not name.lower().endswith((".pyc", ".pyo")), "unsafe_tree")
        parts = name.split("/")
        for i, part in enumerate(parts, 1):
            check(
                part
                and part == part.strip().rstrip(".")
                and part.lower() != ".git"
                and not re.fullmatch(
                    r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", part, re.IGNORECASE
                ),
                "unsafe_path",
            )
            prefix = "/".join(parts[:i])
            check(names.setdefault(prefix.lower(), prefix) == prefix, "unsafe_path")
        check(name not in result and parts[0].lower() not in ("runtime", ".venv"), "unsafe_tree")
        result[name] = (oid.decode("ascii"), int(length))
    return result


class Slots:
    def __init__(self, root, controller, git):
        self.root = local(root)
        self.controller = local(controller)
        self.git = local(git)

    def dependencies(self, release):
        for name, key in (("uv.lock", "lock_sha256"), ("pyproject.toml", "project_sha256")):
            check(
                digest(local(self.controller / name).read_bytes()) == release.fields[key],
                "runtime_update_required",
            )

    def tree(self, directory, commit):
        return files(command(self.git, directory, "ls-tree", "-rlz", commit))

    def stage(self, release, bundle):
        release.fresh()
        release.verify_bundle(bundle)
        self.dependencies(release)
        commit = release.fields["commit"]
        check(
            bundle.startswith(f"# v2 git bundle\n{commit} HEAD\n\nPACK".encode()), "invalid_bundle"
        )
        check(shutil.disk_usage(self.root).free >= 2 << 30, "storage_limit")
        slot = secrets.token_hex(8)
        path = self.root / slot
        path.mkdir()
        local(path)
        command(self.git, path, "init", "--template=", "--object-format=sha1")
        pack = path / ".git" / "agent.bundle"
        with pack.open("xb") as output:
            output.write(bundle)
            output.flush()
            os.fsync(output.fileno())
        release.verify_bundle(pack.read_bytes())
        command(self.git, path, "bundle", "verify", str(pack))
        command(self.git, path, "bundle", "unbundle", str(pack))
        pack.unlink()
        check(
            not command(self.git, path, "fsck", "--strict", "--full", "--unreachable", commit),
            "invalid_bundle",
        )
        self.tree(path, commit)  # no links, submodules, aliases or unsafe names before checkout
        command(self.git, path, "checkout", "--no-recurse-submodules", "--detach", commit)
        self.verify(slot, release)
        return slot

    def verify(self, slot, release):
        check(hex_id(slot, 16), "unsafe_path")
        self.dependencies(release)
        path = local(self.root / slot)
        local(path / ".git")
        commit = release.fields["commit"]
        check(
            command(self.git, path, "rev-parse", "--verify", "HEAD").strip() == commit.encode(),
            "checkout_changed",
        )
        tracked = self.tree(path, commit)
        for name, (oid, length) in tracked.items():
            file = local(path / name)
            check(file.is_file() and file.stat().st_size == length, "checkout_changed")
            # The signed Git SHA-1 tree defines blob identities. The outer signature
            # binds a separate SHA-256 digest to the complete transfer.
            obj = sha1(f"blob {length}\0".encode(), usedforsecurity=False)
            with file.open("rb") as stream:
                while block := stream.read(65536):
                    obj.update(block)
            check(obj.hexdigest() == oid, "checkout_changed")
        for parent, dirs, names in os.walk(path, onerror=raise_io):
            if Path(parent) == path:
                dirs.remove(".git")
                if "runtime" in dirs:
                    local(path / "runtime")
                    dirs.remove("runtime")  # local Windows compatibility logs
            for directory in dirs:
                local(Path(parent) / directory)
            for name in names:
                file = local(Path(parent) / name)
                check(
                    file.relative_to(path).as_posix() in tracked,
                    "checkout_changed",
                )
        info = parse((path / "services/lab-agent/release.json").read_bytes())
        check(
            info == {k: release.fields[k] for k in ("version", "min_mac", "notes")}
            and "services/lab-agent/agent.py" in tracked
            and digest((path / "uv.lock").read_bytes()) == release.fields["lock_sha256"]
            and digest((path / "pyproject.toml").read_bytes()) == release.fields["project_sha256"],
            "release_mismatch",
        )
        return path


def raise_io(error):
    raise error
