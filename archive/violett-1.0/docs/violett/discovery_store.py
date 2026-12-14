"""Durable checkpoints, lineage and review evidence for continuous local experiments."""

import json
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from violett.discovery_cases import ASSISTANT_SKILLS
from violett.assistant_benchmarks import BENCHMARK_VERSION, EVIDENCE_SCOPE, OBJECTIVES

DETAIL_CYCLES = 200
PARENT_LIMIT = 3
STALL_AFTER = 12
WIN_CONDITION = ("Beat live Violett on two independent sets of new cases and preserve every passing case. "
                 "A child must also beat its parent on both sets.")
ARCHIVE_REASON = "This experiment used the earlier synthetic skill benchmarks. It has not established a gain on a practical assistant objective."
RUBRIC_ARCHIVE_REASON = "Earlier scoring missed correct paraphrases and accepted some contradictory answers. Scores from this rubric are archived. The questions and replies are preserved."
DISCOVERY_SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_cycles (
    id INTEGER PRIMARY KEY,
    revision INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    model TEXT NOT NULL,
    parent_id INTEGER,
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '{}',
    checkpoint TEXT,
    evidence TEXT,
    signature TEXT,
    retained INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0,
    UNIQUE(revision, sequence)
);
CREATE UNIQUE INDEX IF NOT EXISTS discovery_running ON discovery_cycles(revision) WHERE status='testing';
CREATE INDEX IF NOT EXISTS discovery_recent ON discovery_cycles(revision, model, id DESC);
CREATE INDEX IF NOT EXISTS discovery_review ON discovery_cycles(revision, model, status, signature);
CREATE INDEX IF NOT EXISTS discovery_losses ON discovery_cycles(revision, model, signature)
    WHERE json_extract(summary,'$.losses')>0;
CREATE INDEX IF NOT EXISTS discovery_parents ON discovery_cycles(revision, model, retained);
CREATE INDEX IF NOT EXISTS discovery_expiring ON discovery_cycles(id)
    WHERE evidence IS NOT NULL AND retained=0 AND status NOT IN ('proposal','approved','rejected','withdrawn','setback');
CREATE INDEX IF NOT EXISTS discovery_event_idx ON events(json_extract(data,'$.discovery_id'), id)
    WHERE json_type(data,'$.discovery_id')='integer' AND kind IN ('round','gpu','inference');
CREATE TABLE IF NOT EXISTS discovery_totals (
    revision INTEGER PRIMARY KEY,
    cycles INTEGER NOT NULL,
    replies INTEGER NOT NULL
);
"""

CAMPAIGN_SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_campaigns (
    id INTEGER PRIMARY KEY,
    revision INTEGER NOT NULL,
    model TEXT NOT NULL,
    skill TEXT NOT NULL,
    challenge_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0,
    parent_id INTEGER,
    best_id INTEGER,
    winner_id INTEGER,
    blocker TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS discovery_open_campaign ON discovery_campaigns(revision,model) WHERE status='active';
CREATE INDEX IF NOT EXISTS discovery_recent_campaign ON discovery_campaigns(revision,model,id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS discovery_campaign_attempt ON discovery_cycles(campaign_id,attempt)
    WHERE campaign_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS discovery_campaign_donor ON discovery_cycles(
    campaign_id,json_extract(summary,'$.losses'),json_extract(summary,'$.heldout_wins') DESC,
    json_extract(summary,'$.wins') DESC,id DESC)
    WHERE campaign_id IS NOT NULL AND json_extract(summary,'$.wins')>0;
"""


def initialize_campaigns(conn):
    conn.execute("BEGIN IMMEDIATE")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(discovery_cycles)")}
    for name in ("campaign_id", "attempt"):
        if name not in columns:
            conn.execute(f"ALTER TABLE discovery_cycles ADD COLUMN {name} INTEGER")
    if "benchmark_version" not in columns:
        conn.execute("ALTER TABLE discovery_cycles ADD COLUMN benchmark_version INTEGER NOT NULL DEFAULT 1")
    conn.executescript(CAMPAIGN_SCHEMA)
    conn.execute("BEGIN IMMEDIATE")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(discovery_campaigns)")}
    for name in ("material_since", "feedback_marker"):
        if name not in columns:
            conn.execute(f"ALTER TABLE discovery_campaigns ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
    if "benchmark_version" not in columns:
        conn.execute("ALTER TABLE discovery_campaigns ADD COLUMN benchmark_version INTEGER NOT NULL DEFAULT 1")
    marks = ",".join("?" for _ in ASSISTANT_SKILLS)
    skills = tuple(ASSISTANT_SKILLS)
    # An interrupted legacy trial remains available for inspection. It must
    # neither become a real-assistant proposal nor quietly discard past scores.
    conn.execute(
        f"UPDATE discovery_campaigns SET status='archived',updated=?,blocker=? "
        f"WHERE status='active' AND skill NOT IN ({marks})", (_now(), ARCHIVE_REASON, *skills))
    legacy = conn.execute(
        f"SELECT id,status FROM discovery_cycles WHERE (retained=1 OR status IN ('testing','proposal','kept')) "
        f"AND (campaign_id IS NULL OR campaign_id IN (SELECT id FROM discovery_campaigns WHERE skill NOT IN ({marks})))",
        skills,
    ).fetchall()
    for row in legacy:
        conn.execute(
            "UPDATE discovery_cycles SET status='archived',retained=0,updated=?,"
            "summary=json_set(summary,'$.archive_reason',?,'$.archived_from',?) WHERE id=?",
            (_now(), ARCHIVE_REASON, row["status"], row["id"]))
        conn.execute("INSERT INTO events(time,kind,message,data) VALUES(?,?,?,?)",
                     (_now(), "discovery", ARCHIVE_REASON, _json({"discovery_id": row["id"], "prior_status": row["status"]})))
    outdated = conn.execute(f"SELECT id FROM discovery_campaigns WHERE skill IN ({marks}) AND benchmark_version<? "
                            "AND status NOT IN ('archived','superseded')", (*skills, BENCHMARK_VERSION)).fetchall()
    for campaign in outdated:
        conn.execute("UPDATE discovery_campaigns SET status='archived',blocker=?,updated=? WHERE id=?",
                     (RUBRIC_ARCHIVE_REASON, _now(), campaign["id"]))
        conn.execute("UPDATE discovery_cycles SET summary=json_set(summary,'$.archive_reason',?,'$.archived_from',status),"
                     "retained=0,status=CASE WHEN status IN ('approved','rejected') THEN status ELSE 'archived' END "
                     "WHERE campaign_id=? AND status!='archived'", (RUBRIC_ARCHIVE_REASON, campaign["id"]))
        conn.execute("INSERT INTO events(time,kind,message,data) VALUES(?,?,?,?)", (_now(), "discovery",
                     RUBRIC_ARCHIVE_REASON, _json({"campaign_id": campaign["id"]})))


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SUMMARY_FIELDS = "id,revision,sequence,model,parent_id,created,updated,status,summary,retained,calls,campaign_id,attempt,benchmark_version"


def _summary(row):
    columns = dict(row)
    result = json.loads(columns.pop("summary"))
    result.update(columns)
    result["retained"] = bool(result["retained"])
    result["proposal"] = result["status"] == "proposal"
    return result


def _owns(conn, owner, revision):
    return conn.execute(
        "SELECT generation FROM lab WHERE id=1 AND enabled=1 AND revision=? AND owner=? AND lease>?",
        (revision, owner, time.time()),
    ).fetchone()


def _pool(conn, revision, model):
    return [_summary(row) for row in conn.execute(
        f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE revision=? AND model=? AND retained=1 "
        "ORDER BY json_extract(summary,'$.heldout_wins') DESC, json_extract(summary,'$.wins') DESC, id DESC",
        (revision, model),
    )]


def _recent(conn, revision, model, count=6):
    return [_summary(row) for row in conn.execute(
        f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE revision=? AND model=? "
        "AND status NOT IN ('testing','interrupted') ORDER BY id DESC LIMIT ?", (revision, model, count),
    )]


def _candidate(conn, cycle_id):
    if cycle_id is None:
        return None
    row = conn.execute(f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE id=?", (cycle_id,)).fetchone()
    return _summary(row) if row else None


def _open_campaign(conn, revision, model, signals):
    row = conn.execute(
        "SELECT * FROM discovery_campaigns WHERE revision=? AND model=? AND status='active'", (revision, model),
    ).fetchone()
    if row:
        return row

    # Select an observed weakness from recent evidence. Ignore confirmation replays and controls.
    targets = {(key, title): index for key, skill in ASSISTANT_SKILLS.items() for index, title in enumerate(skill.challenges, 1)}
    existing = {(r["skill"], r["title"]) for r in conn.execute(
        "SELECT skill,title FROM discovery_campaigns WHERE revision=? AND model=? AND status IN ('won','parked')",
        (revision, model))}
    targets = {target: value for target, value in targets.items() if target not in existing}
    if not targets:
        return None
    tested, missed = Counter(), Counter()
    for sample in conn.execute(
        "SELECT evidence FROM discovery_cycles WHERE revision=? AND model=? AND benchmark_version=? AND evidence IS NOT NULL "
        "ORDER BY id DESC LIMIT 48", (revision, model, BENCHMARK_VERSION),
    ):
        for comparison in json.loads(sample["evidence"]):
            target = comparison.get("skill"), comparison.get("case")
            if comparison.get("group") in ("trial", "heldout") and target in targets:
                tested[target] += 1
                missed[target] += comparison.get("baseline_passed") is False
    signal_counts, flags = Counter(), Counter()
    for signal in signals or ():
        signal_counts[signal["skill"]] += signal["count"]
        if signal.get("source") == "reply flag":
            flags[signal["skill"]] += signal["count"]

    def priority(target):
        return (flags[target[0]], missed[target] / (tested[target] + 4), signal_counts[target[0]], missed[target])

    skill, title = target = max(targets, key=priority)
    errors, checks = missed[target], tested[target]
    reason = (f"Live Violett missed {errors} of {checks} recent "
              f"{'check' if checks == 1 else 'checks'} on this task.")
    if not missed[target]:
        if flags[skill]:
            count = flags[skill]
            reason = f"{count} recent flagged {'reply concerns' if count == 1 else 'replies concern'} this skill."
        elif signal_counts[skill]:
            reason = "Confidence practice identified a miss in this skill."
        else:
            reason = "This assistant task has not been evaluated on the current live policy."
    parent = next((p for p in _pool(conn, revision, model) if p.get("skill") == skill and p.get("challenge") == title), None)
    now = _now()
    campaign_id = conn.execute(
        "INSERT INTO discovery_campaigns(revision,model,skill,challenge_index,title,reason,status,created,updated,parent_id,benchmark_version) "
        "VALUES (?,?,?,?,?,?,'active',?,?,?,?)",
        (revision, model, skill, targets[target], title, reason, now, now, parent["id"] if parent else None, BENCHMARK_VERSION),
    ).lastrowid
    marker = _flag_marker(signals, skill)
    conn.execute("UPDATE discovery_campaigns SET feedback_marker=? WHERE id=?", (marker, campaign_id))
    return conn.execute("SELECT * FROM discovery_campaigns WHERE id=?", (campaign_id,)).fetchone()


def _flag_marker(signals, skill):
    return max((s.get("latest_flag", 0) for s in signals or () if s["skill"] == skill), default=0)


def _material_history(conn, campaign):
    records = conn.execute(
        "SELECT summary,status FROM discovery_cycles WHERE campaign_id=? AND id>? AND signature IS NOT NULL "
        "AND json_type(summary,'$.material_key')='text' ORDER BY id", (campaign["id"], campaign["material_since"]))
    history = []
    for row in records:
        result = json.loads(row["summary"])
        history.append({key: result[key] for key in ("material_key", "heldout_wins", "confirmation_wins",
                        "material_heldout_wins", "material_confirmation_wins", "losses", "parent_losses", "campaign_win")
                        if key in result} | {"status": row["status"]})
    return history


def _eligible_history(conn, campaign, capabilities, base, fresh=False):
    from violett.discovery_protocol import DEFAULT_ROUTE, material_recipe
    history = [] if fresh else _material_history(conn, campaign)
    for key in (*capabilities, DEFAULT_ROUTE):
        signature = _json(sorted(material_recipe(base, key, skill=campaign["skill"])))
        blocked = conn.execute(
            "SELECT id FROM discovery_cycles WHERE revision=? AND model=? AND signature=? AND "
            "(status='rejected' OR (benchmark_version=? AND json_extract(summary,'$.losses')>0)) ORDER BY id DESC LIMIT 1",
            (campaign["revision"], campaign["model"], signature, BENCHMARK_VERSION)).fetchone()
        if blocked:
            history.append({"material_key": key, "status": "ineligible", "losses": 1, "blocking_cycle_id": blocked["id"]})
    return history


def _reference(conn, campaign, capabilities):
    parent = _candidate(conn, campaign["parent_id"])
    if not parent or parent.get("superseded_by") or not parent["retained"]:
        return None
    key = parent.get("material_key")
    if capabilities is not None and key and key != "direct" and key not in capabilities:
        return None
    return parent


def _resume_parked(conn, revision, model, capabilities, signals, base):
    from violett.discovery_protocol import material_trials
    for campaign in conn.execute("SELECT * FROM discovery_campaigns WHERE revision=? AND model=? AND status='parked' "
                                 "ORDER BY updated,id", (revision, model)):
        marker = _flag_marker(signals, campaign["skill"])
        new_feedback = marker > campaign["feedback_marker"]
        parent = None if new_feedback else _reference(conn, campaign, capabilities)
        history = _eligible_history(conn, campaign, capabilities, base, fresh=new_feedback)
        if not material_trials(capabilities, history, base, parent["recipe"] if parent else None, skill=campaign["skill"]):
            continue
        since = campaign["material_since"]
        if new_feedback:
            since = conn.execute("SELECT COALESCE(MAX(id),0) FROM discovery_cycles WHERE campaign_id=?",
                                 (campaign["id"],)).fetchone()[0]
        conn.execute("UPDATE discovery_campaigns SET status='active',updated=?,material_since=?,feedback_marker=?,"
                     "parent_id=?,blocker='' WHERE id=?", (_now(), since, max(marker, campaign["feedback_marker"]),
                     parent["id"] if parent else None, campaign["id"]))
        return conn.execute("SELECT * FROM discovery_campaigns WHERE id=?", (campaign["id"],)).fetchone()
    return None


def _campaign_record(conn, row, planner=False):
    if not row:
        return None
    campaign = dict(row)
    spec = OBJECTIVES.get(campaign["skill"])
    campaign["benefit"] = spec[campaign["challenge_index"] - 1][1] if spec else ""
    campaign["evidence_scope"] = EVIDENCE_SCOPE if spec else ""
    attempts = campaign["attempts"]
    campaign.update(attempt=attempts + int(campaign["status"] == "active"),
                    stalled=attempts >= STALL_AFTER and campaign["status"] == "active",
                    win_condition=WIN_CONDITION, best=_candidate(conn, row["best_id"]))
    parent = _candidate(conn, row["parent_id"])
    campaign["parent_name"] = parent["name"] if parent else "Live Violett"
    campaign["recent_attempts"] = [_summary(item) for item in conn.execute(
        f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE campaign_id=? AND signature IS NOT NULL "
        "ORDER BY attempt DESC LIMIT 6", (row["id"],),
    )]
    if planner:
        campaign["material_attempts"] = _material_history(conn, campaign)
        campaign["tried_recipes"] = [json.loads(item[0]) for item in conn.execute(
            "SELECT DISTINCT signature FROM discovery_cycles WHERE campaign_id=? AND signature IS NOT NULL", (row["id"],),
        )]
        campaign["mentors"] = [_summary(item) for item in conn.execute(
            f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE campaign_id=? AND json_extract(summary,'$.wins')>0 "
            "AND status NOT IN ('withdrawn','rejected','setback') ORDER BY json_extract(summary,'$.losses'),"
            "json_extract(summary,'$.heldout_wins') DESC,json_extract(summary,'$.wins') DESC,id DESC LIMIT 3", (row["id"],),
        )]
    return campaign


def _fitness(summary):
    return (-summary.get("control_losses", 0), -summary["losses"], -summary.get("parent_losses", 0),
            min(summary["heldout_wins"], summary.get("confirmation_wins", 0)),
            summary.get("trial_wins", 0), summary["wins"])


def _campaign_blocker(result, prior_loss, prior_review):
    if result.get("losses") or result.get("parent_losses"):
        return "The challenger lost a case its parent or live Violett passed."
    if prior_loss:
        return "An earlier comparison found a regression for the same reply policy."
    if prior_review and prior_review["status"] == "rejected":
        return "This reply policy has already been rejected for this revision."
    if result.get("candidate_passed") == result.get("baseline_passed"):
        return "The challenger tied live Violett."
    if result.get("parent_compared") and result.get("candidate_passed") == result.get("parent_passed"):
        return "The challenger tied its parent."
    return "The gains did not repeat on both independent test sets."


def discovery_objective(discovery, spec, other):
    active = discovery["active"]
    latest = discovery["recent"][0] if discovery["recent"] else None
    if not active and not latest and spec["phase"] != "Ready for discovery":
        return other
    if spec["clones"] or (
        other["status"] != "complete" and spec["owner"] and not spec["phase"].startswith("Discovery")
    ):
        return other
    focus = discovery.get("campaign")
    if focus and focus["status"] != "archived" and (not active or active["campaign_id"] == focus["id"]):
        working = bool(active and active["working"])
        status = ("complete" if focus["status"] == "won" else
                  "paused" if not spec["enabled"] else "running" if working else "waiting")
        steps = []
        if active and active["total"]:
            steps.append({"label": f"Challenger {active['attempt']} · local model calls",
                          "done": active["done"], "total": active["total"]})
        return {
            "title": focus["title"], "description": " ".join(filter(None, (focus["benefit"], focus["reason"]))), "status": status,
            "reason": active["phase"] if working else spec["phase"],
            "steps": steps, "next_action": ("Review the verified improvement." if status == "complete" else
                                           "Revisit after new relevant feedback or a new local method." if focus["status"] == "parked"
                                           else focus["win_condition"]),
            "action_target": "proposals" if status == "complete" else None,
            "previous_result": focus["blocker"],
        }
    if active:
        working = active["working"]
        return {
            "title": active.get("name") or "Choose the next experiment",
            "description": active.get("hypothesis") or "Review recent results and choose a change to test on a local clone.",
            "status": "running" if working else "paused" if not spec["enabled"] else "waiting",
            "reason": (
                "Progress is saved. Experiments are paused." if not spec["enabled"]
                else active["phase"] + "." if working else "Progress is saved. " + spec["phase"] + "."
            ),
            "steps": [{"label": "Local model calls completed", "done": active["done"], "total": active["total"]}],
            "next_action": "Compare the clone with live Violett on fresh cases and controls, then start the next cycle.",
            "action_target": "discovery" if latest else None,
            "previous_result": latest.get("objective_summary", latest.get("archive_reason", "")) if latest else "",
        }
    return {
        "title": "Choose the next experiment",
        "description": "Use recent misses and surviving variants to design another local test.",
        "status": "waiting" if spec["enabled"] else "paused",
        "reason": spec["phase"] + "." if spec["enabled"] else "Start experiments to continue.",
        "steps": [], "next_action": "Review the latest result." if latest else "",
        "action_target": "discovery" if latest else None,
        "previous_result": latest.get("objective_summary", latest.get("archive_reason", "")) if latest else "",
    }


class DiscoveryStore:
    def has_active_campaign(self, revision):
        with self.connect() as conn:
            return bool(conn.execute("SELECT 1 FROM discovery_campaigns WHERE revision=? AND status IN ('active','parked','won') LIMIT 1",
                                     (revision,)).fetchone())

    def start_discovery(self, owner, revision, model, signals=None, capabilities=None):
        """Resume this model's checkpoint, or breed one new experiment under the lab lease."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            owned = _owns(conn, owner, revision)
            if not owned:
                return None
            conn.execute("UPDATE discovery_campaigns SET status='superseded',updated=? "
                         "WHERE revision=? AND status IN ('active','parked') AND model!=?", (_now(), revision, model))
            row = conn.execute(
                "SELECT * FROM discovery_cycles WHERE revision=? AND status='testing'", (revision,),
            ).fetchone()
            if row and capabilities is not None:
                key = json.loads(row["summary"]).get("material_key")
                parent = _candidate(conn, row["parent_id"])
                parent_key = parent.get("material_key") if parent else None
                if any(k and k != "direct" and k not in capabilities for k in (key, parent_key)):
                    reason = "The local model required by this challenger is unavailable."
                    conn.execute("UPDATE discovery_cycles SET status='interrupted',updated=?,"
                                 "summary=json_set(summary,'$.archive_reason',?) WHERE id=?",
                                 (_now(), reason, row["id"]))
                    self.record(conn, "discovery", reason, {"discovery_id": row["id"]})
                    row = None
            if row and row["model"] != model:
                conn.execute(
                    "UPDATE discovery_cycles SET status='interrupted', checkpoint=NULL WHERE id=?", (row["id"],),
                )
                self.record(conn, "discovery", "Retired an unfinished cycle after the local model changed.",
                            {"discovery_id": row["id"]})
                row = None
            recent = _recent(conn, revision, model)
            if not row:
                sequence = conn.execute(
                    "SELECT COALESCE(MAX(sequence),0)+1 FROM discovery_cycles WHERE revision=?", (revision,),
                ).fetchone()[0]
                campaign = conn.execute("SELECT * FROM discovery_campaigns WHERE revision=? AND model=? AND status='active'",
                                        (revision, model)).fetchone()
                base = self._settings(conn)["recipe"]
                planned = None
                if not campaign and capabilities is not None:
                    campaign = _resume_parked(conn, revision, model, capabilities, signals, base)
                while True:
                    if not campaign:
                        campaign = _open_campaign(conn, revision, model, signals)
                    if not campaign:
                        return {"waiting": True, "reason": "Waiting for new experiment evidence"}
                    parent = _reference(conn, campaign, capabilities)
                    if capabilities is None:
                        break
                    from violett.discovery_protocol import material_trials
                    eligible = material_trials(capabilities, _eligible_history(conn, campaign, capabilities, base),
                                               base, parent["recipe"] if parent else None, skill=campaign["skill"])
                    if eligible:
                        planned = eligible[0]
                        break
                    conn.execute("UPDATE discovery_campaigns SET status='parked',blocker=?,updated=? WHERE id=?",
                                 ("All available model changes have been tested. Waiting for new evidence or a different local method.",
                                  _now(), campaign["id"]))
                    self.record(conn, "discovery", "Parked an objective with no untested local mechanism.",
                                {"campaign_id": campaign["id"]})
                    campaign = None
                if campaign["parent_id"] and not parent:
                    conn.execute("UPDATE discovery_campaigns SET parent_id=NULL WHERE id=?", (campaign["id"],))
                    self.record(conn, "discovery", "Returned to live Violett because the reference parent is unavailable.",
                                {"campaign_id": campaign["id"], "parent_id": campaign["parent_id"]})
                if parent and planned and parent.get("material_key") == planned:
                    # Replicate the reference on fresh evidence against live. An identical
                    # additional reference arm would spend compute and prevent a fair win.
                    parent = None
                now = _now()
                attempt = conn.execute("SELECT COALESCE(MAX(attempt),0)+1 FROM discovery_cycles WHERE campaign_id=?",
                                       (campaign["id"],)).fetchone()[0]
                cursor = conn.execute(
                    "INSERT INTO discovery_cycles(revision,sequence,model,parent_id,created,updated,status,summary,campaign_id,attempt,benchmark_version) "
                    "VALUES (?,?,?,?,?,?,'testing',?,?,?,?)",
                    (revision, sequence, model, parent["id"] if parent else None, now, now,
                     _json({"parent_name": parent["name"] if parent else "Live Violett", "material_key": planned}),
                     campaign["id"], attempt, BENCHMARK_VERSION),
                )
                row = conn.execute("SELECT * FROM discovery_cycles WHERE id=?", (cursor.lastrowid,)).fetchone()
                self.record(conn, "discovery", f"Started challenger {attempt} for {campaign['title']}.",
                            {"discovery_id": row["id"], "parent_id": row["parent_id"], "revision": revision,
                             "campaign_id": campaign["id"], "attempt": attempt})
            parent_row = conn.execute(
                f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE id=?", (row["parent_id"],),
            ).fetchone()
            # Mark this iteration's normal round/GPU audit entries for the same retention as its replies.
            conn.execute(
                "UPDATE events SET data=json_set(data,'$.discovery_id',?) WHERE id IN "
                "(SELECT id FROM events ORDER BY id DESC LIMIT 10) AND kind IN ('round','gpu') "
                "AND json_extract(data,'$.round')=?", (row["id"], owned["generation"]),
            )
            campaign = conn.execute("SELECT * FROM discovery_campaigns WHERE id=?", (row["campaign_id"],)).fetchone()
            focus = _campaign_record(conn, campaign, planner=True)
            if focus:
                focus["attempt"] = row["attempt"]
                if capabilities is not None:
                    focus["capabilities"] = list(capabilities)
                    focus["planned_key"] = json.loads(row["summary"]).get("material_key")
                    focus["material_attempts"] = _eligible_history(conn, campaign, capabilities, self._settings(conn)["recipe"])
            return {
                "id": row["id"], "sequence": row["sequence"], "revision": revision,
                "parent": _summary(parent_row) if parent_row else None, "recent": recent,
                "checkpoint": json.loads(row["checkpoint"]) if row["checkpoint"] else None,
                "campaign": focus,
            }

    def save_discovery(self, owner, revision, cycle_id, checkpoint):
        summary = {key: checkpoint[key] for key in (
            "name", "skill", "skill_label", "challenge", "objective", "source", "hypothesis",
            "recipe", "parent_name", "design_parent_id", "design_parent_name", "done", "total", "pair_count",
            "current_case", "current_side", "current_group",
            "current_stage", "material_key", "mechanism", "mechanism_description", "arm_compute",
        ) if key in checkpoint}
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _owns(conn, owner, revision):
                return False
            return bool(conn.execute(
                "UPDATE discovery_cycles SET summary=?,checkpoint=?,updated=?,calls=? "
                "WHERE id=? AND revision=? AND status='testing' AND calls<=?",
                (_json(summary), _json(checkpoint), _now(), checkpoint["done"], cycle_id, revision, checkpoint["done"]),
            ).rowcount)

    def finish_discovery(self, owner, revision, cycle_id, result):
        summary = {key: value for key, value in result.items() if key != "paired_results"}
        signature = _json(sorted(result["recipe"]))
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _owns(conn, owner, revision):
                return False
            row = conn.execute(
                "SELECT model,sequence,calls,campaign_id,attempt FROM discovery_cycles WHERE id=? AND revision=? AND status='testing'",
                (cycle_id, revision),
            ).fetchone()
            if not row:
                return False
            prior_review = conn.execute(
                "SELECT id,status FROM discovery_cycles WHERE revision=? AND model=? AND signature=? "
                "AND status IN ('proposal','rejected') LIMIT 1", (revision, row["model"], signature),
            ).fetchone()
            has_loss = result["losses"] > 0
            prior_loss = conn.execute(
                "SELECT id FROM discovery_cycles WHERE revision=? AND model=? AND signature=? "
                "AND benchmark_version=? AND json_extract(summary,'$.losses')>0 LIMIT 1", (revision, row["model"], signature, BENCHMARK_VERSION),
            ).fetchone()
            campaign = conn.execute("SELECT * FROM discovery_campaigns WHERE id=?", (row["campaign_id"],)).fetchone()
            on_target = not campaign or (
                result.get("protocol_version", 0) >= 4 and result.get("material_key")
                and result.get("campaign_id") == campaign["id"]
                and result.get("skill") == campaign["skill"] and result.get("challenge") == campaign["title"]
            )
            eligible = on_target and result["survives"] and not has_loss and not prior_loss and not prior_review
            focused_win = bool(on_target and result.get("campaign_win"))
            qualifies = result["proposal"] and (not row["campaign_id"] or focused_win)
            status = "pruned"
            if has_loss:
                # Subsequent observed regressions invalidate the same exact policy's earlier
                # clean result, including a pending proposal awaiting the user's decision.
                conn.execute(
                    "UPDATE discovery_cycles SET retained=0,status=CASE WHEN status='proposal' THEN 'withdrawn' "
                    "ELSE 'pruned' END, summary=json_set(summary,'$.superseded_by',?) WHERE revision=? AND "
                    "model=? AND signature=? AND (retained=1 OR status='proposal')",
                    (cycle_id, revision, row["model"], signature),
                )
                if prior_review and prior_review["status"] == "proposal":
                    status = "setback"
                    conn.execute("UPDATE discovery_campaigns SET status='parked',updated=?,winner_id=NULL,blocker=? "
                                 "WHERE status='won' AND winner_id=?", (_now(), "Fresh tests withdrew the winning "
                                 "proposal after a regression. Other eligible changes can still be tested.", prior_review["id"]))
                    self.record(conn, "discovery", "Withdrew a proposal after the same policy regressed on fresh cases.",
                                {"discovery_id": cycle_id, "withdrawn_id": prior_review["id"]})
            elif eligible:
                status = "proposal" if qualifies else "kept"
            elif prior_review:
                status = "tested"
            conn.execute(
                "UPDATE discovery_cycles SET status=?,summary=?,evidence=?,checkpoint=NULL,signature=?,"
                "retained=?,updated=? WHERE id=?",
                (status, _json(summary), _json(result["paired_results"]), signature,
                 int(eligible), _now(), cycle_id),
            )
            # Keep distinct recipes in the parent pool. Preserve every pending proposal independently.
            signatures = set()
            for variant in _pool(conn, revision, row["model"]):
                recipe = tuple(sorted(variant["recipe"]))
                if len(signatures) >= PARENT_LIMIT or recipe in signatures:
                    conn.execute(
                        "UPDATE discovery_cycles SET retained=0,status=CASE WHEN status='kept' THEN 'pruned' "
                        "ELSE status END WHERE id=?", (variant["id"],),
                    )
                else:
                    signatures.add(recipe)
            conn.execute(
                "INSERT INTO discovery_totals VALUES (?,1,?) ON CONFLICT(revision) DO UPDATE SET "
                "cycles=cycles+1, replies=replies+excluded.replies", (revision, row["calls"]),
            )
            status = conn.execute("SELECT status FROM discovery_cycles WHERE id=?", (cycle_id,)).fetchone()[0]
            if campaign:
                best = _candidate(conn, campaign["best_id"])
                best_id = cycle_id if on_target and (not best or _fitness(result) > _fitness(best)) else campaign["best_id"]
                won = status == "proposal" and focused_win
                blocker = "" if won else _campaign_blocker(result, prior_loss, prior_review)
                if not on_target:
                    blocker = "This result did not test the focused objective with the current evaluation protocol."
                parked = on_target and result.get("campaign_saturated") and not won
                if parked:
                    blocker = (blocker + " " + result.get("saturation_reason", "")).strip()
                reference_id = campaign["parent_id"]
                if status == "kept" and on_target and not result.get("parent_losses"):
                    # A partial material gain becomes the reference for the next distinct
                    # challenger. Its matched comparison still always includes live Violett.
                    reference_id = cycle_id
                conn.execute(
                    "UPDATE discovery_campaigns SET attempts=attempts+1,calls=calls+?,updated=?,best_id=?,"
                    "blocker=?,status=?,winner_id=?,parent_id=? WHERE id=? AND status='active'",
                    (row["calls"], _now(), best_id, blocker, "won" if won else "parked" if parked else "active",
                     cycle_id if won else None, reference_id, campaign["id"]),
                )
                if parked:
                    self.record(conn, "discovery", "Parked the objective after testing available material changes.",
                                {"campaign_id": campaign["id"], "reason": blocker})
                if won:
                    self.record(conn, "discovery", f"Challenger {row['attempt']} met the objective {campaign['title']}.",
                                {"campaign_id": campaign["id"], "winner_id": cycle_id})
            self.record(conn, "discovery", f"Cycle {row['sequence']} {status}. {result['objective_summary']}",
                        {"discovery_id": cycle_id, "revision": revision, "sequence": row["sequence"]})
            self._trim_discovery(conn, cycle_id)
            return True

    @staticmethod
    def _trim_discovery(conn, cycle_id):
        cutoff = cycle_id - DETAIL_CYCLES
        if cutoff < 1:
            return
        conn.execute(
            "UPDATE discovery_cycles SET evidence=NULL WHERE id<=? AND evidence IS NOT NULL "
            "AND retained=0 AND status NOT IN ('proposal','approved','rejected','withdrawn','setback','archived') "
            "AND NOT EXISTS (SELECT 1 FROM discovery_campaigns c WHERE c.status IN ('active','parked') "
            "AND c.revision=discovery_cycles.revision AND c.model=discovery_cycles.model "
            "AND discovery_cycles.id IN (c.best_id,c.parent_id))", (cutoff,),
        )
        since = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds")
        conn.execute(
            "DELETE FROM events INDEXED BY discovery_event_idx WHERE json_type(data,'$.discovery_id')='integer' AND "
            "json_extract(data,'$.discovery_id')<=? AND time<? AND kind IN ('round','gpu','inference')",
            (cutoff, since),
        )

    @staticmethod
    def _discovery_snapshot(conn, spec):
        revision = spec["revision"]
        row = conn.execute(
            f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE revision=? ORDER BY id DESC LIMIT 1", (revision,),
        ).fetchone()
        totals = conn.execute("SELECT cycles,replies FROM discovery_totals WHERE revision=?", (revision,)).fetchone()
        view = {"active": None, "recent": [], "shortlist": [], "proposals": [], "campaign": None, "previous_campaign": None,
                "archived_proposals": [], "archived_proposal_count": 0, "parked_campaigns": [],
                "totals": dict(totals) if totals else {"cycles": 0, "replies": 0}}
        if not row:
            return view
        model = row["model"]
        # Resuming an older parked objective must immediately replace the display.
        campaigns = conn.execute("SELECT * FROM discovery_campaigns WHERE revision=? AND model=? "
                                 "ORDER BY (status='active') DESC,updated DESC,id DESC LIMIT 2",
                                 (revision, model)).fetchall()
        if campaigns:
            view["campaign"] = _campaign_record(conn, campaigns[0])
        if len(campaigns) > 1:
            previous = campaigns[1]
            view["previous_campaign"] = {**dict(previous), "winner": _candidate(conn, previous["winner_id"])}
        if row["status"] == "testing":
            active = _summary(row)
            active.update({
                "stage": "testing" if active.get("done") else "planning",
                "phase": spec["phase"],
                "working": bool(spec["enabled"] and spec["owner"] and spec["phase"].startswith("Discovery")),
            })
            active.setdefault("done", 0)
            active.setdefault("total", 0)
            view["active"] = active
            if view["campaign"] and active["campaign_id"] == view["campaign"]["id"]:
                view["campaign"]["attempt"] = active["attempt"]
        view["recent"] = _recent(conn, revision, model)
        view["parked_campaigns"] = [dict(c) for c in conn.execute(
            "SELECT id,title,skill,attempts,blocker FROM discovery_campaigns WHERE revision=? AND model=? "
            "AND status='parked' ORDER BY updated DESC,id", (revision, model))]
        archive = "FROM discovery_cycles WHERE revision=? AND status='archived' AND json_extract(summary,'$.archived_from')='proposal'"
        view["archived_proposals"] = [_summary(r) for r in conn.execute(
            f"SELECT {SUMMARY_FIELDS} {archive} ORDER BY id DESC LIMIT 12", (revision,))]
        view["archived_proposal_count"] = conn.execute("SELECT COUNT(*) " + archive, (revision,)).fetchone()[0]
        view["shortlist"] = _pool(conn, revision, model)
        view["proposals"] = [_summary(proposal) for proposal in conn.execute(
            f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE revision=? AND model=? AND status='proposal' "
            "ORDER BY json_extract(summary,'$.heldout_wins') DESC,id DESC", (revision, model),
        )]
        return view

    def discovery_detail(self, cycle_id):
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {SUMMARY_FIELDS},evidence FROM discovery_cycles WHERE id=?", (cycle_id,),
            ).fetchone()
        if row is None:
            return None
        detail = _summary(row)
        evidence = detail.pop("evidence")
        detail["paired_results"] = json.loads(evidence) if evidence else []
        return detail

    def _review_discovery(self, conn, action, cycle_id, spec):
        from violett.evolution_store import ReviewError

        revision = spec["revision"]
        row = conn.execute(
            f"SELECT {SUMMARY_FIELDS} FROM discovery_cycles WHERE id=? AND revision=? AND status='proposal' AND "
            "model=(SELECT model FROM discovery_cycles WHERE revision=? ORDER BY id DESC LIMIT 1)",
            (cycle_id, revision, revision),
        ).fetchone()
        if not row:
            raise ReviewError("This discovery proposal is no longer available for review.")
        candidate = _summary(row)
        status = "approved" if action == "approve" else "rejected"
        conn.execute("UPDATE discovery_cycles SET status=?,retained=0 WHERE id=?", (status, cycle_id))
        if action == "reject":
            conn.execute("UPDATE discovery_campaigns SET status='parked',updated=?,winner_id=NULL,blocker=? "
                         "WHERE status='won' AND winner_id=?", (_now(), "Mark rejected the winning proposal. "
                         "Other eligible changes can still be tested.", cycle_id))
        self.record(conn, "review", f"{status.title()} {candidate['name']} from discovery cycle {candidate['sequence']}.",
                    {"discovery_id": cycle_id, "recipe": candidate["recipe"], "revision": revision})
        return candidate
