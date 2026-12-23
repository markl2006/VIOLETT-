"""Loopback JSON origin for a private Tailscale Serve HTTPS reverse proxy."""

import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

from .agent import Agent
from .contracts import ADAPTER_CONTEXT, Fault, Row, decode, encode, require


class Handler(BaseHTTPRequestHandler):
    server: "Server"

    # Reject ambiguous paths before BaseHTTPRequestHandler can normalize "//".
    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        if not self.requestline.startswith(self.command + " /v1/"):
            self.send_error(400)
            return False
        return True

    def log_message(self, *args: object) -> None:
        pass  # no access logs, peer addresses, request paths, headers or body echoes

    def send_error(self, code: int, *args: object, **kwargs: object) -> None:
        self._reply(code, {"error": "invalid_request"})

    def _reply(self, status: int, data: Row) -> None:
        body = encode({"v": 1, **data}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _dispatch(self) -> Row:
        agent = self.server.agent
        # Tailscale Serve attaches identity on requests from untagged tailnet
        # devices. This is a deployment guard, NOT the authentication mechanism.
        for name in (
            "Tailscale-User-Login",
            "Authorization",
            "Content-Length",
            "Content-Type",
            "X-Violett-Landscape",
            "X-Violett-Report",
            "X-Violett-Research",
            "X-Violett-Phase-F",
            "X-Violett-Phase-1-Adapter",
            "X-Violett-Adapter-Candidate",
            "X-Violett-Adapter-Full",
            "X-Violett-Adapter-Thinking",
        ):
            require(len(self.headers.get_all(name, [])) <= 1)
        require(
            bool(self.headers.get("Tailscale-User-Login", "").strip())
            and "Origin" not in self.headers,
            "private_serve_required",
            403,
        )
        require("Transfer-Encoding" not in self.headers and "Content-Encoding" not in self.headers)
        post = self.command == "POST"
        pairing = post and self.path == "/v1/pair"
        if not pairing:
            agent.authenticate(self.headers.get("Authorization", ""))
        length = self.headers.get("Content-Length", "0")
        require(bool(re.fullmatch("[0-9]{1,4}", length)))
        if post:
            require(self.headers.get_content_type() == "application/json")
            require(0 < int(length) <= 4096, "body_limit", 413)
            raw = self.rfile.read(int(length))
            require(len(raw) == int(length))
            body = decode(raw)
            if pairing:
                return {"token": agent.pair(body)}
            if self.path == "/v1/development/update" and agent.development:
                return agent.development.update(body)
            if self.path == "/v1/runs":
                return {"run": agent.start(body)}
            if match := re.fullmatch(r"/v1/runs/([0-9a-f]{32})/cancel", self.path):
                require(body == {})
                return {"run": agent.cancel(match[1])}
        else:
            require(int(length) == 0)
            if self.path == "/v1/development" and agent.development:
                return agent.development.status()
            if self.path == "/v1/health":
                status: Row = dict(
                    agent.health(
                        landscape=self.headers.get("X-Violett-Landscape") == "1",
                        phase_f=self.headers.get("X-Violett-Phase-F") == "1",
                        research=self.headers.get("X-Violett-Research") == "1",
                    )
                )
                if self.headers.get("X-Violett-Report") == "1":
                    status["report_v"] = 1
                # Older Macs deserialize both fields with a closed suite enum.
                adapter = (
                    self.headers.get("X-Violett-Phase-1-Adapter") == "1"
                    and self.headers.get("X-Violett-Adapter-Thinking") == "1"
                )
                if adapter:
                    status["adapter_context"] = ADAPTER_CONTEXT
                else:
                    status["suites"].remove("phase_1_adapter")
                candidate = adapter and self.headers.get("X-Violett-Adapter-Candidate") == "1"
                if candidate and (families := agent.config.family_approvals()):
                    status["family_approvals"] = families
                # Version 1 clients require exactly eight sets and 460 task records.
                if candidate and self.headers.get("X-Violett-Adapter-Full") == "2":
                    from .adapter_preflight import identity_status

                    latest = status["latest"]
                    status["adapter_identity"] = (
                        "busy"
                        if latest and latest["status"] in ("running", "cancelling")
                        else identity_status(agent.config)
                    )
                else:
                    status["suites"].remove("phase_1_adapter_full")
                    latest = status["latest"]
                    if latest and (
                        latest["settings"]["suite"] == "phase_1_adapter_full"
                        or latest["settings"]["configuration"] in ("train_v3", "train_v6")
                    ):
                        status["latest"] = None
                if not candidate:
                    status.pop("candidate_model", None)
                    status.pop("candidate_digest", None)
                    latest = status["latest"]
                    if (
                        latest
                        and latest["settings"]["suite"] == "phase_1_adapter"
                        and (not adapter or "candidate_model" in latest["settings"])
                    ):
                        status["latest"] = None
                return status
            if match := re.fullmatch(r"/v1/runs/([0-9a-f]{32})/result", self.path):
                return agent.result(match[1])
            if match := re.fullmatch(
                r"/v1/runs/([0-9a-f]{32})/events\?after=([0-9]{1,6})", self.path
            ):
                return agent.events(match[1], int(match[2]))
        raise Fault("unknown_action", 404)

    def do_GET(self) -> None:
        try:
            result = self._dispatch()
        except Fault as exc:
            self._reply(exc.status, {"error": exc.code})
        except Exception:  # noqa: BLE001 - private error details must not cross the wire
            self._reply(500, {"error": "agent_error"})
        else:
            self._reply(200, result)

    do_POST = do_GET


class Server(ThreadingMixIn, HTTPServer):
    allow_reuse_address = False
    request_queue_size = 8

    def __init__(self, agent: Agent, port: int = 48731, *, listener: socket.socket | None = None):
        self.agent = agent
        self.slots = threading.BoundedSemaphore(16)
        address = ("127.0.0.1", port)
        if listener is None:
            super().__init__(address, Handler)
        else:
            # The development manager keeps the exclusive loopback port across restarts.
            require(listener.getsockname() == address, "wrong_listener")
            super().__init__(address, Handler, bind_and_activate=False)
            self.socket.close()
            self.socket = listener
            self.server_name, self.server_port = address

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request: socket.socket, client_address: tuple) -> None:
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(8)
        super().process_request(request, client_address)

    def process_request_thread(self, request: socket.socket, client_address: tuple) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request: socket.socket, client_address: tuple) -> None:
        pass  # clients may disconnect while a reply is being written
