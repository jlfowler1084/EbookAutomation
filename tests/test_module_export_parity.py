"""EB-399 follow-up: the module manifest and the module export the same functions.

EB-399 was a bug where three BookFinder functions were in the psm1's
Export-ModuleMember list but not in the psd1's FunctionsToExport, so importing
the module through its manifest hid them. These tests read both lists as text
(no PowerShell needed) and fail when they differ, when either cannot be parsed,
or when the feature manifest leaves out the BookFinder functions.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PSD1 = ROOT / "module" / "EbookAutomation.psd1"
PSM1 = ROOT / "module" / "EbookAutomation.psm1"
FEATURE_MANIFEST = ROOT / "feature-manifest.json"

BOOKFINDER = {
    "Invoke-EbookBookSearch",
    "Invoke-EbookBookDownload",
    "Invoke-EbookBookDownloadFromList",
}


def _strip_comments(text: str) -> str:
    """Remove <# #> blocks and # line comments, outside quoted strings."""
    text = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
    text = re.sub(r"`\r?\n", " ", text)  # line continuation
    out = []
    for line in text.splitlines():
        quote = None
        cut = len(line)
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif ch == "#":
                cut = i
                break
        out.append(line[:cut])
    return "\n".join(out)


def _balanced_array(text: str, start: int) -> str:
    """Text inside the @( ... ) that opens at text[start] == '@'."""
    assert text.startswith("@(", start)
    depth = 0
    quote = None
    for i in range(start + 1, len(text)):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start + 2 : i]
    raise ValueError("unbalanced @( ... ) list")


def _names(body: str) -> set:
    """Names in a list body: quoted or bare, separated by commas or newlines."""
    names = set()
    for token in re.split(r"[,\s]+", body.strip()):
        token = token.strip().strip("'\"")
        if token:
            names.add(token)
    return names


def parse_psd1_exports(text: str) -> set:
    text = _strip_comments(text)
    m = re.search(r"\bFunctionsToExport\s*=\s*", text)
    assert m, "FunctionsToExport not found in the module manifest (.psd1)"
    rest = text[m.end():]
    if rest.startswith("@("):
        return _names(_balanced_array(text, m.end()))
    # A single bare or quoted value, or a comma list on one line.
    return _names(rest.splitlines()[0])


def parse_psm1_exports(text: str) -> set:
    text = _strip_comments(text)
    names = set()
    calls = 0
    for m in re.finditer(r"\bExport-ModuleMember\b", text):
        line_end = text.find("\n", m.end())
        line_end = len(text) if line_end == -1 else line_end
        fm = re.search(r"-Function\b\s*", text[m.end():])
        if not fm:
            continue
        calls += 1
        pos = m.end() + fm.end()
        if text.startswith("@(", pos):
            names |= _names(_balanced_array(text, pos))
        else:
            # -Function a, b, c on the rest of the line (to the next -Parameter)
            line = text[pos:line_end]
            line = re.split(r"\s-[A-Za-z]+\b", line)[0]
            names |= _names(line)
    assert calls, "no 'Export-ModuleMember -Function' found in the module (.psm1)"
    return names


@pytest.fixture(scope="module")
def psd1_exports():
    return parse_psd1_exports(PSD1.read_text(encoding="utf-8-sig"))


@pytest.fixture(scope="module")
def psm1_exports():
    return parse_psm1_exports(PSM1.read_text(encoding="utf-8-sig"))


def test_lists_are_not_empty_and_plain(psd1_exports, psm1_exports):
    assert psd1_exports, "FunctionsToExport parsed as empty: the parser is wrong or the list was lost"
    assert psm1_exports, "Export-ModuleMember parsed as empty: the parser is wrong or the list was lost"
    for name in psd1_exports | psm1_exports:
        assert re.fullmatch(r"[A-Za-z][A-Za-z0-9]*-[A-Za-z0-9]+", name), (
            f"unexpected export entry {name!r}: a wildcard or malformed name hides drift"
        )


def test_psd1_and_psm1_export_the_same_functions(psd1_exports, psm1_exports):
    only_psm1 = sorted(psm1_exports - psd1_exports)
    only_psd1 = sorted(psd1_exports - psm1_exports)
    assert not only_psm1 and not only_psd1, (
        "module export lists differ.\n"
        f"  in Export-ModuleMember (psm1) but missing from FunctionsToExport (psd1): {only_psm1}\n"
        f"  in FunctionsToExport (psd1) but missing from Export-ModuleMember (psm1): {only_psd1}"
    )


def test_feature_manifest_lists_bookfinder_functions(psd1_exports):
    data = json.loads(FEATURE_MANIFEST.read_text(encoding="utf-8"))
    listed = {f["name"] for f in data["exported_functions"]}
    missing = sorted(BOOKFINDER - listed)
    assert not missing, f"feature-manifest.json exported_functions lacks: {missing}"
    assert BOOKFINDER <= psd1_exports


# Parser self-tests on invented text, so a parser regression cannot pass as "equal".
def test_parser_handles_commas_comments_and_continuations():
    psd1 = "@{\n FunctionsToExport = @(\n 'A-One', 'B-Two' # note\n 'C-Three'\n )\n}"
    assert parse_psd1_exports(psd1) == {"A-One", "B-Two", "C-Three"}
    psm1 = (
        "# Export-ModuleMember -Function 'Z-Commented'\n"
        "Export-ModuleMember -Function @(\n 'A-One'\n 'B-Two', 'C-Three'\n)\n"
        "Export-ModuleMember -Function D-Four, E-Five -Alias x\n"
    )
    assert parse_psm1_exports(psm1) == {"A-One", "B-Two", "C-Three", "D-Four", "E-Five"}


def test_parser_rejects_missing_lists():
    with pytest.raises(AssertionError):
        parse_psd1_exports("@{ ModuleVersion = '1' }")
    with pytest.raises(AssertionError):
        parse_psm1_exports("function A-One {}")
