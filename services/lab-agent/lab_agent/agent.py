"""Single-owner scheduler and durable ordered event journal."""

import json
import platform
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from .contracts import (
    ADAPTERS,
    CONTEXT,
    EVENT_COUNT,
    EVENT_KINDS,
    EVENT_LIMIT,
    LANDSCAPE,
    PILOTS,
    REPORT_LIMIT,
    RESEARCH,
    SUITES,
    TRACE_LIMIT,
    Config,
    Event,
    Fault,
    Health,
    Row,
    Run,
    Sample,
    Settings,
    Status,
    check_artifact,
    encode,
    hex_id,
    new_run,
    require,
    utc,
    validate_worker_error,
    worker_error,
)
from .supervisor import execute

if TYPE_CHECKING:
    from .development import Development

Emitter = Callable[[str, Row], None]
Runner = Callable[[Config, Settings, Emitter, threading.Event], Row]
ACTIVE = ("running", "cancelling")


class Agent:
    """All database reads and writes are serialized, including event cursor snapshots."""

    def __init__(self, path: Path | str, config: Config, runner: Runner = execute):
        self.config = config
        self.runner = runner
        self.lock = threading.RLock()
        self.worker: threading.Thread | None = None
        self.stop = threading.Event()
        self.closing = False
        self.next_research_sample = 0.0
        self.development: Development | None = None
        self.sample = Sample(
            gpu=None, system=None, ollama=None, cpu_pct=None, error="awaiting_sample"
        )
        self.code: str | None = None
        self.expires = 0.0
        self.remaining = 0
        self.db = sqlite3.connect(path, check_same_thread=False)
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            self.db.close()
            raise Fault("journal_version_mismatch")
        self.db.executescript("""
            PRAGMA trusted_schema=OFF;
            PRAGMA secure_delete=ON;
            PRAGMA user_version=1;
            CREATE TABLE IF NOT EXISTS pairing (
                slot INTEGER PRIMARY KEY CHECK(slot=1), owner TEXT, verifier BLOB
            );
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, metadata TEXT NOT NULL,
                size INTEGER NOT NULL DEFAULT 0, report TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                run TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(run,seq)
            );
        """)
        pair = self.db.execute("SELECT owner, verifier FROM pairing").fetchone()
        self.owner, self.verifier = pair or (None, None)
        # The process lock is held before opening this journal. The old job's
        # kernel handle died with it. Never silently rerun an interrupted request.
        latest = self._latest()
        if latest and latest["status"] in ACTIVE:
            self._finish(latest, "interrupted", "agent_restarted")

    def close(self) -> None:
        with self.lock:
            self.closing = True
            self.stop.set()
        if self.worker:
            self.worker.join()
        with self.lock:
            self.db.close()

    def begin_pair(self) -> str:
        with self.lock:
            require(self.owner is None, "already_paired", 409)
            self.code = secrets.token_hex(6)
            self.expires = time.monotonic() + 300
            self.remaining = 5
            return self.code

    def pair(self, body: Row) -> str:
        require(body.keys() == {"code"})
        with self.lock:
            self.remaining -= 1
            require(
                self.code is not None
                and self.remaining >= 0
                and time.monotonic() < self.expires
                and hex_id(body["code"], 12)
                and secrets.compare_digest(body["code"], self.code),
                "pairing_denied",
                401,
            )
            token = secrets.token_hex(32)
            verifier = sha256(token.encode()).digest()
            owner = secrets.token_hex(16)
            with self.db:
                self.db.execute("INSERT INTO pairing VALUES(1,?,?)", (owner, verifier))
            self.owner, self.verifier = owner, verifier
            self.code = None
            return token

    def revoke(self) -> None:
        # Called by the local CLI only with exclusive access to stopped service state.
        with self.lock, self.db:
            require(self.worker is None, "agent_busy", 409)
            self.db.execute("DELETE FROM pairing")
            self.owner = self.verifier = self.code = None

    def authenticate(self, header: str) -> None:
        token = header.removeprefix("Bearer ")
        with self.lock:
            require(
                self.verifier is not None
                and token != header
                and hex_id(token, 64)
                and secrets.compare_digest(sha256(token.encode()).digest(), self.verifier),
                "unauthorized",
                401,
            )

    def _latest(self) -> Run | None:
        result = self.db.execute(
            "SELECT metadata FROM runs WHERE owner=? ORDER BY rowid DESC LIMIT 1", (self.owner,)
        ).fetchone()
        return json.loads(result[0]) if result else None

    def _qualified(self) -> bool:
        """Only the owner's latest diagnostic attests this specific approval."""
        # Select the newest diagnostic even if its first event is missing. An
        # inner join would silently grant credit for an older successful run.
        for metadata, first in self.db.execute(
            """SELECT metadata, payload FROM runs
               LEFT JOIN events ON events.run = runs.id AND events.seq=1
               WHERE runs.owner=? ORDER BY runs.rowid DESC""",
            (self.owner,),
        ):
            run = json.loads(metadata)
            if run["settings"]["suite"] == "diagnostic":
                if first is None:
                    return False
                try:
                    started = json.loads(first)
                    identity = started["data"]
                    return (
                        started["kind"] == "run_started"
                        and identity["commit"] == self.config.commit
                        and identity["suite"] == "diagnostic"
                        and identity["digest"] == self.config.digest
                        and run["status"] == "succeeded"
                        and run["commit"] == self.config.commit
                        and run["settings"]["model"] == self.config.model
                        and run["settings"]["context"] == CONTEXT
                    )
                except (KeyError, TypeError, ValueError):
                    return False
        return False

    def _run(self, name: str) -> Run:
        result = self.db.execute(
            "SELECT metadata FROM runs WHERE owner=? AND id=?", (self.owner, name)
        ).fetchone()
        if not result:
            raise Fault("unknown_run", 404)
        return json.loads(result[0])

    def health(
        self, *, landscape: bool = False, research: bool = False, phase_f: bool = False
    ) -> Health:
        phase_f = phase_f and landscape and research
        with self.lock:
            latest = self._latest()
            # Legacy clients reject unknown fields and unknown suite identifiers.
            if latest and (
                (not landscape and latest["settings"]["suite"] in LANDSCAPE)
                or (not phase_f and latest["settings"]["suite"] == "phase_f")
                or (not research and latest["settings"]["suite"] in RESEARCH)
            ):
                latest = None
            result = Health(
                v=1,
                platform=platform.system() + " " + platform.release(),
                python=platform.python_version(),
                commit=self.config.commit,
                model=self.config.model,
                digest=self.config.digest,
                contexts=[CONTEXT],
                suites=list(SUITES),
                latest=latest,
                **self.sample,
            )
            if self.config.candidate_model and self.config.candidate_digest:
                result["candidate_model"] = self.config.candidate_model
                result["candidate_digest"] = self.config.candidate_digest
            if landscape:
                result["suites"].extend(LANDSCAPE)
                result["landscape"] = {"v": 1, "ready": self._qualified()}
            if research:
                result["suites"].extend(RESEARCH)
                result["research"] = True
            if phase_f:
                result["suites"].append("phase_f")
                result["phase_f"] = True
            return result

    def _append(self, run: Run, kind: str, data: Row) -> None:
        """Caller owns the transaction. Reserve a final event even on budget errors."""
        run["last_seq"] += 1
        seq = run["last_seq"]
        event = Event(seq=seq, utc=utc(), kind=kind, data=data)
        payload = encode(event)
        length = len(payload.encode("utf-8"))
        name = run["id"]
        if kind != "run_completed":
            size = self.db.execute("SELECT size FROM runs WHERE id=?", (name,)).fetchone()[0]
            require(
                seq < EVENT_COUNT and length <= EVENT_LIMIT and size + length <= TRACE_LIMIT - 1024,
                "trace_limit",
            )
        self.db.execute("INSERT INTO events VALUES(?,?,?)", (name, seq, payload))
        self.db.execute(
            "UPDATE runs SET metadata=?,size=size+? WHERE id=?", (encode(run), length, name)
        )

    def _finish(
        self,
        run: Run,
        status: Status,
        error: str | None,
        report: str | None = None,
        outcomes: Row | None = None,
    ) -> None:
        with self.db:
            run.update(status=status, error=error)
            # Retain the v1 terminal spelling for already paired Phase B clients.
            final = {
                "status": status,
                "error": error,
                "execution_status": "completed" if status == "succeeded" else status,
            }
            if outcomes is not None and status == "succeeded":
                final["outcomes"] = outcomes
            self._append(run, "run_completed", final)
            self.db.execute("UPDATE runs SET report=? WHERE id=?", (report, run["id"]))

    def sample_ready(self, sample: Sample) -> None:
        with self.lock, self.db:
            self.sample = sample
            run = self._latest()
            if run and run["status"] in ACTIVE:
                if run["settings"]["suite"] in PILOTS:
                    # Health stays current. Reserve journal space for trials over 48 hours.
                    now = time.monotonic()
                    if now < self.next_research_sample:
                        return
                    self.next_research_sample = now + 20
                try:
                    self._append(run, "system_sample", dict(sample))
                except Fault:
                    # Do not consume the remaining task event budget with hardware samples.
                    pass

    def start(self, body: Row) -> Run:
        require(body.keys() in ({"id", "settings"}, {"id", "settings", "expected"}))
        require(hex_id(body["id"], 32))
        name = body["id"]
        settings = Settings.parse(body["settings"], self.config)
        with self.lock:
            require(not self.closing, "shutting_down", 503)
            expected = body.get("expected")
            if "expected" in body:
                require(
                    type(expected) is dict
                    and expected.keys() == {"commit", "digest"}
                    and hex_id(expected["commit"], 40)
                    and hex_id(expected["digest"], 64)
                )
                require(
                    expected["commit"] == self.config.commit
                    and expected["digest"] == self.config.digest,
                    "revision_mismatch",
                    409,
                )
            prior = self.db.execute(
                "SELECT metadata,owner FROM runs WHERE id=?", (name,)
            ).fetchone()
            if prior:
                existing = json.loads(prior[0])
                require(
                    prior[1] == self.owner and existing["settings"] == settings.to_wire(),
                    "request_conflict",
                    409,
                )
                if expected:
                    first = self.db.execute(
                        "SELECT payload FROM events WHERE run=? AND seq=1", (name,)
                    ).fetchone()
                    require(
                        existing["commit"] == expected["commit"]
                        and first is not None
                        and json.loads(first[0])["data"]["digest"] == expected["digest"],
                        "revision_mismatch",
                        409,
                    )
                return existing
            latest = self._latest()
            require(not latest or latest["status"] not in ACTIVE, "busy", 409)
            require(not self.development or not self.development.busy, "busy", 409)
            if settings.suite == "phase_f":
                require(expected is not None, "revision_required", 409)
            if settings.suite in PILOTS:
                self.next_research_sample = 0.0
            if (
                settings.suite in ("qualification", *ADAPTERS)
                or settings.suite in LANDSCAPE
                or settings.suite in PILOTS
            ):
                require(self._qualified(), "diagnostic_required", 409)
            run = new_run(name, settings, self.config)
            with self.db:
                self.db.execute(
                    "INSERT INTO runs(id,owner,metadata) VALUES(?,?,?)",
                    (name, self.owner, encode(run)),
                )
                started = {
                    "suite": settings.suite,
                    "commit": self.config.commit,
                    # Older compatibility readers require a null digest.
                    "digest": self.config.digest
                    if expected or settings.suite != "compatibility"
                    else None,
                }
                if settings.candidate_model:
                    started["candidate_model"] = settings.candidate_model
                    started["candidate_digest"] = settings.candidate_digest
                if settings.family_approvals:
                    started["family_approvals"] = settings.family_approvals
                self._append(run, "run_started", started)
            self.stop = threading.Event()
            self.worker = threading.Thread(target=self._execute, args=(name, settings), daemon=True)
            try:
                self.worker.start()
            except RuntimeError:
                self.worker = None
                self._finish(run, "failed", "worker_unavailable")
            return run

    def _execute(self, name: str, settings: Settings) -> None:
        landscape = settings.suite in LANDSCAPE
        research = settings.suite in PILOTS
        adapter = settings.suite in ADAPTERS
        restricted = landscape or research or adapter or settings.configuration == "heldout"
        evidence = set()
        adapter_events: list[tuple[str, Row]] = []
        arm_events = ("model_identity", "environment_validated", "task_started", "task_completed")
        reported_error = None
        research_probes: dict[str, Row] = {}
        trials = []
        grades = []
        phase_f = settings.suite == "phase_f"
        timeline = None
        fields: tuple[str, ...] = ("arm", "task", "repeat", "status", "error", "elapsed_ns")
        if landscape:
            fields += ("first_token_ns", "first_visible_ns")

        def emit(kind: str, data: Row) -> None:
            nonlocal reported_error
            require(kind in EVENT_KINDS and type(data) is dict, "invalid_event")
            check_artifact(data, restricted)
            if adapter and kind == "error" and "exception_type" in data:
                validate_worker_error(data)
                reported_error = data["error"]
            if research:
                from .research import validate_event

                if phase_f and data.get("scored") is True:
                    require(timeline is not None, "invalid_schedule")
                    timeline.append(kind, data)
                else:
                    validate_event(kind, data, self.config)
                # Bind the worker report to the actual journaled preflight, including
                # optional model fingerprints. Never buffer the scored trial payloads.
                if kind in (
                    "model_identity",
                    "environment_validated",
                    "resources",
                    "generation_completed",
                    "task_completed",
                ) and not data.get("scored"):
                    require(kind not in research_probes, "duplicate_probe")
                    research_probes[kind] = json.loads(encode(data))
            elif landscape:
                if kind in ("task_started", "prompt_submitted", "response"):
                    require(
                        data.get("restricted") is True and "context" not in data,
                        "restricted_artifact",
                    )
                require(
                    not kind.startswith("tool_")
                    and (kind != "prompt_submitted" or data.get("tools") == [])
                    and (kind != "task_completed" or data.get("tool_calls") == 0),
                    "invalid_tool_policy",
                )
            with self.lock, self.db:
                self._append(self._run(name), kind, data)
                if adapter:
                    if kind in arm_events:
                        # Keep the journal order, independent of the paired report layout.
                        adapter_events.append((kind, json.loads(encode(data))))
                elif settings.suite == "qualification" or landscape or research:
                    if kind == "task_completed" and data.get("scored") is True:
                        trials.append(tuple(data.get(k) for k in fields))
                    elif landscape and kind == "evaluation" and data.get("scored") is True:
                        grades.append(data.get("scores"))
                    elif kind in ("generation_completed", "environment_validated") or (
                        kind == "model_identity"
                        and data.get("digest") == self.config.digest
                        and data.get("tag") == settings.model
                        and data.get("context") == settings.context
                    ):
                        evidence.add(kind)

        report = error = outcomes = None
        status: Status = "failed"
        stage = "execution"
        try:
            if phase_f:
                from .phase_f import Timeline

                timeline = Timeline(settings, self.config)
            result = self.runner(self.config, settings, emit, self.stop)
            if reported_error is not None:
                raise Fault(reported_error)
            stage = "validation"
            if settings.suite == "phase_1_adapter_full":
                from .phase_1_adapter import check_full_artifact

                check_full_artifact(result)
            else:
                check_artifact(result, restricted, gate_report=adapter)
            payload = encode(result)
            require(len(payload.encode("utf-8")) <= REPORT_LIMIT, "report_limit")
            require(result["platform"] == "win32", "invalid_runtime")
            if settings.suite == "compatibility":
                good = (
                    result["exit_code"] == 0 and result["outcome"] == "OK" and result["tests"] > 0
                )
            else:
                require(result["scope"] == "live", "invalid_runtime")
                if settings.suite == "diagnostic":
                    good = result["ok"] is True
                elif timeline is not None:
                    timeline.validate(result, research_probes)
                    good = True
                elif research:
                    from .research import validate

                    validate(result, settings, self.config, research_probes, trials)
                    good = True
                elif landscape:
                    from .landscape import completed_outcomes

                    outcomes = completed_outcomes(result, settings, self.config.commit)
                    good = True
                elif adapter:
                    from .phase_1_adapter import validate as validate_adapter

                    validate_adapter(result, settings, adapter_events, self.config)
                    good = True
                else:
                    good = result["complete"] is True
                    if good:
                        from .qualification import completed_outcomes

                        outcomes = completed_outcomes(result, settings)
                if good:
                    model = result["checks"]["model"]
                    require(
                        model["digest"] == self.config.digest
                        and model["tag"] == settings.model
                        and model["context"] == settings.context
                        and model["thinking"] is adapter
                        and model["quantization"] == "Q4_K_M",
                        "invalid_model",
                    )
            if not landscape:
                # A legacy qualification may archive a partial result for inspection.
                report = payload
            if outcomes is not None:
                require(
                    {"model_identity", "environment_validated", "generation_completed"} <= evidence
                    and trials == [tuple(row[k] for k in fields) for row in result["rows"]],
                    "invalid_trace",
                )
            if landscape:
                require(
                    grades
                    == [
                        {k: v for k, v in row["scores"].items() if v is not None}
                        for row in result["rows"]
                    ],
                    "invalid_trace",
                )
                report = payload
            if good:
                status = "succeeded"
            else:
                error = result.get("error") or (
                    "incomplete_schedule"
                    if settings.suite == "qualification"
                    else "benchmark_failed"
                )
        except Exception as exc:  # noqa: BLE001 - never expose private exception text
            error = exc.code if isinstance(exc, Fault) else "worker_failed"
            if reported_error is not None:
                error = reported_error
            elif adapter and not self.stop.is_set():
                details = worker_error(exc, stage)
                error = details["error"]
                try:
                    emit("error", details)
                except Fault:
                    pass  # Preserve the terminal event even at the trace limit.
        with self.lock:
            if self.stop.is_set():
                status, report, error = "cancelled", None, None
            self._finish(self._run(name), status, error, report, outcomes)

    def cancel(self, name: str) -> Run:
        with self.lock, self.db:
            run = self._run(name)
            if run["status"] == "running":
                run["status"] = "cancelling"
                self.db.execute("UPDATE runs SET metadata=? WHERE id=?", (encode(run), name))
                self.stop.set()
            return run

    def events(self, name: str, after: int) -> Row:
        with self.lock:
            run = self._run(name)
            require(0 <= after <= run["last_seq"], "invalid_cursor")
            page: list[Event] = []
            length = 0
            for (payload,) in self.db.execute(
                "SELECT payload FROM events WHERE run=? AND seq>? ORDER BY seq LIMIT 128",
                (name, after),
            ):
                length += len(payload.encode("utf-8"))
                if length > 512 * 1024:
                    break
                page.append(json.loads(payload))
            return {"run": run, "events": page}

    def result(self, name: str) -> Row:
        with self.lock:
            run = self._run(name)
            require(run["status"] not in ACTIVE, "not_finished", 409)
            data = self.db.execute("SELECT report FROM runs WHERE id=?", (name,)).fetchone()[0]
            return {"run": run, "report": json.loads(data) if data else None}
