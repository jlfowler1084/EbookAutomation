"""Kill a timed-out child and every process it started, even after the child itself has exited (EB-418).

``taskkill /T`` and psutil's ``children(recursive=True)`` walk the tree from the child's PID. Once the child
has exited, its grandchildren (Calibre, Kindle Previewer, ebook-convert workers) cannot be reached that way:
they keep the inherited pipes open, ``communicate()`` waits on them, and they survive the kill.

On Windows each child is put in a Job Object as soon as it starts (:class:`ProcessJob`). Every process it
starts afterwards joins the same job, so :meth:`ProcessJob.terminate` reaches them whoever exited first. The
PID walk (:func:`kill_process_tree`) still runs after it, for a process started in the moment before the
child joined the job, or when no job could be made (an exited child, a stand-in object, another platform).

The job is terminated only on the timeout path; a run that finishes normally is left exactly as before.
Standard library only (``ctypes``); psutil is used when importable, never required.

Used by ``tools/test_pipeline.py`` (``run_captured``) and ``tools/scan_bench.py`` (``run_with_tree_kill``).
"""
from __future__ import annotations

import logging
import os
import subprocess
from typing import Any

logger = logging.getLogger("proc_tree")

_IS_WINDOWS = os.name == "nt"
_TERMINATED_EXIT_CODE = 1  # what Popen.kill() (TerminateProcess) gives a process on Windows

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


class ProcessJob:
    """A Windows Job Object holding one child this code started, and everything that child starts.

    :meth:`attach` takes the handle ``subprocess.Popen`` keeps for the process it created (``_handle``),
    never a PID: a PID can name an unrelated process (a stand-in object in a test, or a reused number), and
    terminating the job would then kill it. Anything without that handle gets an empty job. Every method is
    best effort and never raises.
    """

    def __init__(self, handle: Any = None):
        self._handle = handle

    @property
    def attached(self) -> bool:
        return self._handle is not None

    @classmethod
    def attach(cls, proc: Any) -> ProcessJob:
        process_handle = getattr(proc, "_handle", None)
        if not _IS_WINDOWS or process_handle is None:
            return cls()
        job = None
        try:
            job = _kernel32.CreateJobObjectW(None, None)
            if not job:
                return cls()
            if not _kernel32.AssignProcessToJobObject(job, int(process_handle)):
                logger.debug("proc_tree: pid %s could not join a job (error %s)",
                             getattr(proc, "pid", "?"), ctypes.get_last_error())
                _kernel32.CloseHandle(job)
                return cls()
            return cls(job)
        except Exception as exc:  # noqa: BLE001 - no job means the PID walk alone, as before
            logger.debug("proc_tree: no job for pid %s (%s)", getattr(proc, "pid", "?"), type(exc).__name__)
            if job:
                try:
                    _kernel32.CloseHandle(job)
                except Exception:  # noqa: BLE001
                    pass
            return cls()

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
        """Release the job handle. The processes in it are not touched (no kill-on-close)."""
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
