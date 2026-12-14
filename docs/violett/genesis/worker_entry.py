"""Isolated stdin/stdout adapter for the fixed, data-only retrieval interpreter."""

import builtins
import importlib.util
import json
import os
import socket
import sys
from pathlib import Path


def main():
    directory = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("retrieval", directory / "retrieval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
        resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

    # Only trusted adapter code runs here. The candidate grammar has no name lookup,
    # imports, IO, native calls or loops. This hook also catches accidental IO by our adapter.
    def restrict(event, args):
        if (event in {"open", "compile", "exec", "import", "subprocess.Popen", "sys.settrace", "sys.setprofile"}
                or event.startswith(("os.", "socket.", "winreg.", "ctypes.", "shutil."))):
            raise PermissionError("Retrieval worker capability denied")
    sys.addaudithook(restrict)
    for access in (lambda: builtins.open(__file__, "rb"), socket.socket, lambda: os.listdir(".")):
        try:
            access()
        except PermissionError:
            continue
        raise RuntimeError("Worker denial self-test failed")
    init = json.loads(sys.stdin.buffer.readline(600_001))
    if set(init) != {"program", "notes"}:
        raise ValueError("Expected program and synthetic notes")
    model = module.Retriever(init["program"], init["notes"])
    print('{"ready":true}', flush=True)
    for _ in range(256):
        line = sys.stdin.buffer.readline(4097)
        if not line:
            break
        if len(line) > 4096:
            raise ValueError("Query exceeds allowance")
        query = json.loads(line)
        if not isinstance(query, str) or len(query) > 1000:
            raise ValueError("Invalid query")
        response = json.dumps(model.predict(query), ensure_ascii=True, allow_nan=False)
        if len(response) > 32768:
            raise ValueError("Result exceeds allowance")
        print(response, flush=True)


if __name__ == "__main__":
    main()
