"""Check the versioned training command without installing GPU dependencies."""

import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, call

import pytest

import train_lora_v3 as pipeline
import train_lora_v4 as v4
import train_lora_v5 as v5
import train_lora_v6 as v6
import train_lora_v8 as v8
from benchmarks.phase_1_adapter import train_lora_v7 as v7
from scripts import train_adapter

ROOT = Path(__file__).resolve().parents[1]


def test_help_is_standalone(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", "-S", ROOT / "scripts/train_adapter.py", "--help"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    for option in ("--version", "--repo", "--llama-cpp", "--quantizer", "--epochs"):
        assert option in result.stdout


@pytest.mark.parametrize(
    ("recipe", "per_family", "epochs"),
    [(v5, 26, 3), (v6, 38, 2), (v7, 46, 2), (v8, 36, 2)],
)
def test_only_training_files_are_used_and_every_update_is_balanced(
    monkeypatch, recipe, per_family, epochs
):
    reads = Counter()
    original = Path.read_text

    def track(path, *args, **kwargs):
        reads[path.parent.name] += 1
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track)
    rows = recipe.read_examples(ROOT)
    expected_reads = {
        "fixtures_train_v4": 40,
        "fixtures_train_v3": 40,
        "fixtures_train_v2": 30,
        "fixtures_train": 10,
    }
    if recipe in (v5, v6):
        # Reproducibility for the historical recipes that used the smoke examples.
        expected_reads["fixtures"] = 10
    if recipe in (v6, v7, v8):
        expected_reads["fixtures_train_v5"] = 60
    if recipe is v7:
        expected_reads["fixtures_train_v6"] = 50
    if recipe in (v7, v8):
        assert not {"fixtures", "fixtures_heldout", "fixtures_heldout_ext"}.intersection(reads)
        assert all(row["id"].startswith("train-") for row in rows)
    assert reads == expected_reads
    assert len({row["task"] for row in rows}) == sum(expected_reads.values())
    assert all(not row["id"].startswith("heldout-") for row in rows)
    families = {"memory", "planning", "reasoning", "robustness", "tools"}
    assert Counter(r["family"] for r in rows) == dict.fromkeys(families, per_family)
    batches = list(recipe.balanced_batches(rows, recipe.EPOCHS))
    assert batches == list(recipe.balanced_batches(rows, recipe.EPOCHS))
    assert len(batches) == epochs
    for epoch in batches:
        assert len(epoch) == per_family
        assert sorted(i for group in epoch for i in group) == list(range(len(rows)))
        assert all({rows[i]["family"] for i in group} == families for group in epoch)


@pytest.mark.parametrize(
    "args",
    [
        ["--version", "9"],
        ["--version", "8", "--fixtures-dir", "fixtures_train_v6"],
        ["--version", "5", "--epochs", "0"],
        ["--version", "5", "--fixtures-dir", "fixtures_heldout"],
        ["--version", "6", "--fixtures-dir", "fixtures_heldout_ext"],
        ["--version", "7", "--fixtures-dir", "fixtures"],
    ],
)
def test_rejects_unknown_recipe_invalid_epochs_and_split_overrides(args):
    with pytest.raises(SystemExit) as exc:
        train_adapter.main([*args, "--check-only"])
    assert exc.value.code == 2


@pytest.mark.parametrize("digests", [[], ["4653b9e7"], ["a" * 64] * 2, ["x" * 64]])
def test_refuse_missing_ambiguous_or_invalid_digest(monkeypatch, digests):
    tags = [{"name": v5.TARGET, "digest": digest} for digest in digests]
    tags.append({"name": "violett-adapter-5:other", "digest": "b" * 64})
    monkeypatch.setattr(pipeline, "api", Mock(return_value={"models": tags}))
    with pytest.raises(RuntimeError, match="digest"):
        pipeline.installed_digest(None, v5.TARGET)


@pytest.mark.parametrize(
    ("version", "count", "epochs", "rate"),
    [
        (3, 50, 4, 1e-4),
        (4, 90, 2, 5e-5),
        (5, 130, 3, 5e-5),
        (6, 190, 2, 5e-5),
        (7, 230, 2, 5e-5),
        (8, 180, 2, 5e-5),
    ],
)
def test_command_checks_trains_exports_and_prints_exact_digest(
    tmp_path, monkeypatch, capsys, version, count, epochs, rate
):
    (tmp_path / "convert_hf_to_gguf.py").touch()
    quantizer = tmp_path / "llama-quantize.exe"
    quantizer.touch()
    repo = tmp_path / "training checkout"
    inputs = Path("benchmarks/phase_1_adapter")
    # Leave out excluded sets so accidental reads fail before any training.
    for folder in (ROOT / inputs).glob("fixtures_train*"):
        if not folder.is_dir() or folder.name == "fixtures_train_v7":
            continue
        if version == 8 and folder.name == "fixtures_train_v6":
            continue
        shutil.copytree(folder, repo / inputs / folder.name)
    if version <= 6:
        shutil.copytree(ROOT / inputs / "fixtures", repo / inputs / "fixtures")
    out = repo / "runtime" / f"adapter-out-v{version}"
    gguf = f"violett-adapter-{version}-Q4_K_M.gguf"
    target = f"violett-adapter-{version}:latest"
    transformers = Mock()
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setitem(sys.modules, "torch", Mock())
    monkeypatch.setattr(pipeline.shutil, "which", lambda name: name)
    base_tag = {"name": "qwen3.5:9b", "digest": "b" * 64}
    candidate = {"name": target, "digest": "a" * 64}
    inventory = Mock(side_effect=[{"models": [base_tag]}, {"models": [base_tag, candidate]}])
    monkeypatch.setattr(pipeline, "api", inventory)
    source = "FROM baseline\nTEMPLATE {{ .Prompt }}\nPARAMETER temperature 1\n"
    info = {"template": "{{ .Prompt }}", "modelfile": source}
    operations = Mock()
    operations.verify_prompts.side_effect = lambda client, tag, tok, rows: (rows, info)
    monkeypatch.setattr(pipeline, "verify_prompts", operations.verify_prompts)
    monkeypatch.setattr(pipeline, "train", operations.train)
    monkeypatch.setattr(pipeline, "merge", operations.merge)
    monkeypatch.setattr(pipeline.subprocess, "run", operations.run)

    train_adapter.main(
        [
            "--version",
            str(version),
            "--repo",
            str(repo),
            "--llama-cpp",
            str(tmp_path),
            "--quantizer",
            str(quantizer),
        ]
    )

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
    rows, batches, destination, lr = operations.train.call_args.args
    assert (len(rows), destination, lr) == (count, out, rate)
    schedule = pipeline.shuffled_batches if version == 3 else v4.balanced_batches
    assert batches == list(schedule(rows, epochs))
    assert [probe.args[1:] for probe in operations.verify_prompts.call_args_list] == [
        ("qwen3.5:9b", tok, rows),
        (target, tok, rows),
    ]
    operations.merge.assert_called_once_with(out, tok)
    convert, quantize, create = operations.run.call_args_list
    assert "--no-mtp" in convert.args[0]
    assert quantize == call([quantizer, out / "merged-f16.gguf", out / gguf, "Q4_K_M"], check=True)
    assert create.args[0] == ["ollama", "create", target, "-f", "Modelfile"]
    assert create.kwargs["cwd"] == out
    assert (out / "Modelfile").read_text() == source.replace("baseline", "./" + gguf)
    assert inventory.call_args.args[1] == "/api/tags"
    assert f"Ollama digest for {target}: " + "a" * 64 in capsys.readouterr().out


def test_command_honors_epoch_override_with_no_training_in_check_mode(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "transformers", Mock())
    monkeypatch.setattr(pipeline, "verify_prompts", Mock(return_value=([], {})))
    monkeypatch.setattr(pipeline, "train", Mock())
    train_adapter.main(["--version", "5", "--epochs", "2", "--check-only"])
    assert "130 examples, 2 epochs, 52 updates" in capsys.readouterr().out
    pipeline.train.assert_not_called()


def test_v8_runs_from_a_flat_copy(tmp_path):
    # Simulate C:\violett-adapter-test without the repository or benchmarks package.
    for version in (3, 4, 5, 8):
        shutil.copy(ROOT / f"train_lora_v{version}.py", tmp_path)
    result = subprocess.run(
        [sys.executable, "-E", "-S", "train_lora_v8.py", "--help"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--check-only" in result.stdout
    # Import only the adjacent scripts, then exercise the real fixture loader.
    subprocess.run(
        [
            sys.executable,
            "-E",
            "-S",
            "-c",
            (
                "import sys, pathlib, train_lora_v8 as v8\n"
                "assert len(v8.read_examples(pathlib.Path(sys.argv[1]))) == 180\n"
                "assert v8.TARGET == 'violett-adapter-8:latest'"
            ),
            str(ROOT),
        ],
        cwd=tmp_path,
        check=True,
    )


@pytest.mark.parametrize("version,recipe,count", [(7, v7, 230), (8, v8, 180)])
def test_rejects_incomplete_pool_before_contacting_ollama(monkeypatch, version, recipe, count):
    rows = recipe.read_examples(ROOT)
    monkeypatch.setattr(recipe, "read_examples", lambda repo: rows[:-1])
    monkeypatch.setattr(pipeline, "verify_prompts", Mock())
    with pytest.raises(RuntimeError, match=f"Expected {count} examples, got {count - 1}"):
        train_adapter.main(["--version", str(version), "--check-only"])
    pipeline.verify_prompts.assert_not_called()


@pytest.mark.parametrize("version,count", [(7, 230), (8, 180)])
@pytest.mark.parametrize("candidate", [False, True])
@pytest.mark.parametrize("offset", [-1, 1])
def test_rejects_wrong_prompt_count_before_reporting_success(
    tmp_path, monkeypatch, capsys, version, count, candidate, offset
):
    tag = f"violett-adapter-{version}:latest" if candidate else pipeline.BASE_TAG
    matched = count + offset
    (tmp_path / "convert_hf_to_gguf.py").touch()
    quantizer = tmp_path / "llama-quantize.exe"
    quantizer.touch()
    monkeypatch.setitem(sys.modules, "transformers", Mock())
    monkeypatch.setattr(pipeline, "api", Mock(return_value={"models": []}))
    monkeypatch.setattr(pipeline.shutil, "which", lambda name: name)
    monkeypatch.setattr(pipeline, "merge", Mock())
    monkeypatch.setattr(pipeline.subprocess, "run", Mock())
    monkeypatch.setattr(pipeline, "installed_digest", Mock())

    def verify(client, model, tok, rows):
        count = matched if model == tag else len(rows)
        return [None] * count, {"modelfile": "FROM base\nTEMPLATE x\nPARAMETER temperature 1\n"}

    monkeypatch.setattr(pipeline, "verify_prompts", verify)
    with pytest.raises(
        RuntimeError, match=f"{tag}: expected {count} matched prompts, got {matched}"
    ):
        train_adapter.main(
            [
                "--version",
                str(version),
                "--export-only",
                "--out",
                str(tmp_path),
                "--llama-cpp",
                str(tmp_path),
                "--quantizer",
                str(quantizer),
            ]
        )
    if tag == pipeline.BASE_TAG:
        pipeline.merge.assert_not_called()
    pipeline.installed_digest.assert_not_called()
    assert "Verified " not in capsys.readouterr().out
