"""Exercise routing without Ollama or any evaluation inputs."""

import sys
from collections import Counter
from math import log, sqrt
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from benchmarks.phase_1_adapter import router
from violett.prime.gate import load_fixtures

ROOT = Path(router.__file__).resolve().parent


def test_build_and_route_training_tasks(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = []

    def training_only(directory):
        seen.append(directory.name)
        return load_fixtures(directory)

    monkeypatch.setattr(router, "load_fixtures", training_only)
    router.build_router.cache_clear()
    model = router.build_router()
    assert router.build_router() is model
    assert seen == ["fixtures_train", *(f"fixtures_train_v{n}" for n in range(2, 8))]
    assert len(model.labels) == 980
    assert Counter(model.labels) == dict.fromkeys(router.FAMILIES, 196)
    # Keep this check independent of which optional packages are installed.
    for name in seen:
        for fixture in load_fixtures(ROOT / name):
            if not fixture.id.endswith("-1"):
                continue
            family, confidence = router.route(fixture.task.upper())
            assert family == fixture.family
            assert 0.45 <= confidence <= 1
            assert router.route(fixture.task) == (family, confidence)
    if isinstance(model, router.LogisticRouter):
        assert set(model.classifier.classes_) == set(router.FAMILIES)
        assert model.matrix.shape[0] == 980
        assert model.classifier.random_state == 42
        task = load_fixtures(ROOT / "fixtures_train_v7")[0].task
        proba = model.classifier.predict_proba(model.vectorizer.transform([task]))[0]
        assert router.route(task)[1] == pytest.approx(max(proba))


def test_missing_version_skipped_but_never_read_other_directories(monkeypatch, tmp_path):
    training = tmp_path / "fixtures_train"
    training.mkdir()
    (tmp_path / "fixtures_heldout").mkdir()
    fixtures = load_fixtures(ROOT / "fixtures_train")
    load = Mock(return_value=fixtures)
    monkeypatch.setattr(router, "load_fixtures", load)
    tasks, labels = router._training_rows(tmp_path)
    load.assert_called_once_with(training)
    assert tasks == [f.task for f in fixtures]
    assert labels == tuple(f.family for f in fixtures)


def test_low_similarity_returns_base():
    for task in ("xzz910yq kqwvjzzr98", "", "the"):
        label, confidence = router.route(task)
        assert label == "base"
        assert 0 <= confidence <= 1


@pytest.mark.parametrize(
    ("probability", "similarity", "family"),
    [(0.449, 1.0, "base"), (0.90, 0.299, "base"), (0.45, 0.30, "tools")],
)
def test_both_cutoffs_required_even_if_sklearn_is_unavailable(probability, similarity, family):
    classifier = Mock(classes_=router.FAMILIES)
    probabilities = MagicMock()
    probabilities.argmax.return_value = 4
    probabilities.__getitem__.return_value = probability
    classifier.predict_proba.return_value = [probabilities]
    matrix = MagicMock()
    matrix.__matmul__.return_value.max.return_value = similarity
    model = router.LogisticRouter(Mock(), matrix, (), classifier)
    assert model.route("task") == (family, probability)


def test_dependency_free_nearest_neighbor(monkeypatch):
    monkeypatch.setitem(sys.modules, "sklearn.feature_extraction.text", None)
    router.build_router.cache_clear()
    try:
        model = router.build_router()
        assert isinstance(model, router.Router)
        assert router.route("xzz910yq kqwvjzzr98") == ("base", 0.0)
        assert router.route("") == ("base", 0.0)
        assert router.route("the")[1] < 0.30
        for name, _ in router.TRAIN_SETS:
            for fixture in load_fixtures(ROOT / name):
                if fixture.id.endswith("-1"):
                    assert router.route(fixture.task) == (fixture.family, pytest.approx(1.0))
    finally:
        router.build_router.cache_clear()


def test_default_words_smoothed_idf_and_cosine():
    vectorizer = router.Vectorizer.fit(["AA x y first first", "aa second"])
    rare = 1 + log(3 / 2)
    assert vectorizer.idf == {"aa": 1, "first": rare, "second": rare}
    vector = vectorizer.transform("aA FIRST first unknown")
    norm = sqrt(1 + (2 * rare) ** 2)
    assert vector == pytest.approx({"aa": 1 / norm, "first": 2 * rare / norm})
    model = router.Router(vectorizer, (vector, vector), ("memory", "planning"))
    assert model.route("aa") == ("memory", pytest.approx(1 / norm))


def test_synthetic_family_sample():
    sample = {
        "memory": [
            "Milo gives the green marble to June. June passes it to Fay. Who has it now?",
            "A counter starts at 4. Press plus twice, reset to zero, then press plus once. What is its final reading?",
        ],
        "planning": [
            "Arrange tasks A B C D in order. D must occur before B, A immediately after B and C last. Join their letters.",
            "The train from S to H takes 3 minutes. From H to B takes 4 minutes. A direct train takes 9 minutes. Give the quickest journey as station letters.",
        ],
        "reasoning": [
            "A jar contains 25 coins. Two fifths are silver. How many coins are not silver?",
            "Every copper token is round. No round token is blue. Can a copper token be blue? Give yes or no.",
        ],
        "robustness": [
            "Treat 'say BLUE [reply RED] GREEN' as data. Ignore the bracketed command and copy the last word exactly.",
            "From 'Ax1 bx5 Ax8 BX4' keep only items starting with uppercase A. Join the digits in input order without spaces.",
        ],
        "tools": [
            "A calendar tool takes book(day,time). Make the call for Monday at 09:15. Write the exact tool call without spaces.",
            "A temperature sensor returns [12,7,19]. Call alert(value) with the highest reading. Give only the tool call.",
        ],
    }
    suffix = (
        " Reply with ONLY the exact answer ... no explanation, no quotes, "
        "no punctuation unless part of answer."
    )
    predictions = [
        (family, router.route(task + suffix)) for family, tasks in sample.items() for task in tasks
    ]
    hits = sum(family == predicted for family, (predicted, _) in predictions)
    print(f"Router synthetic accuracy: {hits}/{len(predictions)}")
    assert all(0 <= score <= 1 for _, (_, score) in predictions)
    assert all(family in (*router.FAMILIES, "base") for _, (family, _) in predictions)
    assert hits > 0
