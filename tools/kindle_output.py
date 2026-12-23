"""The exact path of the file Convert-ToKindle made, for the harnesses that run it in a ``pwsh`` child (EB-478).

PowerShell writes redirected output in the console's code page, so the path in the log line ``done -> <path>`` can lose
characters: with code page 437 the curly apostrophe of a title arrives as a straight one, and the path then names no
file. ``PRINT_PATH`` makes the child print the path once more as JSON with every non-ASCII character escaped. It leaves
the console's encoding alone, because the module reads its Python helpers through that same setting: a changed one would
let the harness test something else than production runs.
"""

from __future__ import annotations

import json
import re

# Goes behind the Convert-ToKindle call in the -Command string. A result without a path prints nothing.
PRINT_PATH = (
    " | ForEach-Object { $_; if ($_.OutputPath) { 'kindle-output: ' + "
    "(ConvertTo-Json ([string]$_.OutputPath) -Compress -EscapeHandling EscapeNonAscii) } }"
)

_LINE = re.compile(r'^kindle-output: (".*")\s*$', re.MULTILINE)


def exact_path(logged: str, output: str) -> str:
    """The path as ``PRINT_PATH`` printed it in ``output``; ``logged``, the path from the log line, without such a line.

    Ask only after a ``done ->`` line was found: a book served from the conversion cache has a path too, but no file
    was made (EB-455).
    """
    lines = _LINE.findall(output or "")
    if not lines:
        return logged
    try:
        return json.loads(lines[-1])
    except ValueError:
        return logged
