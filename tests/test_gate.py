from violett.prime.gate import Fixture, gate, paired_sign_flip, score


def test_score_exact_match():
    assert score("hello", "hello") == 1.0


def test_score_mismatch():
    assert score("hello", "world") == 0.0


def test_paired_sign_flip_zero_differences():
    scores = [1.0, 0.0, 1.0]
    assert paired_sign_flip(scores, scores) == 1.0


def test_paired_sign_flip_consistently_better_candidate():
    assert paired_sign_flip([0.0] * 5, [1.0] * 5) < 0.05


def test_gate_aa():
    fixtures = [Fixture("one", "echo", "hello", "hello"), Fixture("two", "echo", "hi", "hi")]

    def baseline(fixture):
        return "hello"

    result = gate(fixtures, baseline, baseline)
    assert result.passed is False
    assert result.delta == 0.0
    assert result.p_value == 1.0


def test_gate_passes_strictly_better_candidate():
    # Five paired wins reach the default significance threshold.
    fixtures = [Fixture(str(i), "echo", str(i), str(i)) for i in range(5)]
    result = gate(fixtures, lambda f: "wrong", lambda f: f.task)

    assert result.passed is True
    assert result.delta == 1.0
    assert result.p_value < 0.05
