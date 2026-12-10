"""EB-366 Unit 1: bounded, read-only text reader for PDF and EPUB files.

Downloads files are untrusted, and only a separate process can bound the time a
PDF library spends on a bad file. ``probe_text`` therefore runs the extraction in
a child process (this file, started as a script) that the parent stops at the
time limit, tree-kill included.

Design points that are easy to get wrong:

* **Result channel.** The child writes ``json.dumps(..., ensure_ascii=True)`` as
  bytes to ``sys.stdout.buffer``. The parent reads the pipe in binary mode with a
  hard byte cap and decodes strictly. No result file is written: the text of a
  possibly private file never touches disk.
* **Child stderr** goes to a caller-supplied log path, or is discarded. It never
  reaches the console, because error text can carry file names.
* **Environment.** The child gets an allowlisted environment (no API keys, no
  proxy variables) and runs with the system temp folder as its working
  directory, never the file's folder.
* **Nothing is extracted to disk.** EPUB entries are read from the archive into
  memory under an entry-count cap and a per-entry byte cap.
* **Known gap:** no memory limit is placed on the child. A Windows job object
  would do it, but it is not simple to add; the time limit and the byte caps are
  the bounds that exist today.

This module imports only the standard library (plus PyMuPDF inside the worker),
so the worker starts quickly and the parent never imports ``tools/scan_bench``
(whose top-level code reconfigures stdout/stderr and imports ``llm_providers``).
"""
from __future__ import annotations

import codecs
import hashlib
import json
import logging
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import asdict, dataclass, fields
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

# Bound into the pilot's design freeze: bump when reading behaviour changes.
READER_VERSION = "textprobe-v1"

STATUS_READABLE = "readable"
STATUS_UNREADABLE = "unreadable"
STATUS_UNSUPPORTED = "unsupported"

CAT_NO_TEXT = "no_text"  # R16: nothing to read in the window
CAT_LIMIT = "limit"  # R15: too large, timed out, encrypted, corrupt, refused

SUPPORTED_EXTS = frozenset({".pdf", ".epub"})

_DRAIN_TIMEOUT_S = 3.0
_READ_CHUNK = 65536
_ENV_ALLOWLIST = frozenset({"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP"})


@dataclass(frozen=True)
class Limits:
    """Starting limits from the plan; tuned on the development set and fixed at the design freeze."""

    max_file_bytes: int = 300 * 1024 * 1024
    front_pages: int = 12
    front_chars: int = 24_000
    evidence_front_pages: int = 30
    evidence_tail_pages: int = 5
    evidence_chars: int = 80_000
    time_limit_s: int = 60
    min_letters: int = 200
    epub_entry_bytes: int = 4 * 1024 * 1024
    epub_max_entries: int = 10_000
    max_result_bytes: int = 4 * 1024 * 1024


@dataclass(frozen=True)
class ProbeResult:
    status: str
    category: str | None = None
    reason: str = ""
    page_count: int = 0
    pages_read: int = 0
    chars_read: int = 0
    cut_short: bool = False
    front_text: str = ""
    evidence_text: str = ""
    text_digest: str = ""

    @property
    def readable(self) -> bool:
        return self.status == STATUS_READABLE


@dataclass(frozen=True)
class ChildOutcome:
    payload: dict | None
    failure: str | None  # timeout | oversized | abnormal_exit | undecodable | no_output | spawn_failed


# =========================================================================== parent side
def _unreadable(category: str, reason: str, **kw) -> ProbeResult:
    return ProbeResult(status=STATUS_UNREADABLE, category=category, reason=reason, **kw)


def probe_text(path: Path | str, limits: Limits | None = None, error_log: Path | str | None = None) -> ProbeResult:
    """Read a bounded slice of ``path``'s text. Never raises for a bad file; never modifies it."""
    limits = limits or Limits()
    path = Path(path)
    if path.suffix.lower() not in SUPPORTED_EXTS:
        return ProbeResult(status=STATUS_UNSUPPORTED, reason=f"unsupported format {path.suffix.lower() or '(none)'}")
    try:
        size = path.stat().st_size
    except OSError:
        return _unreadable(CAT_LIMIT, "stat failed")
    if size > limits.max_file_bytes:
        return _unreadable(CAT_LIMIT, "file size over limit")
    if size == 0:
        return _unreadable(CAT_NO_TEXT, "empty file")

    outcome = _run_child(_worker_cmd(path, limits), limits, error_log=error_log)
    if outcome.payload is None:
        return _unreadable(CAT_LIMIT, f"reader failed: {outcome.failure}")
    return _result_from_payload(outcome.payload, limits)


def _result_from_payload(payload: dict, limits: Limits) -> ProbeResult:
    try:
        status = payload["status"]
        if status == STATUS_UNREADABLE:
            return _unreadable(
                payload["category"],
                str(payload.get("reason", ""))[:200],
                page_count=int(payload.get("page_count", 0)),
                pages_read=int(payload.get("pages_read", 0)),
            )
        front = str(payload.get("front_text", ""))
        evidence = str(payload.get("evidence_text", ""))
        page_count = int(payload.get("page_count", 0))
        pages_read = int(payload.get("pages_read", 0))
        cut_short = bool(payload.get("cut_short", False))
    except (KeyError, TypeError, ValueError):
        return _unreadable(CAT_LIMIT, "reader failed: undecodable")

    letters = sum(1 for ch in front if ch.isalnum())
    if letters < limits.min_letters:
        return _unreadable(CAT_NO_TEXT, "too little text in window", page_count=page_count, pages_read=pages_read)
    return ProbeResult(
        status=STATUS_READABLE,
        page_count=page_count,
        pages_read=pages_read,
        chars_read=len(front),
        cut_short=cut_short,
        front_text=front,
        evidence_text=evidence,
        text_digest=hashlib.sha256(front.encode("utf-8")).hexdigest(),
    )


def _worker_cmd(path: Path, limits: Limits) -> list[str]:
    # -E: ignore PYTHON* variables; -P: do not put this folder (tools/book_filer) on sys.path.
    return [
        sys.executable,
        "-E",
        "-P",
        str(Path(__file__).resolve()),
        "--worker",
        str(path),
        json.dumps(asdict(limits)),
    ]


def _child_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() in _ENV_ALLOWLIST}


def _import_psutil():
    try:
        import psutil
    except ImportError:
        return None
    return psutil


def _kill_process_tree(pid: int) -> None:
    """Kill ``pid`` and every descendant while ``pid`` is still alive.

    ``subprocess.run(timeout=...)`` on Windows kills only the direct child and then blocks
    until every grandchild holding the inherited pipe handles exits, so a timeout there
    cannot be trusted to stop a process tree. psutil is used when importable;
    ``taskkill /F /T /PID`` otherwise. Every kill is wrapped so one failure cannot skip the rest.
    """
    psutil = _import_psutil()
    if psutil is not None:
        try:
            parent = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return
        except Exception as exc:  # noqa: BLE001 - never abort the kill sequence
            logger.debug("textprobe kill: could not open pid %s: %s", pid, type(exc).__name__)
            return
        try:
            children = parent.children(recursive=True)
        except Exception as exc:  # noqa: BLE001
            logger.debug("textprobe kill: could not list children: %s", type(exc).__name__)
            children = []
        for child in children:
            try:
                child.kill()
            except Exception as exc:  # noqa: BLE001 - one failure must not skip the rest
                logger.debug("textprobe kill: child kill failed: %s", type(exc).__name__)
        try:
            parent.kill()
        except Exception as exc:  # noqa: BLE001 - the caller's proc.kill() still runs
            logger.debug("textprobe kill: parent kill failed: %s", type(exc).__name__)
        return

    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("textprobe kill: taskkill failed: %s", type(exc).__name__)


def _drain(stream, buf: bytearray, cap: int, overflow: threading.Event) -> None:
    try:
        while True:
            chunk = stream.read1(_READ_CHUNK)
            if not chunk:
                return
            if len(buf) + len(chunk) > cap:
                overflow.set()
                return
            buf.extend(chunk)
    except (OSError, ValueError):
        return


def _run_child(cmd: list[str], limits: Limits, error_log: Path | str | None = None) -> ChildOutcome:
    """Run ``cmd``, return its JSON stdout payload or a named failure. Stops the whole tree at the limit."""
    log_fh = None
    try:
        if error_log is not None:
            log_fh = open(error_log, "ab")  # noqa: SIM115 - closed in finally
        stderr_target = log_fh if log_fh is not None else subprocess.DEVNULL
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=stderr_target,
                env=_child_env(),
                cwd=tempfile.gettempdir(),
                creationflags=flags,
            )
        except OSError:
            return ChildOutcome(None, "spawn_failed")

        buf = bytearray()
        overflow = threading.Event()
        reader = threading.Thread(target=_drain, args=(proc.stdout, buf, limits.max_result_bytes, overflow), daemon=True)
        reader.start()
        deadline = time.monotonic() + limits.time_limit_s

        failure: str | None = None
        try:
            reader.join(timeout=limits.time_limit_s)
            if overflow.is_set():
                failure = "oversized"
            elif reader.is_alive():
                failure = "timeout"
            else:
                try:
                    proc.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    failure = "timeout"
        except BaseException:  # an interrupt (Ctrl-C, a shutdown) while waiting must not leave the reader running
            _kill_process_tree(proc.pid)
            try:
                proc.kill()
            except OSError:
                pass
            raise

        if failure is not None:
            _kill_process_tree(proc.pid)  # while the root is still alive
            try:
                proc.kill()
            except OSError:
                pass
            reader.join(timeout=_DRAIN_TIMEOUT_S)
        try:
            proc.wait(timeout=_DRAIN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            logger.error("textprobe: pid %s did not exit after the tree kill", proc.pid)
        try:
            proc.stdout.close()
        except OSError:
            pass

        if failure is not None:
            return ChildOutcome(None, failure)
        if proc.returncode != 0:
            return ChildOutcome(None, "abnormal_exit")
        if not buf:
            return ChildOutcome(None, "no_output")
        try:
            payload = json.loads(bytes(buf).decode("utf-8"))  # strict decode
        except (UnicodeDecodeError, ValueError):
            return ChildOutcome(None, "undecodable")
        if not isinstance(payload, dict):
            return ChildOutcome(None, "undecodable")
        return ChildOutcome(payload, None)
    finally:
        if log_fh is not None:
            log_fh.close()


# =========================================================================== worker side
class _TextExtractor(HTMLParser):
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "blockquote", "title"}
    _SKIP = {"script", "style", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth:
            self.parts.append(data)


def _html_to_text(raw: bytes) -> str:
    try:
        html = raw.decode("utf-8")
    except UnicodeDecodeError:
        html = raw.decode("cp1252", errors="replace")
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\f\v\r]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _cut_at_word(text: str, limit: int) -> tuple[str, bool]:
    """Cut ``text`` to at most ``limit`` chars on a word boundary. Returns (text, was_cut)."""
    if len(text) <= limit:
        return text, False
    if text[limit].isspace():
        return text[:limit].rstrip(), True
    head = text[:limit]
    idx = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"))
    return (head[:idx].rstrip() if idx > 0 else head), True


_ENTITY_RE = re.compile(rb"<!ENTITY", re.IGNORECASE)
_DOCTYPE_SUBSET_RE = re.compile(rb"<!DOCTYPE[^>\[]*\[", re.IGNORECASE)


def _has_entity_declaration(raw: bytes) -> bool:
    """True for an ENTITY declaration or a DOCTYPE with an internal subset.

    A plain XHTML DOCTYPE (public identifier only) is ubiquitous in real EPUBs and carries
    no expansion risk, so it is allowed.
    """
    return bool(_ENTITY_RE.search(raw) or _DOCTYPE_SUBSET_RE.search(raw))


_NOT_UTF8_BOMS = (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
_NUL = bytes(1)


def _check_package_bytes(raw: bytes) -> None:
    """Refuse a package-level XML file that is not UTF-8, then one that declares entities.

    The entity check works on raw bytes, and UTF-16/32 text hides ``<!ENTITY`` from a byte
    pattern while the XML parser still decodes and honours it. So a UTF-16/32 byte-order mark,
    or any NUL byte, is refused before the pattern runs and before the parser sees the file.
    A UTF-8 byte-order mark is fine.
    """
    if _NUL in raw or raw.startswith(_NOT_UTF8_BOMS):
        raise _Refused(CAT_LIMIT, "package file is not utf-8")
    if _has_entity_declaration(raw):
        raise _Refused(CAT_LIMIT, "entity declaration in package")


class _Refused(Exception):
    def __init__(self, category: str, reason: str) -> None:
        super().__init__(reason)
        self.category = category
        self.reason = reason


def _read_capped(zf: zipfile.ZipFile, name: str, cap: int) -> tuple[bytes, bool]:
    with zf.open(name) as fh:
        data = fh.read(cap + 1)
    return (data[:cap], True) if len(data) > cap else (data, False)


def _safe_member(base_dir: str, href: str) -> str | None:
    href = unquote(href.split("#", 1)[0])
    if not href or href.startswith("/") or "\\" in href or ":" in href.split("/", 1)[0]:
        return None
    joined = posixpath.normpath(posixpath.join(base_dir, href))
    if joined.startswith("..") or joined.startswith("/") or "/../" in f"/{joined}/":
        return None
    return joined


def _epub_documents(path: Path, limits: Limits) -> tuple[list[str], int, bool, zipfile.ZipFile]:
    """Open the archive and return (ordered member names, spine count, any_entry_capped, zf)."""
    zf = zipfile.ZipFile(path)
    try:
        names = zf.namelist()
        if len(names) > limits.epub_max_entries:
            raise _Refused(CAT_LIMIT, "too many archive entries")
        cap = limits.epub_entry_bytes

        container_raw, _ = _read_capped(zf, "META-INF/container.xml", cap)
        _check_package_bytes(container_raw)
        container = ET.fromstring(container_raw)
        rootfile = container.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
        if rootfile is None or not rootfile.get("full-path"):
            raise _Refused(CAT_LIMIT, "no package file")
        opf_name = _safe_member("", rootfile.get("full-path"))
        if opf_name is None:
            raise _Refused(CAT_LIMIT, "unsafe package path")
        opf_raw, _ = _read_capped(zf, opf_name, cap)
        _check_package_bytes(opf_raw)
        opf = ET.fromstring(opf_raw)

        base = posixpath.dirname(opf_name)
        manifest = {
            el.get("id"): el.get("href")
            for el in opf.iter()
            if el.tag.endswith("}item") or el.tag == "item"
            if el.get("id") and el.get("href")
        }
        spine_members: list[str] = []
        for el in opf.iter():
            if el.tag.endswith("}itemref") or el.tag == "itemref":
                href = manifest.get(el.get("idref"))
                member = _safe_member(base, href) if href else None
                if member is not None and member in names:
                    spine_members.append(member)

        if "META-INF/encryption.xml" in names:
            enc_raw, _ = _read_capped(zf, "META-INF/encryption.xml", cap)
            _check_package_bytes(enc_raw)
            enc = ET.fromstring(enc_raw)
            encrypted = {
                posixpath.normpath(unquote(el.get("URI", "")))
                for el in enc.iter()
                if el.tag.endswith("}CipherReference") and el.get("URI")
            }
            if encrypted & set(spine_members):  # font obfuscation alone does not count
                raise _Refused(CAT_LIMIT, "encrypted content")
        return spine_members, len(spine_members), False, zf
    except BaseException:
        zf.close()
        raise


def _read_epub(path: Path, limits: Limits) -> dict:
    members, page_count, _, zf = _epub_documents(path, limits)
    with zf:
        budget = max(limits.front_chars, limits.evidence_chars)
        texts: dict[int, str] = {}
        any_capped = False

        def load(i: int) -> str:
            nonlocal any_capped
            if i not in texts:
                raw, capped = _read_capped(zf, members[i], limits.epub_entry_bytes)
                if _has_entity_declaration(raw):
                    raise _Refused(CAT_LIMIT, "entity declaration in content")
                any_capped = any_capped or capped
                texts[i] = _html_to_text(raw)
            return texts[i]

        front_parts: list[str] = []
        total = 0
        used = 0
        for i in range(min(page_count, limits.evidence_front_pages)):
            t = load(i)
            used += 1
            front_parts.append(t)
            total += len(t)
            if total >= budget:
                break
        # Front window: the first documents, up to front_pages and front_chars.
        front_raw = "\n\n".join(load(i) for i in range(min(page_count, limits.front_pages)))
        front, front_cut = _cut_at_word(front_raw, limits.front_chars)
        # An entry that was itself cut at the byte cap also counts as cut short.
        evidence_raw = "\n\n".join(front_parts)
        tail_start = max(used, page_count - limits.evidence_tail_pages)
        tail = [load(i) for i in range(tail_start, page_count)]
        if tail:
            evidence_raw = evidence_raw + "\n\n" + "\n\n".join(tail)
        evidence, _ = _cut_at_word(evidence_raw, limits.evidence_chars)
        pages_read = min(page_count, limits.front_pages)
        return {
            "status": STATUS_READABLE,
            "page_count": page_count,
            "pages_read": pages_read,
            "cut_short": bool(front_cut or any_capped or page_count > limits.front_pages),
            "front_text": front,
            "evidence_text": evidence,
        }


def _read_pdf(path: Path, limits: Limits) -> dict:
    import fitz  # PyMuPDF; imported here so the parent never needs it

    doc = fitz.open(str(path))
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise _Refused(CAT_LIMIT, "encrypted pdf")
        page_count = doc.page_count

        def page_text(i: int) -> str:
            return doc.load_page(i).get_text("text")

        front_parts: list[str] = []
        pages_read = 0
        total = 0
        for i in range(min(page_count, limits.front_pages)):
            t = page_text(i)
            pages_read += 1
            front_parts.append(t)
            total += len(t)
            if total >= limits.front_chars:
                break
        front, front_cut = _cut_at_word("".join(front_parts), limits.front_chars)

        ev_parts = list(front_parts)
        ev_end = min(page_count, limits.evidence_front_pages)
        total_ev = sum(len(p) for p in ev_parts)
        for i in range(pages_read, ev_end):
            if total_ev >= limits.evidence_chars:
                break
            t = page_text(i)
            ev_parts.append(t)
            total_ev += len(t)
        tail_start = max(ev_end, page_count - limits.evidence_tail_pages)
        for i in range(tail_start, page_count):
            ev_parts.append(page_text(i))
        evidence, _ = _cut_at_word("".join(ev_parts), limits.evidence_chars)
        return {
            "status": STATUS_READABLE,
            "page_count": page_count,
            "pages_read": pages_read,
            "cut_short": bool(front_cut or page_count > pages_read),
            "front_text": front,
            "evidence_text": evidence,
        }
    finally:
        doc.close()


def _worker_read(path: Path, limits: Limits) -> dict:
    """Run in the child. Error text is reduced to a class name: messages can carry file names."""
    try:
        if path.suffix.lower() == ".pdf":
            return _read_pdf(path, limits)
        return _read_epub(path, limits)
    except _Refused as exc:
        return {"status": STATUS_UNREADABLE, "category": exc.category, "reason": exc.reason}
    except zipfile.BadZipFile:
        return {"status": STATUS_UNREADABLE, "category": CAT_LIMIT, "reason": "corrupt archive"}
    except MemoryError:
        return {"status": STATUS_UNREADABLE, "category": CAT_LIMIT, "reason": "out of memory"}
    except Exception as exc:  # noqa: BLE001 - any parser failure is "unreadable", never a crash
        return {"status": STATUS_UNREADABLE, "category": CAT_LIMIT, "reason": f"corrupt: {type(exc).__name__}"}


def _worker_main(argv: list[str]) -> int:
    path = Path(argv[2])
    allowed = {f.name for f in fields(Limits)}
    limits = Limits(**{k: v for k, v in json.loads(argv[3]).items() if k in allowed})
    out = sys.stdout.buffer
    sys.stdout = sys.stderr  # a stray print() in a parser must not corrupt the protocol channel
    result = _worker_read(path, limits)
    out.write(json.dumps(result, ensure_ascii=True).encode("ascii"))
    out.flush()
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--worker":
        sys.exit(_worker_main(sys.argv))
    sys.exit("textprobe is a library; it runs itself only as a worker")
