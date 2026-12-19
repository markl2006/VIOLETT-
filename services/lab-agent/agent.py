"""VIOLETT Lab Windows agent. Start from a reviewed checkout using Python 3.11 -I."""

import argparse
import asyncio
import ctypes
import os
import sqlite3
import sys
import threading
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from lab_agent import Agent, Config, Server
from lab_agent.contracts import MODELS, Fault, decode, encode, require
from lab_agent.supervisor import ROOT, verify_checkout


def serve(agent: Agent, pair: bool, *, on_ready=None, listener=None) -> None:
    sys.path[1:1] = [str(ROOT / "src"), str(ROOT)]
    from lab_agent.probes import monitor

    with Server(agent, listener=listener) as server:
        if pair:
            code = agent.begin_pair()
            print(f"One-time Mac pairing code {code} (5 minutes, 5 attempts)", flush=True)
        else:
            require(agent.owner is not None, "use_serve_--pair")
        stop = threading.Event()
        samples = threading.Thread(target=asyncio.run, args=(monitor(agent, stop),), daemon=True)
        samples.start()
        try:
            if on_ready:
                on_ready(server)
            else:
                print("Serving Lab v1 on 127.0.0.1:48731. Press Ctrl+C to stop.", flush=True)
            server.serve_forever()
        finally:
            stop.set()
            samples.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    configure = commands.add_parser("configure", allow_abbrev=False)
    configure.add_argument("--commit", required=True, help="Reviewed full Git SHA")
    configure.add_argument("--digest", required=True, help="Independently approved SHA-256")
    configure.add_argument("--model", choices=MODELS, default=MODELS[0])
    commands.add_parser("serve", allow_abbrev=False).add_argument("--pair", action="store_true")
    commands.add_parser("revoke")
    args = parser.parse_args()
    require(
        sys.platform == "win32"
        and sys.version_info[:2] == (3, 11)
        and sys.flags.isolated
        and sys.maxsize > 2**32,
        "use_windows_python_3.11_x64_-I",
    )
    require(not ctypes.windll.shell32.IsUserAnAdmin(), "use_standard_user")
    import msvcrt

    root = Path(os.environ["LOCALAPPDATA"]) / "VIOLETT" / "LabAgent"
    root.mkdir(parents=True, exist_ok=True)
    with (root / "lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Fault("agent_already_running") from None

        path = root / "approval.json"
        if args.action == "configure":
            config = Config(args.commit, args.digest, args.model)
            verify_checkout(config)
            staged = root / "approval.tmp"
            staged.write_text(encode(asdict(config)), encoding="utf-8")
            staged.replace(path)
            print("Saved reviewed checkout and model approval.")
            return
        require(path.exists(), "configure_first")
        config = Config(**decode(path.read_bytes()))
        if args.action == "serve":
            verify_checkout(config)
        agent = Agent(root / "journal.sqlite3", config)
        try:
            if args.action == "revoke":
                agent.revoke()
                print("Pairing revoked. A new pairing cannot access previous runs.")
            else:
                serve(agent, args.pair)
        finally:
            agent.close()


if __name__ == "__main__":
    try:
        main()
    except Fault as exc:
        raise SystemExit(exc.code) from None
    except (OSError, sqlite3.Error, KeyError, TypeError):
        raise SystemExit("Check account, storage, port and local configuration.") from None
    except KeyboardInterrupt:
        print("Stopped.")
