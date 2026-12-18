"""The paired v1 extension. All transitions run under the scheduler's lock."""

import re
import secrets
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from .contracts import Row, hex_id, require

if TYPE_CHECKING:
    from .agent import Agent


def version(value: object) -> tuple[int, ...]:
    require(
        type(value) is str
        and bool(re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", value)),
        "invalid_version",
    )
    return tuple(map(int, value.split(".")))


class Management:
    """Anonymous pipes to the local supervisor. No location or executable crosses v1."""

    def __init__(self, agent: "Agent", boot: Row, notify: Callable[[Row], None]):
        self.agent = agent
        self.notify = notify
        self.identity = {
            "challenge": secrets.token_hex(16),
            "version": boot["version"],
            "protocol": 1,
            "commit": agent.config.commit,
        }
        self.supervisor_version = boot["supervisor_version"]
        self.minimum = version(boot["min_mac"])
        self.mac: str | None = None
        self.pending = False
        self.restart: tuple[str, float] | None = None
        self.status = boot["status"]
        agent.management = self

    def update(self, status: Row, *, reset: bool = False) -> None:
        with self.agent.lock:
            # Discovery might already be in flight when a user approves. Only the
            # supervisor's explicit rejection may reopen this process to runs.
            if reset:
                self.pending = False
                self.mac = None
                self.identity["challenge"] = secrets.token_hex(16)
            if not self.pending:
                self.status = status

    def health(self) -> Row:
        data = dict(self.identity, supervisor_version=self.supervisor_version, **self.status)
        del data["commit"]  # The enclosing health record already carries this field.
        if (
            data["phase"] == "available"
            and self.mac
            and version(self.mac) < version(data["offer"]["min_mac"])
        ):
            data.update(phase="incompatible", reason="mac_update_required")
        return data

    def can_run(self) -> bool:
        return (
            self.mac is not None
            and self.status["phase"] not in ("installing", "verifying")
            and (self.restart is None or time.monotonic() >= self.restart[1])
        )

    def reserve_restart(self, body: Row) -> Row:
        """Close the final health-to-restart race without a persistent PC lockout."""
        with self.agent.lock:
            require(body.keys() == {*self.identity, "mac", "target", "latest"})
            latest = self.agent._latest()
            require(
                self.can_run()
                and self.status["phase"] in ("idle", "available")
                and type(body["protocol"]) is int
                and all(body[k] == v for k, v in self.identity.items())
                and self.mac == body["mac"]
                and version(body["target"]) > version(self.mac)
                and not self.agent.closing
                and not (self.agent.worker and self.agent.worker.is_alive())
                and (latest is None or latest["status"] not in ("running", "cancelling"))
                and body["latest"] == (latest["id"] if latest else None),
                "restart_unavailable",
                409,
            )
            self.restart = body["target"], time.monotonic() + 120
            return {"target": body["target"], "challenge": self.identity["challenge"]}

    def exchange(self, body: Row, *, approve: bool) -> Row:
        with self.agent.lock:
            required = {*self.identity, "mac"}
            if approve:
                required.update(("id", "latest"))
            require(body.keys() == required)
            require(
                type(body["protocol"]) is int
                and all(body[k] == v for k, v in self.identity.items())
                and version(body["mac"]) >= self.minimum,
                "incompatible_session",
                409,
            )
            if not approve:
                if self.mac != body["mac"] or self.status["phase"] == "verifying":
                    self.notify({"event": "handshake", **body})
                self.mac = body["mac"]
                if self.restart and self.mac == self.restart[0]:
                    self.restart = None
                return body
            latest = self.agent._latest()
            offer = self.status["offer"]
            require(
                self.can_run()
                and self.mac == body["mac"]
                and self.status["phase"] == "available"
                and offer is not None
                and hex_id(body["id"], 64)
                and body["id"] == offer["id"]
                and version(self.mac) >= version(offer["min_mac"])
                and not self.agent.closing
                and not (self.agent.worker and self.agent.worker.is_alive())
                and (latest is None or latest["status"] not in ("running", "cancelling"))
                and body["latest"] == (latest["id"] if latest else None),
                "update_unavailable",
                409,
            )
            self.pending = True
            self.status = {"phase": "installing", "reason": None, "offer": None}
            self.notify({"event": "approve", "id": offer["id"], "mac": self.mac})
            return {"id": offer["id"]}
