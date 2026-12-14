"""Run an explicitly configured Prime recovery startup on an exclusive listener."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import sys


@contextmanager
def exclusive_listener(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(socket.SOMAXCONN)
        yield listener


def serve(root, port=8766):
    # Uvicorn can initialize its application before binding. Hold the TCP
    # listener first so a competing launcher cannot open Prime's shared state.
    with exclusive_listener(port) as listener:
        import uvicorn

        root = root.resolve(strict=True)
        os.chdir(root)
        sys.path.insert(0, str(root))
        config = uvicorn.Config(
            "violett_server:app", host="127.0.0.1", port=port,
            lifespan="on", access_log=False,
        )
        server = uvicorn.Server(config)
        server.run(sockets=[listener])
        return 0 if server.started else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.project_root
    if not root.is_absolute() or any(
        not (root / name).is_file()
        for name in ("main.py", "violett_server.py", "violett/__init__.py")
    ):
        parser.error("Use an absolute, verified Prime source root with its runtime package")
    raise SystemExit(serve(root))


if __name__ == "__main__":
    main()
