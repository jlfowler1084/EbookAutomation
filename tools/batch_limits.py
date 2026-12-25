"""Let batch jobs leave RAM and CPU to the local Flash model, which runs on the same PC (EB-510).

    import batch_limits

    with batch_limits.below_normal_priority(), ProcessPoolExecutor(batch_limits.worker_limit()) as pool:
        ...

Flash uses 16 threads on the 16-core CPU. Beside one audio render and seven extractions it generated 41 tokens per second
with that load at normal priority and 88 with it below normal; alone it generates 108 (medians, 2026-12-24). On the same day
a script with 20 workers, about 1.8 GB each, helped to use up the free RAM.

Windows gives a process started inside the block the same lower priority, so one block around the start of a job is enough.
A single conversion does not use this: somebody waits for it. On other systems the priority is left as it is.
Standard library only.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger("batch_limits")

MAX_WORKERS = 8
RESERVE_GB = 16   # stays free for Flash and everything else
GB_PER_WORKER = 2

_IS_WINDOWS = os.name == "nt"
_BELOW_NORMAL = 0x4000
_LOW_CLASSES = (_BELOW_NORMAL, 0x40)  # below normal, idle

if _IS_WINDOWS:  # pragma: no branch - the declarations are needed only where the calls can run
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # a private instance: no shared argtypes
    _kernel32.GetCurrentProcess.argtypes = ()
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GetPriorityClass.argtypes = (wintypes.HANDLE,)
    _kernel32.GetPriorityClass.restype = wintypes.DWORD
    _kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.SetPriorityClass.restype = wintypes.BOOL

    class _MemoryStatus(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
            (name, ctypes.c_uint64) for name in (
                "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile", "ullTotalVirtual",
                "ullAvailVirtual", "ullAvailExtendedVirtual")]

    _kernel32.GlobalMemoryStatusEx.argtypes = (ctypes.POINTER(_MemoryStatus),)
    _kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL


def free_ram_gb() -> float | None:
    """The RAM Windows can hand out now, in GB, or None when it cannot be read."""
    if not _IS_WINDOWS:
        return None
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return status.ullAvailPhys / 2**30


def worker_limit(free_gb: float | None = None) -> int:
    """How many worker processes a batch job may start: 1 to 8, by the RAM that is free (read now when not given)."""
    if free_gb is None:
        free_gb = free_ram_gb()
    if free_gb is None:
        return MAX_WORKERS
    return max(1, min(MAX_WORKERS, int((free_gb - RESERVE_GB) // GB_PER_WORKER)))


def priority_class() -> int | None:
    """This process's Windows priority class, or None where there is none."""
    return (_kernel32.GetPriorityClass(_kernel32.GetCurrentProcess()) or None) if _IS_WINDOWS else None


def set_priority_class(value: int) -> bool:
    """Give this process a Windows priority class. True when Windows accepted it."""
    return _IS_WINDOWS and bool(_kernel32.SetPriorityClass(_kernel32.GetCurrentProcess(), value))


@contextmanager
def below_normal_priority() -> Iterator[None]:
    """Run a block, and every process it starts, at below-normal CPU priority; afterwards the priority is as before.

    A process that already runs that low or lower is left alone. A refusal is logged and the job runs all the same.
    """
    before = priority_class()
    if before is None or before in _LOW_CLASSES:
        yield
        return
    if not set_priority_class(_BELOW_NORMAL):
        logger.warning("could not lower the CPU priority; the job runs at the priority it has")
        yield
        return
    try:
        yield
    finally:
        set_priority_class(before)
