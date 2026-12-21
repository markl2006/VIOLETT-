"""Per-user Windows development manager. Only external, offline maintenance changes this file."""

import argparse
import ctypes
import hashlib
import http.client
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import closing, suppress
from pathlib import Path

ORIGIN = "https://github.com/markl2006/VIOLETT-.git"
ADDRESS = ("127.0.0.1", 48731)
AGENT = Path("services/lab-agent/agent.py")
CONTROLLER = AGENT.with_name("manager.py")
PYTHON = Path(".venv/Scripts/python.exe")
CONTRACT = {"protocol": 1, "mac_helper": 1, "manager": 1, "agent": 1, "lab": 1}
WIRE = {key: CONTRACT[key] for key in ("protocol", "manager", "agent")}
# The one unversioned manager shipped by #21, normalized to LF. Only for offline migration.
LEGACY = "585ab76b095659b14bbfd48625234c8af40095d1cb6ade4e90b938989efaab23"


class Failure(Exception):
    """Only fixed codes from here may reach the paired Mac."""


def commit(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{40}", value):
        raise Failure("invalid_commit")
    return value


def local(path):
    """Reject symlinks, junctions and redirects, including any redirected ancestor."""
    if path.is_symlink() or path.resolve() != path:
        raise Failure("redirected_development_path")
    return path


def tool(name, tree):
    # Do not let SearchPath pick git.exe or uv.exe from the current checkout.
    blocked = tree.parent if tree.parent.name == "LabDevelopment" else tree
    for item in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(item.strip('"'))
        if folder.is_absolute():
            exe = (folder / name).resolve()
            if (
                exe.is_file()
                and exe.parent != Path.cwd().resolve()
                and not exe.is_relative_to(blocked)
                and not exe.is_relative_to(Path(__file__).resolve().parent)
            ):
                return exe
    raise Failure("missing_development_tools")


def environment(*executables):
    # Do not pass Git/uv overrides, proxies, Python search paths or personal credentials.
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "PROGRAMFILES",
        "PROGRAMW6432",
        "PROGRAMFILES(X86)",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "SYSTEMDRIVE",
        "TEMP",
        "TMP",
        "COMSPEC",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    paths = [str(exe.parent) for exe in executables]
    if "SYSTEMROOT" in env:
        paths.append(str(Path(env["SYSTEMROOT"]) / "System32"))
    env.update(
        PATH=os.pathsep.join(paths),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https",
        UV_PYTHON_DOWNLOADS="never",
        NoDefaultCurrentDirectoryInExePath="1",
    )
    return env


def command(tree, name, *args, timeout=15, error="checkout_failed"):
    exe = tool(name, tree)
    if name == "git.exe":
        args = (
            "--no-optional-locks",
            "--no-replace-objects",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "http.followRedirects=false",
            *args,
        )
    env = environment(exe)
    env["GIT_CEILING_DIRECTORIES"] = str(tree.parent)
    try:
        return subprocess.check_output(
            [exe, *args],
            cwd=tree,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=timeout,
        ).strip()
    except (subprocess.SubprocessError, OSError):
        raise Failure(error) from None


def check_main(root, target):
    ref = command(
        root,
        "git.exe",
        "ls-remote",
        "--exit-code",
        ORIGIN,
        "refs/heads/main",
        timeout=30,
        error="github_unavailable",
    )
    if ref != commit(target).encode() + b"\trefs/heads/main":
        raise Failure("main_changed")


def checkout(root, build):
    name = build["directory"]
    if not re.fullmatch("[0-9a-f]{16}", name):
        raise Failure("invalid_development_directory")
    return local(root / name)


def compatible(tree):
    def unique(items):
        if len(items) != len(dict(items)):
            raise Failure("incompatible_components")
        return dict(items)

    try:
        data = json.loads(
            local(tree / "lab-development.json").read_bytes(), object_pairs_hook=unique
        )
    except (ValueError, OSError):
        raise Failure("incompatible_components") from None
    if data != CONTRACT or any(type(v) is not int for v in data.values()):
        raise Failure("incompatible_components")


def clean(tree, target):
    local(tree)
    if (
        not local(tree / ".git").is_dir()
        or command(tree, "git.exe", "rev-parse", "--verify", "HEAD") != commit(target).encode()
        or command(tree, "git.exe", "status", "--porcelain", "--untracked-files=all")
        or not local(tree / AGENT).is_file()
        or not local(tree / CONTROLLER).is_file()
    ):
        raise Failure("checkout_changed")


def verify(root, build):
    tree = checkout(root, build)
    clean(tree, build["commit"])
    compatible(tree)
    return tree


def stage(root, target):
    build = {"directory": secrets.token_hex(8), "commit": commit(target)}
    tree = checkout(root, build)
    tree.mkdir()
    command(
        tree,
        "git.exe",
        "clone",
        "--depth=1",
        "--config",
        "core.autocrlf=false",
        "--template=",
        "--single-branch",
        "--branch",
        "main",
        "--no-tags",
        "--no-checkout",
        ORIGIN,
        ".",
        timeout=150,
        error="github_unavailable",
    )
    # Do not run project/dependency code until the exact approved tree and components agree.
    if command(tree, "git.exe", "rev-parse", "refs/remotes/origin/main") != target.encode():
        raise Failure("main_changed")
    entries = command(tree, "git.exe", "ls-tree", "-r", "-z", target)
    if any(row.startswith((b"120000 ", b"160000 ")) for row in entries.split(b"\0")):
        raise Failure("unsupported_checkout_link")
    command(tree, "git.exe", "switch", "--detach", target, timeout=30)
    verify(root, build)
    if (tree / ".venv").exists():
        raise Failure("unexpected_environment")
    command(
        tree,
        "uv.exe",
        "--no-config",
        "sync",
        "--frozen",
        "--python",
        sys.executable,
        timeout=300,
        error="dependency_setup_failed",
    )
    verify(root, build)
    check_main(root, target)
    return build


def atomic(path, payload):
    local(path)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    Path(out.name).replace(path)


def read(path):
    return json.loads(local(path).read_bytes())


def digest(source):
    return hashlib.sha256(source.replace(b"\r\n", b"\n")).hexdigest()


def save(root, active, deployment=None):
    state = {
        "active": active,
        "deployment": deployment,
        "controller": digest(Path(__file__).read_bytes()),
    }
    atomic(root / "state.json", json.dumps(state).encode())


def versions(message, fields):
    if any(type(message.get(key)) is not int or message[key] != WIRE[key] for key in fields):
        raise Failure("incompatible_agent")


def agent_identity(health, target):
    """Bind the pairing and both local model approvals across Agent replacements."""
    versions(health, WIRE)
    if (
        health.get("commit") != target
        or not health.get("owner")
        or not health.get("model")
        or not isinstance(health.get("digest"), str)
        or not re.fullmatch("[a-f0-9]{64}", health["digest"])
    ):
        raise Failure("agent_identity_mismatch")
    if "candidate_model" in health or "candidate_digest" in health:
        name = health.get("candidate_model")
        if (
            not isinstance(name, str)
            or not name
            or name == health["model"]
            or not isinstance(health.get("candidate_digest"), str)
            or not re.fullmatch("[a-f0-9]{64}", health["candidate_digest"])
        ):
            raise Failure("agent_identity_mismatch")
    return {key: value for key, value in health.items() if key != "commit"}


class Child:
    """The current manager retains the exclusive listener across Agent restarts."""

    def __init__(self, root, build, listener, deployment=None, *, probe=False):
        tree = verify(root, build)
        python = local(tree / PYTHON)
        self.messages = queue.Queue()
        env = environment(tool("git.exe", tree))
        # Keep the local opt-in out of build commands, probes and the control pipe.
        debug_raw = not probe and os.environ.get("VIOLETT_DEBUG_RAW") == "1"
        if debug_raw:
            env["VIOLETT_DEBUG_RAW"] = "1"
        self.process = subprocess.Popen(
            [python, "-I", "-B", "-u", tree / AGENT, "managed", *(["--probe"] if probe else [])],
            cwd=tree,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None if debug_raw else subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        try:
            threading.Thread(target=self.read, daemon=True).start()
            hello = self.receive(15)
            versions(hello, ("protocol", "agent"))
            status = deployment or {}
            self.write(
                commit=build["commit"],
                listener=listener.share(hello["pid"]).hex(),
                target=status.get("target"),
                attempt=status.get("attempt"),
                **WIRE,
            )
            self.identity = agent_identity(self.receive(30), build["commit"])
            # Check that this process really serves HTTP AND still requires authentication.
            with closing(http.client.HTTPConnection(*listener.getsockname(), timeout=5)) as client:
                client.request("GET", "/v1/health", headers={"Tailscale-User-Login": "probe"})
                if client.getresponse().status != 401:
                    raise Failure("agent_authentication_failed")
        except BaseException:
            self.close()
            raise

    def read(self):
        try:
            with self.process.stdout as pipe:
                while line := pipe.readline(512):
                    self.messages.put(line)
        finally:
            self.messages.put(None)

    def receive(self, timeout):
        line = self.messages.get(timeout=timeout)
        if not line or not line.endswith(b"\n"):
            raise Failure("agent_stopped")
        return json.loads(line)

    def write(self, **message):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        self.process.stdin.flush()

    def publish(self, status):
        row = status or {"phase": "idle", "target": None, "attempt": None, "error": None}
        self.write(**{key: row[key] for key in ("phase", "target", "attempt", "error")})

    def close(self):
        with suppress(OSError):
            self.process.stdin.close()
        self.process.wait(timeout=30)


def run(root, listener):
    state = read(root / "state.json")
    current, last = state["active"], state.get("deployment")
    if last and last["phase"] == "staging":
        last = {**last, "phase": "failed", "error": "interrupted"}
        save(root, current, last)
    child = Child(root, current, listener, last)
    try:
        child.publish(last)
        print("Lab development Agent ready. Press Ctrl+C to stop.", flush=True)
        while True:
            try:
                message = child.receive(1)
            except queue.Empty:
                continue
            target, attempt = commit(message["stage"]), message["attempt"]
            if not re.fullmatch("[a-f0-9]{32}", attempt):
                raise Failure("invalid_attempt")
            request = {
                "previous": current["commit"],
                "target": target,
                "attempt": attempt,
                "phase": "staging",
                "error": None,
            }
            try:
                save(root, current, request)
                if target == current["commit"]:
                    check_main(root, target)
                    verify(root, current)
                    ready = {**request, "phase": "ready"}
                    save(root, current, ready)
                    child.publish(ready)
                    continue
                candidate = stage(root, target)
            except (Failure, OSError) as exc:
                error = str(exc) if isinstance(exc, Failure) else "development_storage_failed"
                failed = {**request, "phase": "failed", "error": error}
                with suppress(OSError):
                    save(root, current, failed)
                child.publish(failed)
                continue

            child.publish({**request, "phase": "restarting"})
            identity = child.identity
            child.close()
            child = None
            try:
                child = Child(root, candidate, listener, request)
                if child.identity != identity:
                    raise Failure("agent_identity_mismatch")
                ready = {**request, "phase": "ready"}
                save(root, candidate, ready)
            except Exception as exc:  # noqa: BLE001 - any candidate startup fault restores the old build
                if child:
                    child.close()
                child = Child(root, current, listener, request)
                error = str(exc) if isinstance(exc, Failure) else "startup_failed"
                failed = {**request, "phase": "failed", "error": error + "_previous_restored"}
                with suppress(OSError):
                    save(root, current, failed)
                child.publish(failed)
            else:
                current = candidate
                child.publish(ready)
    finally:
        if child:
            child.close()


def checked_controller(root, state, source, *, previous=False):
    # Local integrity check against the installed state, not a remote signature.
    expected = state.get("controller", LEGACY)
    if digest(source) != expected:
        raise Failure("controller_changed")
    if previous:
        # A preserved controller can implement a different contract than its replacement.
        clean(checkout(root, state["active"]), state["active"]["commit"])
    else:
        verify(root, state["active"])
    return expected


def backup_source(root, state):
    name = state.get("controller", LEGACY)
    if not re.fullmatch("[a-f0-9]{64}", name):
        raise Failure("invalid_controller_backup")
    source = local(root / f"manager-{name}.py").read_bytes()
    checked_controller(root, state, source, previous=True)
    return source


def restore(root):
    """Replay the durable intent after an interrupted offline replacement."""
    intent = local(root / "maintenance.json")
    previous = read(intent)
    script, state = root / "manager.py", root / "state.json"
    if previous is None:
        # Interrupted first install. Preserve any partial output outside the active paths.
        folder = root / ("incomplete-" + secrets.token_hex(8))
        folder.mkdir()
        for path in (state, script):
            if local(path).exists():
                path.replace(folder / path.name)
    else:
        source = backup_source(root, previous)
        atomic(state, json.dumps(previous).encode())
        atomic(script, source)
    intent.unlink()


def maintenance(root, target, *, install):
    script = local(root / "manager.py")
    state = local(root / "state.json")
    previous = None
    if install:
        if state.exists() or script.exists():
            raise Failure("already_installed")
    else:
        previous = read(state)
        old = script.read_bytes()
        name = checked_controller(root, previous, old, previous=True)
        backup = local(root / f"manager-{name}.py")
        if not backup.exists():
            atomic(backup, old)
        if digest(backup.read_bytes()) != name:
            raise Failure("invalid_controller_backup")

    candidate = stage(root, target)
    source = (checkout(root, candidate) / CONTROLLER).read_bytes()
    if digest(source) != digest(Path(__file__).read_bytes()):
        raise Failure("use_reviewed_main_manager")
    # External controller holds manager.lock. Never overwrite the process executing this code.
    intent = root / "maintenance.json"
    atomic(intent, json.dumps(previous).encode())
    try:
        atomic(script, source)
        save(root, candidate)
        verify_replacement(root, target)
        if previous:
            intent.replace(local(root / "previous.json"))
        else:
            intent.unlink()
    except BaseException:
        if intent.exists():
            restore(root)
        raise


def verify_replacement(root, target):
    # Run the installed copy and a real isolated Agent over a private ephemeral listener.
    try:
        output = subprocess.check_output(
            [sys.executable, "-I", "-B", root / "manager.py", "probe", "--commit", target],
            cwd=root,
            env=environment(tool("git.exe", root)),
            timeout=100,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if output.strip() != target.encode():
            raise Failure("controller_probe_failed")
    except (OSError, subprocess.SubprocessError):
        raise Failure("controller_probe_failed") from None


def controller_probe(root, target):
    state = read(root / "state.json")
    if state["active"]["commit"] != commit(target):
        raise Failure("controller_commit_mismatch")
    checked_controller(root, state, Path(__file__).read_bytes())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        child = Child(root, state["active"], listener, probe=True)
        try:
            child.publish(None)
        finally:
            child.close()
        if child.process.returncode != 0:
            raise Failure("controller_probe_failed")
    print(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "maintain", "probe"):
        commands.add_parser(action, allow_abbrev=False).add_argument("--commit", required=True)
    for action in ("run", "recover", "rollback"):
        commands.add_parser(action, allow_abbrev=False)
    args = parser.parse_args()
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 11)
        or not sys.flags.isolated
        or sys.maxsize <= 2**32
        or ctypes.windll.shell32.IsUserAnAdmin()
    ):
        raise Failure("use_standard_windows_account_with_python_3.11_x64_-I")
    profile = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 28, None, 0, profile) != 0 or Path(
        profile.value
    ) != Path(os.environ["LOCALAPPDATA"]):
        raise Failure("use_original_windows_profile")
    root = local(Path(profile.value) / "VIOLETT" / "LabDevelopment")
    if not root.drive or ctypes.windll.kernel32.GetDriveTypeW(root.anchor) != 3:
        raise Failure("use_local_fixed_disk")
    root.mkdir(parents=True, exist_ok=True)
    script = local(root / "manager.py")
    here = local(Path(__file__).absolute())
    if args.action in ("run", "probe"):
        if here != script:
            raise Failure("run_the_installed_manager")
    elif here.is_relative_to(root) or here.name != CONTROLLER.name:
        raise Failure("use_external_maintenance_checkout")
    if args.action == "probe":
        controller_probe(root, args.commit)
        return

    import msvcrt

    with local(root / "manager.lock").open("a+b") as lock:
        try:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Failure("stop_the_manager_first") from None
        intent = local(root / "maintenance.json")
        if args.action == "recover":
            if not intent.is_file():
                raise Failure("no_interrupted_maintenance")
            restore(root)
            print("Recovered. Check the previous installation before starting.")
            return
        if intent.exists():
            raise Failure("recover_interrupted_maintenance_first")
        if args.action == "rollback":
            previous = read(root / "previous.json")
            backup_source(root, previous)
            atomic(intent, json.dumps(previous).encode())
            restore(root)
            print("Restored previous manager and development checkout.")
            return
        if args.action in ("install", "maintain"):
            source = here.parents[2]
            clean(source, args.commit)
            compatible(source)
            check_main(root, args.commit)
            maintenance(root, args.commit, install=args.action == "install")
            print("Lab development manager v1 verified. Run the installed copy.")
            return
        checked_controller(root, read(root / "state.json"), script.read_bytes())
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(ADDRESS)
            listener.listen(8)
            run(root, listener)


if __name__ == "__main__":
    try:
        main()
    except Failure as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        print("Stopped.")
    except Exception:  # noqa: BLE001 - keep host details out of the console
        raise SystemExit(
            "Check the development folder, account, pairing, tools and Agent port."
        ) from None
