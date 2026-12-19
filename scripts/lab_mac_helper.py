#!/usr/bin/python3 -I
"""Standalone helper for the owner's dedicated development copy of VIOLETT Lab."""

import json
import os
import plistlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path.home() / "VIOLETT-Lab-Dev"
UPSTREAM = "https://github.com/markl2006/VIOLETT-.git"
APP = "VIOLETT Lab.app"
BINARY = Path("Contents/MacOS/violett-lab")
HELPER = "lab_mac_helper.py"
SHA = re.compile("[0-9a-f]{40}")


class Failure(Exception):
    """Only these fixed messages may be sent to the UI."""


def require(condition, message):
    if not condition:
        raise Failure(message)


def environment():
    home = Path.home()
    return {
        **{
            k: os.environ[k]
            for k in ("USER", "LOGNAME", "__CF_USER_TEXT_ENCODING")
            if k in os.environ
        },
        "HOME": str(home),
        "TMPDIR": tempfile.gettempdir(),
        "PATH": f"{home}/.cargo/bin:{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:"
        "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "en_US.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "NPM_CONFIG_USERCONFIG": os.devnull,
    }


def run(cwd, args, label, *, capture=False, timeout=300):
    # Do not pass credentials, user-supplied Git redirects or signing settings into builds.
    env = environment()
    if args[0] == "npm":
        env["CARGO_TARGET_DIR"] = str(cwd / "src-tauri/target")
    with subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
    ) as proc:
        try:
            out, _ = proc.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            os.killpg(proc.pid, signal.SIGKILL)
            raise Failure(label + " timed out or was interrupted.") from None
        require(proc.returncode == 0, label + " failed.")
        return out.strip() if capture else None


def validate(app, target=None):
    executable = app / BINARY
    require(
        app.resolve() == app
        and executable.resolve() == executable
        and executable.is_file()
        and os.access(executable, os.X_OK),
        "The Mac development bundle is missing or redirected.",
    )
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    require(
        info.get("CFBundleIdentifier") == "com.violett.lab"
        and info.get("CFBundleExecutable") == executable.name,
        "Unexpected Mac application identity.",
    )
    if target:
        require(target.encode() in executable.read_bytes(), "Wrong Mac build revision.")


def build(work, target):
    git = "/usr/bin/git"
    run(
        work,
        [
            git,
            "-c",
            "http.followRedirects=false",
            "clone",
            "--no-checkout",
            "--no-tags",
            "--single-branch",
            "--branch",
            "main",
            "--depth=1",
            "--",
            UPSTREAM,
            "checkout",
        ],
        "Downloading GitHub main",
    )
    source = work / "checkout"
    head = run(source, [git, "rev-parse", "origin/main"], "Reading main", capture=True)
    require(head == target.encode(), "GitHub main moved. Review the new commit and retry.")
    run(source, [git, "switch", "--detach", target], "Checking out main")
    lab = source / "apps/lab"
    run(lab, ["npm", "ci", "--no-audit", "--no-fund"], "Installing locked npm dependencies")
    run(
        lab,
        ["npm", "run", "tauri", "--", "build", "--bundles", "app", "--no-sign", "--", "--locked"],
        "Building the Mac app with Cargo and Tauri",
        timeout=1800,
    )
    revision = run(source, [git, "rev-parse", "HEAD"], "Checking revision", capture=True)
    dirty = run(source, [git, "status", "--porcelain"], "Checking checkout", capture=True)
    require(revision == head and not dirty, "The Mac checkout changed during the build.")
    app = lab / "src-tauri/target/release/bundle/macos" / APP
    validate(app, target)
    return app


def status(phase, target, error=None):
    data = json.dumps({"phase": phase, "target": target, "error": error})
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as stream:
        stream.write(data.encode())
    os.replace(stream.name, ROOT / "state.json")


def stage(target):
    status("staging", target)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".build-") as work:
        app = build(Path(work), target)
        pending = ROOT / "staged.app"
        if pending.exists():
            validate(pending)
            pending.rename(Path(work) / "discarded.app")
        app.rename(pending)
    status("staged", target)


def wait_for_exit(parent):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            os.kill(parent, 0)
        except ProcessLookupError:
            return
        time.sleep(0.2)
    raise Failure("Lab did not quit. The Mac app is unchanged.")


def launch():
    return subprocess.Popen(
        [ROOT / APP / BINARY],
        cwd=ROOT,
        start_new_session=True,
        env=environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def start_and_verify(target):
    ready = ROOT / "healthy"
    ready.unlink(missing_ok=True)
    proc = launch()
    deadline = time.monotonic() + 90
    try:
        while proc.poll() is None and time.monotonic() < deadline:
            if ready.is_file() and ready.read_bytes().strip() == f"{target} {proc.pid}".encode():
                time.sleep(1)
                require(proc.poll() is None, "The new Mac app exited during startup.")
                status("ready", target)
                return
            time.sleep(0.25)
        raise Failure("The new Mac app did not confirm startup at the requested commit.")
    except BaseException:
        # Stop only the unconfirmed process we created. Never launch two copies.
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise


def restore(target, reason):
    live, previous = ROOT / APP, ROOT / "previous.app"
    if previous.exists():
        validate(previous)
        if live.exists():
            validate(live)
            live.rename(ROOT / "staged.app")
        previous.rename(live)
    validate(live)
    try:
        status(
            "failed",
            target,
            reason + " Previous Mac build restored. Check Windows before retrying.",
        )
    finally:
        launch()


def activate(target, parent):
    live, pending, previous = ROOT / APP, ROOT / "staged.app", ROOT / "previous.app"
    validate(pending, target)
    if parent:
        validate(live)
        require(parent == os.getppid(), "The original Lab process is unavailable.")
        if previous.exists():
            validate(previous)
            shutil.rmtree(previous)
        if os.getpgrp() != os.getpid():
            os.setsid()
    # Establish the recovery state before telling the current app to exit.
    status("restarting", target)
    if parent:
        print("READY", flush=True)
        try:
            wait_for_exit(parent)
        except Failure as exc:
            status("failed", target, str(exc))
            raise
    try:
        if parent:
            live.rename(previous)
        pending.rename(live)
        start_and_verify(target)
    except (Failure, OSError, KeyboardInterrupt) as exc:
        reason = str(exc) if isinstance(exc, Failure) else "Could not start the new Mac app."
        if parent:
            restore(target, reason)
        else:
            status("failed", target, reason)
        raise Failure(reason) from None


def install(target):
    require(not ROOT.exists(), "Keep the existing development folder. Install needs a fresh path.")
    ROOT.mkdir(mode=0o700)
    try:
        shutil.copyfile(__file__, ROOT / HELPER)
        (ROOT / HELPER).chmod(0o700)
        stage(target)
        activate(target, None)
    except BaseException:
        # Only this newly created installation is moved. Never clear a preexisting directory.
        ROOT.rename(ROOT.with_name(ROOT.name + "-unfinished-" + uuid.uuid4().hex))
        raise


def main(argv):
    require(sys.platform == "darwin" and os.getuid() != 0, "Use a standard macOS account.")
    import fcntl

    os.umask(0o077)
    action = argv[0] if argv else ""
    require(
        (action == "recover" and len(argv) == 1)
        or (action in ("stage", "install") and len(argv) == 2 and SHA.fullmatch(argv[1]))
        or (
            action == "switch"
            and len(argv) == 3
            and SHA.fullmatch(argv[1])
            and re.fullmatch("[1-9][0-9]{0,8}", argv[2])
        ),
        "Expected install SHA, stage SHA, switch SHA PID or recover.",
    )
    if action == "install":
        return install(argv[1])
    require(
        ROOT.resolve() == ROOT
        and ROOT.stat().st_uid == os.getuid()
        and stat.S_IMODE(ROOT.stat().st_mode) == 0o700
        and Path(__file__).absolute() == ROOT / HELPER,
        "Use the installed helper in the private Mac development folder.",
    )
    lock = os.open(ROOT, os.O_RDONLY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure("Another Mac update is active.") from None
        if action == "stage":
            validate(ROOT / APP)
            require(
                json.loads((ROOT / "state.json").read_text())["phase"] != "restarting",
                "The last restart was interrupted. Quit Lab and run the recovery command.",
            )
            target = argv[1]
            try:
                stage(target)
            except (Failure, OSError, ValueError, plistlib.InvalidFileException) as exc:
                status("failed", target, safe_message(exc))
                raise
        else:
            state = json.loads((ROOT / "state.json").read_text())
            if action == "recover":
                require(state["phase"] == "restarting", "No interrupted Mac restart.")
                restore(state["target"], "Interrupted Mac restart.")
            else:
                require(
                    state["phase"] == "staged" and state["target"] == argv[1],
                    "The staged Mac commit does not match. Stage again.",
                )
                activate(argv[1], int(argv[2]))
    finally:
        os.close(lock)


def safe_message(exc):
    if isinstance(exc, Failure):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return "Missing Mac development file or tool. Check Git, Cargo, Node and npm."
    return "Check the Mac development folder, permissions and available disk space."


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as exc:  # noqa: BLE001 - never send private exception text to Lab
        if sys.argv[1:2] == ["switch"]:
            print("ERROR " + safe_message(exc), flush=True)
        else:
            print(safe_message(exc), file=sys.stderr)
        sys.exit(1)
