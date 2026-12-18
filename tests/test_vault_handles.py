"""Race directory enumeration against substitution using genuine filesystem aliases."""

import os
import stat
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from link_fixtures import directory_link, file_link

from violett.prime.memory import _vault_files

if os.name == "nt":
    from violett.prime import windows_vault
    from violett.prime.memory import VaultMemory
    from violett.prime.types import BrainRequest, UserContext


class PinnedVaultTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "owner"
        self.prime = self.root / "vault" / "Prime"
        self.folder = self.prime / "Projects"
        self.folder.mkdir(parents=True)
        self.peer = self.base / "peer"
        self.peer.mkdir()
        (self.peer / "secret.md").write_bytes(b"private")
        (self.prime / "safe.md").write_bytes(b"public")

    def after_listing(self, wanted, replace, extra=()):
        module, name = (windows_vault, "_names") if os.name == "nt" else (os, "listdir")
        original = getattr(module, name)
        invoked = False

        def switch(directory):
            nonlocal invoked
            entries = original(directory)
            if wanted in entries and not invoked:
                invoked = True
                replace()
            return entries

        with patch.object(module, name, switch):
            self.assertEqual(_vault_files(self.root), [("Prime/safe.md", b"public"), *extra])
        self.assertTrue(invoked)

    def test_folder_redirect_between_listing_and_open(self):
        with ExitStack() as stack:

            def swap():
                self.folder.rename(self.prime / "moved")
                stack.enter_context(directory_link(self.folder, self.peer))

            self.after_listing("Projects", swap)

    def test_file_redirect_between_listing_and_open(self):
        path = self.folder / "secret.md"
        path.write_bytes(b"old")
        with ExitStack() as stack:

            def swap():
                path.unlink()
                stack.enter_context(file_link(path, self.peer / path.name))

            self.after_listing(path.name, swap)

    def test_pinned_parent_cannot_redirect_a_file_open(self):
        original = self.folder / "secret.md"
        original.write_bytes(b"local")
        with ExitStack() as stack:

            def swap():
                # Windows denies the rename while the handle is live. POSIX keeps
                # the original directory descriptor valid across a successful swap.
                try:
                    self.folder.rename(self.prime / "moved")
                except PermissionError:
                    if os.name != "nt":
                        raise
                else:
                    stack.enter_context(directory_link(self.folder, self.peer))

            self.after_listing("secret.md", swap, [("Prime/Projects/secret.md", b"local")])

    def test_oversized_nonfile_and_non_bmp_names(self):
        (self.folder / "not-a-file.md").mkdir()
        (self.folder / "big.md").write_bytes(b"x" * 65537)
        (self.folder / "航海🚢.md").write_bytes(b"x" * 65536)
        self.assertEqual(
            _vault_files(self.root),
            [("Prime/safe.md", b"public"), ("Prime/Projects/航海🚢.md", b"x" * 65536)],
        )

    if os.name == "nt":

        def test_windows_concurrent_writer_blocks_the_read(self):
            with (self.prime / "safe.md").open("r+b"), self.assertRaises(OSError) as context:
                _vault_files(self.root)
            self.assertEqual(context.exception.winerror, 32)  # ERROR_SHARING_VIOLATION
            self.assertEqual(_vault_files(self.root), [("Prime/safe.md", b"public")])

        def test_windows_unprivileged_link_still_exercises_real_alias(self):
            denial = OSError(1, "Symbolic link privilege unavailable", None, 1314)
            alias = self.folder / "alias.md"
            target = self.peer / "secret.md"
            with patch.object(Path, "symlink_to", side_effect=denial), file_link(alias, target):
                self.assertTrue(alias.samefile(target))
                self.assertEqual(alias.stat().st_nlink, 2)
                self.assertEqual(_vault_files(self.root), [("Prime/safe.md", b"public")])
            self.assertEqual(target.stat().st_nlink, 1)

        def test_windows_swapped_ordinary_account_is_never_read(self):
            memory = VaultMemory({"owner": self.root, "peer": self.peer})
            (self.peer / "vault/Prime").mkdir(parents=True)
            (self.peer / "vault/Prime/leak.md").write_bytes(b"private")
            self.root.rename(self.base / "original")
            self.peer.rename(self.root)
            with (
                patch.object(windows_vault, "_names", side_effect=AssertionError),
                self.assertRaisesRegex(PermissionError, "Account directory changed"),
            ):
                memory._read(UserContext("owner", "test"), BrainRequest("leak"), include=True)

        def test_windows_swapped_ordinary_vault_is_never_read(self):
            (self.peer / "vault/Prime").mkdir(parents=True)
            (self.peer / "vault/Prime/leak.md").write_bytes(b"private")
            memory = VaultMemory({"owner": self.root, "peer": self.peer})
            (self.root / "vault").rename(self.root / "original")
            (self.peer / "vault").rename(self.root / "vault")
            with (
                patch.object(windows_vault, "_names", side_effect=AssertionError),
                self.assertRaisesRegex(PermissionError, "Vault directory changed"),
            ):
                memory._read(UserContext("owner", "test"), BrainRequest("leak"), include=True)

        def test_windows_reparse_metadata_blocks_read_before_content(self):
            original = windows_vault._info
            touched = False

            def reparse(handle):
                nonlocal touched
                info = original(handle)
                if not info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                    info.attributes |= stat.FILE_ATTRIBUTE_REPARSE_POINT
                    touched = True
                return info

            with (
                patch.object(windows_vault, "_info", reparse),
                patch.object(windows_vault._kernel, "ReadFile", side_effect=AssertionError),
            ):
                self.assertEqual(_vault_files(self.root), [])
            self.assertTrue(touched)

        def test_windows_rejects_redirects_at_and_above_account_and_vault(self):
            alias = self.base / "outside"
            with directory_link(alias, self.root), self.assertRaises(PermissionError):
                _vault_files(alias)
            parent = self.base / "accounts"
            parent.mkdir()
            self.root.rename(parent / "owner")
            with directory_link(alias, parent), self.assertRaises(PermissionError):
                _vault_files(alias / "owner")
            self.root.mkdir()
            with directory_link(self.root / "vault", parent / "owner" / "vault"):
                self.assertEqual(_vault_files(self.root), [])

        def test_windows_rejects_streams_and_traversal_before_open(self):
            for part in (
                "",
                ".",
                "..",
                "bad.",
                "bad ",
                "file:stream",
                r"\\server\share",
                "C:peer",
                r"..\other",
                "../other",
                "\0",
                "peer/md",
            ):
                with self.subTest(part=part), self.assertRaises(PermissionError):
                    windows_vault._component(part)
            for path in (Path("relative"), Path(r"\\server\share\root"), self.root / ".."):
                with self.subTest(path=path), self.assertRaises(PermissionError):
                    _vault_files(path)

        def test_windows_reads_more_than_one_directory_buffer(self):
            # FILE_NAMES_INFORMATION is at least 12 + 2*128 bytes for each name.
            for i in range(275):
                (self.prime / (f"middle{i:04}" + "x" * 122)).touch()
            (self.prime / "z.md").write_bytes(b"last")
            self.assertEqual(
                _vault_files(self.root), [("Prime/safe.md", b"public"), ("Prime/z.md", b"last")]
            )
