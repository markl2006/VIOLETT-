"""Authenticated development commands. Only exact commits and deployment IDs cross the API."""

import json
import sys
import threading
from collections.abc import Callable
from hashlib import sha256

from .agent import ACTIVE, Agent
from .contracts import Fault, Row, decode, encode, hex_id, require
from .server import Server

PROTOCOL = 1
AGENT = 1
MANAGER = 1


def check_versions(boot: Row) -> None:
    for key, version in (("protocol", PROTOCOL), ("manager", MANAGER), ("agent", AGENT)):
        require(type(boot.get(key)) is int and boot[key] == version, "incompatible_manager")


class Development:
    def __init__(self, agent: Agent, submit: Callable[[str, str], None], *, manager: int = MANAGER):
        self.agent = agent
        self.manager = manager
        self.submit = submit
        self.publish("idle", None, None)
        agent.development = self

    def publish(
        self, phase: str, target: str | None, attempt: str | None, error: str | None = None
    ) -> None:
        with self.agent.lock:
            require(phase in ("idle", "staging", "restarting", "ready", "failed"))
            if phase == "idle":
                require(target is None and attempt is None)
            else:
                require(hex_id(target, 40) and hex_id(attempt, 32))
            require((phase == "failed") == (error is not None))
            require(phase != "ready" or target == self.agent.config.commit)
            self.busy = phase in ("staging", "restarting")
            self.state = {
                "commit": self.agent.config.commit,
                "protocol": PROTOCOL,
                "manager": self.manager,
                "agent": AGENT,
                "attempt": attempt,
                "target": target,
                "phase": phase,
                "error": error,
            }

    def status(self) -> Row:
        with self.agent.lock:
            return self.state.copy()

    def update(self, body: Row) -> Row:
        require(body.keys() == {"commit", "attempt"})
        target, attempt = body["commit"], body["attempt"]
        require(hex_id(target, 40) and hex_id(attempt, 32))
        # Hold the same lock as Agent.start until the manager owns the idle interval.
        with self.agent.lock:
            latest = self.agent._latest()
            require(
                not self.busy
                and not self.agent.closing
                and not (self.agent.worker and self.agent.worker.is_alive())
                and not (latest and latest["status"] in ACTIVE),
                "busy",
                409,
            )
            require(attempt != self.state["attempt"], "duplicate_attempt", 409)
            self.publish("staging", target, attempt)
            try:
                self.submit(target, attempt)
            except OSError:
                self.publish("failed", target, attempt, "manager_unavailable")
                raise Fault("manager_unavailable", 503) from None
            return {"commit": target, "attempt": attempt}


def managed_loop(server: Server, boot: Row) -> None:
    """The private parent pipes carry status and commit IDs, never bearer credentials."""
    check_versions(boot)
    agent = server.agent
    control = Development(
        agent,
        lambda target, attempt: print(encode({"stage": target, "attempt": attempt}), flush=True),
        manager=boot["manager"],
    )
    # Keep the admission gate shut until the parent has verified this new process.
    if boot["attempt"] is not None:
        control.publish("restarting", boot["target"], boot["attempt"])
    else:
        control.busy = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # The manager compares this whole identity across a checkout replacement.
        # Its 512-byte frame cannot fit a family map and a 128-byte tag.
        # Bind both to one comparison key, retaining the actual digest pins.
        approval = agent.config.to_wire()
        if families := approval.pop("candidate_models_by_family", None):
            tag = approval.get("candidate_model")
            pins = json.dumps([tag, families], sort_keys=True, separators=(",", ":")).encode()
            fingerprint = sha256(pins).hexdigest()
            if tag:
                # '@' cannot occur in an approved literal model tag.
                approval["candidate_model"] = "sha256@" + fingerprint
            else:
                approval["family_sha256"] = fingerprint
        print(
            encode(
                {
                    **approval,
                    "owner": agent.owner,
                    "agent": AGENT,
                    "protocol": PROTOCOL,
                    "manager": control.manager,
                }
            ),
            flush=True,
        )
        while line := sys.stdin.buffer.readline(512):
            status = decode(line)
            control.publish(status["phase"], status["target"], status["attempt"], status["error"])
    finally:
        # Closing the parent pipe also retires the child after a manager crash.
        server.shutdown()
        thread.join()
