"""
violett_daemon.py — 24/7 Autonomous Process Supervisor & Watchdog for VIOLETT
==============================================================================
Monitors the Neural Hub on Mark's RTX 5080 workstation and restarts it on failure.
The hub owns the Sandbox experiment loop.
"""

import os
import sys
import time
import subprocess
import logging
import requests
from violett.paths import STATE_DIR

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PYTHON_EXE = sys.executable
STATE_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [DAEMON] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(STATE_DIR / "violett_daemon.log", encoding="utf-8")
    ]
)
logger = logging.getLogger("violett.daemon")

SERVER_URL = "http://localhost:8765/health"


def is_server_healthy() -> bool:
    try:
        r = requests.get(SERVER_URL, timeout=3.0)
        return r.status_code == 200
    except Exception:
        return False


def start_server_process():
    server_script = os.path.join(CURRENT_DIR, "violett_server.py")
    logger.info(f"Launching VIOLETT Server via: {server_script}")
    proc = subprocess.Popen([PYTHON_EXE, server_script], cwd=CURRENT_DIR)
    return proc


def supervisor_loop():
    logger.info("Starting VIOLETT 24/7 Watchdog Supervisor...")
    server_proc = None

    while True:
        try:
            healthy = is_server_healthy()

            if not healthy:
                logger.warning("VIOLETT server is unreachable or offline! Relaunching...")
                if server_proc and server_proc.poll() is None:
                    server_proc.kill()
                server_proc = start_server_process()
                # Wait for warmup
                time.sleep(12)

        except Exception as e:
            logger.error(f"Error in supervisor loop: {e}")

        time.sleep(20)


if __name__ == "__main__":
    supervisor_loop()
