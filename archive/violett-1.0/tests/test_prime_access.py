from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import socket
import sqlite3
import time
from http.cookies import SimpleCookie
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request, WebSocket
from fastapi.testclient import TestClient

from violett.prime_access import LOCAL_COOKIE, REMOTE_COOKIE, install_prime_access

LOCAL = "http://127.0.0.1:8765"
REMOTE = "https://windows.example.ts.net"
LOGIN = "owner@example.invalid"
REMOTE_HEADERS = {
    "X-Forwarded-Host": "windows.example.ts.net",
    "X-Forwarded-Proto": "https",
    "Tailscale-User-Login": LOGIN,
}


def make_app(state_dir, remote=REMOTE, login=LOGIN):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    access = install_prime_access(app, state_dir, port=8765, remote_origin=remote, remote_login=login)

    @app.get("/")
    async def index():
        return "shell"

    @app.get("/api/prime/private")
    async def private(request: Request):
        return request.state.prime_device

    @app.get("/health/live")
    async def health():
        return {"alive": True}

    @app.get("/legacy")
    async def legacy():
        return "local-only"

    @app.websocket("/ws/audio")
    async def audio(websocket: WebSocket):
        await websocket.accept()
        await websocket.close()

    return app, access


def local_client(app):
    return TestClient(app, base_url=LOCAL, client=("127.0.0.1", 40200))


def remote_client(app):
    return TestClient(app, base_url=REMOTE, headers=REMOTE_HEADERS, client=("127.0.0.1", 40200))


def sign_in_local(client):
    return client.post("/api/prime/local-session", json={"name": "Windows"}, headers={"Origin": LOCAL})


def code_from(client):
    return client.post("/api/prime/pairing-code", headers={"Origin": LOCAL}).json()["code"]


def pair(client, code, name="Mac"):
    return client.post("/api/prime/pair", json={"name": name, "code": code}, headers={"Origin": REMOTE})


def test_prime_boundary_rejects_wrong_peers_hosts_and_origins(tmp_path):
    app, _ = make_app(tmp_path)
    with local_client(app) as local, remote_client(app) as remote:
        assert local.get("/health/live").json() == {"alive": True}
        assert remote.get("/health/live").status_code == 404
        assert remote.get("/legacy").status_code == 404
        assert local.get("/legacy").status_code == 401
        assert local.get("/", headers={"Host": "untrusted.example.invalid"}).status_code == 403
        assert local.get("/health/live", headers={"X-Forwarded-For": "100.64.0.2"}).status_code == 403
        assert local.get("/health/live", headers={"x_forwarded_proto": "https"}).status_code == 403
        assert remote.get("/", headers={"X-Forwarded-Proto": "http"}).status_code == 403
        assert remote.get("/", headers={"Tailscale-User-Login": "other@example.invalid"}).status_code == 403
        assert remote.get("/", headers={"Tailscale-User-Login": ""}).status_code == 403
        assert remote.get("/", headers={"X-Forwarded-Host": "other.example.ts.net"}).status_code == 403
        assert remote.get("/", headers={"Origin": "https://other.example.invalid"}).status_code == 403
        assert remote.get("/").headers["cache-control"] == "no-store"
        assert local.get("/api/prime/private").status_code == 401
        assert remote.get("/api/prime/private").status_code == 401
        assert local.post("/api/prime/local-session", json={"name": "Windows"}).status_code == 403
        assert local.post("/api/prime/local-session", content='{"name":"Windows"}',
                          headers={"Origin": LOCAL, "Content-Type": "text/plain"}).status_code == 415
        assert local.post("/api/prime/local-session", json={"name": "x" * 2000},
                          headers={"Origin": LOCAL}).status_code == 413
        assert remote.post("/api/prime/local-session", json={"name": "Mac"},
                           headers={"Origin": REMOTE}).status_code == 403
    with TestClient(app, base_url=REMOTE, headers=REMOTE_HEADERS, client=("100.64.0.4", 40400)) as direct:
        assert direct.get("/").status_code == 403


def test_pair_device_sessions_revoke_and_survive_restart(tmp_path):
    app, access = make_app(tmp_path)
    with local_client(app) as local, remote_client(app) as mac, remote_client(app) as phone:
        local_session = sign_in_local(local)
        assert local_session.json()["can_pair"] is True
        assert "HttpOnly" in local_session.headers["set-cookie"]
        code = code_from(local)
        paired = pair(mac, code)
        assert paired.status_code == 200
        assert paired.json()["can_pair"] is False
        cookie = paired.headers["set-cookie"]
        assert cookie.startswith(f"{REMOTE_COOKIE}=")
        assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"))
        assert pair(phone, code, "Phone").status_code == 401
        code = code_from(local)
        spaced_code = f"{code[:4]}-{code[4:8]}-{code[8:]}"
        paired_phone = pair(phone, spaced_code, "Phone")
        assert paired_phone.status_code == 200
        assert mac.get("/api/prime/private").json()["name"] == "Mac"
        assert phone.get("/api/prime/private").json()["name"] == "Phone"
        assert mac.get("/api/prime/devices").status_code == 403
        assert mac.post("/api/prime/pairing-code", headers={"Origin": REMOTE}).status_code == 403
        assert mac.post("/api/prime/sign-out", headers={"Origin": LOCAL}).status_code == 403
        assert mac.get("/api/prime/private", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
        assert local.get("/legacy").status_code == 200
        devices = local.get("/api/prime/devices").json()["devices"]
        mac_id = next(device["id"] for device in devices if device["name"] == "Mac")
        phone_id = paired_phone.json()["device"]["id"]
        assert access.device_is_active(mac_id)
        assert len(devices) == 3
        result = local.delete(f"/api/prime/devices/{mac_id}", headers={"Origin": LOCAL})
        assert result.status_code == 204
        assert not access.device_is_active(mac_id)
        assert mac.get("/api/prime/private").status_code == 401
        phone_token = phone.cookies[REMOTE_COOKIE]
        local_token = local.cookies[LOCAL_COOKIE]
        assert phone.get("/api/prime/private", headers={"Cookie": f"{REMOTE_COOKIE}={local_token}"}).status_code == 401

    with sqlite3.connect(tmp_path / "devices.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM sessions WHERE token_hash = ?", (phone_token,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM pairing").fetchone()[0] == 0

    restarted, _ = make_app(tmp_path)
    with remote_client(restarted) as phone:
        phone.cookies.set(REMOTE_COOKIE, phone_token)
        assert phone.get("/api/prime/private").json()["id"] == phone_id
        assert phone.post("/api/prime/sign-out", headers={"Origin": REMOTE}).status_code == 204
        assert phone.get("/api/prime/private", headers={"Cookie": f"{REMOTE_COOKIE}={phone_token}"}).status_code == 401


def test_pair_limits_and_expired_tokens(tmp_path):
    app, _ = make_app(tmp_path)
    with local_client(app) as local, remote_client(app) as mac:
        sign_in_local(local)
        expired = code_from(local)
        with sqlite3.connect(tmp_path / "devices.sqlite3") as db:
            db.execute("UPDATE pairing SET expires_at = 0")
        assert pair(mac, expired).status_code == 401
        for _ in range(7):
            assert pair(mac, "AAAAAAAAAAAA").status_code == 401
        assert pair(mac, code_from(local)).status_code == 429
        with sqlite3.connect(tmp_path / "devices.sqlite3") as db:
            db.execute("UPDATE sessions SET expires_at = 0")
        assert local.get("/api/prime/private").status_code == 401


def test_remote_disabled_and_websocket_origin(tmp_path):
    from starlette.websockets import WebSocketDisconnect

    app, _ = make_app(tmp_path, "", "")
    with local_client(app) as local, remote_client(app) as remote:
        assert remote.get("/").status_code == 403
        assert sign_in_local(local).json()["can_pair"] is False
        assert local.post("/api/prime/pairing-code", headers={"Origin": LOCAL}).status_code == 409
        socket_url = "ws://127.0.0.1:8765/ws/audio"
        with pytest.raises(WebSocketDisconnect), local.websocket_connect(socket_url, headers={"Origin": REMOTE}):
            pytest.fail("Cross-origin socket was accepted")
        with local.websocket_connect(socket_url, headers={"Origin": LOCAL}):
            pass


@pytest.mark.parametrize(("origin", "login"), [
    ("http://windows.example.ts.net", LOGIN), ("https://windows.example.invalid", LOGIN),
    ("https://windows.example.ts.net/path", LOGIN), ("https://windows.example.ts.net", ""),
    ("https://windows.example.ts.net?query=", LOGIN),
    ("https://windows.example.ts.net:443", LOGIN), ("https://windows.example.ts.net:", LOGIN),
])
def test_invalid_remote_configuration_fails_closed(tmp_path, origin, login):
    with pytest.raises(ValueError, match="canonical HTTPS"):
        make_app(tmp_path, origin, login)


@contextmanager
def loopback_tls_proxy(tmp_path, app_factory):
    """Connect real HTTPS and HTTP sockets using temporary test-only TLS trust."""
    import ssl
    import threading
    from datetime import datetime, timedelta, timezone
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import uvicorn

    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    hostname = "windows.example.ts.net"
    now = datetime.now(timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(minutes=30))
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
                   .sign(key, hashes.SHA256()))
    pem = tmp_path / "certificate.pem"
    private_pem = tmp_path / "certificate-key.pem"
    pem.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    private_pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
    tls_server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls_server.load_cert_chain(pem, private_pem)
    tls_client = ssl.create_default_context(cafile=str(pem))

    class Proxy(BaseHTTPRequestHandler):
        def forward(self):
            origin = self.headers.get("Origin")
            headers = {"Host": self.headers["Host"], "X-Forwarded-Host": self.headers["Host"],
                       "X-Forwarded-Proto": "https", "Tailscale-User-Login": LOGIN}
            for name in ("Cookie", "Content-Type", "Content-Length"):
                if name in self.headers:
                    headers[name] = self.headers[name]
            if origin:
                headers["Origin"] = origin
            body = self.rfile.read(int(headers.get("Content-Length", "0")))
            upstream = http.client.HTTPConnection("127.0.0.1", app_port, timeout=15)
            try:
                upstream.request(self.command, self.path, body, headers)
                with upstream.getresponse() as result:
                    streaming = result.headers.get_content_type() == "text/event-stream"
                    data = None if streaming else result.read()
                    self.send_response(result.status)
                    for name, value in result.getheaders():
                        if name.lower() in {"content-type", "set-cookie", "strict-transport-security"}:
                            self.send_header(name, value)
                    if data is not None:
                        self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if streaming:
                        for line in result:
                            self.wfile.write(line)
                            self.wfile.flush()
                    elif data:
                        self.wfile.write(data)
            finally:
                upstream.close()

        do_GET = do_POST = forward

        def log_message(self, *args):
            pass

    class LocalTLSConnection(http.client.HTTPSConnection):
        def connect(self):
            plain = socket.create_connection(("127.0.0.1", self.port), self.timeout)
            with plain:
                self.sock = self._context.wrap_socket(plain, server_hostname=self.host)

    with socket.socket() as listener, ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as proxy:
        listener.bind(("127.0.0.1", 0))
        app_port = listener.getsockname()[1]
        remote_port = proxy.server_address[1]
        local_origin = f"http://127.0.0.1:{app_port}"
        remote_origin = f"https://{hostname}:{remote_port}"
        app = app_factory(app_port, remote_origin)

        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", proxy_headers=False))
        backend = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        proxy.socket = tls_server.wrap_socket(proxy.socket, server_side=True)
        frontend = threading.Thread(target=proxy.serve_forever, daemon=True)
        backend.start()
        frontend.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and backend.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            local = http.client.HTTPConnection("127.0.0.1", app_port, timeout=15)
            remote = LocalTLSConnection(hostname, remote_port, context=tls_client, timeout=15)
            yield local, remote, local_origin, remote_origin
        finally:
            proxy.shutdown()
            server.should_exit = True
            frontend.join(timeout=5)
            backend.join(timeout=30)


@contextmanager
def network_response(connection, method, path, headers=None, data=None):
    try:
        body = json.dumps(data) if data is not None else None
        headers = dict(headers or {})
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body, headers)
        with connection.getresponse() as response:
            yield response
    finally:
        connection.close()


def network_json(connection, method, path, headers=None, data=None):
    with network_response(connection, method, path, headers, data) as response:
        body = response.read()
        return response.status, dict(response.getheaders()), json.loads(body) if body else None


def network_turn(connection, conversation, headers, prompt):
    events = []
    first_delta = None
    incoming = {"text": prompt, "request_id": str(uuid4())}
    started = time.perf_counter()
    with network_response(connection, "POST", f"{conversation}/stream", headers, incoming) as stream:
        assert stream.status == 200 and stream.headers.get_content_type() == "text/event-stream"
        event = None
        for line in stream:
            if line.startswith(b"event: "):
                event = line[7:].strip().decode("ascii")
            elif line.startswith(b"data: "):
                info = json.loads(line[6:])
                if event == "delta" and first_delta is None:
                    first_delta = time.perf_counter()
                if event == "error":
                    pytest.fail(info["message"])
                events.append((event, info))
    finished = time.perf_counter()
    assert events and events[-1][0] == "done" and events[-1][1]["status"] == "complete"
    assert first_delta is not None
    return events, round((first_delta - started) * 1000), round((finished - started) * 1000)


def turn_reply(events):
    return "".join(info["text"] for event, info in events if event == "delta").strip()


def pair_network_devices(local, remote, local_origin, remote_origin, private_path):
    local_headers = {"Origin": local_origin}
    remote_headers = {"Origin": remote_origin}
    status, headers, _ = network_json(local, "POST", "/api/prime/local-session", local_headers, {"name": "Windows"})
    assert status == 200
    local_cookie = SimpleCookie(headers["set-cookie"])[LOCAL_COOKIE].value
    local_headers["Cookie"] = f"{LOCAL_COOKIE}={local_cookie}"
    status, _, pairing = network_json(local, "POST", "/api/prime/pairing-code", local_headers)
    assert status == 200
    assert network_json(remote, "GET", private_path, remote_headers)[0] == 401
    assert network_json(remote, "GET", "/health/live", remote_headers)[0] == 404
    status, headers, paired = network_json(remote, "POST", "/api/prime/pair", remote_headers,
                                          {"name": "TLS probe", "code": pairing["code"]})
    assert status == 200
    assert headers["strict-transport-security"] == "max-age=86400"
    remote_cookie = SimpleCookie(headers["set-cookie"])[REMOTE_COOKIE]
    assert remote_cookie["secure"] and remote_cookie["httponly"]
    remote_headers["Cookie"] = f"{REMOTE_COOKIE}={remote_cookie.value}"
    return local_headers, remote_headers, paired["device"]["id"]


def test_loopback_https_proxy_with_verified_certificate(tmp_path):
    def app_factory(port, remote_origin):
        app = FastAPI()
        install_prime_access(app, tmp_path, port=port, remote_origin=remote_origin, remote_login=LOGIN)

        @app.get("/api/prime/private")
        async def private(request: Request):
            return request.state.prime_device

        return app

    endpoint = "/api/prime/private"
    with loopback_tls_proxy(tmp_path, app_factory) as (local, remote, local_origin, remote_origin):
        _, remote_headers, _ = pair_network_devices(local, remote, local_origin, remote_origin, endpoint)
        status, _, device = network_json(remote, "GET", endpoint, remote_headers)
        assert status == 200 and device["name"] == "TLS probe"
        assert network_json(remote, "GET", endpoint, {**remote_headers, "Origin": local_origin})[0] == 403


@pytest.mark.skipif(os.environ.get("VIOLETT_PRIME_GPU_TLS_TEST") != "1",
                    reason="opt in after stopping the scheduled Prime host")
def test_live_prime_gpu_through_loopback_tls(tmp_path, monkeypatch):
    """Commission real Prime text inference through private-ingress HTTPS on this PC."""
    from dotenv import load_dotenv

    from violett import paths

    ports = {8765, 8766}
    if "LOCALAPPDATA" in os.environ:
        config = Path(os.environ["LOCALAPPDATA"]) / "Violett" / "PrimeHost" / "config.json"
        if config.is_file():
            ports.add(int(json.loads(config.read_text(encoding="utf-8-sig"))["port"]))
    for active_port in ports:
        with socket.socket() as check:
            check.settimeout(0.2)
            assert check.connect_ex(("127.0.0.1", active_port)) != 0, "Stop the scheduled Prime host before this test."

    load_dotenv(paths.PROJECT_ROOT / ".env")
    vault = tmp_path / "vault"
    vault.mkdir()
    iris_state = tmp_path / "iris-state"
    iris_state.mkdir()
    for name in ("VIOLETT_MEMORY_VAULT", "VIOLETT_VAULT_PATH", "IRIS_VAULT_PATH"):
        monkeypatch.setenv(name, str(vault))
    monkeypatch.setattr(paths, "IRIS_STATE_DIR", iris_state)
    monkeypatch.setattr(paths, "TTS_CACHE_DIR", tmp_path / "tts-cache")

    import main
    from memory import unified_memory
    from violett.prime_app import create_app

    # Use the real memory code without recording the probe in the owner's archive.
    monkeypatch.setattr(unified_memory, "DB_FILE", str(vault / "prime-memory.db"))
    monkeypatch.setattr(unified_memory, "FACTS_FILE", str(vault / "facts.json"))
    for setting in main.REPOSITORY_STATE_SETTINGS:
        monkeypatch.setattr(main, setting, str(iris_state / Path(getattr(main, setting)).name))

    def app_factory(port, remote_origin):
        return create_app(port=port, state_dir=tmp_path / "prime-state",
                          remote_origin=remote_origin, remote_login=LOGIN)

    endpoint = "/api/prime/conversations"
    status_path = "/api/prime/status"
    with loopback_tls_proxy(tmp_path, app_factory) as (local, remote, local_origin, remote_origin):
        deadline = time.monotonic() + 90
        while True:
            readiness, _, ready = network_json(local, "GET", "/health/ready")
            if readiness == 200 or time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        assert readiness == 200 and ready["inference_ready"] and ready["gpu_available"], ready
        assert ready["model"].startswith("Qwen3-4B")
        local_headers, remote_headers, remote_device = pair_network_devices(
            local, remote, local_origin, remote_origin, endpoint,
        )
        status, _, conversation = network_json(remote, "POST", endpoint, remote_headers, {})
        assert status == 201
        target = f"{endpoint}/{conversation['id']}"
        before = network_json(remote, "GET", status_path, remote_headers)[2]["inference_samples"]
        prompt = "Explain in two short sentences how clouds form."
        events, first_delta_ms, total_ms = network_turn(remote, target, remote_headers, prompt)
        chunks = sum(event == "delta" for event, _ in events)
        reply = turn_reply(events)
        assert chunks > 4 and len(reply) > 35
        assert network_json(remote, "GET", status_path, remote_headers)[2]["inference_samples"] > before
        status, _, history = network_json(local, "GET", target, local_headers)
        assert status == 200 and [message["text"] for message in history["messages"]] == [prompt, reply]
        assert network_json(remote, "GET", target, remote_headers)[2]["messages"] == history["messages"]

        fact = "the commissioning prototype color is cobalt blue"
        events, _, _ = network_turn(remote, target, remote_headers, f"Remember that {fact}.")
        assert "saved" in turn_reply(events).lower()
        assert unified_memory.recall_voice_facts("commissioning prototype color", 1)[0]["fact"] == f"{fact}."
        status, _, new_conversation = network_json(local, "POST", endpoint, local_headers, {})
        assert status == 201
        recall_target = f"{endpoint}/{new_conversation['id']}"
        events, _, _ = network_turn(local, recall_target, local_headers, "Recall the commissioning prototype color.")
        assert "cobalt blue" in turn_reply(events)

        title, body = "Prime Commission Probe", "Check the fixture calibration."
        draft = vault / "Violett" / "Drafts" / f"{title}.md"
        events, _, _ = network_turn(remote, target, remote_headers, f"Draft a vault note titled {title} with {body}")
        preview = next(info for event, info in events if event == "action")
        assert preview["content"] == f"# {title}\n\n{body}\n" and not draft.exists()
        approval = f"{target}/actions/{preview['id']}"
        assert network_json(remote, "POST", approval, {"Origin": remote_origin}, {"approved": True})[0] == 401
        assert network_json(remote, "POST", approval, {**remote_headers, "Origin": local_origin},
                            {"approved": True})[0] == 403
        assert not draft.exists()
        assert network_json(remote, "POST", approval, remote_headers, {"approved": True})[0] == 200
        assert draft.read_text(encoding="utf-8") == preview["content"]
        assert network_json(remote, "GET", target, remote_headers)[2]["pending_action"] is None
        audit = [json.loads(line) for line in Path(main.ACTIONS_LOG_FILE).read_text(encoding="utf-8").splitlines()]
        assert [(entry["tool"], entry["outcome"]) for entry in audit] == [("write_file", "success")]

        assert network_json(local, "DELETE", f"/api/prime/devices/{remote_device}", local_headers)[0] == 204
        assert network_json(remote, "GET", target, remote_headers)[0] == 401
        print(json.dumps({"model": ready["model"], "gpu": ready["gpu"], "deltas": chunks,
                          "first_delta_ms": first_delta_ms, "total_ms": total_ms,
                          "shared_messages": len(history["messages"]), "revocation_http": 401,
                          "isolated_memory_round_trip": True, "isolated_draft_approval": True}))
