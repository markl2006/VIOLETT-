"""Private child trampoline. stdin/stdout are anonymous pipes to the supervisor."""

import ctypes
import json
import os
import runpy
import socket
import sys
import threading
from dataclasses import replace
from pathlib import Path


def main():
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 11)
        or not sys.flags.isolated
        or ctypes.windll.shell32.IsUserAnAdmin()
    ):
        raise SystemExit(1)
    boot = json.loads(sys.stdin.buffer.readline(16384))
    # Join before loading the candidate. A venv launcher may have an intermediate PID.
    windows = Path(__file__).resolve().parents[1] / "lab-agent/lab_agent/windows.py"
    runpy.run_path(str(windows))["join_job"](boot["job"])
    print(json.dumps({"pid": os.getpid()}), flush=True)
    shared = json.loads(sys.stdin.buffer.readline(8192))
    listener = socket.fromshare(bytes.fromhex(shared["listener"]))
    base = Path(os.environ["LOCALAPPDATA"]) / "VIOLETT"
    tree = base / "LabSupervisor/slots" / boot["slot"]
    if tree != Path.cwd() or tree.parent != base / "LabSupervisor/slots":
        raise SystemExit(1)
    sys.path.insert(0, str(tree / "services/lab-agent"))
    from agent import Agent, Config, decode, serve, verify_checkout
    from lab_agent.management import Management

    # Keep the original manual rollback approval intact. The managed commit
    # comes exclusively from the signed slot selected by the parent.
    data = base / "LabAgent"
    approval = Config(**decode((data / "approval.json").read_bytes()))
    config = replace(approval, commit=boot["commit"])
    verify_checkout(config)
    agent = Agent(data / "journal.sqlite3", config)
    try:
        if not agent.owner or agent.db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SystemExit(1)

        def notify(event):
            sys.stdout.buffer.write((json.dumps(event) + "\n").encode())
            sys.stdout.buffer.flush()

        management = Management(agent, boot, notify)

        def control(server):
            while True:
                frame = sys.stdin.buffer.readline(16384)
                if not frame:
                    break
                message = decode(frame)
                if message == {"stop": True}:
                    break
                if message == {"prepare": True}:
                    with agent.lock:
                        if management.status["phase"] != "verifying" or not management.mac:
                            break
                        notify({"event": "ready", "challenge": management.identity["challenge"]})
                    continue
                management.update(message["status"], reset=message["reset"])
            server.shutdown()

        def ready(server):
            threading.Thread(target=control, args=(server,), daemon=True).start()

        serve(agent, False, on_ready=ready, listener=listener)
    finally:
        agent.close()


if __name__ == "__main__":
    main()
