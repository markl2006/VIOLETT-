"""Run the trusted regression suite with disposable state and an independent host-data guard."""

import ipaddress
import os
from contextlib import chdir
from pathlib import Path
import sys
import tempfile
import traceback


def main(test_args=None):
    import pytest
    import dotenv
    from violett import paths

    real_state = paths.STATE_DIR.resolve()
    real_vault = (Path.home() / "Documents" / "THE VAULT").resolve()
    env_file = paths.PROJECT_ROOT / ".env"
    denied = []
    path_counts = {"open": 1, "sqlite3.connect": 1, "os.mkdir": 1, "os.remove": 1, "os.rmdir": 1,
                   "os.truncate": 1, "os.chmod": 1, "os.utime": 1, "os.rename": 2, "os.link": 2,
                   "os.listdir": 1, "os.scandir": 1}

    def record_denial(operation):
        frames = traceback.extract_stack(limit=18)
        callers = [f"{Path(f.filename).name}:{f.lineno}" for f in frames
                   if Path(f.filename).name != "genesis_regression.py"]
        denied.append((operation, callers[-7:]))

    def guard(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            address = args[1][0]
            try:
                allowed = address == "localhost" or ipaddress.ip_address(address).is_loopback
            except ValueError:
                allowed = False
            if not allowed:
                record_denial("external network")
                raise PermissionError("External network is disabled during regression tests.")
        for name in args[:path_counts.get(event, 0)]:
            if not isinstance(name, (str, bytes, os.PathLike)):
                continue
            value = Path(os.path.abspath(os.fsdecode(name)))
            if value.is_relative_to(real_state) or value.is_relative_to(real_vault) or value == env_file:
                record_denial(event)
                raise PermissionError("The trusted regression runner blocked access to production data.")

    with tempfile.TemporaryDirectory(prefix="violett-genesis-regression-") as temp:
        root = Path(temp)
        vault = root / "vault"
        vault.mkdir()
        for name in ("VIOLETT_MEMORY_VAULT", "VIOLETT_VAULT_PATH", "IRIS_VAULT_PATH"):
            os.environ[name] = str(vault)
        # These are imported constants in the production app. Redirect before collecting any test module.
        paths.STATE_DIR = root / "state"
        paths.IRIS_STATE_DIR = paths.STATE_DIR / "iris"
        paths.TTS_CACHE_DIR = paths.STATE_DIR / "cache/tts"
        dotenv.load_dotenv = lambda *args, **kwargs: False
        sys.addaudithook(guard)
        # IRIS also has its own relative .env reader. Initialize it from an empty
        # configuration directory, before pytest collectors import the hub.
        with chdir(root):
            import main as iris
        args = list(test_args or ["tests"])
        result = pytest.main(["-q", "-p", "no:cacheprovider", "--basetemp", str(root/"cases"), *args])
        print(f"Production data and external network guard: {len(denied)} blocked operations.")
        for operation, callers in denied[:10]:
            print(operation, " > ".join(callers))
        return int(result or bool(denied))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
