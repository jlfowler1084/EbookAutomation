"""Kill a timed-out child and every process it started, even after the child itself has exited (EB-418).

``taskkill /T`` and psutil's ``children(recursive=True)`` walk the tree from the child's PID. Once the child
has exited, its grandchildren (Calibre, Kindle Previewer, ebook-convert workers) cannot be reached that way:
they keep the inherited pipes open, ``communicate()`` waits on them, and they survive the kill.

On Windows each child is put in a Job Object as soon as it starts (:class:`ProcessJob`). Every process it
starts afterwards joins the same job, so :meth:`ProcessJob.terminate` reaches them whoever exited first. The
PID walk (:func:`kill_process_tree`) still runs after it, for a process started in the moment before the
child joined the job, or when no job could be made (an exited child, a stand-in object, another platform).

A plain job is terminated only on the timeout path; a run that finishes normally is left exactly as before.
A job made with ``kill_on_close=True`` (EB-392, local todo 002) also kills whatever is still in it when its
handle closes: at the end of the caller's ``with`` block, and, because Windows closes every handle of a process
that dies, when the caller itself dies (killed, crashed, Ctrl-C). Nothing it started is left running then.
Standard library only (``ctypes``); psutil is used when importable, never required.

Used by ``tools/test_pipeline.py`` (``run_captured``, plain jobs) and ``tools/scan_bench.py``
(``run_with_tree_kill``, kill on close: a resumed bench run must never race a conversion an earlier run left).
"""
from __future__ import annotations

import logging
import os
import subprocess
from typing import Any

logger = logging.getLogger("proc_tree")

_IS_WINDOWS = os.name == "nt"
_TERMINATED_EXIT_CODE = 1  # what Popen.kill() (TerminateProcess) gives a process on Windows
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9  # the JOBOBJECTINFOCLASS value

if _IS_WINDOWS:  # pragma: no branch - the declarations are needed only where the calls can run
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # a private instance: no shared argtypes
    _kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL

    class _BasicLimits(ctypes.Structure):  # JOBOBJECT_BASIC_LIMIT_INFORMATION
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):  # IO_COUNTERS
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _ExtendedLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


def _set_kill_on_close(job: Any) -> bool:
    """Make closing the last handle of ``job`` kill every process in it. True when Windows accepted it."""
    info = _ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    return bool(_kernel32.SetInformationJobObject(
        job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)))


class ProcessJob:
    """A Windows Job Object holding one child this code started, and everything that child starts.

    :meth:`attach` takes the handle ``subprocess.Popen`` keeps for the process it created (``_handle``),
    never a PID: a PID can name an unrelated process (a stand-in object in a test, or a reused number), and
    terminating the job would then kill it. Anything without that handle gets an empty job. Every method is
    best effort and never raises.
    """

    def __init__(self, handle: Any = None, kills_on_close: bool = False):
        self._handle = handle
        self._kills_on_close = bool(handle is not None and kills_on_close)

    @property
    def attached(self) -> bool:
        return self._handle is not None

    @property
    def kills_on_close(self) -> bool:
        """True when closing the job (or the death of this process) kills what is still in it."""
        return self._kills_on_close

    @classmethod
    def attach(cls, proc: Any, *, kill_on_close: bool = False) -> ProcessJob:
        """Put ``proc`` (a ``subprocess.Popen`` this code started) in a new job.

        ``kill_on_close`` ties the processes to this one: closing the job, or this process dying, kills them.
        When that was asked for a real process and cannot be had, a warning says so, and the job is still
        returned without it (or empty), so the timeout kill works as before.
        """
        process_handle = getattr(proc, "_handle", None)
        if not _IS_WINDOWS or process_handle is None:
            return cls()
        pid = getattr(proc, "pid", "?")
        job = None
        kills = False
        try:
            job = _kernel32.CreateJobObjectW(None, None)
            if not job:
                job = None
            else:
                if kill_on_close:
                    try:
                        kills = _set_kill_on_close(job)
                    except Exception as exc:  # noqa: BLE001 - a plain job is still worth having
                        logger.debug("proc_tree: kill-on-close failed (%s)", type(exc).__name__)
                        kills = False
                if not _kernel32.AssignProcessToJobObject(job, int(process_handle)):
                    logger.debug("proc_tree: pid %s could not join a job (error %s)", pid, ctypes.get_last_error())
                    _kernel32.CloseHandle(job)
                    job = None
        except Exception as exc:  # noqa: BLE001 - no job means the PID walk alone, as before
            logger.debug("proc_tree: no job for pid %s (%s)", pid, type(exc).__name__)
            if job:
                try:
                    _kernel32.CloseHandle(job)
                except Exception:  # noqa: BLE001
                    pass
            job = None
        if kill_on_close and not (job is not None and kills):
            logger.warning("proc_tree: pid %s is not tied to this process: if this process dies first, it keeps "
                           "running", pid)
        return cls(job, kills_on_close=kills)

    def terminate(self) -> bool:
        """Kill every process in the job. True when the job was there and the call succeeded."""
        if self._handle is None:
            return False
        try:
            return bool(_kernel32.TerminateJobObject(self._handle, _TERMINATED_EXIT_CODE))
        except Exception as exc:  # noqa: BLE001
            logger.debug("proc_tree: job terminate failed (%s)", type(exc).__name__)
            return False

    def close(self) -> None:
        """Release the job handle. A plain job leaves its processes alone; a kill-on-close job kills them."""
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            _kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self) -> ProcessJob:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


def kill_process_tree(pid: int) -> None:
    """Kill ``pid`` and every descendant still reachable from it. Best effort: never raises.

    psutil (children, recursive) when importable; ``taskkill /F /T /PID`` otherwise. Every kill is wrapped on
    its own, so one failure (``NoSuchProcess``, ``AccessDenied``, anything else) cannot skip the remaining
    children, the parent, or the caller's own ``proc.kill()``. A PID walk cannot reach a descendant whose
    parent has already exited: that is what :class:`ProcessJob` is for.
    """
    try:
        import psutil
    except ImportError:
        psutil = None  # type: ignore[assignment]

    if psutil is not None:
        try:
            parent = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return
        except Exception as exc:  # noqa: BLE001 - never abort the kill sequence
            logger.debug("kill_process_tree: could not open pid %s: %s", pid, type(exc).__name__)
            return
        try:
            children = parent.children(recursive=True)
        except Exception as exc:  # noqa: BLE001
            logger.debug("kill_process_tree: could not list the children of %s: %s", pid, type(exc).__name__)
            children = []
        for child in children:
            try:
                child.kill()
            except Exception as exc:  # noqa: BLE001 - one failure must not skip the rest
                logger.debug("kill_process_tree: could not kill child %s: %s",
                             getattr(child, "pid", "?"), type(exc).__name__)
        try:
            parent.kill()
        except Exception as exc:  # noqa: BLE001 - the caller's proc.kill() still runs
            logger.debug("kill_process_tree: could not kill %s: %s", pid, type(exc).__name__)
        return

    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("taskkill /T /PID %s failed: %s", pid, type(exc).__name__)
