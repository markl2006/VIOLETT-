"""Durable cohort scheduling, matched evidence and reversible local model versions."""

import json
import secrets
import time
from datetime import datetime, timezone

from violett.assistant_benchmarks import BENCHMARK_VERSION
from violett.discovery_cases import passes


COHORT_SIZE = 18
RECHECK_SIZE = 8
PROTOCOL_VERSION = 2

TOURNAMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS tournament_runs (
    id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, model TEXT NOT NULL, protocol TEXT NOT NULL,
    capabilities TEXT NOT NULL, feedback_marker INTEGER NOT NULL, baseline TEXT NOT NULL,
    status TEXT NOT NULL, stage TEXT NOT NULL, cohort INTEGER NOT NULL, reason TEXT NOT NULL,
    created TEXT NOT NULL, updated TEXT NOT NULL, parent_run_id INTEGER, prior_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tournament_run_revision ON tournament_runs(revision,id);
CREATE TABLE IF NOT EXISTS tournament_entrants (
    run_id INTEGER NOT NULL, id TEXT NOT NULL, position INTEGER NOT NULL, cohort INTEGER NOT NULL,
    name TEXT NOT NULL, rationale TEXT NOT NULL, recipe TEXT NOT NULL, status TEXT NOT NULL,
    stage TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, summaries TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(run_id,id)
);
CREATE INDEX IF NOT EXISTS tournament_queue ON tournament_entrants(run_id,cohort,status,done,position);
CREATE TABLE IF NOT EXISTS tournament_cases (
    run_id INTEGER NOT NULL, stage TEXT NOT NULL, idx INTEGER NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY(run_id,stage,idx)
);
CREATE TABLE IF NOT EXISTS tournament_answers (
    run_id INTEGER NOT NULL, entrant TEXT NOT NULL, stage TEXT NOT NULL, idx INTEGER NOT NULL,
    answer TEXT NOT NULL, reused INTEGER NOT NULL, PRIMARY KEY(run_id,entrant,stage,idx)
);
CREATE TABLE IF NOT EXISTS tournament_preparations (
    run_id INTEGER NOT NULL, entrant TEXT NOT NULL, stage TEXT NOT NULL, idx INTEGER NOT NULL,
    data TEXT NOT NULL, PRIMARY KEY(run_id,entrant,stage,idx)
);
CREATE TABLE IF NOT EXISTS tournament_cache (
    run_id INTEGER NOT NULL, key TEXT NOT NULL, answer TEXT NOT NULL, PRIMARY KEY(run_id,key)
);
CREATE TABLE IF NOT EXISTS tournament_versions (
    revision INTEGER PRIMARY KEY, previous_revision INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
    reason TEXT NOT NULL, created TEXT NOT NULL, recipe TEXT NOT NULL, previous_recipe TEXT NOT NULL,
    run_id INTEGER, candidate_id TEXT, evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tournament_exclusions (recipe TEXT PRIMARY KEY, reason TEXT NOT NULL);
"""


def initialize_tournaments(conn):
    conn.execute("BEGIN IMMEDIATE")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(tournament_runs)")}
    if "parent_run_id" not in columns:
        conn.execute("ALTER TABLE tournament_runs ADD COLUMN parent_run_id INTEGER")
    if "prior_count" not in columns:
        conn.execute("ALTER TABLE tournament_runs ADD COLUMN prior_count INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS tournament_single_recheck ON tournament_runs(parent_run_id) "
                 "WHERE parent_run_id IS NOT NULL")
    conn.execute("UPDATE lab SET next_at=0,phase='Ready for updated project handoff trials' WHERE enabled=1 "
                 "AND owner IS NULL AND (SELECT protocol FROM tournament_runs WHERE revision=lab.revision "
                 "ORDER BY id DESC LIMIT 1)!=?", (_version(),))
    conn.commit()


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _owner(conn, owner, revision):
    return conn.execute(
        "SELECT * FROM lab WHERE id=1 AND owner=? AND revision=? AND enabled=1 AND lease>?",
        (owner, revision, time.time()),
    ).fetchone()


def _version():
    return f"{PROTOCOL_VERSION}:{BENCHMARK_VERSION}"


def _stage_size(conn, run, stage):
    return conn.execute("SELECT COUNT(*) FROM tournament_cases WHERE run_id=? AND stage=?", (run, stage)).fetchone()[0]


def _panel_key(stage, cohort):
    return stage if stage == "screen" or cohort == 1 else f"{stage}-{cohort}"


def _panel(conn, run, stage):
    return [json.loads(r[0]) for r in conn.execute(
        "SELECT data FROM tournament_cases WHERE run_id=? AND stage=? ORDER BY idx", (run, stage))]


def _seen_questions(conn, run_id):
    if run_id is None:
        return set()
    return {r[0] for r in conn.execute(
        "SELECT json_extract(data,'$.question') FROM tournament_cases WHERE run_id=? OR run_id="
        "(SELECT parent_run_id FROM tournament_runs WHERE id=?)", (run_id, run_id))}


def _answers(conn, run, stage, entrant, cases):
    return {cases[r["idx"]]["id"]: {**json.loads(r["answer"]), "reused": bool(r["reused"])} for r in conn.execute(
        "SELECT idx,answer,reused FROM tournament_answers WHERE run_id=? AND stage=? AND entrant=?", (run, stage, entrant))}


def _has_answer(conn, work, entrant):
    return conn.execute("SELECT answer FROM tournament_answers WHERE run_id=? AND entrant=? AND stage=? AND idx=?",
                        (work["id"], entrant, work["panel_key"], work["case_index"])).fetchone()


def _eligible_work(conn, owner, revision, work, role):
    if role not in ("baseline", "candidate") or not _owner(conn, owner, revision):
        return False
    return conn.execute(
        "SELECT 1 FROM tournament_runs r JOIN tournament_entrants e ON e.run_id=r.id "
        "WHERE r.id=? AND r.revision=? AND r.status='running' AND e.id=? AND e.status='competing' "
        "AND e.stage=r.stage AND e.stage=? AND e.cohort=r.cohort AND e.done=?",
        (work["id"], revision, work["candidate_id"], work["stage"], work["case_index"]),
    ).fetchone() is not None


def record_version(conn, previous, recipe, kind, name, reason, *, run_id=None, candidate_id=None, evidence=None):
    conn.execute(
        "INSERT INTO tournament_versions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (previous["revision"] + 1, previous["revision"], kind, name, reason, _now(), _json(recipe),
         _json(previous["recipe"]), run_id, candidate_id, _json(evidence or {})),
    )
    if kind == "rollback":
        conn.execute("INSERT OR REPLACE INTO tournament_exclusions VALUES(?,?)",
                     (_json(previous["recipe"]), "Previously rolled back by Mark"))
    if kind == "manual":
        conn.execute("DELETE FROM tournament_exclusions WHERE recipe=?", (_json(recipe),))
    conn.execute("UPDATE tournament_runs SET status='superseded', updated=?,reason='Live Violett changed version.' "
                 "WHERE revision=? AND status IN ('running','exhausted')", (_now(), previous["revision"]))


class TournamentStore:
    def _create_tournament(self, conn, settings, model, capabilities, marker, parent_run_id=None):
        from violett.tournament_protocol import OBJECTIVE, STAGES, build_panels, candidate_lineup, prioritize_lineup

        recipe = json.loads(settings["recipe"])
        excluded = {r[0] for r in conn.execute("SELECT recipe FROM tournament_exclusions")}
        lineup = [c for c in candidate_lineup(recipe, capabilities)
                  if c["recipe"] != recipe and _json(c["recipe"]) not in excluded]
        lineup = prioritize_lineup(lineup, [], recipe)
        prior_count = 0
        reason = "Comparing the first group with live Violett." if lineup else "No eligible changes are available."
        if parent_run_id is not None:
            prior = {r["id"]: json.loads(r["summaries"]) for r in conn.execute(
                "SELECT id,summaries FROM tournament_entrants WHERE run_id=?", (parent_run_id,))}
            prior_count = len(prior)

            def strength(challenger):
                stages = prior[challenger["id"]]
                stage = next(s for s in reversed(STAGES) if s in stages)
                score = stages[stage]
                weakest = min(f["material_wins"] - f["losses"] for f in score["facets"].values())
                return (-STAGES.index(stage), score["control_losses"], -weakest,
                        score["losses"] - score["material_wins"], score["losses"])

            scored = [c for c in lineup if prior.get(c["id"])]
            # A stable sort retains method diversity when several contenders tied on every measure.
            lineup = sorted(scored, key=strength)[:RECHECK_SIZE]
            reason = (f"The first search tested {prior_count} challengers. Rechecking the strongest {len(lineup)} "
                      "on new project requests before drawing a conclusion.")
        now = _now()
        run = conn.execute(
            "INSERT INTO tournament_runs(revision,model,protocol,capabilities,feedback_marker,baseline,status,stage,"
            "cohort,reason,created,updated,parent_run_id,prior_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (settings["revision"], model, _version(), _json(capabilities), marker, _json(recipe),
             "running" if lineup else "exhausted", STAGES[0], 1, reason, now, now, parent_run_id, prior_count),
        ).lastrowid
        if lineup:
            panels = build_panels(secrets.randbits(48), exclude_questions=_seen_questions(conn, parent_run_id))
            conn.executemany("INSERT INTO tournament_cases VALUES(?,?,?,?)",
                             ((run, stage, i, _json(case)) for stage in STAGES for i, case in enumerate(panels[stage])))
            conn.executemany(
                "INSERT INTO tournament_entrants(run_id,id,position,cohort,name,rationale,recipe,status,stage) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                ((run, c["id"], i, i // COHORT_SIZE + 1, c["name"], c["rationale"], _json(c["recipe"]),
                  "competing" if i < COHORT_SIZE else "queued", STAGES[0]) for i, c in enumerate(lineup)),
            )
        self.record(conn, "tournament", reason, {"run_id": run, "entrants": len(lineup), "objective": OBJECTIVE,
                                                 "parent_run_id": parent_run_id, "prior_count": prior_count})
        return conn.execute("SELECT * FROM tournament_runs WHERE id=?", (run,)).fetchone()

    def next_tournament(self, owner, revision, model, capabilities, feedback_marker=0):
        capabilities = sorted(set(capabilities))
        marker = int(feedback_marker or 0)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            settings = _owner(conn, owner, revision)
            if not settings:
                return None
            run = conn.execute("SELECT * FROM tournament_runs WHERE revision=? ORDER BY id DESC LIMIT 1",
                               (revision,)).fetchone()
            if run and (run["protocol"] != _version() or run["model"] != model or
                        run["capabilities"] != _json(capabilities) or
                        (run["status"] == "exhausted" and marker > run["feedback_marker"])):
                conn.execute("UPDATE tournament_runs SET status='superseded',updated=? WHERE id=?", (_now(), run["id"]))
                run = None
            if not run:
                run = self._create_tournament(conn, settings, model, capabilities, marker)
            if run["status"] != "running":
                return {"waiting": True, "reason": run["reason"]}
            stage, run_id = run["stage"], run["id"]
            panel_key = _panel_key(stage, run["cohort"])
            size = _stage_size(conn, run_id, panel_key)
            candidate = conn.execute(
                "SELECT * FROM tournament_entrants WHERE run_id=? AND cohort=? AND status='competing' "
                "AND stage=? AND done<? ORDER BY done,position LIMIT 1", (run_id, run["cohort"], stage, size),
            ).fetchone()
            work = {"id": run_id, "candidate_id": candidate["id"], "name": candidate["name"], "stage": stage,
                    "cohort": run["cohort"], "panel_key": panel_key,
                    "case_index": candidate["done"], "baseline_recipe": json.loads(run["baseline"]),
                    "recipe": json.loads(candidate["recipe"])}
            case = conn.execute("SELECT data FROM tournament_cases WHERE run_id=? AND stage=? AND idx=?",
                                (run_id, panel_key, work["case_index"])).fetchone()
            baseline = _has_answer(conn, work, "")
            prep = conn.execute(
                "SELECT entrant,data FROM tournament_preparations WHERE run_id=? AND stage=? AND idx=? AND entrant IN ('',?)",
                (run_id, panel_key, work["case_index"], candidate["id"]),
            )
            work.update(case=json.loads(case[0]), baseline=json.loads(baseline[0]) if baseline else None,
                        preparation={"candidate" if r["entrant"] else "baseline": json.loads(r["data"]) for r in prep})
            return work

    def tournament_cached_answer(self, work, cache_key):
        with self.connect() as conn:
            row = conn.execute("SELECT answer FROM tournament_cache WHERE run_id=? AND key=?",
                               (work["id"], cache_key)).fetchone()
            return json.loads(row[0]) if row else None

    def save_tournament_preparation(self, owner, revision, work, role, preparation):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _eligible_work(conn, owner, revision, work, role):
                return False
            entrant = "" if role == "baseline" else work["candidate_id"]
            if not _has_answer(conn, work, entrant):
                conn.execute("INSERT OR IGNORE INTO tournament_preparations VALUES(?,?,?,?,?)",
                             (work["id"], entrant, work["panel_key"], work["case_index"], _json(preparation)))
            return True

    def save_tournament_answer(self, owner, revision, work, role, answer, cache_key=None, reused=False):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _eligible_work(conn, owner, revision, work, role):
                return False
            entrant = "" if role == "baseline" else work["candidate_id"]
            if entrant and not _has_answer(conn, work, ""):
                return False
            ident = (work["id"], entrant, work["panel_key"], work["case_index"])
            encoded = _json(answer)
            observed = {**answer, "passed": passes(work["case"], answer["reply"])}
            if not entrant:
                observed["reference_for"] = work["candidate_id"]
            written = conn.execute("INSERT OR IGNORE INTO tournament_answers VALUES(?,?,?,?,?,?)",
                                   (*ident, _json(observed), int(reused))).rowcount
            if not written:
                return True
            if cache_key:
                conn.execute("INSERT OR IGNORE INTO tournament_cache VALUES(?,?,?)", (work["id"], cache_key, encoded))
            conn.execute("DELETE FROM tournament_preparations WHERE run_id=? AND entrant=? AND stage=? AND idx=?", ident)
            if entrant:
                conn.execute("UPDATE tournament_entrants SET done=done+1 WHERE run_id=? AND id=?", (work["id"], entrant))
                if work["case_index"] + 1 == _stage_size(conn, work["id"], work["panel_key"]):
                    self._finish_tournament_entrant(conn, work, revision)
            return True

    def _finish_tournament_entrant(self, conn, work, revision):
        from violett.tournament_protocol import STAGES, rank_survivors, stage_summary

        run, stage, entrant = work["id"], work["stage"], work["candidate_id"]
        panel_key = work["panel_key"]
        cases = _panel(conn, run, panel_key)
        summary = stage_summary(stage, cases, _answers(conn, run, panel_key, "", cases), _answers(conn, run, panel_key, entrant, cases))
        conn.execute("UPDATE tournament_entrants SET summaries=json_set(summaries,?,json(?)),status='scored' "
                     "WHERE run_id=? AND id=?", ("$." + stage, _json(summary), run, entrant))
        current = conn.execute("SELECT * FROM tournament_runs WHERE id=?", (run,)).fetchone()
        peers = conn.execute("SELECT * FROM tournament_entrants WHERE run_id=? AND cohort=? AND stage=? "
                             "AND status IN ('competing','scored') ORDER BY position",
                             (run, current["cohort"], stage)).fetchall()
        if any(p["status"] == "competing" for p in peers):
            return
        summaries = {p["id"]: json.loads(p["summaries"])[stage] for p in peers}
        winners = rank_survivors(stage, summaries)
        for key, result in summaries.items():
            if result["qualified"] and key not in winners:
                result["reason"] = "Cleared the checks. Other challengers ranked higher for the available places."
                conn.execute("UPDATE tournament_entrants SET summaries=json_set(summaries,?,json(?)) WHERE run_id=? AND id=?",
                             ("$." + stage, _json(result), run, key))
        conn.execute("UPDATE tournament_entrants SET status='retired' WHERE run_id=? AND cohort=? AND status='scored'",
                     (run, current["cohort"]))
        self.record(conn, "tournament", f"Finished {stage}. {len(winners)} of {len(peers)} advanced.",
                    {"run_id": run, "cohort": current["cohort"], "stage": stage, "survivors": winners})
        if winners and stage == STAGES[-1]:
            winner = next(p for p in peers if p["id"] == winners[0])
            evidence = json.loads(winner["summaries"])
            if not all(evidence.get(s, {}).get("qualified") for s in STAGES):
                raise ValueError("Each stage must qualify before installation")
            conn.execute("UPDATE tournament_entrants SET status='installed' WHERE run_id=? AND id=?", (run, winner["id"]))
            conn.execute("UPDATE tournament_entrants SET status='superseded' WHERE run_id=? AND status='queued'", (run,))
            reason = "Won across all three skills on both fresh rounds and preserved the passing checks."
            conn.execute("UPDATE tournament_runs SET status='installed',reason=?,updated=? WHERE id=?", (reason, _now(), run))
            settings = self._settings(conn)
            if settings["revision"] != revision:
                raise ValueError("Live version changed during comparison")
            self.record(conn, "proposal", "Project handoff challenger qualified for automatic installation.",
                        {"run_id": run, "candidate_id": winner["id"], "revision": revision, "reason": reason})
            self._apply_version(conn, settings, json.loads(winner["recipe"]), "automatic", winner["name"], reason,
                                run_id=run, candidate_id=winner["id"], evidence=evidence)
        elif winners:
            next_stage = STAGES[STAGES.index(stage) + 1]
            self._ensure_fresh_panel(conn, run, current["cohort"], next_stage)
            conn.executemany("UPDATE tournament_entrants SET stage=?,done=0,status='competing' WHERE run_id=? AND id=?",
                             ((next_stage, run, candidate) for candidate in winners))
            conn.execute("UPDATE tournament_runs SET stage=?,updated=?,reason=? WHERE id=?",
                         (next_stage, _now(), "Survivors are being checked on a fresh set of project requests.", run))
        else:
            following = current["cohort"] + 1
            self._prioritize_queue(conn, current)
            n = conn.execute("UPDATE tournament_entrants SET status='competing' WHERE run_id=? AND cohort=? "
                             "AND status='queued'", (run, following)).rowcount
            if n:
                conn.execute("UPDATE tournament_runs SET cohort=?,stage=?,reason=?,updated=? WHERE id=?",
                             (following, STAGES[0], "Testing the next group on the same project goal.", _now(), run))
            else:
                if current["parent_run_id"] is None:
                    reason = "The first search finished. Its strongest challengers advance to an independent recheck."
                    conn.execute("UPDATE tournament_runs SET status='rechecked',reason=?,updated=? WHERE id=?", (reason, _now(), run))
                    settings = conn.execute("SELECT * FROM lab WHERE id=1").fetchone()
                    self._create_tournament(conn, settings, current["model"], json.loads(current["capabilities"]),
                                            current["feedback_marker"], parent_run_id=run)
                else:
                    reason = (f"The search tested {current['prior_count']} challengers and rechecked the closest contenders. "
                              "None sustained the required improvement on this goal.")
                    conn.execute("UPDATE tournament_runs SET status='exhausted',reason=?,updated=? WHERE id=?", (reason, _now(), run))
                    self.record(conn, "tournament", reason, {"run_id": run, "parent_run_id": current["parent_run_id"]})

    @staticmethod
    def _ensure_fresh_panel(conn, run, cohort, stage):
        from violett.tournament_protocol import build_panels

        key = _panel_key(stage, cohort)
        if _stage_size(conn, run, key):
            return
        seen = _seen_questions(conn, run)
        panel = build_panels(secrets.randbits(48), exclude_questions=seen)[stage]
        conn.executemany("INSERT INTO tournament_cases VALUES(?,?,?,?)",
                         ((run, key, index, _json(case)) for index, case in enumerate(panel)))

    @staticmethod
    def _prioritize_queue(conn, run):
        from violett.tournament_protocol import prioritize_lineup

        rows = conn.execute("SELECT id,recipe,summaries,status FROM tournament_entrants WHERE run_id=? ORDER BY position", (run["id"],))
        waiting, observations = [], []
        for row in rows:
            recipe = json.loads(row["recipe"])
            if row["status"] == "queued":
                waiting.append({"id": row["id"], "recipe": recipe})
            else:
                summary = json.loads(row["summaries"]).get("screen")
                if summary:
                    observations.append({"recipe": recipe, "summary": summary, "panel_id": run["id"]})
        if waiting:
            ordered = prioritize_lineup(waiting, observations, json.loads(run["baseline"]))
            offset = run["cohort"] * COHORT_SIZE
            conn.executemany("UPDATE tournament_entrants SET position=?,cohort=? WHERE run_id=? AND id=?",
                             ((offset + i, run["cohort"] + 1 + i // COHORT_SIZE, run["id"], c["id"])
                              for i, c in enumerate(ordered)))

    def _tournament_snapshot(self, conn, revision):
        from violett.tournament_protocol import FACETS, OBJECTIVE, STAGES

        run = conn.execute("SELECT * FROM tournament_runs WHERE revision=? ORDER BY id DESC LIMIT 1", (revision,)).fetchone()
        versions = []
        for row in conn.execute("SELECT revision,previous_revision,kind,name,reason,created,run_id,candidate_id,evidence "
                                "FROM tournament_versions ORDER BY revision DESC LIMIT 25"):
            versions.append({**dict(row), "evidence": json.loads(row["evidence"])})
        counts = {"total": 0, "competing": 0, "queued": 0, "advanced": 0, "retired": 0}
        view = {"objective": OBJECTIVE, "facets": FACETS, "status": "ready", "reason": "", "revision": revision,
                "kind": "search", "parent_run_id": None, "prior_count": 0,
                "stage": None, "run_id": None, "cohort": 0, "counts": counts, "challengers": [],
                "progress": {"done": 0, "total": 0}, "versions": versions}
        if not run:
            return view
        run_id = run["id"]
        sizes = {r[0]: r[1] for r in conn.execute("SELECT stage,COUNT(*) FROM tournament_cases WHERE run_id=? GROUP BY stage", (run_id,))}
        view.update(run_id=run_id, stage=run["stage"], cohort=run["cohort"], status=run["status"], reason=run["reason"],
                    kind="recheck" if run["parent_run_id"] is not None else "search",
                    parent_run_id=run["parent_run_id"], prior_count=run["prior_count"])
        for candidate in conn.execute("SELECT * FROM tournament_entrants WHERE run_id=? ORDER BY position", (run_id,)):
            summaries = json.loads(candidate["summaries"])
            stage = candidate["stage"]
            status = candidate["status"]
            if status == "scored":
                status = "competing"
            record = {"id": candidate["id"], "name": candidate["name"], "rationale": candidate["rationale"],
                      "stage": stage, "status": status, "cohort": candidate["cohort"],
                      "done": candidate["done"], "total": sizes.get(_panel_key(stage, candidate["cohort"]), 0),
                      "summary": next((summaries[s] for s in reversed(STAGES) if s in summaries), None)}
            view["challengers"].append(record)
            counts["total"] += 1
            if status in ("competing", "queued", "retired"):
                counts[status] += 1
            if status in ("competing", "installed") and stage != STAGES[0]:
                counts["advanced"] += 1
            if candidate["cohort"] == run["cohort"] and stage == run["stage"]:
                view["progress"]["done"] += candidate["done"]
                view["progress"]["total"] += record["total"]
        return view

    def tournament_candidate(self, run_id, candidate_id):
        from violett.tournament_protocol import STAGES

        with self.connect() as conn:
            conn.execute("BEGIN")
            entrant = conn.execute("SELECT * FROM tournament_entrants WHERE run_id=? AND id=?", (run_id, candidate_id)).fetchone()
            if not entrant:
                return None
            view = {"id": entrant["id"], "run_id": run_id, "name": entrant["name"], "rationale": entrant["rationale"],
                    "recipe": json.loads(entrant["recipe"]), "stages": []}
            scores = json.loads(entrant["summaries"])
            for stage in STAGES:
                key = _panel_key(stage, entrant["cohort"])
                cases = _panel(conn, run_id, key)
                baseline = _answers(conn, run_id, key, "", cases)
                answers = _answers(conn, run_id, key, candidate_id, cases)
                if not answers:
                    continue
                pairs = []
                for case in cases:
                    key = case["id"]
                    if key not in answers:
                        continue
                    live, changed = baseline[key], answers[key]
                    live["shared_reference"] = True
                    origin = live.pop("reference_for", None)
                    live["reused"] = live["reused"] or (origin is not None and origin != candidate_id)
                    pairs.append({"case": case.get("case", case["question"]), "question": case["question"],
                                  "expected": case["expected"], "skill": case["skill"], "baseline": live, "candidate": changed,
                                  "baseline_passed": live["passed"] if "passed" in live else passes(case, live["reply"]),
                                  "candidate_passed": changed["passed"] if "passed" in changed else passes(case, changed["reply"])})
                view["stages"].append({"stage": stage, "comparisons": pairs, "summary": scores.get(stage)})
            return view
