#!/usr/bin/python3 -I
"""Standalone helper for the owner's dedicated development copy of VIOLETT Lab."""

import hashlib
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
from contextlib import contextmanager
from pathlib import Path

ROOT = Path.home() / "VIOLETT-Lab-Dev"
UPSTREAM = "https://github.com/markl2006/VIOLETT-.git"
APP = "VIOLETT Lab.app"
BINARY = Path("Contents/MacOS/violett-lab")
HELPER = "lab_mac_helper.py"
SHA = re.compile("[0-9a-f]{40}")
VERSION = {"protocol": 1, "mac_helper": 1, "manager": 1, "agent": 1, "lab": 1}
# PR #21 installed this one unversioned script before there was an installation receipt.
LEGACY = "b2dd9d1d3ed2b8fc2d8af5eb03fa7684d1a39ae17f0dbc9b6de6cae574971c2e"
MAINTENANCE = "maintenance-pending.json"
GIT = "/usr/bin/git"


class Failure(Exception):
    """Only these fixed messages may be sent to the UI."""


def require(condition, message):
    if not condition:
        raise Failure(message)


def read(path, limit=4096):
    require(path.resolve() == path, "The development file is redirected.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(fd)
        require(
            stat.S_ISREG(meta.st_mode)
            and meta.st_nlink == 1
            and meta.st_uid == os.getuid()
            and not meta.st_mode & 0o022
            and meta.st_size <= limit,
            "Expected an owned regular development file.",
        )
        data = stream.read(meta.st_size + 1)
        require(len(data) == meta.st_size, "A development file changed while reading.")
        return data


def write(name, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())
    os.replace(stream.name, ROOT / name)
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def compatible(data, expected=VERSION):
    def distinct(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError
        return dict(pairs)

    try:
        manifest = json.loads(data, object_pairs_hook=distinct)
    except ValueError:
        manifest = None
    require(
        isinstance(manifest, dict)
        and manifest.keys() == VERSION.keys()
        and all(type(item) is int and item > 0 for item in manifest.values())
        and (expected is None or manifest == expected),
        "Incompatible Lab development versions. Follow the helper maintenance instructions.",
    )
    return manifest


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
        "GIT_NO_REPLACE_OBJECTS": "1",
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
    plist = read(app / "Contents/Info.plist", 65536)
    info = plistlib.loads(plist)
    require(
        info.get("CFBundleIdentifier") == "com.violett.lab"
        and info.get("CFBundleExecutable") == executable.name,
        "Unexpected Mac application identity.",
    )
    binary = read(executable, 256 * 1024 * 1024)
    if target:
        require(target.encode() in binary, "Wrong Mac build revision.")
    digest = hashlib.sha256(binary)
    digest.update(plist)
    for path in sorted(app.rglob("*")):
        require(not path.is_symlink(), "The Mac bundle contains a redirected file.")
        if path.is_dir() or path in (executable, app / "Contents/Info.plist"):
            continue
        digest.update(path.relative_to(app).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(read(path, 64 * 1024 * 1024)).digest())
    return digest.hexdigest()


def check_source(source, target, pristine=False):
    def git(*args):
        return run(
            source, [GIT, "-c", "core.fsmonitor=false", *args], "Checking checkout", capture=True
        )

    require(
        source.resolve() == source
        and git("rev-parse", "--verify", "HEAD") == target.encode()
        and git("rev-parse", "--verify", "refs/remotes/origin/main") == target.encode()
        and git("remote", "get-url", "origin") == UPSTREAM.encode(),
        "The Mac checkout does not match the reviewed GitHub main revision.",
    )
    flags = ["--ignored"] if pristine else []
    require(not git("status", "--porcelain", *flags), "The Mac checkout changed during the build.")
    lab = source / "apps/lab"
    require(lab.is_dir() and lab.resolve() == lab, "The Mac source directory is redirected.")
    if pristine:
        tracked = git("ls-files", "-s", "-z", "--", "apps/lab")
        require(
            all(item.startswith((b"100644 ", b"100755 ")) for item in tracked.split(b"\0") if item),
            "The Mac checkout contains a link or submodule in the app.",
        )
    compatible(read(source / "lab-development.json"))


def build(work, target):
    run(
        work,
        [
            GIT,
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
    head = run(
        source,
        [GIT, "rev-parse", "--verify", "refs/remotes/origin/main"],
        "Reading main",
        capture=True,
    )
    require(head == target.encode(), "GitHub main moved. Review the new commit and retry.")
    run(source, [GIT, "switch", "--detach", target], "Checking out main")
    check_source(source, target, pristine=True)
    lab = source / "apps/lab"
    run(lab, ["npm", "ci", "--no-audit", "--no-fund"], "Installing locked npm dependencies")
    check_source(source, target)
    run(
        lab,
        ["npm", "run", "tauri", "--", "build", "--bundles", "app", "--no-sign", "--", "--locked"],
        "Building the Mac app with Cargo and Tauri",
        timeout=1800,
    )
    check_source(source, target)
    app = lab / "src-tauri/target/release/bundle/macos" / APP
    current = run(
        work,
        [
            GIT,
            "-c",
            "http.followRedirects=false",
            "ls-remote",
            "--exit-code",
            "--refs",
            UPSTREAM,
            "refs/heads/main",
        ],
        "Rechecking GitHub main",
        capture=True,
        timeout=60,
    )
    require(
        current == head + b"\trefs/heads/main",
        "GitHub main moved during the Mac build. Review and retry.",
    )
    return app


def status(phase, target, error=None):
    data = json.dumps({"phase": phase, "target": target, "error": error})
    write("state.json", data.encode())


def stage(target):
    status("staging", target)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".build-") as work:
        app = build(Path(work), target)
        digest = validate(app, target)
        pending = ROOT / "staged.app"
        if pending.exists():
            validate(pending)
            pending.rename(Path(work) / "discarded.app")
        app.rename(pending)
        write("staged.sha256", digest.encode())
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
            if ready.is_file() and read(ready).strip() == f"{target} {proc.pid}".encode():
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

    def check_stage():
        digest = validate(pending, target)
        require(
            digest.encode() == read(ROOT / "staged.sha256"), "Staged Mac app changed. Rebuild it."
        )

    check_stage()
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
            check_stage()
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


def reviewed_script(target):
    # Controller maintenance runs from a separate checkout, never from the helper it replaces.
    script = Path(__file__).absolute()
    source = script.parent.parent
    require(
        script == source / "scripts" / HELPER and ROOT not in script.resolve().parents,
        "Run maintenance from a fresh reviewed checkout outside the development folder.",
    )
    check_source(source, target, pristine=True)
    contents = read(script, 128 * 1024)
    expected = run(source, [GIT, "show", f"HEAD:scripts/{HELPER}"], "Checking helper", capture=True)
    require(contents.strip() == expected, "The reviewed Mac helper changed.")
    return contents


def probe(path, expected=VERSION):
    return compatible(
        run(
            ROOT,
            ["/usr/bin/python3", "-I", "-B", str(path), "version"],
            "Testing the Mac helper",
            capture=True,
            timeout=10,
        ),
        expected,
    )


def publish_helper(contents):
    write(HELPER, contents, 0o700)
    write("helper.sha256", hashlib.sha256(contents).hexdigest().encode())
    require(read(ROOT / HELPER, 128 * 1024) == contents, "Mac helper replacement did not match.")
    probe(ROOT / HELPER)


@contextmanager
def locked(path):
    import fcntl

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags | (os.O_DIRECTORY if path == ROOT else os.O_CREAT), 0o600)
    try:
        if path != ROOT:
            meta = os.fstat(fd)
            require(
                stat.S_ISREG(meta.st_mode)
                and meta.st_nlink == 1
                and meta.st_uid == os.getuid()
                and not meta.st_mode & 0o077,
                "Unsafe Mac coordinator lock.",
            )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure("Another Mac update is active.") from None
        yield
    finally:
        os.close(fd)


def require_quit():
    result = subprocess.run(
        ["/usr/bin/pgrep", "-u", str(os.getuid()), "-x", "violett-lab|VIOLETT Lab"],
        env=environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    require(result.returncode == 1, "Quit all Lab copies before Mac maintenance or recovery.")


def install(target):
    require(not ROOT.exists(), "Keep the existing development folder. Install needs a fresh path.")
    contents = reviewed_script(target)
    require_quit()
    ROOT.mkdir(mode=0o700)
    try:
        with locked(ROOT):
            publish_helper(contents)
            stage(target)
            require_quit()
            activate(target, None)
    except BaseException:
        # Only this newly created installation is moved. Never clear a preexisting directory.
        ROOT.rename(ROOT.with_name(ROOT.name + "-unfinished-" + uuid.uuid4().hex))
        raise


def installed_helper():
    current = read(ROOT / HELPER, 128 * 1024)
    receipt = ROOT / "helper.sha256"
    expected = read(receipt).decode() if receipt.exists() else LEGACY
    require(
        hashlib.sha256(current).hexdigest() == expected,
        "Installed helper differs from its receipt or the original PR #21 helper.",
    )
    return current


def rollback_maintenance():
    require_quit()
    saved = json.loads(read(ROOT / MAINTENANCE))
    previous = read(ROOT / "previous-helper.py", 128 * 1024)
    require(
        hashlib.sha256(previous).hexdigest() == saved["helper"],
        "Previous Mac helper failed verification. Keep the installation for inspection.",
    )
    live, old = ROOT / APP, ROOT / "previous.app"
    require(
        validate(old if old.exists() else live) == saved["app"],
        "Previous Mac bundle failed verification. Keep the installation for inspection.",
    )
    # The receipt remains until both restorations finish. Repeating recovery is safe.
    write(HELPER, previous, 0o700)
    write("helper.sha256", saved["helper"].encode())
    if saved["helper"] != LEGACY:
        probe(ROOT / HELPER, saved["versions"])
    if old.exists():
        if live.exists():
            live.rename(ROOT / ("unfinished-" + uuid.uuid4().hex + ".app"))
        old.rename(live)
    status("failed", saved["target"], "Maintenance rolled back. Check the Windows revision.")
    (ROOT / MAINTENANCE).unlink()


def maintain(target, replacement):
    live, old = ROOT / APP, ROOT / "previous.app"
    previous = installed_helper()
    snapshot = {
        "target": target,
        "helper": hashlib.sha256(previous).hexdigest(),
        "app": validate(live),
    }
    if snapshot["helper"] != LEGACY:
        snapshot["versions"] = probe(ROOT / HELPER, expected=None)
    require(
        json.loads(read(ROOT / "state.json"))["phase"] != "restarting",
        "Recover the interrupted app switch before maintenance.",
    )
    probe(Path(__file__).absolute())
    stage(target)
    require_quit()
    require(
        installed_helper() == previous and validate(live) == snapshot["app"],
        "The existing development installation changed during maintenance.",
    )
    if old.exists():
        validate(old)
        shutil.rmtree(old)
    write("previous-helper.py", previous, 0o700)
    require(read(ROOT / "previous-helper.py", 128 * 1024) == previous, "Mac helper backup failed.")
    write(MAINTENANCE, json.dumps(snapshot).encode())
    try:
        publish_helper(replacement)
        live.rename(old)
        activate(target, None)
    except BaseException:
        rollback_maintenance()
        raise
    # The new helper passed its probe and the matching app acknowledged its PID and SHA.
    os.replace(ROOT / MAINTENANCE, ROOT / "previous-helper.json")


def main(argv):
    if argv == ["version"]:
        print(json.dumps(VERSION, separators=(",", ":")))
        return
    require(sys.platform == "darwin" and os.getuid() != 0, "Use a standard macOS account.")
    os.umask(0o077)
    action = argv[0] if argv else ""
    require(
        (action == "recover" and len(argv) == 1)
        or (
            action in ("stage", "install", "maintain", "recover-helper")
            and len(argv) == 2
            and SHA.fullmatch(argv[1])
        )
        or (
            action == "switch"
            and len(argv) == 3
            and SHA.fullmatch(argv[1])
            and re.fullmatch("[1-9][0-9]{0,8}", argv[2])
        ),
        "Expected install SHA, stage SHA, switch SHA PID, recover, maintain SHA or recover-helper SHA.",
    )
    if action == "install":
        return install(argv[1])
    require(
        ROOT.resolve() == ROOT
        and ROOT.stat().st_uid == os.getuid()
        and stat.S_IMODE(ROOT.stat().st_mode) == 0o700,
        "Use the private Mac development folder.",
    )
    with locked(ROOT):
        pending = (ROOT / MAINTENANCE).exists()
        if action in ("maintain", "recover-helper"):
            with locked(ROOT / ".coordinator.lock"):
                require_quit()
                contents = reviewed_script(argv[1])
                if action == "recover-helper":
                    require(pending, "No interrupted Mac helper maintenance.")
                    return rollback_maintenance()
                require(not pending, "Run recover-helper before continuing.")
                return maintain(argv[1], contents)
        require(not pending, "Run recover-helper from a reviewed checkout before continuing.")
        require(Path(__file__).absolute() == ROOT / HELPER, "Use the installed Mac helper.")
        installed_helper()
        state = json.loads(read(ROOT / "state.json"))
        if action == "recover":
            require_quit()
            require(state["phase"] == "restarting", "No interrupted Mac restart.")
            restore(state["target"], "Interrupted Mac restart.")
        elif action == "stage":
            validate(ROOT / APP)
            require(
                state["phase"] != "restarting",
                "The last restart was interrupted. Quit Lab and run the recovery command.",
            )
            try:
                stage(argv[1])
            except (Failure, OSError, ValueError, plistlib.InvalidFileException) as exc:
                status("failed", argv[1], safe_message(exc))
                raise
        else:
            require(
                state["phase"] == "staged" and state["target"] == argv[1],
                "The staged Mac commit does not match. Stage again.",
            )
            activate(argv[1], int(argv[2]))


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
