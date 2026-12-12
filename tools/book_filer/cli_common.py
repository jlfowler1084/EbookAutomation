"""What the two intake CLIs share: exit codes, the parser, the counts-only error handler and the
console test.

The error handler never prints a message taken from an exception, because a message can hold a file
name and a session's console output leaves the machine. It prints the exception's class and, when
known, a row id.

Exit codes follow the repo's 0/1/2/3 convention: 0 ok, 1 warning, 2 a guardrail failed,
3 infrastructure or usage error.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Callable

from .pilot_frame import SourceError

STD_INPUT = -10
STD_OUTPUT = -11


class ExitCode:
    OK = 0
    WARN = 1
    FAIL = 2
    ERROR = 3


class ExitCodeParser(argparse.ArgumentParser):
    """A usage error exits 3 (infrastructure/usage), not argparse's default 2, which is reserved
    for a failed guardrail."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(ExitCode.ERROR, f"{self.prog}: error: {message}\n")


class RowFault(RuntimeError):
    """Wraps a failure with the row id it happened on. Only the cause's class name is ever printed."""

    def __init__(self, row_id: str, cause: BaseException) -> None:
        super().__init__(row_id)
        self.row_id = row_id
        self.cause = cause


def out(line: str) -> None:
    sys.stdout.write(line + "\n")


def err(line: str) -> None:
    sys.stderr.write(line + "\n")


def run_guarded(command: Callable[[], int], *, source_exit: int = ExitCode.ERROR) -> int:
    """Run a command so that nothing file-derived can reach the console through a failure."""
    try:
        return command()
    except SourceError as exc:  # the role and a fixed reason; never a path
        err(f"error: source {exc.source}: {exc.reason}")
        return source_exit
    except RowFault as exc:
        err(f"error: {type(exc.cause).__name__} on row {exc.row_id}")
        return ExitCode.ERROR
    except Exception as exc:  # noqa: BLE001 - the handler must never print file-derived text
        err(f"error: {type(exc).__name__}")
        return ExitCode.ERROR


def is_console_handle(std_id: int) -> bool:
    """True when the operating system reports a console mode for one standard handle.

    ``isatty`` is not used: on Windows it is true for the null device. A pipe, a file and the null
    device all have no console mode. Off Windows the answer is always False.
    """
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    mode = wintypes.DWORD()
    handle = kernel32.GetStdHandle(wintypes.DWORD(std_id & 0xFFFFFFFF))
    return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def has_console() -> bool:
    """A person can be asked: both standard input and standard output are a console. This stops
    scheduled jobs, pipes and input from the null device. It is not a control against someone with
    access to the files, and nothing turns it off."""
    return is_console_handle(STD_INPUT) and is_console_handle(STD_OUTPUT)
