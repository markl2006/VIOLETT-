"""Registry evidence is immutable, synthetic and independently verifiable."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from link_fixtures import directory_link, file_link

from benchmarks import experiments


class ExperimentTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(TemporaryDirectory()))
        self.directory = root / "registry"
        self.sources = root / "src/violett/prime"
        self.sources.mkdir(parents=True)
        self.benchmarks = root / "benchmarks"
        self.benchmarks.mkdir()
        self.enterContext(patch.object(experiments, "_ROOT", root))
        self.enterContext(patch.object(experiments, "_revision", return_value="a" * 40))
        self.report = {
            "provider": "offline simulation",
            "arms": {"baseline": {"passed": 1}},
            "config": {"window": 8192},
            "cases": [{"name": "recall", "failures": ["missing_source"]}],
        }

    def test_unreadable_source_tree_cannot_produce_a_partial_digest(self) -> None:
        with patch("os.scandir", side_effect=PermissionError), self.assertRaises(PermissionError):
            experiments._source_digest()

    def save(self, **changes: Any) -> str:
        args: dict[str, Any] = {
            "seed": 7,
            "hypothesis": "Retrieval improves recall",
            "dataset_digest": "b" * 64,
            "report": self.report,
        }
        args.update(changes)
        return experiments.register(self.directory, **args)

    def test_source_fingerprint_includes_new_code_and_excludes_data(self) -> None:
        first = experiments.read(self.directory, self.save())
        self.assertEqual(first["report"], self.report)
        self.assertEqual(first["code_revision"], "a" * 40)
        (self.sources / "data.json").write_text("not source")
        second = experiments.read(self.directory, self.save())
        self.assertEqual(first["source_digest"], second["source_digest"])
        for root in (self.sources, self.benchmarks):
            (root / "example.py").write_text("# source contents")
            before = second
            second = experiments.read(self.directory, self.save())
            self.assertNotEqual(before["source_digest"], second["source_digest"])
            self.assertNotIn("source contents", str(second))

    def test_immutable_publication_and_digest_verification(self) -> None:
        with patch.object(experiments, "datetime") as clock:
            clock.now.return_value.isoformat.return_value = "2026-01-01T00:00:00+00:00"
            key = self.save()
            with self.assertRaises(FileExistsError):
                self.save()
        path = self.directory / f"{key}.json"
        self.assertEqual([path], list(self.directory.iterdir()))
        self.assertEqual(sha256(path.read_bytes()).hexdigest(), key)
        self.assertEqual(experiments.read(self.directory, key)["run_id"], key)
        path.write_bytes(path.read_bytes().replace(b"baseline", b"altered"))
        with self.assertRaisesRegex(ValueError, "digest"):
            experiments.read(self.directory, key)

    def test_comparisons_require_same_data_and_seed(self) -> None:
        first = self.save()
        other = {**self.report, "arms": {"memory": {"passed": 2}}}
        self.assertEqual(
            experiments.paired(self.directory, first, self.save(report=other)),
            (self.report, other),
        )
        for key in (self.save(seed=1), self.save(dataset_digest="e" * 64)):
            with self.assertRaises(ValueError):
                experiments.paired(self.directory, first, key)

    def test_rejects_invalid_or_live_results_without_writing(self) -> None:
        for changes in (
            {"hypothesis": " "},
            {"dataset_digest": "short"},
            {"seed": True},
            {"report": {**self.report, "provider": "ollama"}},
            {"report": {**self.report, "config": {"seed": 9}}},
            {"report": {**self.report, "loss": float("nan")}},
        ):
            with self.assertRaises(ValueError):
                self.save(**changes)
        self.assertFalse(self.directory.exists())

    def test_no_mixed_output_paths_or_symlink_reads(self) -> None:
        with self.assertRaises(ValueError):
            experiments.read(self.directory, "../private")
        self.directory.mkdir()
        unrelated = self.directory / "notes.md"
        unrelated.write_text("unchanged")
        with self.assertRaises(ValueError):
            self.save()
        self.assertEqual(unrelated.read_text(), "unchanged")
        key = "a" * 64
        link = self.directory / f"{key}.json"
        with file_link(link, unrelated), self.assertRaisesRegex(ValueError, "Missing experiment"):
            experiments.read(self.directory, key)

    def test_registry_cannot_read_or_append_through_a_linked_directory(self) -> None:
        key = self.save()
        original = self.directory.rename(self.directory.with_name("original"))
        with directory_link(self.directory, original):
            with self.assertRaises(ValueError):
                experiments.read(self.directory, key)
            with self.assertRaises(ValueError):
                self.save(seed=8)
        self.assertEqual([p.name for p in original.iterdir()], [f"{key}.json"])

    def test_registry_rejects_hardlinked_record_with_a_valid_digest(self) -> None:
        key = self.save()
        (self.directory.parent / "outside").hardlink_to(self.directory / f"{key}.json")
        with self.assertRaises(ValueError):
            experiments.read(self.directory, key)
        with self.assertRaises(ValueError):
            self.save(seed=8)

    def test_fingerprint_rejects_linked_source_tree(self) -> None:
        outside = self.directory.parent / "private"
        outside.mkdir()
        (outside / "secret.py").write_text("not part of this checkout")
        with directory_link(self.benchmarks / "redirect", outside), self.assertRaises(ValueError):
            self.save()
        self.assertFalse(self.directory.exists())
