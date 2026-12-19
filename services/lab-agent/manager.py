"""Per-user Windows development manager. Install a stable copy outside all checkouts."""

import argparse
import ctypes
import http.client
import json
import os
import queue
import re
import secrets
import shutil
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


class Failure(Exception):
    """Only fixed codes from here may reach the paired Mac."""


def commit(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{40}", value):
        raise Failure("invalid_commit")
    return value


def environment():
    # Ignore inherited Git overrides, credentials, Python search paths and uv redirects.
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
        "PATH",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https",
        UV_PYTHON_DOWNLOADS="never",
    )
    return env


def command(tree, tool, *args, timeout=15, error="checkout_failed"):
    exe = shutil.which(tool)
    if not exe or not Path(exe).is_absolute() or Path(exe).resolve().is_relative_to(tree):
        raise Failure("missing_development_tools")
    try:
        return subprocess.check_output(
            [exe, *args],
            cwd=tree,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=environment(),
            timeout=timeout,
        ).strip()
    except (subprocess.SubprocessError, OSError):
        raise Failure(error) from None


def check_main(root, target):
    ref = command(
        root,
        "git.exe",
        "-c",
        "http.followRedirects=false",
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
    if not re.fullmatch("[0-9a-f]{16}", name) or (root / name).resolve() != root / name:
        raise Failure("invalid_development_directory")
    return root / name


def verify(root, build):
    tree = checkout(root, build)
    if (
        command(tree, "git.exe", "--no-replace-objects", "rev-parse", "--verify", "HEAD")
        != commit(build["commit"]).encode()
        or command(tree, "git.exe", "status", "--porcelain")
        or not (tree / AGENT).is_file()
    ):
        raise Failure("checkout_changed")
    return tree


def stage(root, target):
    build = {"directory": secrets.token_hex(8), "commit": commit(target)}
    tree = checkout(root, build)
    tree.mkdir()
    command(
        tree,
        "git.exe",
        "-c",
        "http.followRedirects=false",
        "clone",
        "--depth=1",
        "--config",
        "core.autocrlf=false",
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
    # Never execute a checkout fetched after main advanced past the confirmation.
    if command(tree, "git.exe", "rev-parse", "refs/remotes/origin/main") != target.encode():
        raise Failure("main_changed")
    command(tree, "git.exe", "switch", "--detach", target, timeout=30)
    verify(root, build)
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


def save(root, active, pending=None):
    # The only durable pointer changes after the candidate binds and passes its health check.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=root, delete=False) as out:
        json.dump({"active": active, "pending": pending}, out)
        out.flush()
        os.fsync(out.fileno())
    Path(out.name).replace(root / "state.json")


class Child:
    """Control only the process we started. Keep the listener stable across restarts."""

    def __init__(self, root, build, listener):
        tree = verify(root, build)
        self.messages = queue.Queue()
        self.process = subprocess.Popen(
            [tree / ".venv/Scripts/python.exe", "-I", "-B", "-u", tree / AGENT, "managed"],
            cwd=tree,
            env=environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        try:
            threading.Thread(target=self.read, daemon=True).start()
            pid = self.receive(15)["pid"]
            self.write(commit=build["commit"], listener=listener.share(pid).hex())
            health = self.receive(30)
            if health.pop("commit") != build["commit"] or not health["owner"]:
                raise Failure("agent_identity_mismatch")
            self.identity = health
            # Verify the new HTTP handler is responding AND still requires authentication.
            with closing(http.client.HTTPConnection(*ADDRESS, timeout=5)) as probe:
                probe.request("GET", "/v1/health", headers={"Tailscale-User-Login": "probe"})
                if probe.getresponse().status != 401:
                    raise Failure("agent_authentication_failed")
        except BaseException:
            self.close()
            raise

    def read(self):
        with self.process.stdout as pipe:
            while line := pipe.readline(512):
                self.messages.put(line)
        self.messages.put(None)

    def receive(self, timeout):
        line = self.messages.get(timeout=timeout)
        if not line:
            raise Failure("agent_stopped")
        return json.loads(line)

    def write(self, **message):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        self.process.stdin.flush()

    def publish(self, phase, target=None, error=None):
        self.write(phase=phase, target=target, error=error)

    def close(self):
        with suppress(OSError):
            self.process.stdin.close()
        self.process.wait(timeout=30)


def run(root, listener):
    state = json.loads((root / "state.json").read_bytes())
    current = state["active"]
    child = Child(root, current, listener)
    try:
        if state["pending"]:
            child.publish("failed", commit(state["pending"]), "interrupted")
            with suppress(OSError):
                save(root, current)
        else:
            child.publish("idle")
        print("Lab development Agent ready. Press Ctrl+C to stop.", flush=True)
        while True:
            try:
                target = commit(child.receive(1)["stage"])
            except queue.Empty:
                continue
            try:
                save(root, current, target)
                if target == current["commit"]:
                    check_main(root, target)
                    verify(root, current)
                    save(root, current)
                    child.publish("ready", target)
                    continue
                candidate = stage(root, target)
            except (Failure, OSError) as exc:
                error = str(exc) if isinstance(exc, Failure) else "development_storage_failed"
                with suppress(OSError):
                    save(root, current)
                child.publish("failed", target, error)
                continue

            child.publish("restarting", target)
            identity = child.identity
            child.close()
            child = None
            try:
                child = Child(root, candidate, listener)
                if child.identity != identity:
                    raise Failure("agent_identity_mismatch")
                save(root, candidate)
            except Exception:  # noqa: BLE001 - any candidate startup fault restores the old build
                if child:
                    child.close()
                child = Child(root, current, listener)
                with suppress(OSError):
                    save(root, current)
                child.publish("failed", target, "startup_failed_previous_restored")
            else:
                current = candidate
                child.publish("ready", target)
    finally:
        if child:
            child.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install", allow_abbrev=False).add_argument("--commit", required=True)
    commands.add_parser("run", allow_abbrev=False)
    args = parser.parse_args()
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 11)
        or not sys.flags.isolated
        or sys.maxsize <= 2**32
        or ctypes.windll.shell32.IsUserAnAdmin()
    ):
        raise Failure("use_standard_windows_account_with_python_3.11_x64_-I")
    root = Path(os.environ["LOCALAPPDATA"]).resolve() / "VIOLETT" / "LabDevelopment"
    root.mkdir(parents=True, exist_ok=True)
    if root.resolve() != root:
        raise Failure("invalid_development_directory")
    import msvcrt

    with (root / "manager.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        manager = root / "manager.py"
        if args.action == "install":
            if (root / "state.json").exists():
                raise Failure("already_installed")
            build = stage(root, args.commit)
            source = checkout(root, build) / AGENT.with_name("manager.py")
            if source.read_text(encoding="utf-8") != Path(__file__).read_text(encoding="utf-8"):
                raise Failure("use_reviewed_main_manager")
            with manager.open("xb") as output:
                output.write(source.read_bytes())
            save(root, build)
            print("Installed Lab development manager. Run the installed copy.")
            return
        if Path(__file__).resolve() != manager:
            raise Failure("run_the_installed_manager")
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
