"""Authenticated development commands. Only fixed Git commits cross the API."""

import sys
import threading
from collections.abc import Callable

from .agent import ACTIVE, Agent
from .contracts import Fault, Row, decode, encode, hex_id, require
from .server import Server


class Development:
    def __init__(self, agent: Agent, submit: Callable[[str], None]):
        self.agent = agent
        self.submit = submit
        self.publish("idle", None)
        agent.development = self

    def publish(self, phase: str, target: str | None, error: str | None = None) -> None:
        with self.agent.lock:
            self.busy = phase in ("staging", "restarting")
            self.state = {
                "commit": self.agent.config.commit,
                "target": target,
                "phase": phase,
                "error": error,
            }

    def status(self) -> Row:
        with self.agent.lock:
            return self.state.copy()

    def update(self, body: Row) -> Row:
        require(body.keys() == {"commit"} and hex_id(body["commit"], 40))
        target = body["commit"]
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
            self.publish("staging", target)
            try:
                self.submit(target)
            except OSError:
                self.publish("failed", target, "manager_unavailable")
                raise Fault("manager_unavailable", 503) from None
            return {"commit": target}


def managed_loop(server: Server) -> None:
    """The private parent pipes carry status and commit IDs, never bearer credentials."""
    agent = server.agent
    control = Development(agent, lambda target: print(encode({"stage": target}), flush=True))
    control.publish("restarting", agent.config.commit)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        health = agent.health(landscape=True)
        print(
            encode(
                {
                    "commit": health["commit"],
                    "owner": agent.owner,
                    "model": health["model"],
                    "digest": health["digest"],
                }
            ),
            flush=True,
        )
        while line := sys.stdin.buffer.readline(512):
            status = decode(line)
            control.publish(status["phase"], status["target"], status["error"])
    finally:
        # Closing the parent pipe also retires the child after a manager crash.
        server.shutdown()
        thread.join()
