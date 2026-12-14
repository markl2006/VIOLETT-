"""Trusted local supervisor, dashboard API and operator pairing."""

import argparse
import asyncio
from collections import deque
import hashlib
import hmac
import ipaddress
import json
import logging
import os
from pathlib import Path
import secrets
import tempfile
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from .baseline import _dpapi, atomic_file, research_baseline
from .campaign import run_next
from .inference import author_on_qwen, scheduler
from .store import GenesisStore


log = logging.getLogger(__name__)
COOKIE = "violett_genesis_operator"
MODEL = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"


def operator_token(directory):
    """Host credential. Install once without replacing a concurrent operator's key."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "operator.key"
    if not path.exists():
        raw = secrets.token_bytes(32)
        sealed = _dpapi(raw) if os.name == "nt" else raw
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
            f.write(sealed)
            tmp = Path(f.name)
        try:
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass
        finally:
            tmp.unlink()
    raw = path.read_bytes()
    return (_dpapi(raw, decrypt=True) if os.name == "nt" else raw).hex()


def mac(key, value):
    return hmac.new(bytes.fromhex(key), value.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_pairing(directory):
    key = operator_token(directory)
    code = secrets.token_hex(5).upper()
    receipt = {"mac": mac(key, "pair/" + code), "expires": time.time() + 300}
    atomic_file(Path(directory) / "pairing.json", json.dumps(receipt).encode())
    return code


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def local_request(conn):
    """Validate both ends and the browser origin, including on websocket upgrades."""
    try:
        if not (conn.client and is_loopback(conn.client.host) and is_loopback(conn.url.hostname)):
            return False
        origin = conn.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            scheme = {"wss": "https", "ws": "http"}.get(conn.url.scheme, conn.url.scheme)
            if (parsed.scheme, parsed.netloc.lower()) != (scheme, conn.url.netloc.lower()):
                return False
        return conn.headers.get("sec-fetch-site") in (None, "same-origin", "none")
    except (TypeError, ValueError):
        return False


async def json_body(request, fields):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "Expected a JSON request.")
    raw = bytearray()
    async for block in request.stream():
        raw.extend(block)
        if len(raw) > 4096:
            raise HTTPException(413, "Request exceeds its allowance.")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        raise HTTPException(422, "Invalid JSON request.") from None
    if not isinstance(body, dict) or body.keys() - fields:
        raise HTTPException(422, "Unexpected control fields.")
    return body


class GenesisService:
    def __init__(self, directory, *, idle, gpu):
        self.directory = Path(directory)
        self.store = GenesisStore(self.directory / "genesis.db")
        self.idle = idle
        self.gpu = gpu
        self.baseline = self.key = None
        self.tasks = []
        self.work_changed = asyncio.Condition()
        self.epoch = 0
        self.closing = False
        self.bad_codes = deque(maxlen=10)
        self.gpu_at = 0
        self.gpu_reading = {}
        self.model_stamp = None
        self.router = self._routes()

    async def start(self):
        def initialize():
            self.store.initialize()
            baseline = research_baseline(self.directory)
            digest = baseline.get("prime_source_sha256")
            if digest:
                manifest = json.loads((self.directory / "prime-baselines" / digest / "manifest.json").read_bytes())
                baseline["model_sha256"] = manifest.get("models", {}).get(MODEL)
            return baseline, operator_token(self.directory)
        if not self.tasks:
            self.baseline, self.key = await asyncio.to_thread(initialize)
            self.closing = False
            self.tasks = [asyncio.create_task(self._worker()) for _ in range(2)]

    async def close(self):
        self.closing = True
        await self._wake_workers()
        if self.tasks:
            # The broker stops at a model-token boundary. Keep lease cleanup inside the worker.
            await asyncio.gather(*self.tasks, return_exceptions=True)
            self.tasks.clear()

    def busy(self):
        return self.closing or not self.idle()["idle"]

    async def _author(self, messages, **kwargs):
        if self.model_stamp is None or self._model_stamp() != self.model_stamp:
            raise ValueError("The shared model changed since the research receipt was verified.")
        return await author_on_qwen(messages, foreground_busy=self.busy, **kwargs)

    async def _wake_workers(self):
        async with self.work_changed:
            self.epoch += 1
            self.work_changed.notify_all()

    async def _worker(self):
        while not self.closing:
            before = self.epoch
            try:
                did_work = await run_next(self.store, self._author, foreground_busy=self.busy)
            except Exception:
                log.exception("Genesis supervisor work failed")
                did_work = False
            if did_work:
                # A completed baseline or generation may unlock several independent siblings.
                await self._wake_workers()
            else:
                async with self.work_changed:
                    try:
                        await asyncio.wait_for(self.work_changed.wait_for(
                            lambda: self.closing or before != self.epoch), timeout=1)
                    except asyncio.TimeoutError:
                        pass

    def _cookie_ok(self, conn):
        value = conn.cookies.get(COOKIE, "")
        try:
            expires, nonce, sig = value.split(".")
            return (len(value) < 150 and int(expires) > time.time() and self.key and
                    hmac.compare_digest(mac(self.key, f"cookie/{expires}.{nonce}"), sig))
        except (ValueError, TypeError):
            return False

    def authorized_probe(self, conn):
        if not self.key or not local_request(conn):
            return False
        supplied = conn.headers.get("x-genesis-token", "")
        return hmac.compare_digest(supplied.encode(), self.key.encode()) or self._cookie_ok(conn)

    def _model_path(self):
        return Path(os.getenv("VIOLETT_LOCAL_MODEL") or Path(os.environ.get("LOCALAPPDATA","")) / "Violett/models" / MODEL)

    def _model_stamp(self):
        path = self._model_path().resolve()
        stamp = path.stat()
        return path, stamp.st_size, stamp.st_mtime_ns

    def _available(self):
        path = self._model_path()
        return bool(self.baseline and self.baseline.get("model_sha256") and path.name.lower() == MODEL.lower() and path.is_file())

    def _verify_weights(self):
        stamp = self._model_stamp()
        if stamp != self.model_stamp:
            with stamp[0].open("rb") as weights:
                actual = hashlib.file_digest(weights, "sha256").hexdigest()
            if actual != self.baseline["model_sha256"] or self._model_stamp() != stamp:
                raise ValueError("The installed Qwen weights differ from the Prime receipt.")
            self.model_stamp = stamp

    def _routes(self):
        api = APIRouter(prefix="/api/genesis")

        def ready(request):
            if not local_request(request):
                raise HTTPException(403, "Open Genesis on this computer.")
            if self.key is None:
                raise HTTPException(503, "The Genesis supervisor is offline.")

        def pairing_request(request):
            ready(request)
            if request.headers.get("x-genesis-client") != "control-center":
                raise HTTPException(403, "Use the local control center.")

        @api.get("")
        async def snapshot(request: Request):
            ready(request)
            data = await asyncio.to_thread(self.store.snapshot)
            if time.monotonic() - self.gpu_at > 1:
                self.gpu_reading = await asyncio.to_thread(self.gpu)
                self.gpu_at = time.monotonic()
            return {**data, "baseline":self.baseline, "gpu":self.gpu_reading,
                    "inference":scheduler.snapshot(self._available()), "legacy":{"url":"/sandbox/history"}}

        @api.get("/idle")
        async def idle(request: Request):
            ready(request)
            return self.idle()

        @api.get("/memory")
        async def memory(request: Request, q: str = Query("", max_length=240)):
            ready(request)
            return {"items":await asyncio.to_thread(self.store.search, q)}

        @api.get("/variants/{variant_id}")
        async def detail(request: Request, variant_id: int):
            ready(request)
            result = await asyncio.to_thread(self.store.variant_detail, variant_id)
            if result is None:
                raise HTTPException(404, "Unknown variant.")
            return result

        @api.get("/session")
        async def session(request: Request):
            pairing_request(request)
            if not self._cookie_ok(request):
                raise HTTPException(401, "Pair this browser to enable controls.")
            return JSONResponse({"token":mac(self.key, "control/" + request.cookies[COOKIE])},
                                headers={"Cache-Control":"no-store"})

        @api.post("/session")
        async def pair(request: Request):
            pairing_request(request)
            body = await json_body(request, {"code"})
            code = body.get("code")
            if not isinstance(code, str) or len(code) > 24:
                raise HTTPException(422, "Invalid pairing code format.")
            if len(self.bad_codes) >= 10 and time.time() - self.bad_codes[0] < 60:
                raise HTTPException(429, "Try pairing again in a minute.")
            path = self.directory / "pairing.json"
            try:
                receipt = json.loads(path.read_bytes())
            except (OSError, ValueError):
                receipt = {}
            if (receipt.get("expires", 0) < time.time() or
                    not hmac.compare_digest(receipt.get("mac",""), mac(self.key, "pair/" + code.strip().upper()))):
                self.bad_codes.append(time.time())
                raise HTTPException(401, "Generate a new local pairing code.")
            path.unlink()
            cookie = f"{int(time.time()) + 86400}.{secrets.token_hex(12)}"
            response = JSONResponse({"paired": True}, headers={"Cache-Control":"no-store"})
            response.set_cookie(COOKIE, cookie + "." + mac(self.key, "cookie/" + cookie),
                                httponly=True, samesite="strict", max_age=86400, path="/")
            return response

        @api.post("/control")
        async def control(request: Request):
            ready(request)
            supplied = request.headers.get("x-genesis-token", "").encode()
            paired = self._cookie_ok(request) and hmac.compare_digest(supplied, mac(
                self.key, "control/" + request.cookies[COOKIE]).encode())
            if not paired and not hmac.compare_digest(supplied, self.key.encode()):
                raise HTTPException(403, "Pair a local operator first.")
            body = await json_body(request, {"action", "mode", "budget", "ancestor_id"})
            action = body.get("action")
            if action == "start":
                mode = body.get("mode", "qwen")
                if mode == "qwen" and not self._available():
                    raise HTTPException(409, "The local Qwen model is unavailable.")
                if not isinstance(body.get("budget", {}), dict) or ("ancestor_id" in body and type(body["ancestor_id"]) is not int):
                    raise HTTPException(422, "Invalid research budget or ancestor.")
                try:
                    if mode == "qwen":
                        await asyncio.to_thread(self._verify_weights)
                    result = await asyncio.to_thread(self.store.start, self.baseline, mode=mode, budget=body.get("budget"),
                                                     ancestor_id=body.get("ancestor_id"))
                    await self._wake_workers()
                    return result
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from None
            if len(body) != 1 or action not in ("pause","resume","stop","emergency_stop","rearm"):
                raise HTTPException(422, "Unknown control.")
            try:
                result = await asyncio.to_thread(self.store.control, action)
                await self._wake_workers()
                return result
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
        return api


if __name__ == "__main__":
    from violett.paths import STATE_DIR
    parser = argparse.ArgumentParser(description="Pair a browser with this computer's Genesis supervisor.")
    parser.add_argument("action", choices=["pair"])
    parser.parse_args()
    print("Genesis pairing code (five minutes):", issue_pairing(STATE_DIR / "genesis"))
