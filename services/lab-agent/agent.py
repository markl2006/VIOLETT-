"""VIOLETT Lab Windows agent. Start from a reviewed checkout using Python 3.11 -I."""

import argparse
import asyncio
import ctypes
import os
import socket
import sqlite3
import sys
import threading
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from lab_agent import Agent, Config, Server
from lab_agent.contracts import MODELS, Fault, Row, decode, encode, require
from lab_agent.supervisor import ROOT, verify_checkout


def require_paired_profile(root: Path) -> None:
    # Managed startup never initializes an empty journal under a different account.
    for name in (
        "approval.json",
        "journal.sqlite3",
        "lock",
        "journal.sqlite3-wal",
        "journal.sqlite3-shm",
        "journal.sqlite3-journal",
    ):
        path = root / name
        require(not path.is_symlink() and path.resolve() == path, "redirected_agent_profile")
        if name in ("approval.json", "journal.sqlite3"):
            require(path.is_file(), "use_existing_paired_profile")


def serve(
    agent: Agent, pair: bool, listener: socket.socket | None = None, boot: Row | None = None
) -> None:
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
            if boot is not None:
                from lab_agent.development import managed_loop

                managed_loop(server, boot)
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
    configure.add_argument("--candidate-model", help="Optional local Phase 1 adapter model")
    configure.add_argument("--candidate-digest", help="Independently approved candidate SHA-256")
    configure.add_argument(
        "--candidate-models-by-family",
        type=Path,
        help="Local JSON file containing the five independently approved family tags and digests",
    )
    commands.add_parser("serve", allow_abbrev=False).add_argument("--pair", action="store_true")
    commands.add_parser("managed", allow_abbrev=False).add_argument("--probe", action="store_true")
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

    listener = boot = None
    if args.action == "managed":
        from lab_agent.development import AGENT, PROTOCOL, check_versions, managed_loop

        require(not sys.stdin.isatty(), "use_development_manager")
        # A Windows venv launcher's PID may differ from that of the interpreter.
        print(encode({"pid": os.getpid(), "protocol": PROTOCOL, "agent": AGENT}), flush=True)
        boot = decode(sys.stdin.buffer.readline(4096))
        check_versions(boot)
        listener = socket.fromshare(bytes.fromhex(boot["listener"]))
        if args.probe:
            # A maintenance check cannot open the user's approval, pairing or journal.
            config = Config(boot["commit"], "0" * 64)
            verify_checkout(config)
            sys.path[1:1] = [str(ROOT / "src"), str(ROOT)]
            from lab_agent.probes import monitor  # noqa: F401 - check imports without sampling

            probe = Agent(":memory:", config)
            try:
                probe.pair({"code": probe.begin_pair()})
                with Server(probe, listener.getsockname()[1], listener=listener) as server:
                    managed_loop(server, boot)
            finally:
                probe.close()
            return

    root = Path(os.environ["LOCALAPPDATA"]) / "VIOLETT" / "LabAgent"
    if boot is not None:
        require_paired_profile(root)
    else:
        root.mkdir(parents=True, exist_ok=True)
    with (root / "lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Fault("agent_already_running") from None

        path = root / "approval.json"
        if args.action == "configure":
            config = Config(
                args.commit,
                args.digest,
                args.model,
                candidate_model=args.candidate_model,
                candidate_digest=args.candidate_digest,
                candidate_models_by_family=(
                    decode(args.candidate_models_by_family.read_bytes())
                    if args.candidate_models_by_family
                    else None
                ),
            )
            verify_checkout(config)
            if config.candidate_models_by_family:
                sys.path[1:1] = [str(ROOT / "src"), str(ROOT)]
                from lab_agent.adapter_preflight import identity_status

                expected = "verified" if config.candidate_model else "unapproved_candidate"
                require(identity_status(config) == expected, "model_identity_mismatch")
            staged = root / "approval.tmp"
            staged.write_text(encode(config.to_wire()), encoding="utf-8")
            staged.replace(path)
            print("Saved reviewed checkout and model approval.")
            return
        require(path.exists(), "configure_first")
        config = Config(**decode(path.read_bytes()))
        if boot is not None:
            config = replace(config, commit=boot["commit"])
        if args.action in ("serve", "managed"):
            verify_checkout(config)
        agent = Agent(root / "journal.sqlite3", config)
        try:
            if args.action == "revoke":
                agent.revoke()
                print("Pairing revoked. A new pairing cannot access previous runs.")
            else:
                serve(agent, args.action == "serve" and args.pair, listener, boot)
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
