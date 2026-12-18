"""Exercise real filesystem aliases with ordinary local user privileges."""

import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def directory_link(link: Path, target: Path) -> Generator[None, None, None]:
    if sys.platform == "win32":
        # The CPython test primitive creates a real NTFS junction, without
        # shell interpretation or the symbolic link privilege.
        import _winapi

        _winapi.CreateJunction(str(target.resolve(strict=True)), str(link.absolute()))
        try:
            yield
        finally:
            link.rmdir()
    else:
        link.symlink_to(target, target_is_directory=True)
        try:
            yield
        finally:
            link.unlink()


@contextmanager
def file_link(link: Path, target: Path) -> Generator[None, None, None]:
    try:
        link.symlink_to(target)
    except OSError as exc:
        # Still exercise a real alias on stock Windows without SeCreateSymbolicLinkPrivilege.
        if sys.platform != "win32" or getattr(exc, "winerror", None) != 1314:
            raise
        link.hardlink_to(target)
    try:
        yield
    finally:
        link.unlink()
