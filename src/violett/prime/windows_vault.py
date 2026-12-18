"""Read Markdown from local Windows volumes using pinned, handle-relative opens.

The only absolute open is the trusted drive root. Each subsequent open names
one component relative to a live handle. Enumeration never grants authority.
"""

import ctypes as c
import re
import stat
import struct
import sys
from collections.abc import Generator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path

if sys.platform != "win32":
    raise ImportError("Windows vault requires the Windows native API")

_nt = c.WinDLL("ntdll", use_last_error=True)
_kernel = c.WinDLL("kernel32", use_last_error=True)
_PTR = c.c_void_p
_ULONG = c.c_uint32


# WinNT.h / ntifs.h. IO_STATUS_BLOCK starts with a pointer-sized union.
class _Unicode(c.Structure):
    _fields_ = [("length", c.c_ushort), ("capacity", c.c_ushort), ("buffer", c.c_wchar_p)]


class _Attributes(c.Structure):
    _fields_ = [
        ("length", _ULONG),
        ("parent", _PTR),
        ("name", c.POINTER(_Unicode)),
        ("flags", _ULONG),
        ("security", _PTR),
        ("quality", _PTR),
    ]


class _IOStatus(c.Structure):
    _fields_ = [("status", _PTR), ("information", c.c_size_t)]


class _Info(c.Structure):
    """BY_HANDLE_FILE_INFORMATION. FILETIME consists of two DWORDs."""

    _fields_ = [
        ("attributes", _ULONG),
        ("created", _ULONG * 2),
        ("accessed", _ULONG * 2),
        ("written", _ULONG * 2),
        ("volume", _ULONG),
        ("high", _ULONG),
        ("low", _ULONG),
        ("links", _ULONG),
        ("id_high", _ULONG),
        ("id_low", _ULONG),
    ]

    def snapshot(self) -> tuple[int, ...]:
        return (self.attributes, self.links, self.high, self.low, *self.written)


_nt.NtCreateFile.argtypes = (
    c.POINTER(_PTR),
    _ULONG,
    c.POINTER(_Attributes),
    c.POINTER(_IOStatus),
    _PTR,
    _ULONG,
    _ULONG,
    _ULONG,
    _ULONG,
    _PTR,
    _ULONG,
)
_nt.NtCreateFile.restype = _ULONG
_nt.NtQueryDirectoryFile.argtypes = (
    _PTR,
    _PTR,
    _PTR,
    _PTR,
    c.POINTER(_IOStatus),
    _PTR,
    _ULONG,
    _ULONG,
    c.c_ubyte,
    _PTR,
    c.c_ubyte,
)
_nt.NtQueryDirectoryFile.restype = _ULONG
_nt.RtlNtStatusToDosError.argtypes = (_ULONG,)
_nt.RtlNtStatusToDosError.restype = _ULONG
_kernel.GetDriveTypeW.argtypes = (c.c_wchar_p,)
_kernel.GetDriveTypeW.restype = _ULONG
_kernel.GetFileType.argtypes = (_PTR,)
_kernel.GetFileType.restype = _ULONG
_kernel.GetFileInformationByHandle.argtypes = (_PTR, c.POINTER(_Info))
_kernel.GetFileInformationByHandleEx.argtypes = (_PTR, c.c_int, _PTR, _ULONG)
_kernel.ReadFile.argtypes = (_PTR, _PTR, _ULONG, c.POINTER(_ULONG), _PTR)
_kernel.CloseHandle.argtypes = (_PTR,)

_FILE_OPEN = 1
_FILE_DIRECTORY_FILE = 1
_FILE_NON_DIRECTORY_FILE = 0x40
_FILE_OPEN_REPARSE_POINT = 0x00200000
_FILE_SYNCHRONOUS_IO_NONALERT = 0x20
_OBJ_CASE_INSENSITIVE = 0x40
_SYNCHRONIZE = 0x00100000
_FILE_ID_INFO = 18
_FILE_TRAVERSE = 0x20
_FILE_READ_ATTRIBUTES = 0x80
_FILE_READ_DATA = 1  # FILE_LIST_DIRECTORY for a directory
_FILE_SHARE_READ = 1
_FILE_SHARE_WRITE = 2
_FILE_NAMES_INFORMATION = 12
_NO_MORE_FILES = 0x80000006
# No such file, name/path disappeared, or wrong kind of object.
_ABSENT = {0xC000000F, 0xC0000034, 0xC000003A, 0xC00000BA, 0xC0000103}


def _component(name: str) -> None:
    if not name or name.endswith((" ", ".")) or any(ch in name for ch in "\\/:\0"):
        raise PermissionError("Unsafe vault component")


def _info(handle: int) -> _Info:
    info = _Info()
    if not _kernel.GetFileInformationByHandle(handle, c.byref(info)):
        raise c.WinError(c.get_last_error())
    return info


def _identity(handle: int) -> bytes:
    # FILE_ID_INFO is a 64-bit volume serial and the full 128-bit file ID.
    identity = c.create_string_buffer(24)
    if not _kernel.GetFileInformationByHandleEx(handle, _FILE_ID_INFO, identity, len(identity)):
        raise c.WinError(c.get_last_error())
    return identity.raw


@contextmanager
def _open(
    parent: int | None, name: str, *, directory: bool, traverse_only: bool = False
) -> Generator[int | None, None, None]:
    if parent is None:
        if not re.fullmatch(r"[a-zA-Z]:\\", name) or _kernel.GetDriveTypeW(name) != 3:
            raise PermissionError("Expected a fixed local drive")
        name = "\\??\\" + name
    else:
        _component(name)
    size = len(name.encode("utf-16-le"))
    if size > 65532:
        raise PermissionError("Oversized vault component")
    text = _Unicode(size, size + 2, name)
    attrs = _Attributes(c.sizeof(_Attributes), parent, c.pointer(text), _OBJ_CASE_INSENSITIVE)
    handle = _PTR()
    io = _IOStatus()
    # Read-only FILE_OPEN never creates anything. Do not share delete access.
    # For files also deny concurrent writers while validating and reading.
    status = _nt.NtCreateFile(
        c.byref(handle),
        _SYNCHRONIZE
        | _FILE_READ_ATTRIBUTES
        | (_FILE_TRAVERSE if traverse_only else _FILE_READ_DATA),
        c.byref(attrs),
        c.byref(io),
        None,
        0,
        _FILE_SHARE_READ | (_FILE_SHARE_WRITE if directory else 0),
        _FILE_OPEN,
        _FILE_OPEN_REPARSE_POINT
        | _FILE_SYNCHRONOUS_IO_NONALERT
        | (_FILE_DIRECTORY_FILE if directory else _FILE_NON_DIRECTORY_FILE),
        None,
        0,
    )
    if status in _ABSENT:
        yield None
        return
    if status != 0 or not handle.value:
        raise c.WinError(_nt.RtlNtStatusToDosError(status))
    try:
        flags = _info(handle.value).attributes
        if flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            yield None
        elif (
            _kernel.GetFileType(handle) != 1
            or bool(flags & stat.FILE_ATTRIBUTE_DIRECTORY) != directory
        ):
            raise PermissionError("Expected a disk object of the requested type")
        else:
            yield handle.value
    finally:
        _kernel.CloseHandle(handle)


def _names(directory: int) -> list[str]:
    # FILE_NAMES_INFORMATION is a chain of offsets, not NUL-terminated strings.
    buffer = c.create_string_buffer(65536)
    io = _IOStatus()
    names: list[str] = []
    restart = True
    while True:
        status = _nt.NtQueryDirectoryFile(
            directory,
            None,
            None,
            None,
            c.byref(io),
            buffer,
            len(buffer),
            _FILE_NAMES_INFORMATION,
            False,
            None,
            restart,
        )
        if status == _NO_MORE_FILES:
            return sorted(names)
        if status != 0:
            raise c.WinError(_nt.RtlNtStatusToDosError(status))
        restart = False
        data = buffer.raw[: io.information]
        offset = 0
        while True:
            delta, _, size = struct.unpack_from("<III", data, offset)
            start = offset + 12
            end = start + size
            if not size or size % 2 or end > len(data) or (delta and delta < 12 + size):
                raise OSError("Invalid directory entry")
            name = data[start:end].decode("utf-16-le")
            if name not in (".", ".."):
                _component(name)
                names.append(name)
            if not delta:
                break
            offset += delta


def _read_file(directory: int, name: str, limit: int) -> bytes | None:
    with _open(directory, name, directory=False) as handle:
        if handle is None:
            return None
        before = _info(handle)
        if before.links != 1 or before.high or before.low > limit:
            return None
        data = c.create_string_buffer(before.low + 1)
        received = _ULONG()
        if not _kernel.ReadFile(handle, data, len(data), c.byref(received), None):
            raise c.WinError(c.get_last_error())
        if received.value != before.low or _info(handle).snapshot() != before.snapshot():
            raise PermissionError("Markdown changed while reading")
        return data.raw[: received.value]


def _markdown(directory: int, names: list[str], prefix: str, limit: int) -> list[tuple[str, bytes]]:
    entries = []
    for name in names:
        if name.endswith(".md"):
            data = _read_file(directory, name, limit)
            if data is not None:
                entries.append((prefix + name, data))
    return entries


def _account(stack: ExitStack, root: Path) -> tuple[int, list[bytes]]:
    """Identify all components by volume and file ID, including 8.3 aliases."""
    if not root.is_absolute() or len(root.parts) < 2:
        raise PermissionError("Expected an absolute private account directory")
    directory = None
    chain = []
    for part in root.parts:
        directory = stack.enter_context(_open(directory, part, directory=True, traverse_only=True))
        if directory is None:
            raise PermissionError("Missing or redirected account directory")
        chain.append(_identity(directory))
    if directory is None:
        raise PermissionError("Missing account directory")
    return directory, chain


def _prime(stack: ExitStack, account: int, *, scan: bool) -> tuple[int | None, tuple[bytes, ...]]:
    ids: list[bytes] = []
    parent = account
    for part in ("vault", "Prime"):
        handle = stack.enter_context(
            _open(parent, part, directory=True, traverse_only=not scan or part != "Prime")
        )
        if handle is None:
            return None, tuple(ids)
        ids.append(_identity(handle))
        parent = handle
    return parent, tuple(ids)


def identify(roots: Mapping[str, Path]) -> dict[str, tuple[bytes, ...]]:
    # Do not resolve a junction (possibly pointing off-host) to compare roots.
    try:
        with ExitStack() as stack:
            opened = {uid: _account(stack, root) for uid, root in roots.items()}
            for uid, (_, chain) in opened.items():
                if any(chain[-1] in other for peer, (_, other) in opened.items() if peer != uid):
                    raise ValueError("Account roots must be disjoint")
            # Existing vault boundaries are stable. A new empty account may
            # acquire its vault later. Note additions and edits remain visible.
            return {
                uid: (chain[-1], *_prime(stack, account, scan=False)[1])
                for uid, (account, chain) in opened.items()
            }
    except OSError as exc:
        raise ValueError("Invalid Windows vault root") from exc


def vault_files(
    root: Path, folders: frozenset[str], limit: int, expected: tuple[bytes, ...] | None
) -> list[tuple[str, bytes]]:
    with ExitStack() as stack:
        account, chain = _account(stack, root)
        if expected and chain[-1] != expected[0]:
            raise PermissionError("Account directory changed")
        directory, ids = _prime(stack, account, scan=True)
        if expected and ids[: len(expected) - 1] != expected[1:]:
            raise PermissionError("Vault directory changed")
        if directory is None:
            return []
        names = _names(directory)
        entries = _markdown(directory, names, "Prime/", limit)
        for child in sorted(folders.intersection(names)):
            with _open(directory, child, directory=True) as sub:
                if sub is not None:
                    entries.extend(_markdown(sub, _names(sub), f"Prime/{child}/", limit))
        return entries
