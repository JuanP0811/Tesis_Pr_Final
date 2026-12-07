"""Allowlisted immutable byte snapshots, with Windows handle/path verification.

This is code-level confinement, not an OS sandbox for the current Python user.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat

from .contracts import MAX_MANIFEST_BYTES
from .errors import BundleError

DENIED_ROOT_PARTS = {"evaluator_private", "rca_blind_runs", "re2_ob", "experiment_controller"}
DATA_PATH = re.compile(r"data/src-[a-f0-9]{12}\.parquet\Z")


def check_chain(path: Path) -> None:
    current = Path(path.anchor)
    try:
        for part in path.parts[1:]:
            current /= part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise BundleError("REPARSE_POINT")
    except OSError as exc:
        raise BundleError("FILE_UNAVAILABLE") from exc


def _open_windows(path: Path):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    # OPEN_EXISTING, OPEN_REPARSE_POINT. Share reads only: deny write/delete while held.
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000 | 0x08000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise BundleError("FILE_OPEN_DENIED")
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    try:
        class AttributeTag(ctypes.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]
        info = AttributeTag()
        get_info = kernel.GetFileInformationByHandleEx
        get_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        if not get_info(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise BundleError("HANDLE_VERIFICATION")
        if info.attributes & (0x400 | 0x10):
            raise BundleError("REPARSE_POINT")
        final = kernel.GetFinalPathNameByHandleW
        final.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        final.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(32768)
        n = final(handle, buf, len(buf), 0)
        if n == 0 or n >= len(buf):
            raise BundleError("HANDLE_VERIFICATION")
        actual = buf.value
        if actual.startswith("\\\\?\\"):
            actual = actual[4:]
        if os.path.normcase(actual) != os.path.normcase(str(path)):
            raise BundleError("HANDLE_PATH_MISMATCH")
        fd = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY)
        handle = None  # fd owns the OS handle now
        return os.fdopen(fd, "rb")
    finally:
        if handle is not None:
            close(handle)


def _open_file(path: Path):
    if os.name == "nt":
        return _open_windows(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    return os.fdopen(fd, "rb")


class BundleAccess:
    def __init__(self, root: Path | str):
        raw = Path(os.path.abspath(root))
        if raw.anchor.startswith("\\\\") or any(p.casefold() in DENIED_ROOT_PARTS or "re2ob_" in p.casefold() for p in raw.parts):
            raise BundleError("PRIVATE_ROOT")
        check_chain(raw)
        if not raw.is_dir():
            raise BundleError("INPUT_ROOT")
        self.root = raw
        self.allowed: dict[str, tuple[str, str]] = {}
        self.audit: list[str] = []

    def _read(self, relative: str, maximum: int, expected_hash: str | None = None) -> bytes:
        if relative != "run_manifest.json" and not DATA_PATH.fullmatch(relative):
            raise BundleError("UNSAFE_PATH")
        path = self.root.joinpath(*relative.split("/"))
        check_chain(path)
        try:
            with _open_file(path) as f:
                before = os.fstat(f.fileno())
                check_chain(path)
                if not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
                    raise BundleError("INPUT_LIMIT")
                payload = f.read(maximum + 1)
                after = os.fstat(f.fileno())
                if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                    raise BundleError("INPUT_CHANGED")
        except OSError as exc:
            raise BundleError("FILE_OPEN_DENIED") from exc
        if len(payload) > maximum:
            raise BundleError("INPUT_LIMIT")
        if expected_hash is not None and hashlib.sha256(payload).hexdigest() != expected_hash:
            raise BundleError("HASH_MISMATCH")
        self.audit.append(relative)
        return payload

    def manifest_bytes(self, name: str = "run_manifest.json") -> bytes:
        if name != "run_manifest.json":
            raise BundleError("MANIFEST_NAME")
        return self._read(name, MAX_MANIFEST_BYTES)

    def authorize(self, manifest) -> None:
        self.allowed = {s["alias"]: (s["relative_path"], s["sha256"]) for s in manifest.data["sources"]
                        if s["availability"]["status"] in {"available", "partial"}}

    def source_bytes(self, descriptor: dict, maximum: int) -> bytes:
        expected = self.allowed.get(descriptor["alias"])
        if expected is None or expected != (descriptor["relative_path"], descriptor["sha256"]):
            raise BundleError("UNLISTED_FILE")
        return self._read(expected[0], maximum, expected[1])
