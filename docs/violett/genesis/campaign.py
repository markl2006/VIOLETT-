"""Bounded retrieval campaigns. Only the supervisor can write scores, select parents or change state."""

import asyncio
import json
import secrets
import time

from . import evaluation
from .retrieval import program_schema, recipe, validate_program
from .store import FAMILIES, _event, _insert_variant, _load, _memory, _usage, digest, encode


class LostLease(Exception):
    pass


class BudgetReached(Exception):
    pass


class InferenceInterrupted(Exception):
    """An admitted local generation yielded before it produced a complete program."""


_IN, _OUT, _MS = 2600, 384, 30000
_LEASE_SECONDS = 90


def _best(rows):
    # Selection can consult the public development split only. Tie-breaks are stable.
    return max(rows, key=lambda row: (json.loads(row["metrics"])["accuracy"], -row["id"]))


def _complementary_parent(rows):
    best = _best(rows)
    missed = {j["id"] for j in json.loads(best["receipt"])["judgments"] if not j["correct"]}
    def recovered(row):
        return sum(j["id"] in missed and j["correct"] for j in json.loads(row["receipt"])["judgments"])
    alternative = max(rows, key=lambda row: (recovered(row), json.loads(row["metrics"])["accuracy"], -row["id"]))
    return alternative if recovered(alternative) else best


def _advance(store, db, campaign):
    """Add the next generation or freeze one finalist per strategy before opening either private panel."""
    cid = campaign["id"]
    rows = db.execute("SELECT * FROM variants WHERE campaign_id=? ORDER BY ordinal", (cid,)).fetchall()
    if any(r["status"] in ("queued", "working") for r in rows):
        return
    base = rows[0]
    if base["status"] != "completed":
        store._close(db, cid, "failed", "The frozen baseline could not be measured. No comparison was accepted.")
        return
    measured = [r for r in rows if r["status"] == "completed" and r["arm"] != "baseline"]
    evolution = [r for r in measured if r["arm"] == "evolution"]
    controls = [r for r in measured if r["arm"] == "control"]
    ordinals = {r["ordinal"] for r in rows}
    if 4 not in ordinals and campaign["mode"] == "qwen" and controls:
        parent = _best(controls)
        _insert_variant(db, cid, "control", "open", parent["id"], 1, 4)
        return
    if campaign["budget"]["generations"] > 1 and 5 not in ordinals and evolution:
        parent = _complementary_parent(evolution)
        _insert_variant(db, cid, "evolution", "hybrid", parent["id"], 2, 5)
        _event(db, "Selected an ancestor using development evidence for a combined retrieval hypothesis.", cid, parent["id"])
        if controls:
            _insert_variant(db, cid, "control", "open", _best(controls)["id"], 2, 6)
        return
    if not measured:
        store._close(db, cid, "failed", "No alternative produced a valid implementation for independent comparison.")
        return
    if all(r["confirmation"] is None for r in rows) and base["stage"] != "Validation failed":
        selected = [base] + [_best(candidates) for candidates in (evolution, controls) if candidates]
        for row in selected:
            db.execute("UPDATE variants SET status='queued',stage='Independent validation',confirmation=? WHERE id=?",
                       (encode({"selected_on": "development"}), row["id"]))
        _event(db, "Froze the development finalists before opening the independent panels.", cid)
        return
    finalists = [r for r in rows if r["confirmation"] is not None]
    if not all(r["status"] == "completed" and "confirmation" in json.loads(r["confirmation"]) for r in finalists):
        store._close(db, cid, "failed", "Independent validation was incomplete. No discovery was declared.")
        return
    parts = []
    for r in finalists:
        validation = json.loads(r["confirmation"])
        acc = validation["confirmation"]["metrics"]["accuracy"]
        parts.append(f"{r['name']} {acc:.1%}")
    explanation = "Independent confirmation grounded accuracy: " + ", ".join(parts) + ". "
    if campaign["mode"] == "reference":
        explanation += "Trusted reference implementations. No coding-agent comparison was run."
    elif not controls or not evolution:
        explanation += "One strategy lacked a valid candidate. The workflow comparison is incomplete."
    else:
        experimental, conventional = (_best(group) for group in (evolution, controls))
        exp_result, ctrl_result = (json.loads(r["confirmation"])["confirmation"] for r in (experimental, conventional))
        comparison = evaluation.compare(ctrl_result, exp_result)
        explanation += (f"Evolutionary vs single-agent paired difference {comparison['delta']:+.1%} "
                        f"(95% interval {comparison['lower']:+.1%} to {comparison['upper']:+.1%}). "
                        "One authoring seed; workflow superiority is unconfirmed.")
    store._close(db, cid, "completed", explanation)


def _claim(store):
    now = time.time()
    with store.connect(write=True) as db:
        row = db.execute("SELECT * FROM campaigns WHERE status='running'").fetchone()
        if not row:
            return None
        c = _load(row, ("baseline", "budget", "suite"))
        if now - c["started"] >= c["budget"]["wall_seconds"]:
            store._close(db, c["id"], "cancelled", "Campaign wall-time budget reached.")
            return None
        # An orphaned admission counts against the budget until independently settled.
        expired = db.execute("SELECT id,attempts FROM variants WHERE campaign_id=? AND status='working' AND expires<?",
                             (c["id"], now)).fetchall()
        for orphan in expired:
            retry = orphan["attempts"] < 2
            db.execute("UPDATE variants SET status=?,lease=NULL,expires=NULL,reason=? WHERE id=?",
                       ("queued" if retry else "failed", "The previous worker lease expired.", orphan["id"]))
            _event(db, "A worker lease expired. Its outstanding reservation was retained.", c["id"], orphan["id"])
        _advance(store, db, c)
        active = db.execute("SELECT COUNT(*) FROM variants WHERE campaign_id=? AND status='working'", (c["id"],)).fetchone()[0]
        if active >= c["budget"]["workers"]:
            return None
        row = db.execute("""SELECT v.* FROM variants v LEFT JOIN variants p ON p.id=v.parent_id
            WHERE v.campaign_id=? AND v.status='queued' AND (p.id IS NULL OR p.receipt IS NOT NULL)
            AND (v.arm='baseline' OR EXISTS(SELECT 1 FROM variants b
                 WHERE b.campaign_id=v.campaign_id AND b.arm='baseline' AND b.receipt IS NOT NULL))
            AND (v.confirmation IS NULL OR v.arm='baseline' OR EXISTS(
               SELECT 1 FROM variants b WHERE b.campaign_id=v.campaign_id AND b.arm='baseline'
               AND b.status='completed' AND b.confirmation IS NOT NULL))
            ORDER BY v.ordinal LIMIT 1""", (c["id"],)).fetchone()
        if not row:
            # Failed baseline or failed independent baseline blocks every dependent trial.
            failed_base = db.execute("""SELECT 1 FROM variants WHERE campaign_id=? AND arm='baseline'
                                     AND status IN ('failed','rejected','cancelled')""", (c["id"],)).fetchone()
            if failed_base:
                store._close(db, c["id"], "failed", "The baseline failed. Dependent comparisons were cancelled.")
            return None
        lease = secrets.token_hex(16)
        stage = "Independent validation" if row["confirmation"] else "Preparing implementation"
        db.execute("""UPDATE variants SET status='working',stage=?,started=COALESCE(started,?),lease=?,expires=?,
                      attempts=attempts+1 WHERE id=?""", (stage, now, lease, now+_LEASE_SECONDS, row["id"]))
        db.execute("INSERT INTO work_log(lease,campaign_id,arm,variant_id,opened,expires) VALUES(?,?,?,?,?,?)",
                   (lease, c["id"], row["arm"], row["id"], now, now+_LEASE_SECONDS))
        _event(db, stage + " · " + row["name"], c["id"], row["id"])
        return c, _load(row, ("program", "receipt", "confirmation")), lease


def _owns(db, vid, lease):
    return db.execute("""SELECT 1 FROM variants JOIN campaigns c ON c.id=variants.campaign_id
        WHERE variants.id=? AND lease=? AND expires>? AND variants.status='working' AND c.status='running'""",
        (vid, lease, time.time())).fetchone() is not None


def _check(db, vid, lease):
    if not _owns(db, vid, lease):
        raise LostLease()


def _reserve(store, c, v, lease, call_id, seed, messages, schema):
    cap = c["budget"]
    with store.connect(write=True) as db:
        _check(db, v["id"], lease)
        if db.execute("SELECT COUNT(*) FROM calls WHERE variant_id=?", (v["id"],)).fetchone()[0] >= 8:
            raise BudgetReached("This implementation reached its limit of eight admitted model calls.")
        totals = _usage(db, c["id"])[v["arm"]]
        for metric, addition in (("prompt_tokens", _IN), ("output_tokens", _OUT), ("inference_ms", _MS)):
            if totals[metric] + totals["unresolved_" + metric] + addition > cap[metric]:
                raise BudgetReached("The strategy's " + metric.replace("_", " ") + " allowance is exhausted.")
        if totals["active_seconds"] + _MS/1000 > cap["arm_wall_seconds"]:
            raise BudgetReached("The strategy wall-time allowance is exhausted.")
        db.execute("INSERT INTO calls(lease,campaign_id,arm,variant_id,at,reserved_in,reserved_out,reserved_ms) VALUES(?,?,?,?,?,?,?,?)",
                   (call_id, c["id"], v["arm"], v["id"], time.time(), _IN, _OUT, _MS))
        db.execute("INSERT INTO author_inputs VALUES(?,?,?,?)", (call_id, seed, digest(messages), digest(schema)))


def _settle(store, lease, result):
    usage = [result.get(k) for k in ("prompt_tokens", "tokens", "duration_ms")]
    if any(type(value) is not int or value < 0 for value in usage):
        raise ValueError("Inference returned incomplete usage; its full reservation is retained.")
    with store.connect(write=True) as db:
        db.execute("UPDATE calls SET actual_in=?,actual_out=?,actual_ms=?,model=? WHERE lease=? AND actual_out IS NULL",
                   (*usage, str(result.get("model", ""))[:160], lease))
    if any(value > cap for value, cap in zip(usage, (_IN, _OUT, _MS))):
        raise BudgetReached("Measured inference exceeded its reservation. This trial was stopped.")


def _prepare_messages(store, c, v):
    with store.connect() as db:
        parent = db.execute("SELECT program,metrics,receipt FROM variants WHERE id=?", (v["parent_id"],)).fetchone()
        # Only public development measurements and previously accepted bounded source enter the model context.
        previous = db.execute("""SELECT title,body FROM memory WHERE kind='development result' AND campaign_id<?
                                 ORDER BY id DESC LIMIT 2""", (c["id"],)).fetchall()
    family = v["family"]
    schema = program_schema()
    if family != "open":
        schema["properties"]["family"] = {"enum": [family]}
    example = evaluation.author_context(c["seed"])
    # Sampler limits are enforced again by the broker using the actual model tokenizer.
    public = {"hypothesis": v["hypothesis"], "parent": json.loads(parent["program"]),
              "development_example": example, "previous_findings": [dict(r) for r in previous]}
    if v["arm"] == "control":
        public["strategy"] = "Design the best single implementation. On a revision, improve your own previous design."
    if parent["metrics"]:
        public["parent_development_accuracy"] = json.loads(parent["metrics"])["accuracy"]
    if parent["receipt"]:
        public["parent_development_cases"] = json.loads(parent["receipt"]).get("by_kind", {})
    return [{"role": "system", "content": "Author a bounded JSON retrieval implementation for fictional project notes. "
             "Combine only the allowed operators. Return the program object only."},
            {"role": "user", "content": encode(public)}], schema


async def _author(store, c, v, lease, author, cancelled):
    messages, schema = _prepare_messages(store, c, v)
    for attempt in range(2):
        call_id = lease + ":" + str(attempt)
        seed = c["seed"] + v["ordinal"] * 2 + attempt
        _reserve(store, c, v, lease, call_id, seed, messages, schema)
        call_deadline = time.time() + _MS / 1000
        try:
            result = await author(messages, max_tokens=_OUT, seed=seed,
                                  cancelled=lambda: cancelled() or time.time() >= call_deadline, response_schema=schema)
        except Exception as exc:
            if getattr(exc, "admitted", True) is False:
                with store.connect(write=True) as db:
                    db.execute("DELETE FROM calls WHERE lease=? AND actual_out IS NULL", (call_id,))
            raise
        _settle(store, call_id, result)
        if result.get("interrupted"):
            raise InferenceInterrupted()
        try:
            raw = result["reply"]
            if not isinstance(raw, str) or len(raw) > 8000:
                raise ValueError("Author output was outside the bounded program format.")
            program = validate_program(json.loads(raw))
            if program["family"] == "baseline" or v["family"] not in ("open", program["family"]):
                raise ValueError("Implement the assigned method family.")
            return program
        except ValueError as err:
            if attempt:
                raise
            messages += [{"role": "assistant", "content": str(result.get("reply", ""))[:900]},
                         {"role": "user", "content": "Repair the retrieval implementation. " + str(err)[:300]}]


def _stage(store, v, lease, stage):
    with store.connect(write=True) as db:
        _check(db, v["id"], lease)
        db.execute("UPDATE variants SET stage=?,expires=? WHERE id=?", (stage, time.time()+_LEASE_SECONDS, v["id"]))
        db.execute("UPDATE work_log SET expires=? WHERE lease=?", (time.time()+_LEASE_SECONDS, lease))


def _parent_commit(store, c, v):
    commit = c["baseline"].get("source_commit")
    with store.connect() as db:
        row = db.execute("SELECT receipt FROM variants WHERE id=?", (v["parent_id"],)).fetchone()
        if row and row[0]:
            commit = json.loads(row[0]).get("source_commit") or commit
    return commit


def _save_program(store, c, v, lease, program):
    with store.connect(write=True) as db:
        _check(db, v["id"], lease)
        key = digest(program)
        duplicate = db.execute("""SELECT id FROM variants WHERE campaign_id=? AND arm=? AND source_hash=? AND id!=?
                                  AND status='completed' ORDER BY id LIMIT 1""", (c["id"], v["arm"], key, v["id"])).fetchone()
        db.execute("UPDATE variants SET program=?,source_hash=? WHERE id=?", (encode(program), key, v["id"]))
        if duplicate:
            reason = "Identical implementation already measured in variant " + str(duplicate[0]) + "."
            db.execute("""UPDATE variants SET status='duplicate',classification='archived',reason=?,finished=?,
                       stage='Finished',lease=NULL,expires=NULL WHERE id=?""", (reason, time.time(), v["id"]))
            _event(db, reason, c["id"], v["id"])
        return bool(duplicate)


async def run_next(store, author=None, foreground_busy=None, predictor_factory=None):
    """Run one leased variant or one frozen evaluation. No campaign starts implicitly."""
    if foreground_busy and foreground_busy():
        return False
    work = await asyncio.to_thread(_claim, store)
    if work is None:
        await asyncio.to_thread(store.flush_report)
        return False
    c, v, lease = work
    cid, vid = c["id"], v["id"]
    last_check = 0
    valid = True
    deadline = min(c["started"] + c["budget"]["wall_seconds"], time.time() + 60)

    def cancelled():
        nonlocal valid, last_check
        if time.time() >= deadline:
            return True
        if valid and time.monotonic() >= last_check + 0.05:
            last_check = time.monotonic()
            with store.connect() as db:
                valid = _owns(db, vid, lease)
                if valid and v["arm"] != "baseline":
                    valid = _usage(db, cid)[v["arm"]]["active_seconds"] < c["budget"]["arm_wall_seconds"]
        return not valid

    try:
        if digest(evaluation.suite_manifest(seed=c["seed"])) != digest(c["suite"]):
            raise ValueError("The independent fixture or evaluator manifest changed.")
        if predictor_factory is None:
            from .isolation import worker_factory
            predictor_factory = worker_factory(store.path.parent / "workspaces", cancelled=cancelled,
                                               expected_hashes=c["baseline"].get("files"))

        def evaluate(program, split):
            return evaluation.evaluate(program, seed=c["seed"], split=split, cancelled=cancelled, predictor_factory=predictor_factory)

        if v["confirmation"] is not None:
            validation = v["confirmation"]
            for split in ("holdout", "confirmation"):
                if split in validation:
                    continue
                _stage(store, v, lease, "Evaluating " + split)
                deadline = min(c["started"] + c["budget"]["wall_seconds"], time.time() + 60)
                report = await asyncio.to_thread(evaluate, v["program"], split)
                with store.connect(write=True) as db:
                    _check(db, vid, lease)
                    validation[split] = report
                    if v["arm"] != "baseline":
                        other = db.execute("SELECT confirmation FROM variants WHERE campaign_id=? AND arm='baseline'", (cid,)).fetchone()
                        validation[split + "_comparison"] = evaluation.compare(json.loads(other[0])[split], report)
                    db.execute("UPDATE variants SET confirmation=? WHERE id=?", (encode(validation), vid))
            conclusion = "Completed both independent panels. Production release gates remain unverified."
            if v["arm"] != "baseline":
                evidence = validation["confirmation_comparison"]
                missed = [k.replace("_", " ") for k, passing in evidence["gates"].items() if not passing]
                conclusion = "Independent confirmation. " + evidence["message"]
                if missed:
                    conclusion += " Unmet research thresholds: " + ", ".join(missed) + "."
                else:
                    conclusion += " All synthetic comparison thresholds passed."
            with store.connect(write=True) as db:
                _check(db, vid, lease)
                classification = v["classification"]
                if v["arm"] != "baseline" and all(validation[s+"_comparison"]["improved"] for s in ("holdout","confirmation")):
                    classification = "elite"
                    db.execute("""INSERT INTO releases(campaign_id,variant_id,stage,digest,decision,at)
                        VALUES(?,?,'research_evidence',?,'Staging and explicit approval required',?)""",
                        (cid, vid, v["source_hash"], time.time()))
                db.execute("""UPDATE variants SET status='completed',reason=?,classification=?,stage='Finished',finished=?,lease=NULL,
                              expires=NULL WHERE id=?""", (conclusion, classification, time.time(), vid))
                _event(db, "Independent evaluation finished.", cid, vid)
                _memory(db, "independent result", v["name"], conclusion, cid, vid)
                _advance(store, db, c)
            return True

        program = v["program"]
        if program is None:
            if c["mode"] == "reference" or v["arm"] == "baseline":
                program = validate_program(recipe(v["family"]))
            else:
                if author is None:
                    raise ValueError("Local Qwen authoring is unavailable for this campaign.")
                _stage(store, v, lease, "Authoring local retrieval program")
                program = await _author(store, c, v, lease, author, cancelled)
            if _save_program(store, c, v, lease, program):
                return True
        _stage(store, v, lease, "Evaluating development examples")
        parent_commit = _parent_commit(store, c, v)
        commit = None
        if parent_commit:
            from .baseline import archive_variant
            commit = await asyncio.to_thread(archive_variant, store.path.parent, parent_commit, program)
        deadline = min(c["started"] + c["budget"]["wall_seconds"], time.time() + 60)
        receipt = await asyncio.to_thread(evaluate, program, "development")
        receipt["source_commit"] = commit
        receipt["source_hash"] = digest(program)
        receipt["implementation_origin"] = ("trusted reference" if c["mode"] == "reference" or v["arm"] == "baseline"
                                            else "local Qwen program")
        with store.connect(write=True) as db:
            _check(db, vid, lease)
            comparison = None
            classification = "baseline"
            reason = "Measured the current voice retrieval baseline against fictional notes."
            if v["arm"] != "baseline":
                ref = db.execute("SELECT receipt FROM variants WHERE campaign_id=? AND arm='baseline'", (cid,)).fetchone()
                base = json.loads(ref[0])
                comparison = evaluation.compare(base, receipt)
                classification = "promising" if comparison["delta"] >= 0 else "archived"
                changes = []
                for kind, counts in sorted(receipt["by_kind"].items()):
                    delta = counts["correct"] - base["by_kind"][kind]["correct"]
                    if delta:
                        changes.append(f"{kind} {delta:+d}")
                reason = comparison["message"] + (" Change in correct cases by type: " + ", ".join(changes) + "."
                                                  if changes else " No change in correct counts for any case type.")
            db.execute("""UPDATE variants SET status='completed',stage='Development complete',classification=?,reason=?,
                metrics=?,comparison=?,receipt=?,finished=?,lease=NULL,expires=NULL WHERE id=?""",
                (classification, reason, encode(receipt["metrics"]), encode(comparison), encode(receipt), time.time(), vid))
            _event(db, "Recorded independent development measurements.", cid, vid)
            _memory(db, "development result", v["name"], reason, cid, vid)
            _advance(store, db, c)
        return True
    except LostLease:
        return True
    except Exception as exc:
        # Raw model text, arbitrary exception contents and paths never enter the engineering memory.
        not_admitted = getattr(exc, "admitted", True) is False
        with store.connect(write=True) as db:
            if not _owns(db, vid, lease):
                return True
            if not_admitted or isinstance(exc, InferenceInterrupted):
                db.execute("UPDATE variants SET status='queued',stage='Waiting for inference',lease=NULL,expires=NULL WHERE id=?", (vid,))
                if isinstance(exc, InferenceInterrupted):
                    _event(db, "Local inference yielded. Its measured work was charged and the trial was requeued.", cid, vid)
                return False
            if isinstance(exc, BudgetReached):
                reason = str(exc)
            elif isinstance(exc, InterruptedError):
                reason = "Trial interrupted or time limit reached."
            elif isinstance(exc, (ValueError, TypeError, KeyError)):
                reason = "Implementation or evidence failed validation (" + type(exc).__name__ + ")."
            else:
                reason = "Worker unavailable or failed (" + type(exc).__name__ + ")."
            db.execute("""UPDATE variants SET status='failed',classification='rejected',stage='Finished',reason=?,
                          finished=?,lease=NULL,expires=NULL WHERE id=?""", (reason, time.time(), vid))
            _event(db, reason, cid, vid)
            _memory(db, "failed trial", v["name"], reason, cid, vid)
            _advance(store, db, c)
        return True


def replay(store, variant_id, split="confirmation"):
    """Replay a frozen receipt with the restricted predictor and compare deterministic per-query judgments."""
    from .isolation import worker_factory

    detail = store.variant_detail(variant_id)
    if not detail or not detail["program"]:
        raise ValueError("This variant has no recorded implementation.")
    report = detail["receipt"] if split == "development" else (detail["confirmation"] or {}).get(split)
    if not report or detail["source_hash"] != digest(detail["program"]):
        raise ValueError("No matching source and receipt are available for this split.")
    seed = report["seed"]
    if report["suite_hash"] != evaluation.suite_manifest(seed)["suite_hash"]:
        raise ValueError("Restore the saved evaluator and dataset to replay this receipt.")
    deadline = time.monotonic()+60
    with store.connect() as db:
        baseline = json.loads(db.execute("SELECT baseline FROM campaigns WHERE id=?", (detail["campaign_id"],)).fetchone()[0])
    def stop():
        with store.connect() as db:
            mode = db.execute("SELECT mode FROM genesis_control").fetchone()[0]
        return time.monotonic() >= deadline or mode not in ("ready", "stopped")
    if stop():
        raise ValueError("Replay requires an idle, armed supervisor.")
    factory = worker_factory(store.path.parent/"workspaces", cancelled=stop, expected_hashes=baseline.get("files"))
    measured = evaluation.evaluate(detail["program"], seed=seed, split=split, cancelled=stop, predictor_factory=factory)
    def judgments(value):
        return [{k: v for k, v in row.items() if k != "latency_ms"} for row in value["judgments"]]
    return {"variant_id": variant_id, "split": split, "suite_hash": report["suite_hash"],
            "identical_judgments": judgments(report) == judgments(measured), "metrics": measured["metrics"]}


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from .store import GenesisStore

    parser = argparse.ArgumentParser(description="Local trusted Genesis operator")
    parser.add_argument("--db", required=True, type=Path, help="Path to the existing Genesis database")
    parser.add_argument("action", choices=("pause", "resume", "stop", "emergency_stop", "rearm", "report", "replay"))
    parser.add_argument("record_id", nargs="?", type=int)
    parser.add_argument("--split", choices=evaluation.SPLITS, default="confirmation")
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("Select an existing Genesis database.")
    ledger = GenesisStore(args.db)
    ledger.initialize()
    try:
        if args.action in ("report", "replay") and not args.record_id:
            parser.error("Supply a campaign ID for report or a variant ID for replay.")
        if args.action == "report":
            print(ledger.export_report(args.record_id))
        elif args.action == "replay":
            print(json.dumps(replay(ledger, args.record_id, args.split), indent=2))
        else:
            print(json.dumps(ledger.control(args.action)))
    except ValueError as err:
        parser.error(str(err))
