"""Machine-local working copies, checkpoints and comparison receipts for feature development."""

import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from violett import feature_exoskeleton as exo


_ACTIVE = ("designing", "building", "testing")
_FIELDS = ("id", "name", "idea", "objective", "status", "phase", "done", "total", "summary", "outcome",
           "base_revision", "created", "updated", "base_passed", "variant_passed", "wins", "losses",
           "heldout_wins", "control_losses")


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _artifact_path(variant_id):
    return "feature-experiments/variant-" + str(int(variant_id))


def initialize_feature_lab(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS feature_variants (
            id INTEGER PRIMARY KEY, created TEXT NOT NULL, updated TEXT NOT NULL, status TEXT NOT NULL,
            phase TEXT NOT NULL, name TEXT NOT NULL, idea TEXT NOT NULL DEFAULT '', objective TEXT,
            base_revision INTEGER NOT NULL, recipe TEXT NOT NULL, inventory TEXT NOT NULL, engine TEXT NOT NULL,
            base_source TEXT NOT NULL, base_model TEXT NOT NULL, seed INTEGER NOT NULL,
            source TEXT, fingerprint TEXT, behavior TEXT, outcome TEXT, summary TEXT NOT NULL DEFAULT '',
            total INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0,
            base_passed INTEGER NOT NULL DEFAULT 0, variant_passed INTEGER NOT NULL DEFAULT 0,
            wins INTEGER NOT NULL DEFAULT 0, losses INTEGER NOT NULL DEFAULT 0,
            heldout_wins INTEGER NOT NULL DEFAULT 0, control_losses INTEGER NOT NULL DEFAULT 0);
        CREATE UNIQUE INDEX IF NOT EXISTS feature_one_active ON feature_variants((1))
            WHERE status IN ('designing','building','testing');
        CREATE INDEX IF NOT EXISTS feature_signature ON feature_variants(engine,base_revision,objective,behavior);
        CREATE TABLE IF NOT EXISTS feature_attempts (
            id INTEGER PRIMARY KEY, variant_id INTEGER NOT NULL, stage TEXT NOT NULL, error TEXT NOT NULL,
            reply TEXT NOT NULL, model TEXT NOT NULL, tokens INTEGER NOT NULL, duration_ms INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS feature_attempt_variant ON feature_attempts(variant_id,id);
        CREATE TABLE IF NOT EXISTS feature_cases (
            variant_id INTEGER NOT NULL, idx INTEGER NOT NULL, data TEXT NOT NULL,
            base_preparation TEXT, variant_preparation TEXT, base_answer TEXT, variant_answer TEXT,
            PRIMARY KEY(variant_id,idx));
    """)


def _brief(row):
    record = {**{k: row[k] for k in _FIELDS}, "artifact_path": _artifact_path(row["id"])}
    name = record["name"]
    if name == record["objective"] and name in exo.FEATURE_BRIEFS:
        record["name"] = exo.FEATURE_BRIEFS[name]["title"]
    elif re.fullmatch(r"[a-z0-9]+(?:[_-][a-z0-9]+)+", name):
        record["name"] = re.sub(r"[_-]", " ", name).capitalize()
    # Early pilots called identical inputs a tie. Preserve the original receipt on disk.
    if record["outcome"] == "tied" and record["summary"].startswith("The feature changed 0 of "):
        record["outcome"] = "inactive"
        record["summary"] = f"Never activated in the {record['done']} test conversations. All answers used the base."
    return record


def _variant_page(conn, before, limit):
    query = "SELECT " + ",".join(_FIELDS) + " FROM feature_variants"
    params = []
    if before is not None:
        query += " WHERE id < ?"
        params.append(before)
    rows = conn.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit + 1)).fetchall()
    return {"variants": [_brief(row) for row in rows[:limit]],
            "next_before": rows[limit - 1]["id"] if len(rows) > limit else None}


def feature_lab_page(store, before=None, limit=12):
    if not 1 <= limit <= 50 or (before is not None and before < 1):
        raise ValueError("Invalid variant history cursor or page size")
    with store.connect() as conn:
        return _variant_page(conn, before, limit)


def feature_lab_snapshot(conn):
    variants = _variant_page(conn, None, 6)["variants"]
    return {"active": next((v for v in variants if v["status"] in _ACTIVE), None),
            "total": conn.execute("SELECT COUNT(*) FROM feature_variants").fetchone()[0], "variants": variants}


def feature_lab_detail(store, variant_id):
    with store.connect() as conn:
        conn.execute("BEGIN")
        row = conn.execute("SELECT * FROM feature_variants WHERE id=?", (variant_id,)).fetchone()
        if not row:
            return None
        detail = _brief(row)
        detail.update(base_source=json.loads(row["base_source"]), source=json.loads(row["source"]) if row["source"] else None,
                      base_model=row["base_model"], base_recipe=json.loads(row["recipe"]), engine_fingerprint=row["engine"],
                      author_attempts=[dict(r) for r in conn.execute(
                          "SELECT stage,error,model,tokens,duration_ms FROM feature_attempts WHERE variant_id=? ORDER BY id",
                          (variant_id,))], results=[])
        for r in conn.execute("SELECT data,base_answer,variant_answer FROM feature_cases WHERE variant_id=? "
                              "AND variant_answer IS NOT NULL ORDER BY idx", (variant_id,)):
            case, base, trial = (json.loads(value) for value in r)
            detail["results"].append({
                "label": case.get("label", case.get("case", case["id"])), "split": case["group"], "input": case["messages"],
                "expected": case["expected"], "base_output": base["reply"], "variant_output": trial["reply"],
                "passed_base": base["passed"], "passed_variant": trial["passed"], "changed": trial["changed"],
                "reused": trial.get("reused", False), "base_model": base["model"], "variant_model": trial["model"],
                "base_ms": base["duration_ms"], "variant_ms": trial["duration_ms"],
            })
        return detail


@contextmanager
def owned(store, owner, revision):
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        lease = conn.execute("SELECT 1 FROM lab WHERE id=1 AND owner=? AND enabled=1 AND revision=? AND lease>?",
                             (owner, revision, time.time())).fetchone()
        yield conn if lease else None


def current_work(store, owner, spec, model, inventory, engine):
    with owned(store, owner, spec["revision"]) as conn:
        if conn is None:
            return None
        active = conn.execute("SELECT * FROM feature_variants WHERE status IN ('designing','building','testing')").fetchone()
        if active and (active["base_revision"] != spec["revision"] or active["inventory"] != inventory
                       or active["engine"] != engine or active["recipe"] != encode(spec["recipe"])):
            conn.execute("UPDATE feature_variants SET status='archived',outcome='archived',phase='Archived',"
                         "summary='The base changed before the comparison finished.',updated=? WHERE id=?",
                         (_now(), active["id"]))
            active = None
        if active is None:
            now = _now()
            row = conn.execute("INSERT INTO feature_variants(created,updated,status,phase,name,base_revision,recipe,"
                               "inventory,engine,base_source,base_model,seed) VALUES(?,?,'designing',"
                               "'Choosing a feature','Choosing a feature',?,?,?,?,?,?,?)",
                               (now, now, spec["revision"], encode(spec["recipe"]), inventory, engine,
                                encode(exo.BASE_SOURCE), model, secrets.randbits(30)))
            active = conn.execute("SELECT * FROM feature_variants WHERE id=?", (row.lastrowid,)).fetchone()
        work = dict(active)
        work["attempts"] = [dict(r) for r in conn.execute(
            "SELECT stage,error,substr(reply,1,2200) AS reply FROM feature_attempts WHERE variant_id=? ORDER BY id",
            (work["id"],))]
        if work["status"] in ("designing", "building"):
            work["recent"] = [dict(r) for r in conn.execute(
                "SELECT objective,name,idea,outcome,summary FROM feature_variants WHERE id<? ORDER BY id DESC LIMIT 8", (work["id"],))]
        if work["status"] == "testing":
            r = conn.execute("SELECT * FROM feature_cases WHERE variant_id=? AND idx=?",
                             (work["id"], work["done"])).fetchone()
            work["case"] = json.loads(r["data"])
            for key in ("base_preparation", "variant_preparation", "base_answer"):
                work[key] = json.loads(r[key]) if r[key] else None
        return work


def _display_name(authored, work):
    for name in (authored, work["name"]):
        if name and name.casefold() != work["objective"].casefold() and "_" not in name:
            return name
    return exo.FEATURE_BRIEFS[work["objective"]]["title"]


def record_design(store, owner, work, result, error, plan=None, source=None, cases=None, behavior=None, inactive_probes=0):
    with owned(store, owner, work["base_revision"]) as conn:
        if conn is None or not conn.execute("SELECT 1 FROM feature_variants WHERE id=? AND status=?",
                                           (work["id"], work["status"])).fetchone():
            return
        idx, stage, now = work["id"], work["status"], _now()
        conn.execute("INSERT INTO feature_attempts(variant_id,stage,error,reply,model,tokens,duration_ms) "
                     "VALUES(?,?,?,?,?,?,?)", (idx, stage, error, result["reply"][:12000], result["model"],
                                               result["tokens"], result["duration_ms"]))
        if error:
            attempts = conn.execute("SELECT COUNT(*) FROM feature_attempts WHERE variant_id=? AND stage=?",
                                    (idx, stage)).fetchone()[0]
            if attempts >= 2:
                if inactive_probes:
                    feature = source["features"][0]
                    msg = f"Never activated on {inactive_probes} design probes. Skipped answer testing."
                    conn.execute("UPDATE feature_variants SET status='completed',phase='Finished',outcome='inactive',"
                                 "summary=?,source=?,name=?,idea=?,behavior=?,updated=? WHERE id=?",
                                 (msg, encode(source), _display_name(feature["name"], work), feature["reason"],
                                  behavior, now, idx))
                else:
                    conn.execute("UPDATE feature_variants SET status='failed',phase='Finished',outcome='failed',"
                                 "summary=?,updated=? WHERE id=?", ("The design could not be tested. " + error, now, idx))
            return
        if plan:
            conn.execute("UPDATE feature_variants SET objective=?,name=?,idea=?,status='building',"
                         "phase='Writing the feature',updated=? WHERE id=?", (*plan, now, idx))
            return
        fingerprint = hashlib.sha256(encode(source["features"][0]["program"]).encode()).hexdigest()
        previous = conn.execute(
            "SELECT id FROM feature_variants WHERE engine=? AND inventory=? AND base_revision=? AND objective=? "
            "AND status='completed' AND (fingerprint=? OR behavior=?) ORDER BY id DESC LIMIT 1",
            (work["engine"], work["inventory"], work["base_revision"], work["objective"], fingerprint, behavior),
        ).fetchone()
        encoded = encode(source)
        feature = source["features"][0]
        name, purpose = _display_name(feature["name"], work), feature["reason"]
        if previous:
            reason = f"Matched variant {previous['id']} on the comparison probes. Skipped a repeat trial."
            conn.execute("UPDATE feature_variants SET status='duplicate',phase='Finished',outcome='duplicate',"
                         "source=?,fingerprint=?,behavior=?,name=?,idea=?,summary=?,updated=? WHERE id=?",
                         (encoded, fingerprint, behavior, name, purpose, reason, now, idx))
            return
        conn.execute("UPDATE feature_variants SET status='testing',phase='Testing the feature',name=?,idea=?,"
                     "source=?,fingerprint=?,behavior=?,total=?,updated=? WHERE id=?",
                     (name, purpose, encoded, fingerprint, behavior, len(cases), now, idx))
        conn.executemany("INSERT INTO feature_cases(variant_id,idx,data) VALUES(?,?,?)",
                         ((idx, index, encode(case)) for index, case in enumerate(cases)))


def checkpoint(store, owner, work, field, result):
    if field not in ("base_preparation", "variant_preparation", "base_answer", "variant_answer"):
        raise ValueError("Unknown feature checkpoint")
    with owned(store, owner, work["base_revision"]) as conn:
        if conn is None:
            return
        row = conn.execute("SELECT * FROM feature_variants WHERE id=? AND status='testing' AND done=?",
                           (work["id"], work["done"])).fetchone()
        if not row:
            return
        written = conn.execute(f"UPDATE feature_cases SET {field}=? WHERE variant_id=? AND idx=? AND {field} IS NULL",
                               (encode(result), work["id"], work["done"])).rowcount
        if not written or field != "variant_answer":
            return
        base, trial = int(work["base_answer"]["passed"]), int(result["passed"])
        win, loss = int(trial > base), int(trial < base)
        heldout = work["case"]["group"] == "heldout"
        control = work["case"]["group"] == "control"
        conn.execute("UPDATE feature_variants SET done=done+1,base_passed=base_passed+?,variant_passed=variant_passed+?,"
                     "wins=wins+?,losses=losses+?,heldout_wins=heldout_wins+?,control_losses=control_losses+?,updated=? "
                     "WHERE id=?", (base, trial, win, loss, win * heldout, loss * control, _now(), work["id"]))
        if work["done"] + 1 == work["total"]:
            row = conn.execute("SELECT * FROM feature_variants WHERE id=?", (work["id"],)).fetchone()
            if row["wins"] and row["losses"]:
                outcome = "mixed"
            elif row["wins"]:
                outcome = "improved"
            elif row["losses"]:
                outcome = "regressed"
            else:
                outcome = "tied"
            changed = conn.execute("SELECT COUNT(*) FROM feature_cases WHERE variant_id=? AND "
                                   "json_extract(variant_answer,'$.changed')=1", (row["id"],)).fetchone()[0]
            if changed:
                summary = (f"Passed {row['variant_passed']}/{row['total']} checks (base {row['base_passed']}/{row['total']}). "
                           f"{row['wins']} gained, {row['losses']} lost. {row['heldout_wins']} gains on held-back cases.")
            else:
                outcome = "inactive"
                summary = f"Never activated in the {row['total']} test conversations. All answers used the base."
            conn.execute("UPDATE feature_variants SET status='completed',phase='Finished',outcome=?,summary=? WHERE id=?",
                         (outcome, summary, work["id"]))
            store.record(conn, "feature", f"Finished {row['name']}.", {"feature_variant_id": work["id"], "outcome": outcome})


def mark_artifact_failure(store, owner, work):
    with owned(store, owner, work["base_revision"]) as conn:
        if conn is not None:
            conn.execute("UPDATE feature_variants SET status='failed',phase='Finished',outcome='failed',"
                         "summary='The working copy differs from its recorded source. Testing stopped.',updated=? "
                         "WHERE id=? AND status IN ('testing','building','designing')", (_now(), work["id"]))


class ArtifactMismatch(ValueError):
    pass


def _immutable(path, data):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
            temp = Path(tmp.name)
        try:
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    actual = path.read_bytes()
    if actual != data:
        raise ArtifactMismatch("Saved copy has changed")
    return actual


def load_copy(store, work, arm, interpreter):
    """Build a reproducible copy and load its checked feature source, never import code from its folder."""
    folder = Path(store.path).parent / _artifact_path(work["id"]) / arm
    encoded = work["base_source"] if arm == "base" else work["source"]
    src = json.loads(encoded)
    data = (json.dumps(src, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    manifest = {"model": work["base_model"], "model_inventory": work["inventory"],
                "base_revision": work["base_revision"], "recipe": json.loads(work["recipe"]),
                "engine_fingerprint": work["engine"], "interpreter_sha256": hashlib.sha256(interpreter).hexdigest(),
                "entry_point": "feature_exoskeleton.apply_features",
                "features_sha256": hashlib.sha256(data).hexdigest(), "features": "features.json"}
    _immutable(folder / "feature_exoskeleton.py", interpreter)
    _immutable(folder / "manifest.json", (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode())
    return json.loads(_immutable(folder / "features.json", data))
