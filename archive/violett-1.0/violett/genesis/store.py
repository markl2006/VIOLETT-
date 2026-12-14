"""Trusted Genesis ledger. This database has no dependency on production or Learning records."""

import difflib
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


TITLE = "Find the right project note"
OBJECTIVE = "Find the current decision and cite its supporting passage in a fictional Obsidian vault."
CRITERIA = "Compare grounded top-one accuracy, false answers, temporal corrections, retrieval time and resource use on independent families."
BUDGET = {"wall_seconds": 5400, "arm_wall_seconds": 1800, "prompt_tokens": 24000, "output_tokens": 8000,
          "inference_ms": 600000, "api_cents": 0, "generations": 2, "workers": 2}
MIN_BUDGET = {"wall_seconds": 1, "arm_wall_seconds": 1, "prompt_tokens": 0, "output_tokens": 0,
              "inference_ms": 0, "api_cents": 0, "generations": 1, "workers": 1}
MAX_BUDGET = dict(BUDGET, workers=2)
ACTIVE = ("queued", "running", "paused")
FAMILIES = {
    "baseline": ("Current voice retrieval", "Rank matching notes using the current literal phrase and first matching passage."),
    "keyword": ("Keyword and heading retrieval", "Weight titles, headings and terms to recover paraphrased requests."),
    "graph": ("Links and aliases", "Follow explicit project aliases and relationships to find the current supporting record."),
    "hybrid": ("Combined retrieval", "Use lexical and structural evidence together on requests missed by either strategy."),
    "open": ("Single-agent retriever", "Let one local designer choose and revise one implementation under the same pooled budget."),
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def _load(row, columns):
    result = dict(row)
    for col in columns:
        if result.get(col) is not None:
            result[col] = json.loads(result[col])
    return result


def _event(db, message, campaign=None, variant=None):
    db.execute("INSERT INTO events(at,message,campaign_id,variant_id) VALUES(?,?,?,?)",
               (time.time(), message, campaign, variant))


def _memory(db, kind, title, body, campaign, variant=None):
    db.execute("INSERT INTO memory(at,kind,title,body,campaign_id,variant_id) VALUES(?,?,?,?,?,?)",
               (time.time(), kind, title, body, campaign, variant))


def _usage(db, campaign):
    usage = {}
    for arm in ("evolution", "control"):
        metrics = db.execute(
            """SELECT COUNT(*) AS calls_reserved, COUNT(actual_out) AS calls_metered,
            COALESCE(SUM(actual_in),0) AS prompt_tokens, COALESCE(SUM(actual_out),0) AS output_tokens,
            COALESCE(SUM(actual_ms),0) AS inference_ms,
            COALESCE(SUM(CASE WHEN actual_out IS NULL THEN reserved_in ELSE 0 END),0) AS unresolved_prompt_tokens,
            COALESCE(SUM(CASE WHEN actual_out IS NULL THEN reserved_out ELSE 0 END),0) AS unresolved_output_tokens,
            COALESCE(SUM(CASE WHEN actual_out IS NULL THEN reserved_ms ELSE 0 END),0) AS unresolved_inference_ms
            FROM calls WHERE campaign_id=? AND arm=?""", (campaign, arm)).fetchone()
        usage[arm] = dict(metrics, api_cents=0)
        usage[arm]["active_seconds"] = db.execute("""SELECT COALESCE(SUM(MAX(0,COALESCE(closed,MIN(expires,?))-opened)),0)
            FROM work_log WHERE campaign_id=? AND arm=?""", (time.time(), campaign, arm)).fetchone()[0]
    return usage


def _insert_variant(db, campaign, arm, family, parent, generation, order):
    name, hypothesis = FAMILIES[family]
    return db.execute(
        """INSERT INTO variants(campaign_id,parent_id,generation,arm,family,name,hypothesis,status,ordinal)
        VALUES(?,?,?,?,?,?,?,'queued',?)""",
        (campaign, parent, generation, arm, family, name, hypothesis, order)).lastrowid


class GenesisStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect(write=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError("This Genesis database needs a compatible supervisor.")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables and "genesis_control" not in tables:
                raise ValueError("Select a dedicated Genesis database.")
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS genesis_control(id INTEGER PRIMARY KEY CHECK(id=1),mode TEXT,updated REAL);
                INSERT OR IGNORE INTO genesis_control VALUES(1,'ready',0);
                CREATE TABLE IF NOT EXISTS campaigns(
                    id INTEGER PRIMARY KEY, title TEXT, objective TEXT, criteria TEXT, mode TEXT NOT NULL,
                    status TEXT NOT NULL, baseline TEXT NOT NULL, budget TEXT NOT NULL, seed INTEGER NOT NULL,
                    suite TEXT NOT NULL, created REAL NOT NULL, started REAL NOT NULL, finished REAL, summary TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS one_campaign ON campaigns((1))
                    WHERE status IN ('queued','running','paused');
                CREATE TABLE IF NOT EXISTS variants(
                    id INTEGER PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
                    parent_id INTEGER REFERENCES variants(id), generation INTEGER, arm TEXT, family TEXT,
                    name TEXT,hypothesis TEXT,status TEXT NOT NULL,ordinal INTEGER NOT NULL,
                    classification TEXT,reason TEXT,metrics TEXT,comparison TEXT,source_hash TEXT,
                    program TEXT,receipt TEXT,confirmation TEXT,stage TEXT,started REAL,finished REAL,
                    lease TEXT,expires REAL,attempts INTEGER NOT NULL DEFAULT 0,UNIQUE(campaign_id,ordinal));
                CREATE TABLE IF NOT EXISTS calls(
                    lease TEXT PRIMARY KEY, campaign_id INTEGER, arm TEXT, variant_id INTEGER, at REAL,
                    reserved_in INTEGER,reserved_out INTEGER,reserved_ms INTEGER,
                    actual_in INTEGER,actual_out INTEGER,actual_ms INTEGER,model TEXT);
                CREATE TABLE IF NOT EXISTS author_inputs(
                    call_id TEXT PRIMARY KEY REFERENCES calls(lease) ON DELETE CASCADE,
                    seed INTEGER NOT NULL,prompt_hash TEXT NOT NULL,schema_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS work_log(lease TEXT PRIMARY KEY,campaign_id INTEGER,arm TEXT,
                    variant_id INTEGER,opened REAL,expires REAL,closed REAL);
                CREATE TRIGGER IF NOT EXISTS close_work AFTER UPDATE OF lease ON variants
                    WHEN OLD.lease IS NOT NULL AND NEW.lease IS NULL BEGIN
                    UPDATE work_log SET closed=MIN(expires,(julianday('now') - 2440587.5)*86400.0)
                    WHERE lease=OLD.lease AND closed IS NULL; END;
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at REAL,message TEXT,campaign_id INTEGER,variant_id INTEGER);
                CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY,at REAL,kind TEXT,title TEXT,body TEXT,campaign_id INTEGER,variant_id INTEGER);
                CREATE TABLE IF NOT EXISTS releases(id INTEGER PRIMARY KEY,campaign_id INTEGER,variant_id INTEGER,stage TEXT,
                    digest TEXT,decision TEXT,at REAL);
                CREATE TABLE IF NOT EXISTS exports(campaign_id INTEGER PRIMARY KEY,memory_id INTEGER NOT NULL);
                PRAGMA user_version=1;
                COMMIT;
            """)

    def start(self, baseline, *, mode="reference", budget=None, seed=None, ancestor_id=None):
        from .evaluation import suite_manifest

        if mode not in ("reference", "qwen") or not isinstance(baseline, dict) or not baseline:
            raise ValueError("Supply a pinned baseline and select reference or qwen mode.")
        limits = {**BUDGET, **(budget or {})}
        for key, value in limits.items():
            if key not in BUDGET or type(value) is not int or not MIN_BUDGET[key] <= value <= MAX_BUDGET[key]:
                raise ValueError("Unsupported campaign budget: " + key)
        seed = secrets.randbelow(2**30) if seed is None else seed
        if type(seed) is not int or not 0 <= seed < 2**31:
            raise ValueError("Invalid campaign seed.")
        suite = suite_manifest(seed=seed)
        if "files" in baseline and baseline["files"].get("retrieval.py") != suite["source_hashes"]["retrieval.py"]:
            raise ValueError("The reviewed retriever and the frozen evaluator disagree on the source fingerprint.")
        now = time.time()
        with self.connect(write=True) as db:
            if db.execute("SELECT mode FROM genesis_control").fetchone()[0] == "emergency":
                raise ValueError("Rearm Genesis before starting a campaign.")
            if db.execute("SELECT 1 FROM campaigns WHERE status IN ('queued','running','paused')").fetchone():
                raise ValueError("A campaign is already open.")
            cid = db.execute(
                """INSERT INTO campaigns(title,objective,criteria,mode,status,baseline,budget,seed,suite,created,started)
                VALUES(?,?,?,?,'running',?,?,?,?,?,?)""",
                (TITLE, OBJECTIVE, CRITERIA, mode, encode(baseline), encode(limits), seed, encode(suite), now, now)).lastrowid
            base = _insert_variant(db, cid, "baseline", "baseline", None, 0, 0)
            parents = {"keyword": base, "graph": base}
            if ancestor_id is not None:
                old = db.execute("""SELECT v.*,c.baseline AS old_baseline FROM variants v JOIN campaigns c
                    ON c.id=v.campaign_id WHERE v.id=? AND v.status='completed' AND v.arm='evolution'""", (ancestor_id,)).fetchone()
                if (mode != "qwen" or not old or old["family"] not in parents or
                        json.loads(old["old_baseline"]).get("source_commit") != baseline.get("source_commit") or
                        not baseline.get("source_commit")):
                    raise ValueError("Select a measured lexical or graph ancestor from the same pinned source.")
                parents[old["family"]] = old["id"]
            _insert_variant(db, cid, "evolution", "keyword", parents["keyword"], 1, 1)
            _insert_variant(db, cid, "evolution", "graph", parents["graph"], 1, 2)
            if mode == "qwen":
                _insert_variant(db, cid, "control", "open", base, 1, 3)
            db.execute("UPDATE genesis_control SET mode='running',updated=? WHERE id=1", (now,))
            _event(db, "Started a bounded synthetic retrieval campaign.", cid)
            _memory(db, "objective", TITLE, OBJECTIVE, cid)
            return self._campaign(db, db.execute("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone())

    def _close(self, db, campaign, status, reason):
        now = time.time()
        db.execute("UPDATE campaigns SET status=?,finished=?,summary=? WHERE id=?", (status, now, reason, campaign))
        db.execute("""UPDATE variants SET status='cancelled',reason=?,finished=?,lease=NULL,expires=NULL
                      WHERE campaign_id=? AND status IN ('queued','working')""", (reason, now, campaign))
        db.execute("UPDATE genesis_control SET mode='ready',updated=? WHERE id=1", (now,))
        _event(db, reason, campaign)
        _memory(db, "campaign result", TITLE, reason, campaign)

    def control(self, action):
        now = time.time()
        with self.connect(write=True) as db:
            mode = db.execute("SELECT mode FROM genesis_control").fetchone()[0]
            row = db.execute("SELECT id,status FROM campaigns WHERE status IN ('queued','running','paused')").fetchone()
            cid = row["id"] if row else None
            if action == "emergency_stop":
                if row:
                    self._close(db, cid, "cancelled", "Emergency stop terminated this campaign.")
                new_mode = "emergency"
            elif action == "rearm" and mode == "emergency":
                new_mode = "ready"
            elif action == "stop" and row:
                self._close(db, cid, "cancelled", "Stopped by the operator.")
                new_mode = "stopped"
            elif action == "pause" and row and mode == "running":
                new_mode = "paused"
                db.execute("UPDATE campaigns SET status='paused' WHERE id=?", (cid,))
                db.execute("""UPDATE variants SET status='queued',lease=NULL,expires=NULL,stage='Paused'
                            WHERE campaign_id=? AND status='working'""", (cid,))
            elif action == "resume" and row and mode == "paused":
                new_mode = "running"
                db.execute("UPDATE campaigns SET status='running' WHERE id=?", (cid,))
            else:
                raise ValueError("This control is unavailable in the current state.")
            db.execute("UPDATE genesis_control SET mode=?,updated=? WHERE id=1", (new_mode, now))
            _event(db, "Operator control: " + action.replace("_", " "), cid)
            return {"mode": new_mode, "updated": now}

    @staticmethod
    def _campaign(db, row):
        info = _load(row, ("baseline", "budget", "suite"))
        info["usage"] = _usage(db, row["id"])
        return info

    def snapshot(self):
        with self.connect() as db:
            campaigns = [self._campaign(db, r) for r in db.execute("SELECT * FROM campaigns ORDER BY id DESC LIMIT 30")]
            variants = [_load(r, ("metrics", "comparison")) for r in db.execute("""
                SELECT id,campaign_id,parent_id,generation,arm,family,name,hypothesis,status,classification,reason,
                    metrics,comparison,source_hash,stage,started,finished
                FROM variants WHERE campaign_id IN (SELECT id FROM campaigns ORDER BY id DESC LIMIT 30) ORDER BY id""")]
            workers = [dict(r, elapsed_seconds=max(0, time.time()-r["started"])) for r in db.execute("""
                SELECT v.id AS variant_id,v.campaign_id,v.name,v.stage,w.opened AS started
                FROM variants v JOIN work_log w ON w.lease=v.lease WHERE v.status='working'""")]
            totals = dict(db.execute("""SELECT (SELECT COUNT(*) FROM campaigns) AS campaigns,
                (SELECT COUNT(*) FROM variants) AS variants,
                (SELECT COUNT(*) FROM variants WHERE status='completed') AS completed,
                (SELECT COUNT(*) FROM releases WHERE stage='validated') AS discoveries,
                (SELECT COUNT(*) FROM releases WHERE stage='deployed') AS releases""").fetchone())
            return {"control": dict(db.execute("SELECT mode,updated FROM genesis_control").fetchone()),
                    "campaigns": campaigns, "variants": variants, "workers": workers, "totals": totals,
                    "events": [dict(r) for r in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 32")],
                    "releases": [dict(r) for r in db.execute("SELECT * FROM releases ORDER BY id DESC LIMIT 50")]}

    def variant_detail(self, variant_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM variants WHERE id=?", (variant_id,)).fetchone()
            if row is None:
                return None
            record = _load(row, ("program", "metrics", "comparison", "receipt", "confirmation"))
            record.pop("lease")
            record.pop("expires")
            parent = db.execute("SELECT program FROM variants WHERE id=?", (row["parent_id"],)).fetchone()
            before = json.loads(parent[0]) if parent and parent[0] else {}
            record["diff"] = ""
            if record["program"] and parent:
                old, new = (json.dumps(p, sort_keys=True, indent=2).splitlines() for p in (before, record["program"]))
                record["diff"] = "\n".join(difflib.unified_diff(old, new, "parent/retrieval.json", "variant/retrieval.json", lineterm=""))
            record["events"] = [dict(r) for r in db.execute("SELECT * FROM events WHERE variant_id=? ORDER BY id", (variant_id,))]
            record["authoring"] = [dict(r) for r in db.execute("""
                SELECT i.seed,i.prompt_hash,i.schema_hash,c.at,c.model,c.reserved_in AS prompt_cap,
                    c.reserved_out AS output_cap,c.reserved_ms AS time_cap_ms,c.actual_in AS prompt_tokens,
                    c.actual_out AS output_tokens,c.actual_ms AS inference_ms
                FROM calls c LEFT JOIN author_inputs i ON i.call_id=c.lease
                WHERE c.variant_id=? ORDER BY c.at,c.lease""", (variant_id,))]
            return record

    def search(self, query="", limit=50):
        if len(query) > 240 or not 1 <= limit <= 200:
            raise ValueError("Invalid memory query.")
        with self.connect() as db:
            return [dict(r) for r in db.execute("""SELECT * FROM memory WHERE instr(lower(title||' '||body),lower(?))>0
                                                   ORDER BY id DESC LIMIT ?""", (query, limit))]

    def record_verification(self, campaign_id, title, measurements):
        if not isinstance(title, str) or not re.fullmatch(r"[\w .()/-]{1,100}", title):
            raise ValueError("Use a short verification label.")
        if type(measurements) is not dict or not 1 <= len(measurements) <= 24:
            raise ValueError("Provide measured values.")
        for name, value in measurements.items():
            if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z][\w-]{0,60}", name) or
                    value is not None and (type(value) not in (int, float, bool) or not math.isfinite(value))):
                raise ValueError("Verification values must be numeric, boolean, or unavailable.")
        with self.connect(write=True) as db:
            if not db.execute("SELECT 1 FROM campaigns WHERE id=?", (campaign_id,)).fetchone():
                raise ValueError("Unknown campaign.")
            _memory(db, "verification", title, encode(measurements), campaign_id)

    def export_report(self, campaign_id):
        """Render committed measurements in the private development directory. Safe to retry."""
        with self.connect() as db:
            c = db.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
            if not c or c["status"] in ACTIVE:
                raise ValueError("A closed campaign is required to export a report.")
            rows = db.execute("SELECT id,name,arm,generation,source_hash,classification,reason,confirmation FROM variants WHERE campaign_id=? ORDER BY id",
                              (campaign_id,)).fetchall()
            usage = _usage(db, campaign_id)
            checks = db.execute("SELECT title,body FROM memory WHERE kind='verification' AND campaign_id=? ORDER BY id",
                                (campaign_id,)).fetchall()
            revision = db.execute("SELECT MAX(id) FROM memory WHERE campaign_id=?", (campaign_id,)).fetchone()[0] or 0
        lines = [f"# Genesis research campaign {campaign_id}", "", "## Objective", "", c["objective"],
                 "", "## Result", "", c["summary"], "", "## Implementations", ""]
        for row in rows:
            lines.append(f"- **{row['name']}** · {row['arm']}, generation {row['generation']} · "
                         f"{row['classification'] or 'unclassified'}. {row['reason'] or ''} "
                         f"Source digest `{row['source_hash'] or 'unavailable'}`.")
        lines.extend(["", "## Independent confirmation", ""])
        for row in rows:
            frozen = json.loads(row["confirmation"] or "{}")
            if "confirmation" not in frozen:
                continue
            panel = frozen["confirmation"]
            counts, metrics = panel["counts"], panel["metrics"]
            lines.extend([f"### {row['name']} (variant {row['id']})", "",
                          f"Grounded citations: {counts['grounded']}/{counts['answerable']}. "
                          f"False answers on missing evidence: {counts['false_answers']}/{counts['unanswerable']}. "
                          f"Retrieval p95: {metrics['p95_ms']:.2f} ms.", ""])
            lines.append("Correct cases by type: " + ", ".join(f"{kind} {val['correct']}/{val['total']}"
                         for kind, val in sorted(panel["by_kind"].items())) + ".")
            if paired := frozen.get("confirmation_comparison"):
                lines.extend(["", paired["message"], ""])
                misses = [k.replace("_", " ") for k, good in paired["gates"].items() if not good]
                lines.append("Unmet research thresholds: "+", ".join(misses)+"." if misses else "All synthetic comparison gates passed.")
        lines.extend(["", "## Reproduction", "", f"Fixture seed {c['seed']}. Evaluator digest "
                      f"`{json.loads(c['suite'])['suite_hash']}`.", "", "## Local inference", ""])
        for arm, data in usage.items():
            lines.append(f"- {arm}: {data['calls_metered']} metered calls, {data['prompt_tokens']} prompt tokens, "
                         f"{data['output_tokens']} generated tokens and {data['inference_ms']} ms of inference. "
                         f"{data['calls_reserved']-data['calls_metered']} unresolved reservations.")
        if checks:
            lines.extend(["", "## Deployment and verification measurements", ""])
            lines.extend(f"- {r['title']} · `{r['body']}`" for r in checks)
        location = self.path.parent / "development" / "Experiments"
        location.mkdir(parents=True, exist_ok=True)
        path = location / f"campaign-{campaign_id}.md"
        with tempfile.NamedTemporaryFile(mode="w", dir=location, encoding="utf-8", delete=False) as out:
            out.write("\n".join(lines) + "\n")
        try:
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)
        with self.connect(write=True) as db:
            db.execute("INSERT INTO exports VALUES(?,?) ON CONFLICT(campaign_id) DO UPDATE SET memory_id=excluded.memory_id",
                       (campaign_id, revision))
        return path

    def flush_report(self):
        with self.connect() as db:
            pending = db.execute("""SELECT c.id FROM campaigns c LEFT JOIN exports e ON e.campaign_id=c.id
                 WHERE c.status IN ('cancelled','completed','failed') AND
                 COALESCE(e.memory_id,-1)<COALESCE((SELECT MAX(id) FROM memory m WHERE m.campaign_id=c.id),0)
                 ORDER BY c.id LIMIT 1""").fetchone()
        if pending:
            self.export_report(pending[0])
