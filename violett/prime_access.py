"""Same-origin device sessions for the loopback-only Prime server."""

import asyncio
import hashlib
import re
import secrets
import sqlite3
import time
from collections import deque
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect, HTTPConnection
from starlette.responses import JSONResponse

LOCAL_COOKIE = "violett-local-session"
REMOTE_COOKIE = "__Host-violett-session"
SESSION_SECONDS = 7 * 24 * 60 * 60
PAIRING_SECONDS = 5 * 60
HEALTH_PATHS = {"/health/live", "/health/ready"}
ENTRY_PATHS = {"/", "/phone", "/api/prime/session"}
SESSION_PATHS = {"/api/prime/local-session", "/api/prime/pair"}
SAFE_METHODS = {"GET", "HEAD"}
CONTENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; media-src 'self' blob:; font-src 'self'; manifest-src 'self'; "
    "worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
TAILNET_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}ts\.net")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
CODE_RE = re.compile(r"[0-9A-F]{12}")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _timestamp(value: int) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class DeviceName(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class PairingRequest(DeviceName):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


def _valid_name(name: str) -> str:
    if not name.isprintable():
        raise HTTPException(400, "Use printable characters in the device name.")
    return name


async def _device_payload(request: Request, model):
    """Bound the input before parsing either unauthenticated session endpoint."""
    raw = bytearray()
    try:
        async with asyncio.timeout(8):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 1536:
                    raise HTTPException(413, "Device request is too large.")
                raw.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Device request took too long.") from exc
    except ClientDisconnect as exc:
        raise HTTPException(400, "Device request was interrupted.") from exc
    try:
        return model.model_validate_json(raw)
    except ValueError as exc:
        raise HTTPException(422, "Invalid device request fields.") from exc


class DeviceStore:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.path = state_dir / "devices.sqlite3"
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    token_hash TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    context TEXT NOT NULL,
                    local INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pairing (
                    code_hash TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL
                );
            """)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _device(row, current_id=None):
        return {
            "id": row["id"], "name": row["name"], "local": bool(row["local"]),
            "created_at": _timestamp(row["created_at"]),
            "expires_at": _timestamp(row["expires_at"]),
            "last_seen_at": _timestamp(row["last_seen_at"]),
            "current": row["id"] == current_id,
        }

    def issue(self, name: str, context: str, *, local: bool, code: str | None = None):
        now = int(time.time())
        token, device_id = secrets.token_urlsafe(32), secrets.token_hex(16)
        record = {
            "id": device_id, "name": name, "local": int(local), "created_at": now,
            "expires_at": now + SESSION_SECONDS, "last_seen_at": now,
        }
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not local:
                used = db.execute(
                    "DELETE FROM pairing WHERE code_hash = ? AND expires_at > ?", (_digest(code), now),
                )
                if not used.rowcount:
                    return None
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            db.execute(
                """INSERT INTO sessions
                       (id, token_hash, name, context, local, created_at, expires_at, last_seen_at)
                   VALUES (:id, :token_hash, :name, :context, :local, :created_at, :expires_at, :last_seen_at)""",
                {**record, "token_hash": _digest(token), "context": context},
            )
        return token, self._device(record, device_id)

    def lookup(self, token: str, context: str):
        if not TOKEN_RE.fullmatch(token):
            return None
        now = int(time.time())
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT * FROM sessions WHERE token_hash = ? AND context = ? AND expires_at > ?",
                (_digest(token), context, now),
            ).fetchone()
            if row is None:
                return None
            record = dict(row)
            if now - record["last_seen_at"] >= 60:
                db.execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (now, record["id"]))
                record["last_seen_at"] = now
        return self._device(record, record["id"])

    def issue_code(self):
        code = secrets.token_hex(6).upper()
        expires_at = int(time.time()) + PAIRING_SECONDS
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM pairing")
            db.execute("INSERT INTO pairing VALUES (?, ?)", (_digest(code), expires_at))
        return {"code": code, "expires_at": _timestamp(expires_at)}

    def devices(self, current_id: str):
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM sessions WHERE expires_at > ? ORDER BY last_seen_at DESC, id",
                (int(time.time()),),
            ).fetchall()
        return [self._device(row, current_id) for row in rows]

    def revoke(self, device_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE id = ?", (device_id,))

    def device_is_active(self, device_id: str) -> bool:
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT 1 FROM sessions WHERE id = ? AND expires_at > ?", (device_id, int(time.time())),
            ).fetchone() is not None


class PrimeAccess:
    def __init__(self, state_dir: Path, port: int, remote_origin: str, remote_login: str):
        self.local_origins = {host: f"http://{host}" for host in (f"127.0.0.1:{port}", f"localhost:{port}")}
        if port == 80:
            self.local_origins.update({host: f"http://{host}" for host in ("127.0.0.1", "localhost")})
        remote_origin, remote_login = remote_origin.strip(), remote_login.strip()
        self.remote_host = ""
        if remote_origin or remote_login:
            url = urlsplit(remote_origin)
            name, remote_port = url.hostname or "", url.port
            authority = name if remote_port is None else f"{name}:{remote_port}"
            if (not TAILNET_HOST.fullmatch(name) or remote_origin != f"https://{authority}" or
                    not re.fullmatch(r"[!-~]{1,254}", remote_login) or remote_port in {0, 443} or
                    "," in remote_login):
                raise ValueError("Configure a canonical HTTPS .ts.net origin and the owner Tailscale login.")
            self.remote_host = authority
        self.remote_origin = remote_origin
        self.remote_login = remote_login.casefold()
        self.remote_context = _digest(f"{remote_origin}\n{self.remote_login}")
        self.store = DeviceStore(state_dir)
        self.pairing_attempts = deque()

    def _connection(self, scope, headers):
        client = scope.get("client")
        if not client or client[0] != "127.0.0.1":
            return None
        hosts = headers.getlist("host")
        if len(hosts) != 1:
            return None
        host = hosts[0].lower()
        proxy_headers = (name.decode("ascii", "ignore").lower().replace("_", "-") for name, _ in headers.raw)
        if host in self.local_origins and not any(
            name in {"forwarded", "x-real-ip"} or name.startswith(("x-forwarded-", "tailscale-"))
            for name in proxy_headers
        ):
            return self.local_origins[host], True
        if (self.remote_host and host == self.remote_host and
                [value.lower() for value in headers.getlist("x-forwarded-host")] == [host] and
                headers.getlist("x-forwarded-proto") == ["https"] and
                [value.casefold() for value in headers.getlist("tailscale-user-login")] == [self.remote_login]):
            return self.remote_origin, False
        return None

    def middleware(self, app):
        async def protect(scope, receive, send):
            kind = scope["type"]
            if kind not in {"http", "websocket"}:
                await app(scope, receive, send)
                return
            headers = Headers(scope=scope)
            connection = self._connection(scope, headers)
            origin, local = connection if connection else ("", False)
            path = scope["path"]
            method = scope.get("method", "WEBSOCKET")

            async def secured_send(event):
                if event["type"] == "http.response.start":
                    output = MutableHeaders(scope=event)
                    output["Cache-Control"] = "no-store"
                    output["Content-Security-Policy"] = CONTENT_POLICY
                    output["X-Content-Type-Options"] = "nosniff"
                    output["Referrer-Policy"] = "no-referrer"
                    output["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
                    if connection and not local:
                        output["Strict-Transport-Security"] = "max-age=86400"
                await send(event)

            async def deny(status, message):
                if kind == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": message}, status)(scope, receive, secured_send)

            if connection is None:
                await deny(403, "Unrecognized connection.")
                return
            public_read = method in SAFE_METHODS and (path in ENTRY_PATHS or path.startswith("/prime-assets/"))
            health = method in SAFE_METHODS and path in HEALTH_PATHS
            if not local and (kind == "websocket" or not (public_read or path.startswith("/api/prime/"))):
                await deny(404, "Not found.")
                return
            request_origins = headers.getlist("origin")
            fetch_site = headers.get("sec-fetch-site")
            if ((request_origins and request_origins != [origin]) or
                    (method not in SAFE_METHODS and request_origins != [origin]) or
                    ((path.startswith("/api/") or method not in SAFE_METHODS) and
                     fetch_site not in {None, "same-origin", "none"})):
                await deny(403, "Same-origin request required.")
                return
            starts_session = method == "POST" and path in SESSION_PATHS
            if starts_session and headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
                await deny(415, "Expected JSON.")
                return
            device = None
            if not health and not (public_read and path != "/api/prime/session"):
                cookie = HTTPConnection(scope).cookies.get(LOCAL_COOKIE if local else REMOTE_COOKIE, "")
                device = self.store.lookup(cookie, "local" if local else self.remote_context)
            if not (public_read or health or starts_session) and device is None:
                await deny(401, "Sign in to VIOLETT.")
                return
            scope.setdefault("state", {}).update(prime_device=device, prime_local=local)
            await app(scope, receive, secured_send)
        return protect

    def device_is_active(self, device_id: str) -> bool:
        return self.store.device_is_active(device_id)

    def require_local(self, request: Request) -> None:
        if not request.state.prime_local:
            raise HTTPException(403, "Manage devices from the Windows host.")

    def session_view(self, request: Request, device):
        local = request.state.prime_local
        return {"authenticated": bool(device), "device": device,
                "can_pair": bool(device and local and self.remote_host), "local": local}

    def limit_pairing(self) -> None:
        now = time.monotonic()
        while self.pairing_attempts and self.pairing_attempts[0] <= now - 60:
            self.pairing_attempts.popleft()
        if len(self.pairing_attempts) >= 8:
            raise HTTPException(429, "Too many pairing attempts. Wait one minute.", headers={"Retry-After": "60"})
        self.pairing_attempts.append(now)


def _set_cookie(request: Request, response: Response, token: str | None):
    remote = not request.state.prime_local
    name = REMOTE_COOKIE if remote else LOCAL_COOKIE
    if token is None:
        response.delete_cookie(name, secure=remote, httponly=True, samesite="strict")
    else:
        response.set_cookie(name, token, max_age=SESSION_SECONDS, secure=remote, httponly=True, samesite="strict")


def install_prime_access(app: FastAPI, state_dir: Path, *, port: int, remote_origin="", remote_login="") -> PrimeAccess:
    access = PrimeAccess(state_dir, port, remote_origin, remote_login)
    app.add_middleware(access.middleware)

    @app.get("/api/prime/session")
    async def session(request: Request):
        return access.session_view(request, request.state.prime_device)

    @app.post("/api/prime/local-session")
    async def start_local_session(request: Request, response: Response):
        access.require_local(request)
        payload = await _device_payload(request, DeviceName)
        device = request.state.prime_device
        if device is None:
            token, device = access.store.issue(_valid_name(payload.name), "local", local=True)
            _set_cookie(request, response, token)
        return access.session_view(request, device)

    @app.post("/api/prime/pair")
    async def pair(request: Request, response: Response):
        if request.state.prime_local:
            raise HTTPException(403, "Enter the code on the private HTTPS site.")
        access.limit_pairing()
        payload = await _device_payload(request, PairingRequest)
        name = _valid_name(payload.name)
        code = payload.code.replace("-", "").replace(" ", "").upper()
        issued = None
        if CODE_RE.fullmatch(code):
            issued = access.store.issue(name, access.remote_context, local=False, code=code)
        if issued is None:
            raise HTTPException(401, "Pairing code is invalid, expired, or already used.")
        previous = request.state.prime_device
        if previous is not None:
            access.store.revoke(previous["id"])
        token, device = issued
        _set_cookie(request, response, token)
        return access.session_view(request, device)

    @app.post("/api/prime/pairing-code")
    async def pairing_code(request: Request):
        access.require_local(request)
        if not access.remote_host:
            raise HTTPException(409, "Private HTTPS access is disabled on this host.")
        return access.store.issue_code()

    @app.get("/api/prime/devices")
    async def devices(request: Request):
        access.require_local(request)
        return {"devices": access.store.devices(request.state.prime_device["id"])}

    @app.delete("/api/prime/devices/{device_id}", status_code=204)
    async def revoke(device_id: str, request: Request):
        access.require_local(request)
        access.store.revoke(device_id)
        result = Response(status_code=204)
        if device_id == request.state.prime_device["id"]:
            _set_cookie(request, result, None)
        return result

    @app.post("/api/prime/sign-out", status_code=204)
    async def sign_out(request: Request):
        access.store.revoke(request.state.prime_device["id"])
        result = Response(status_code=204)
        _set_cookie(request, result, None)
        return result

    return access
