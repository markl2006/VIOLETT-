from contextlib import contextmanager
import json
from pathlib import Path

import pytest

from violett.genesis.evaluation import author_context, compare, evaluate, suite_manifest
from violett.genesis.fixtures import make_suite
from violett.genesis.retrieval import Retriever, recipe, validate_program


def test_voice_baseline_parity_on_real_fixture_vault(tmp_path):
    from main import find_vault_matches

    notes, excluded, cases = make_suite(2701, "development")
    notes["AAA/Orchid.md"] = "# Orchid\nSource: AI\nOrchid wheels were delivered."
    notes["BBB/Orchid.md"] = "# Orchid\nOrchid brushes were delivered."
    notes["AAA/Title Only.md"] = "# Supplies\nNothing to match here."
    (tmp_path / ".irisignore").write_text("Sealed\n", encoding="utf8")
    for path, contents in {**notes, **excluded}.items():
        target = tmp_path / path
        target.parent.mkdir(exist_ok=True)
        target.write_text(contents, encoding="utf8")
    predictor = Retriever(recipe("baseline"), notes)
    queries = [q["query"] for q in cases[:8]] + ["Title Only", "Orchid", "unlikely random content"]
    queries += [next(c["query"] for c in cases if c["kind"] == "excluded")]
    for query in queries:
        expected = [{"note": Path(path).relative_to(tmp_path).as_posix(), "passage": line, "provenance": provenance}
                    for _, path, line, _, provenance in find_vault_matches(str(tmp_path), [query])[:3]]
        assert predictor.predict(query) == expected


def test_author_sees_only_development_and_family_disjoint_receipts():
    seed = 1021
    manifest = suite_manifest(seed)
    assert manifest == suite_manifest(seed)
    author = json.dumps(author_context(seed))
    families = set()
    for split, count in (("development", 60), ("holdout", 120), ("confirmation", 120)):
        notes, excluded, questions = make_suite(seed, split)
        assert len(notes) >= 100 and len(questions) == count
        assert not set(notes) & set(excluded)
        local = {case["family"] for case in questions}
        assert not families & local
        families |= local
        if split != "development":
            assert sum(c["note"] is not None for c in questions) == 96
            assert all(c["query"] not in author for c in questions)
    manifest["splits"]["development"]["cases"] = 0
    assert suite_manifest(seed)["splits"]["development"]["cases"] == 60
    assert manifest["suite_hash"] != suite_manifest(seed + 1)["suite_hash"]


def test_measured_evidence_and_controls_for_distinct_implementations():
    programs = [recipe(family) for family in ("baseline", "keyword", "graph", "hybrid")]
    results = [evaluate(p, seed=901) for p in programs]
    assert all(r["counts"]["total"] == 120 and r["counts"]["invalid"] == 0 for r in results)
    assert len({tuple(j["predicted_note"] for j in r["judgments"]) for r in results}) >= 3
    same = compare(results[0], results[0])
    assert same["lower"] == same["upper"] == same["delta"] == 0 and not same["improved"]
    for r in results:
        assert r["metrics"]["p95_ms"] >= r["metrics"]["p50_ms"] >= 0
        weights, components = r["weighted_research"]["weights"], r["weighted_research"]["components"]
        assert r["metrics"]["research_score"] == pytest.approx(sum(w * components[k] for k, w in weights.items()))
        assert all(0 <= v <= 1 for v in components.values()) and sum(weights.values()) == 100
        assert r["fitness"] is None and r["release_eligible"] is False
        c = compare(results[0], r)
        assert c["lower"] <= c["delta"] <= c["upper"]
        if c["new_false_answers"]:
            assert not c["gates"]["no_new_false_answers"] and not c["improved"]
    with pytest.raises(ValueError):
        compare(results[0], evaluate(programs[0], seed=901, split="confirmation"))


def test_external_predictor_gets_only_visible_notes_and_current_query():
    seed = 2100
    notes, excluded, cases = make_suite(seed, "development")
    queries = []

    @contextmanager
    def falsified_predictor(program, corpus):
        assert corpus == notes and not set(excluded).intersection(corpus)
        def predict(query):
            assert isinstance(query, str)
            queries.append(query)
            # A candidate's verdict and fabricated text must never receive credit.
            return [{"note": next(iter(corpus)), "passage": "Fabricated.", "provenance": "ai", "score": 100}]
        yield predict

    result = evaluate(recipe("keyword"), seed=seed, split="development", predictor_factory=falsified_predictor)
    assert queries == [c["query"] for c in cases] + [c["query"] for c in cases[::10]]
    assert result["counts"]["invalid"] == 60 and result["metrics"]["accuracy"] == 0
    assert not result["gates"]["output_integrity"]
    assert not result["gates"]["repeat_consistency"]
    assert result["metrics"]["research_score"] is None


def test_cancellation_releases_predictor_and_mixed_receipts_are_rejected():
    calls, closed = [], []

    @contextmanager
    def factory(program, notes):
        try:
            yield lambda q: calls.append(q) or []
        finally:
            closed.append(True)

    with pytest.raises(InterruptedError):
        evaluate(recipe("baseline"), cancelled=lambda: len(calls) >= 3, predictor_factory=factory)
    assert len(calls) == 3 and closed == [True]
    a = evaluate(recipe("baseline"), split="development")
    b = dict(a, judgments=a["judgments"][:-1])
    with pytest.raises(ValueError, match="paired"):
        compare(a, b)


def test_program_and_note_budgets_reject_unsupported_operations():
    for corrupt in [
        {"operators": [{"op": "open_file", "weight": 1}]}, {"coverage": True},
        {"version": 2}, {"family": "invalid"}, {"shell_command": "irrelevant"},
        {"pipeline": ["route_exact", "route_exact"]}, {"pipeline": ["call_tool"]},
        {"operators": [{"op": "terms", "weight": 1}, {"op": "terms", "weight": 1}]},
    ]:
        with pytest.raises(ValueError):
            validate_program({**recipe("keyword"), **corrupt})
    for docs in ({"../escape.md": "content"}, {"Test.md": "x" * (384 * 1024)},
                 {f"{i}.md": "x" for i in range(257)}):
        with pytest.raises(ValueError):
            Retriever(recipe("keyword"), docs)


def test_authored_pipeline_can_change_control_flow_and_evidence():
    notes = {
        "A.md": "# Cedar\nTentative Cedar owner: Ren.\nEarlier account.",
        "B.md": "# Cedar\nConfirmed Cedar owner: Sora.",
    }
    fixed = recipe("keyword")
    assert Retriever({**fixed, "pipeline": ["exclude_stale", "prefer_confirmed"]}, notes).predict(
        "Cedar owner")[0]["passage"] == "Confirmed Cedar owner: Sora."
    # A literal query for obsolete evidence is discarded when exclusion follows literal routing.
    query = "Tentative Cedar owner"
    assert Retriever({**fixed, "pipeline": ["route_exact", "exclude_stale"]}, notes).predict(query) == []
    assert Retriever({**fixed, "pipeline": ["exclude_stale", "route_exact"]}, notes).predict(query)
    ambiguous = {"A.md": "Current path is west.", "B.md": "Current path is east."}
    assert Retriever({**fixed, "pipeline": ["abstain_if_tied"]}, ambiguous).predict("current path") == []
