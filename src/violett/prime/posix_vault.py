"""Read Markdown on POSIX using directory descriptors and no-follow opens."""

import errno
import os
import stat
import sys
from contextlib import ExitStack
from pathlib import Path

if sys.platform == "win32":
    raise ImportError("Directory descriptor vault requires POSIX")


def _markdown(directory: int, prefix: str, names: list[str], limit: int) -> list[tuple[str, bytes]]:
    """Read bounded regular files through a pinned directory, including on cache hits."""
    entries = []
    for name in names:
        if not name.endswith(".md"):
            continue
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                    continue
                data = os.read(fd, info.st_size + 1)
                if len(data) != info.st_size:
                    raise PermissionError("Markdown changed while reading")
                entries.append((prefix + name, data))
            finally:
                os.close(fd)
        except (FileNotFoundError, IsADirectoryError):
            continue
        except OSError as error:
            if error.errno != errno.ELOOP:
                raise
    return entries


def vault_files(root: Path, folders: frozenset[str], limit: int) -> list[tuple[str, bytes]]:
    # Walk only the allowed tree. Opening each component relative to a pinned
    # descriptor prevents a renamed or replaced parent from redirecting a read.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        directory = os.open(root, flags)
        stack.callback(os.close, directory)
        for part in ("vault", "Prime"):
            try:
                directory = os.open(part, flags, dir_fd=directory)
            except (FileNotFoundError, NotADirectoryError):
                return []
            stack.callback(os.close, directory)
        names = sorted(os.listdir(directory))
        entries = _markdown(directory, "Prime/", names, limit)
        for child in sorted(folders.intersection(names)):
            try:
                sub = os.open(child, flags, dir_fd=directory)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as error:
                if error.errno == errno.ELOOP:
                    continue
                raise
            try:
                entries.extend(_markdown(sub, f"Prime/{child}/", sorted(os.listdir(sub)), limit))
            finally:
                os.close(sub)
        return entries
