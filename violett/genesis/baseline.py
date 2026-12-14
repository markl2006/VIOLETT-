"""Host-owned source receipts. Personal runtime data is never an export input."""

import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
from importlib import metadata
from zipfile import ZipFile, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[2]
PRIME_FILES = (
    "main.py", "run_voice.py", "violett_server.py", "violett_daemon.py",
    "start_violett_24_7.bat", "start_violett_native.bat", "requirements.txt", "requirements-dev.txt",
    "memory/unified_memory.py", "tools/web_search.py", "g2_bridge/g2_hud.py", "g2_bridge/mobile_app.html",
    "assets/manifest.json", "assets/violett_logo.svg", "assets/sandbox/index.html",
    "assets/sandbox/sandbox.css", "assets/sandbox/sandbox.js",
) + tuple("violett/" + name + ".py" for name in (
    "__init__", "assistant_benchmarks", "confidence_followup", "discovery", "discovery_cases",
    "discovery_examples", "discovery_methods", "discovery_protocol", "discovery_rules", "discovery_store",
    "evolution", "evolution_store", "feature_exoskeleton", "feature_experiments_cases", "feature_lab",
    "feature_lab_store", "hardware", "inference_variants", "lab_benchmarks", "lab_objective", "learning",
    "local_lily_converter", "local_s2s_engine", "memory_engine", "model_router", "native_s2s_engine",
    "paths", "reply_policy", "s2s_engine", "sandbox", "speaker_verifier", "tournament_protocol",
    "tournament_runner", "tournament_store", "voice_actions",
))
WORKER_FILES = ("retrieval.py", "worker_entry.py")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def source_file(root, name):
    root = Path(root).resolve()
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"Invalid source path: {name}")
    return path.read_bytes()


def atomic_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
        target.write(data)
        temp = Path(target.name)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _dpapi(data, decrypt=False):
    if os.name != "nt":
        raise RuntimeError("Capturing the private Prime baseline requires Windows user-bound encryption.")
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(data)
    inp, out = Blob(len(data), ctypes.cast(buf, ctypes.c_void_p)), Blob()
    call = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not call(ctypes.byref(inp), None, None, None, None, 1, ctypes.byref(out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def capture_prime(directory, root=ROOT):
    """Capture reviewed pre-Genesis application sources locally, encrypted for their Windows owner."""
    directory = Path(directory)
    files = {name: source_file(root, name) for name in PRIME_FILES}
    hashes = {name: digest(data) for name, data in files.items()}
    receipt = {"format": 1, "sources": hashes, "source_sha256": digest(encoded(hashes)),
               "python": platform.python_version(), "packages": {}}
    for name in ("fastapi", "uvicorn", "llama-cpp-python", "faster-whisper", "torch", "onnxruntime",
                 "kokoro-onnx", "anthropic", "numpy", "python-dotenv", "ctranslate2", "silero-vad"):
        try:
            receipt["packages"][name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            receipt["packages"][name] = None
    model = Path(os.environ.get("LOCALAPPDATA", "")) / "Violett/models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
    paths = [model, root / "models/llm/Llama-3.2-1B-Instruct-Q4_K_M.gguf"]
    receipt["models"] = {}
    for path in paths:
        if path.is_file():
            with path.open("rb") as stream:
                receipt["models"][path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    folder = directory / "prime-baselines" / receipt["source_sha256"]
    sealed = folder / "source.zip.dpapi"
    content = io.BytesIO()
    with ZipFile(content, "w", ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    if not sealed.exists():
        atomic_file(sealed, _dpapi(content.getvalue()))
    # Reopen the protected backup and verify every original byte before recording it.
    with ZipFile(io.BytesIO(_dpapi(sealed.read_bytes(), decrypt=True))) as archive:
        if set(archive.namelist()) != set(hashes) or any(digest(archive.read(n)) != h for n,h in hashes.items()):
            raise ValueError("Prime backup failed its recovery check.")
    atomic_file(folder / "manifest.json", encoded(receipt))
    atomic_file(directory / "prime-baselines/current.json", encoded({"source_sha256": receipt["source_sha256"]}))
    return receipt


def _git(directory, *args, data=None):
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_NAME="Genesis", GIT_COMMITTER_NAME="Genesis", GIT_AUTHOR_EMAIL="genesis@localhost",
               GIT_COMMITTER_EMAIL="genesis@localhost", GIT_AUTHOR_DATE="2000-01-01T00:00:00Z",
               GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
    result = subprocess.run(["git", *args], cwd=directory, env=env, input=data, capture_output=True,
                            timeout=15, check=True)
    return result.stdout.decode().strip()


def _source_commit(directory, files, parent=None):
    repo = Path(directory) / "sources.git"
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / "HEAD").exists():
        _git(repo, "init", "--quiet", "--bare", "--template=")
    entries = []
    if parent:
        if len(parent) != 40 or any(c not in "0123456789abcdef" for c in parent):
            raise ValueError("Unknown source parent")
        previous = _git(repo, "ls-tree", parent)
        entries = [s for s in previous.splitlines() if s.split("\t", 1)[1] not in files]
    for name, value in files.items():
        blob = _git(repo, "hash-object", "-w", "--stdin", data=value)
        entries.append(f"100644 blob {blob}\t{name}")
    tree = _git(repo, "mktree", data=("\n".join(entries) + "\n").encode())
    commit = _git(repo, "commit-tree", tree, *(["-p",parent] if parent else []), "-m", "Reviewed retrieval source")
    _git(repo, "update-ref", "refs/genesis/" + commit, commit)
    return commit


def archive_variant(directory, parent_commit, program):
    return _source_commit(directory, {"program.json": encoded(program)}, parent_commit)


def pin_evaluator(directory):
    """Keep the supervisor's reproducible test source outside the workers' source history."""
    sources = {name: source_file(Path(__file__).parent, name) for name in
               ("evaluation.py", "fixtures.py", "retrieval.py")}
    hashes = {name: digest(data) for name, data in sources.items()}
    fingerprint = digest(encoded(hashes))
    archive_path = Path(directory) / "evaluators" / fingerprint / "suite.zip"
    if not archive_path.exists():
        buf = io.BytesIO()
        with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
            for name, body in sources.items():
                archive.writestr(name, body)
        atomic_file(archive_path, buf.getvalue())
    with ZipFile(archive_path) as archive:
        if set(archive.namelist()) != set(hashes) or any(digest(archive.read(n)) != h for n,h in hashes.items()):
            raise ValueError("The independent evaluator archive failed its integrity check.")
    return fingerprint


def research_baseline(directory):
    directory = Path(directory)
    files = {name: source_file(Path(__file__).parent, name) for name in WORKER_FILES}
    hashes = {name: digest(body) for name,body in files.items()}
    commit = _source_commit(directory, files)
    private = directory / "prime-baselines/current.json"
    parent = json.loads(private.read_bytes())["source_sha256"] if private.exists() else None
    return {"name": "Prime phrase retrieval", "source_sha256": digest(encoded(hashes)), "source_commit": commit,
            "prime_source_sha256": parent, "files": hashes, "capability": "synthetic-note-retrieval",
            "evaluator_archive_sha256": pin_evaluator(directory)}
