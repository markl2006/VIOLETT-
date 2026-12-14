"""Persistent settings, population, and audit trail for Violett's local lab."""

import json
import math
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from violett.paths import STATE_DIR
from violett.discovery_store import DISCOVERY_SCHEMA, DiscoveryStore, discovery_objective, initialize_campaigns
from violett.tournament_store import TOURNAMENT_SCHEMA, TournamentStore, initialize_tournaments, record_version
from violett.lab_benchmarks import BENCHMARK_VERSION
from violett.lab_objective import RECENT_WORK_SECONDS, summarize_objective

LAB_DB = STATE_DIR / "sandbox" / "evolution.sqlite3"
PACES = {"balanced": {"batch_size": 1, "rest": 120}, "fast": {"batch_size": 3, "rest": 0}}

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0,
    recipe TEXT NOT NULL DEFAULT '[]',
    previous_recipe TEXT,
    generation INTEGER NOT NULL DEFAULT 0,
    owner TEXT,
    lease REAL NOT NULL DEFAULT 0,
    next_at REAL NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT 'Paused',
    tokens INTEGER NOT NULL DEFAULT 0,
    compute_ms INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO lab (id) VALUES (1);
CREATE TABLE IF NOT EXISTS lab_activity (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    pace TEXT NOT NULL DEFAULT 'balanced',
    clones TEXT NOT NULL DEFAULT '[]'
);
INSERT OR IGNORE INTO lab_activity (id) VALUES (1);
CREATE TABLE IF NOT EXISTS lab_inference_slot (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    owner TEXT NOT NULL,
    revision INTEGER NOT NULL,
    activity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    time TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_kind_time ON events(kind, time);
CREATE TABLE IF NOT EXISTS feature_compute (
    id INTEGER PRIMARY KEY CHECK(id=1),
    calls INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    compute_ms INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO feature_compute(id) VALUES(1);
CREATE TABLE IF NOT EXISTS population (
    id TEXT PRIMARY KEY,
    record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tried (
    signature TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS learning_jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    created TEXT NOT NULL,
    status TEXT NOT NULL,
    input TEXT NOT NULL,
    result TEXT
);
CREATE INDEX IF NOT EXISTS learning_jobs_status ON learning_jobs(status);
CREATE TABLE IF NOT EXISTS learning_progress (
    job_id TEXT PRIMARY KEY,
    done INTEGER NOT NULL,
    total INTEGER NOT NULL
);
"""


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ReviewError(ValueError):
    """The requested lab review is no longer applicable."""


class LabStore(DiscoveryStore, TournamentStore):
    def __init__(self, path):
        self.path = path

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            # Two hubs converting an older database can each hold a read lock.
            # SQLite returns BUSY immediately when both try to upgrade it to WAL.
            deadline = time.monotonic() + 3
            while True:
                try:
                    conn.execute("PRAGMA journal_mode=WAL").fetchone()
                    break
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            conn.executescript(SCHEMA)
            conn.executescript(DISCOVERY_SCHEMA)
            conn.executescript(TOURNAMENT_SCHEMA)
            initialize_tournaments(conn)
            initialize_campaigns(conn)
            from violett.feature_lab import initialize_feature_lab
            initialize_feature_lab(conn)
            conn.execute(
                "UPDATE lab SET phase='Ready to develop a feature',next_at=0 WHERE enabled=1 AND owner IS NULL "
                "AND phase IN ('All planned tests complete','Waiting for new experiment evidence',"
                "'All available challengers tested on the project handoff','Ready for project handoff trials')"
            )

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=3, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def record(conn, kind, message, data=None):
        conn.execute(
            "INSERT INTO events (time, kind, message, data) VALUES (?, ?, ?, ?)",
            (utc_now(), kind, message, json.dumps(data or {}, ensure_ascii=False)),
        )

    def event(self, kind, message, data=None):
        with self.connect() as conn:
            self.record(conn, kind, message, data)
            if kind == "inference":
                conn.execute(
                    "UPDATE lab SET tokens=tokens+?, compute_ms=compute_ms+? WHERE id=1",
                    (data["tokens"], data["duration_ms"]),
                )
                if data.get("feature_variant_id") is not None:
                    conn.execute(
                        "UPDATE feature_compute SET calls=calls+1,tokens=tokens+?,compute_ms=compute_ms+? WHERE id=1",
                        (data["tokens"], data["duration_ms"]),
                    )

    def feature_status(self):
        from violett.feature_lab import feature_lab_snapshot

        with self.connect() as conn:
            conn.execute("BEGIN")
            spec = self._settings(conn)
            slot = conn.execute("SELECT activity FROM lab_inference_slot WHERE owner=? AND revision=?",
                                (spec["owner"], spec["revision"])).fetchone()
            since = (datetime.now(timezone.utc) - timedelta(seconds=RECENT_WORK_SECONDS)).isoformat(timespec="seconds")
            recent = dict(conn.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(json_extract(data,'$.tokens')),0) AS tokens,"
                " COALESCE(SUM(json_extract(data,'$.duration_ms')),0) AS compute_ms FROM events"
                " WHERE kind='inference' AND time>=? AND json_extract(data,'$.feature_variant_id') IS NOT NULL", (since,),
            ).fetchone())
            totals = dict(conn.execute("SELECT calls,tokens,compute_ms FROM feature_compute WHERE id=1").fetchone())
            return {
                **totals, "feature_lab": feature_lab_snapshot(conn),
                "enabled": bool(spec["enabled"]), "phase": spec["phase"] if spec["enabled"] else "Paused",
                "busy": bool(spec["owner"]), "pace": spec["pace"], "revision": spec["revision"],
                "inference": json.loads(slot[0]) if slot else None,
                "retry_in": max(0, math.ceil(spec["next_at"] - time.time())) if spec["enabled"] and not spec["owner"] else None,
                "recent_work": {**recent, "window_seconds": RECENT_WORK_SECONDS},
            }

    def settings(self):
        with self.connect() as conn:
            return self._settings(conn)

    @staticmethod
    def _settings(conn):
        settings = dict(conn.execute(
            "SELECT lab.*, lab_activity.pace, lab_activity.clones FROM lab JOIN lab_activity USING (id) WHERE id=1"
        ).fetchone())
        settings["recipe"] = json.loads(settings["recipe"])
        if settings["lease"] <= time.time() and settings["owner"]:
            settings["phase"] = "Waiting for worker" if settings["enabled"] else "Paused"
            settings["owner"] = None
        settings["clones"] = json.loads(settings["clones"]) if settings["owner"] else []
        return settings

    def enable(self, enabled):
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE lab SET enabled=?, next_at=0 WHERE id=1 AND enabled!=?", (enabled, enabled)
            ).rowcount
            if changed:
                self.record(conn, "control", "Continuous experiments enabled." if enabled else "Continuous experiments paused.")

    def set_pace(self, pace):
        config = PACES[pace]
        with self.connect() as conn:
            changed = conn.execute("UPDATE lab_activity SET pace=? WHERE id=1 AND pace!=?", (pace, pace)).rowcount
            if changed:
                conn.execute(
                    "UPDATE lab SET next_at=? WHERE id=1 AND owner IS NULL AND next_at>? "
                    "AND phase IN ('Between rounds', 'Between batches')",
                    (time.time() + config["rest"], time.time()),
                )
                self.record(conn, "control", f"Exploration pace set to {pace.title()}.", config)

    def claim(self, owner):
        now = time.time()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = self._settings(conn)
            if not current["enabled"] or current["next_at"] > now or current["owner"]:
                return False
            conn.execute("UPDATE lab SET owner=?, lease=?, phase='Checking available compute' WHERE id=1", (owner, now + 300))
            conn.execute("UPDATE lab_activity SET clones='[]' WHERE id=1")
            conn.execute("UPDATE learning_jobs SET status='queued' WHERE status='studying'")
            return True

    def phase(self, owner, phase, revision):
        with self.connect() as conn:
            return bool(conn.execute(
                "UPDATE lab SET phase=?, lease=? WHERE id=1 AND owner=? AND enabled=1 AND revision=?",
                (phase, time.time() + 300, owner, revision),
            ).rowcount)

    @contextmanager
    def inference_slot(self, owner, revision, activity):
        # Only time inside the model call occupies the single slot. Do not hold
        # a database transaction while the GPU is running.
        with self.connect() as conn:
            entered = conn.execute(
                "INSERT OR REPLACE INTO lab_inference_slot "
                "SELECT 1,owner,revision,? FROM lab "
                "WHERE id=1 AND owner=? AND revision=? AND enabled=1 AND lease>?",
                (json.dumps(activity), owner, revision, time.time()),
            ).rowcount
        try:
            yield bool(entered)
        finally:
            if entered:
                with self.connect() as conn:
                    conn.execute("DELETE FROM lab_inference_slot WHERE owner=? AND revision=?", (owner, revision))

    def publish_clones(self, owner, clones):
        with self.connect() as conn:
            conn.execute(
                "UPDATE lab_activity SET clones=? WHERE id=1 AND EXISTS(SELECT 1 FROM lab WHERE id=1 AND owner=?)",
                (json.dumps(clones), owner),
            )

    def release(self, owner, phase, delay):
        with self.connect() as conn:
            released = conn.execute(
                "UPDATE lab SET owner=NULL, lease=0, phase=?, next_at=? WHERE id=1 AND owner=?",
                (phase, time.time() + delay, owner),
            ).rowcount
            if released:
                if phase in ("All planned tests complete", "Waiting for new experiment evidence",
                             "All available challengers tested on the project handoff"):
                    conn.execute("UPDATE lab SET next_at=0 WHERE id=1 AND EXISTS (SELECT 1 FROM learning_jobs WHERE status='queued')")
                unfinished = json.loads(conn.execute("SELECT clones FROM lab_activity WHERE id=1").fetchone()[0])
                if unfinished:
                    self.record(conn, "deferred", "Released unfinished clones from the interrupted batch.", {"clones": unfinished})
                conn.execute("UPDATE lab_activity SET clones='[]' WHERE id=1")

    def begin_round(self, owner):
        with self.connect() as conn:
            conn.execute("UPDATE lab SET generation=generation+1 WHERE id=1 AND owner=?", (owner,))
            current = self._settings(conn)
            self.record(conn, "round", f"Started round {current['generation']}.", {
                "round": current["generation"], "revision": current["revision"], "recipe": current["recipe"],
            })
            return current

    def tried(self, prefix):
        with self.connect() as conn:
            return {
                row[0][len(prefix):] for row in conn.execute(
                    "SELECT signature FROM tried WHERE signature LIKE ?", (prefix + "%",)
                )
            }

    def population(self, revision):
        with self.connect() as conn:
            return self._population(conn, revision)

    @staticmethod
    def _population(conn, revision):
        records = [json.loads(row[0]) for row in conn.execute("SELECT record FROM population")]
        return sorted(
            (item for item in records if item["revision"] == revision and item.get("benchmark") == BENCHMARK_VERSION),
            key=lambda item: (
                -item["confirmed_gain"], -item["heldout_gain"], -item["trial_gain"], item["median_ms"], item["id"],
            ),
        )

    def finish_candidate(self, signature, candidate, owner=None):
        with self.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO tried (signature) VALUES (?)", (signature,))
            self.record(conn, "evaluation", candidate["name"] + " evaluated.", candidate)
            settings = self._settings(conn)
            if owner and settings["owner"] == owner:
                remaining = [clone for clone in settings["clones"] if clone["id"] != candidate["id"]]
                conn.execute("UPDATE lab_activity SET clones=? WHERE id=1", (json.dumps(remaining),))
            if not candidate["survives"] or settings["revision"] != candidate["revision"]:
                self.record(conn, "pruned", f"Removed {candidate['name']} from the breeding pool.", {"id": candidate["id"]})
                return
            conn.execute("INSERT INTO population (id, record) VALUES (?, ?)", (candidate["id"], json.dumps(candidate)))
            for excess in self._population(conn, candidate["revision"])[3:]:
                conn.execute("DELETE FROM population WHERE id=?", (excess["id"],))
                self.record(conn, "pruned", f"Removed {excess['name']} from the breeding pool.", {"id": excess["id"]})

    def finish_verification(self, candidate, result):
        with self.connect() as conn:
            self.record(conn, "verification", f"Retested {candidate['name']} with a fresh seed.", result)
            row = conn.execute("SELECT record FROM population WHERE id=?", (candidate["id"],)).fetchone()
            if not row:
                return
            current = json.loads(row[0])
            current.setdefault("verification_runs", []).append(result)
            conn.execute("UPDATE population SET record=? WHERE id=?", (json.dumps(current), candidate["id"]))

    def enqueue_learning(self, kind, data, job_id=None, *, wake=True):
        job_id = job_id or uuid4().hex
        with self.connect() as conn:
            added = conn.execute(
                "INSERT OR IGNORE INTO learning_jobs VALUES (?, ?, ?, 'queued', ?, NULL)",
                (job_id, kind, utc_now(), json.dumps(data, ensure_ascii=False)),
            ).rowcount
            if added and wake:
                conn.execute(
                    "UPDATE lab SET next_at=0 WHERE id=1 AND owner IS NULL "
                    "AND phase IN ('All planned tests complete', 'Waiting for new experiment evidence', 'Between batches', "
                    "'Between rounds', 'All available challengers tested on the project handoff')"
                )
            if added:
                message = "Saved a reply flag for Learning." if kind == "feedback" else f"Queued {kind} work."
                self.record(conn, "learning", message, {"job_id": job_id})
        return job_id

    @staticmethod
    def _learning_record(row):
        return {**dict(row), "input": json.loads(row["input"]), "result": json.loads(row["result"] or "null")}

    def learning_jobs(self):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM learning_jobs ORDER BY status IN ('queued', 'studying', 'review') DESC, rowid DESC LIMIT 30"
            ).fetchall()
        return [self._learning_record(row) for row in rows]

    def latest_practice_result(self, revision):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT result FROM learning_jobs WHERE kind='practice' AND status='complete' "
                "AND json_extract(result, '$.revision')=? ORDER BY rowid DESC LIMIT 1", (revision,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def recent_feedback_reasons(self):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT rowid AS sequence, json_extract(input, '$.note') AS note FROM learning_jobs WHERE kind='feedback' "
                "ORDER BY rowid DESC LIMIT 40"
            ) if row["note"]]

    def update_learning_progress(self, job_id, done, total):
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO learning_progress (job_id, done, total) VALUES (?, ?, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET done=excluded.done, total=excluded.total",
                (job_id, done, total),
            )

    def take_learning(self):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM learning_jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if row:
                conn.execute("UPDATE learning_jobs SET status='studying' WHERE id=?", (row["id"],))
                self.record(conn, "learning", f"Started {row['kind']} work.", {"job_id": row["id"]})
                return self._learning_record(row)

    def finish_learning(self, job, status, result=None):
        with self.connect() as conn:
            conn.execute(
                "UPDATE learning_jobs SET status=?, result=? WHERE id=?",
                (status, json.dumps(result, ensure_ascii=False), job["id"]),
            )
            self.record(conn, "learning", f"Learning item {status}.", {"job_id": job["id"], "kind": job["kind"]})

    def review_learning(self, job_id, approve, persist):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM learning_jobs WHERE id=? AND status='review'", (job_id,)).fetchone()
            if not row:
                raise ReviewError("This study result is no longer awaiting review.")
            job = self._learning_record(row)
            if approve:
                persist(job["result"])
            status = "saved" if approve else "dismissed"
            conn.execute("UPDATE learning_jobs SET status=? WHERE id=?", (status, job_id))
            self.record(conn, "learning", f"Learning item {status}.", {"job_id": job_id})

    def review(self, action, candidate_id=None):
        if action not in {"approve", "reject", "rollback"}:
            raise ReviewError("Unknown review decision.")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            spec = self._settings(conn)
            if action == "rollback":
                if spec["previous_recipe"] is None:
                    raise ReviewError("There is no previous reply policy to restore.")
                recipe = json.loads(spec["previous_recipe"])
                name = "Previous reply policy restored."
            elif isinstance(candidate_id, str) and candidate_id.startswith("discovery-"):
                candidate = self._review_discovery(conn, action, candidate_id.removeprefix("discovery-"), spec)
                if action == "reject":
                    return
                recipe = candidate["recipe"]
                name = f"Applied {candidate['name']} from discovery to local conversation."
            else:
                row = conn.execute("SELECT record FROM population WHERE id=?", (candidate_id,)).fetchone()
                candidate = json.loads(row[0]) if row else None
                if not candidate or candidate["revision"] != spec["revision"] or (
                    candidate.get("benchmark") != BENCHMARK_VERSION or not candidate["proposal"]
                ):
                    raise ReviewError("This proposal is no longer available for review.")
                if action == "reject":
                    conn.execute("DELETE FROM population WHERE id=?", (candidate_id,))
                    self.record(conn, "review", f"Rejected {candidate['name']}.", candidate)
                    return
                recipe = candidate["recipe"]
                name = f"Approved {candidate['name']} for local conversation."

            self._apply_version(conn, spec, recipe, "rollback" if action == "rollback" else "manual", name, name,
                                candidate_id=candidate_id)

    def _apply_version(self, conn, spec, recipe, kind, name, reason, *, run_id=None, candidate_id=None, evidence=None):
        conn.execute(
            "UPDATE lab SET revision=revision+1, recipe=?, previous_recipe=?, next_at=0 WHERE id=1",
            (json.dumps(recipe), json.dumps(spec["recipe"])),
        )
        record_version(conn, spec, recipe, kind, name, reason, run_id=run_id, candidate_id=candidate_id, evidence=evidence)
        self.record(conn, "review", name, {"kind": kind, "candidate_id": candidate_id, "run_id": run_id,
                                         "revision": spec["revision"] + 1, "from": spec["recipe"], "to": recipe})
        conn.execute(
            "UPDATE discovery_cycles SET retained=0, checkpoint=NULL, "
            "status=CASE WHEN status IN ('testing','proposal','kept') THEN 'superseded' ELSE status END "
            "WHERE revision=? AND (retained=1 OR status IN ('testing','proposal','kept'))", (spec["revision"],),
        )
        conn.execute("UPDATE discovery_campaigns SET status='superseded',updated=? WHERE revision=? AND status='active'",
                     (utc_now(), spec["revision"]))
        retired = [row[0] for row in conn.execute("SELECT id FROM population")]
        conn.execute("DELETE FROM population")
        if retired:
            self.record(conn, "pruned", "Cleared the breeding pool after changing the baseline.", {"ids": retired})

    def snapshot(self, after=None):
        with self.connect() as conn:
            conn.execute("BEGIN")
            spec = self._settings(conn)
            slot = conn.execute("SELECT activity FROM lab_inference_slot WHERE owner=? AND revision=?",
                                (spec["owner"], spec["revision"])).fetchone()
            population = self._population(conn, spec["revision"])
            if after is None:
                rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 24").fetchall()
            else:
                rows = conn.execute("SELECT * FROM events WHERE id>? ORDER BY id LIMIT 100", (after,)).fetchall()
            events = [{**dict(row), "data": json.loads(row["data"])} for row in rows]
            discovery = self._discovery_snapshot(conn, spec)
            tournament = self._tournament_snapshot(conn, spec["revision"])
            objective = self._objective(conn, spec, population, discovery)
            since = (datetime.now(timezone.utc) - timedelta(seconds=RECENT_WORK_SECONDS)).isoformat(timespec="seconds")
            recent_work = dict(conn.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(json_extract(data, '$.tokens')), 0) AS tokens, "
                "COALESCE(SUM(json_extract(data, '$.duration_ms')), 0) AS compute_ms "
                "FROM events WHERE kind='inference' AND time>=?", (since,),
            ).fetchone())
            recent_work["window_seconds"] = RECENT_WORK_SECONDS
        return {
            "enabled": bool(spec["enabled"]),
            "phase": spec["phase"] if spec["enabled"] else "Paused",
            "busy": bool(spec["owner"]),
            "inference": json.loads(slot[0]) if slot else None,
            "retry_in": max(0, math.ceil(spec["next_at"] - time.time())) if spec["enabled"] and not spec["owner"] else None,
            "pace": spec["pace"],
            "paces": PACES,
            "clones": [clone for clone in spec["clones"] if clone["revision"] == spec["revision"]],
            "generation": spec["generation"],
            "recipe": spec["recipe"],
            "revision": spec["revision"],
            "can_rollback": spec["previous_recipe"] is not None,
            "tokens": spec["tokens"],
            "compute_ms": spec["compute_ms"],
            "population": population,
            "proposals": [item for item in population if item["proposal"]],
            "objective": objective,
            "discovery": discovery,
            "tournament": tournament,
            "recent_work": recent_work,
            "events": events,
        }

    def _objective(self, conn, spec, population, discovery):
        revision = spec["revision"]
        pattern = f"{revision}:{BENCHMARK_VERSION}:*"
        last = conn.execute(
            "SELECT signature FROM tried WHERE signature GLOB ? ORDER BY rowid DESC LIMIT 1", (pattern,),
        ).fetchone()
        tested = conn.execute(
            "SELECT COUNT(*) FROM tried WHERE signature GLOB ?", (last[0].rsplit(":", 1)[0] + ":*",),
        ).fetchone()[0] if last else 0
        job = conn.execute(
            "SELECT j.*, p.done, p.total FROM learning_jobs j LEFT JOIN learning_progress p ON p.job_id=j.id "
            "WHERE j.status IN ('studying','queued') OR (j.kind='confidence_followup' AND j.status='complete' "
            "AND json_extract(j.result, '$.revision')=?) "
            "ORDER BY CASE j.status WHEN 'studying' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
            "CASE WHEN j.status='complete' THEN -j.rowid ELSE j.rowid END LIMIT 1",
            (revision,),
        ).fetchone()
        reviews = conn.execute("SELECT COUNT(*) FROM learning_jobs WHERE status='review'").fetchone()[0]
        other = summarize_objective(spec, population, tested, self._learning_record(job) if job else None, reviews)
        if job and job["status"] in ("queued", "studying") and not spec["phase"].startswith("Discovery"):
            return other
        return discovery_objective(discovery, spec, other)

    def journal(self):
        with self.connect() as conn:
            for row in conn.execute("SELECT * FROM events ORDER BY id"):
                yield json.dumps({**dict(row), "data": json.loads(row["data"])}, ensure_ascii=False) + "\n"


def active_recipe():
    return LabStore(LAB_DB).settings()["recipe"] if LAB_DB.is_file() else []
