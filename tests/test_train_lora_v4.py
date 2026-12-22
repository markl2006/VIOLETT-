"""Check the v4 recipe offline, without GPU libraries or an Ollama server."""

import random
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, call

import pytest

import train_lora_v3 as pipeline
import train_lora_v4 as training

ROOT = Path(__file__).resolve().parents[1]


def test_training_opens_only_the_four_training_sets(monkeypatch):
    reads = Counter()
    original = Path.read_text

    def track(path, *args, **kwargs):
        reads[path.parent.name] += 1
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track)
    rows = training.read_examples(ROOT)
    assert reads == {
        "fixtures_train_v3": 40,
        "fixtures_train_v2": 30,
        "fixtures_train": 10,
        "fixtures": 10,
    }
    assert len({row["task"] for row in rows}) == 90
    assert all(not row["id"].startswith("heldout-") for row in rows)


@pytest.mark.parametrize(
    ("name", "count"), [("fixtures_heldout", 10), ("fixtures_heldout_ext", 30)]
)
def test_shared_loader_refuses_evaluation_directories(name, count):
    with pytest.raises(RuntimeError, match="Invalid training directory"):
        pipeline.load_training_sets(ROOT, [(name, count)])


def test_v4_rejects_unequal_family_counts(monkeypatch):
    rows = training.read_examples(ROOT)
    rows[0]["family"] = rows[-1]["family"]
    monkeypatch.setattr(pipeline, "load_training_sets", lambda repo, sets: rows)
    with pytest.raises(RuntimeError, match="Unbalanced training set"):
        training.read_examples(ROOT)


def test_every_v4_update_has_one_of_each_family_without_replacement():
    rows = training.read_examples(ROOT)
    batches = list(training.balanced_batches(rows, training.EPOCHS))
    assert len(batches) == 2
    assert batches[0] != batches[1]
    assert batches == list(training.balanced_batches(rows, training.EPOCHS))
    for epoch in batches:
        assert len(epoch) == 18
        assert sorted(i for group in epoch for i in group) == list(range(90))
        for group in epoch:
            assert len(group) == 5
            assert {rows[i]["family"] for i in group} == {
                "memory",
                "planning",
                "reasoning",
                "robustness",
                "tools",
            }


def test_v3_still_uses_the_original_shuffle():
    rows = pipeline.read_examples(ROOT)
    rng = random.Random(42)
    order = list(range(50))
    for epoch in pipeline.shuffled_batches(rows, 4):
        rng.shuffle(order)
        assert epoch == [order[i : i + 5] for i in range(0, 50, 5)]


def test_v4_checks_base_trains_exports_and_rechecks_candidate(tmp_path, monkeypatch):
    # Exercise CLI wiring, including the default output and model name, with no GPU or writes to the repo.
    (tmp_path / "convert_hf_to_gguf.py").touch()
    quantizer = tmp_path / "llama-quantize.exe"
    quantizer.touch()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "train_lora_v4.py",
            "--repo",
            str(tmp_path),
            "--llama-cpp",
            str(tmp_path),
            "--quantizer",
            str(quantizer),
        ],
    )
    rows = training.read_examples(ROOT)
    monkeypatch.setattr(training, "read_examples", lambda repo: rows)
    transformers = Mock()
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setitem(sys.modules, "torch", Mock())
    monkeypatch.setattr(pipeline.shutil, "which", lambda name: name)
    monkeypatch.setattr(pipeline, "api", Mock(return_value={"models": [{"name": pipeline.TARGET}]}))
    source = "FROM baseline\nTEMPLATE {{ .Prompt }}\nPARAMETER temperature 1\n"
    info = {"template": "{{ .Prompt }}", "modelfile": source}
    operations = Mock()
    operations.verify_prompts.return_value = (rows, info)
    monkeypatch.setattr(pipeline, "verify_prompts", operations.verify_prompts)
    monkeypatch.setattr(pipeline, "train", operations.train)
    monkeypatch.setattr(pipeline, "merge", operations.merge)
    monkeypatch.setattr(pipeline.subprocess, "run", operations.run)

    training.main()

    out = tmp_path / "runtime" / "adapter-out-v4"
    gguf = "violett-adapter-4-Q4_K_M.gguf"
    target = "violett-adapter-4:latest"
    tok = transformers.AutoTokenizer.from_pretrained.return_value
    assert [op[0] for op in operations.method_calls] == [
        "verify_prompts",
        "train",
        "merge",
        "run",
        "run",
        "run",
        "verify_prompts",
    ]
    assert [probe.args[1:] for probe in operations.verify_prompts.call_args_list] == [
        ("qwen3.5:9b", tok, rows),
        (target, tok, rows),
    ]
    operations.train.assert_called_once_with(
        rows, list(training.balanced_batches(rows, 2)), out, 5e-5
    )
    operations.merge.assert_called_once_with(out, tok)
    _, quantize, create = operations.run.call_args_list
    assert quantize == call([quantizer, out / "merged-f16.gguf", out / gguf, "Q4_K_M"], check=True)
    assert create.args[0] == ["ollama", "create", target, "-f", "Modelfile"]
    assert create.kwargs["cwd"] == out
    assert (out / "Modelfile").read_text() == source.replace("baseline", "./" + gguf)
