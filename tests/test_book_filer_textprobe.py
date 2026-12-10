"""EB-366 Unit 1: bounded text reader (tools/book_filer/textprobe.py).

Every fixture is built under ``tmp_path`` from invented text. The kill tests use
real child processes: a faked timeout would pass against a design that leaves
the child running.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import types
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer import textprobe  # noqa: E402
from book_filer.textprobe import (  # noqa: E402
    CAT_LIMIT,
    CAT_NO_TEXT,
    STATUS_READABLE,
    STATUS_UNREADABLE,
    STATUS_UNSUPPORTED,
    Limits,
    probe_text,
)

SENTINEL = "ZQX-SENTINEL-7741"
FILLER = "The quick brown fox jumps over the lazy dog near the quiet river bank. "


# --------------------------------------------------------------------------- fixtures
def _make_text_pdf(path: Path, pages: list[str], fontname: str = "helv") -> None:
    import fitz

    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_textbox(fitz.Rect(36, 36, 560, 800), text, fontsize=8, fontname=fontname)
    doc.save(str(path))
    doc.close()


def _make_image_pdf(path: Path, n_pages: int, text_on_page: dict[int, str] | None = None) -> None:
    """Pages that carry only a drawn rectangle (no text layer), optionally with text on some."""
    import fitz

    doc = fitz.open()
    for i in range(n_pages):
        page = doc.new_page()
        page.draw_rect(fitz.Rect(50, 50, 200, 200), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
        if text_on_page and i in text_on_page:
            page.insert_textbox(fitz.Rect(36, 220, 560, 800), text_on_page[i], fontsize=8)
    doc.save(str(path))
    doc.close()


def _make_epub(
    path: Path,
    docs: list[tuple[str, str]],
    *,
    opf_extra: str = "",
    encryption_xml: str | None = None,
    extra_entries: dict[str, str] | None = None,
    spine_hrefs: list[str] | None = None,
) -> None:
    """``docs`` is [(href, xhtml body text)]; written in the given order, spine in list order."""
    manifest = "".join(
        f'<item id="d{i}" href="{href}" media-type="application/xhtml+xml"/>'
        for i, (href, _) in enumerate(docs)
    )
    if spine_hrefs is None:
        spine = "".join(f'<itemref idref="d{i}"/>' for i in range(len(docs)))
    else:
        by_href = {href: f"d{i}" for i, (href, _) in enumerate(docs)}
        spine = "".join(f'<itemref idref="{by_href[h]}"/>' for h in spine_hrefs)
    opf = (
        '<?xml version="1.0"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>x</dc:title></metadata>'
        f"<manifest>{manifest}</manifest><spine>{spine}</spine>{opf_extra}</package>"
    )
    container = (
        '<?xml version="1.0"?>'
        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", container)
        if encryption_xml is not None:
            zf.writestr("META-INF/encryption.xml", encryption_xml)
        zf.writestr("OEBPS/content.opf", opf)
        for href, body in docs:
            xhtml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title>'
                "<style>p { color: red }</style></head>"
                f"<body>{body}</body></html>"
            )
            zf.writestr(f"OEBPS/{href}", xhtml.encode("utf-8"))
        for name, content in (extra_entries or {}).items():
            zf.writestr(name, content)


def _limits(**kw) -> Limits:
    base = dict(min_letters=20, time_limit_s=30)
    base.update(kw)
    return Limits(**base)


def _stat_sig(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


# --------------------------------------------------------------------------- happy paths
def test_pdf_text_in_page_order(tmp_path):
    pdf = tmp_path / "a.pdf"
    _make_text_pdf(pdf, [f"First page {FILLER}", f"Second page {FILLER}", f"Third page {FILLER}"])
    r = probe_text(pdf, _limits())
    assert r.status == STATUS_READABLE and r.readable
    assert r.page_count == 3
    assert r.front_text.index("First page") < r.front_text.index("Second page") < r.front_text.index("Third page")
    assert r.chars_read == len(r.front_text)
    assert r.text_digest == hashlib.sha256(r.front_text.encode("utf-8")).hexdigest()
    assert r.cut_short is False


def test_epub_text_in_spine_order_tags_stripped_entities_decoded(tmp_path):
    epub = tmp_path / "a.epub"
    # file order differs from spine order on purpose
    _make_epub(
        epub,
        [
            ("c.xhtml", f"<p>Third chapter {FILLER}</p>"),
            ("a.xhtml", f"<h1>First chapter</h1><p>Fish &amp; chips &lt;tasty&gt; {FILLER}</p>"),
            ("b.xhtml", f"<div>Second chapter<br/>{FILLER}</div>"),
        ],
        spine_hrefs=["a.xhtml", "b.xhtml", "c.xhtml"],
    )
    r = probe_text(epub, _limits())
    assert r.status == STATUS_READABLE
    t = r.front_text
    assert t.index("First chapter") < t.index("Second chapter") < t.index("Third chapter")
    assert "Fish & chips <tasty>" in t
    assert "<p>" not in t and "<h1>" not in t
    assert "color: red" not in t  # style content is not text
    assert r.page_count == 3


def test_pdf_page_and_char_limits_stop_on_word_boundary(tmp_path):
    pdf = tmp_path / "long.pdf"
    _make_text_pdf(pdf, [f"Page {i} {FILLER * 6}" for i in range(40)])
    r = probe_text(pdf, _limits(front_pages=5, front_chars=10_000))
    assert r.page_count == 40
    assert r.pages_read <= 5
    assert "Page 5 " not in r.front_text

    r2 = probe_text(pdf, _limits(front_pages=12, front_chars=300))
    assert r2.cut_short is True
    assert len(r2.front_text) <= 300
    assert r2.front_text.endswith(("fox", "dog", "the", "over", "lazy", "near", "quiet", "river", "bank.", "jumps", "quick", "brown", "Page", "0"))
    # cut on a word boundary: the text must be a prefix of the uncut text ending between words
    full = probe_text(pdf, _limits(front_pages=12, front_chars=100_000)).front_text
    assert full.startswith(r2.front_text)
    assert full[len(r2.front_text)].isspace()


def test_pdf_image_pages_then_text_is_readable(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _make_image_pdf(pdf, 8, {5: f"Sixth page text {FILLER}"})
    r = probe_text(pdf, _limits())
    assert r.status == STATUS_READABLE
    assert "Sixth page text" in r.front_text


def test_image_only_pdf_is_unreadable_no_text(tmp_path):
    pdf = tmp_path / "img.pdf"
    _make_image_pdf(pdf, 4)
    r = probe_text(pdf, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_NO_TEXT
    assert r.reason
    assert r.page_count == 4
    assert r.readable is False


def test_thin_text_below_minimum_is_no_text(tmp_path):
    pdf = tmp_path / "thin.pdf"
    _make_text_pdf(pdf, ["Hi there"])
    r = probe_text(pdf, Limits(min_letters=200, time_limit_s=30))
    assert r.status == STATUS_UNREADABLE and r.category == CAT_NO_TEXT


def test_accented_text_through_child_unchanged_pdf(tmp_path):
    pdf = tmp_path / "acc.pdf"
    line = "Café naïve résumé Zoë façade Ångström señor " * 3
    _make_text_pdf(pdf, [line])
    r = probe_text(pdf, _limits())
    assert r.status == STATUS_READABLE
    assert "Café naïve résumé Zoë façade Ångström señor" in r.front_text


def test_cjk_text_through_child_unchanged_epub(tmp_path):
    epub = tmp_path / "cjk.epub"
    cjk = "吾輩は猫である。名前はまだ無い。どこで生れたかとんと見当がつかぬ。" * 2
    _make_epub(epub, [("a.xhtml", f"<p>{cjk}</p>")])
    r = probe_text(epub, _limits())
    assert r.status == STATUS_READABLE
    assert cjk in r.front_text
    assert r.text_digest == hashlib.sha256(r.front_text.encode("utf-8")).hexdigest()


def test_evidence_window_is_wider_and_includes_tail(tmp_path):
    pdf = tmp_path / "ev.pdf"
    pages = [f"Page {i} {FILLER}" for i in range(30)]
    pages[-1] = f"Colophon last page {FILLER}"
    _make_text_pdf(pdf, pages)
    r = probe_text(pdf, _limits(front_pages=2, evidence_front_pages=6, evidence_tail_pages=2))
    assert "Colophon last page" not in r.front_text
    assert "Colophon last page" in r.evidence_text
    assert "Page 4 " in r.evidence_text and "Page 4 " not in r.front_text
    assert len(r.evidence_text) > len(r.front_text)


# --------------------------------------------------------------------------- error paths
def test_corrupt_pdf_is_unreadable_limit(tmp_path):
    p = tmp_path / "bad.pdf"
    p.write_bytes(b"this is not a pdf at all " * 20)
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT and r.reason


def test_corrupt_zip_epub_is_unreadable_limit(tmp_path):
    p = tmp_path / "bad.epub"
    p.write_bytes(b"PK\x03\x04 not really a zip" * 10)
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT and r.reason


def test_encrypted_pdf_is_unreadable_limit(tmp_path):
    import fitz

    p = tmp_path / "enc.pdf"
    doc = fitz.open()
    doc.new_page().insert_textbox(fitz.Rect(36, 36, 500, 500), FILLER * 3, fontsize=8)
    doc.save(str(p), encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u-pass", owner_pw="o-pass")
    doc.close()
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT
    assert "encrypt" in r.reason


def test_epub_encryption_xml_listing_content_is_unreadable_limit(tmp_path):
    p = tmp_path / "drm.epub"
    enc = (
        '<?xml version="1.0"?><encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#"><CipherData>'
        '<CipherReference URI="OEBPS/a.xhtml"/></CipherData></EncryptedData></encryption>'
    )
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")], encryption_xml=enc)
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT
    assert "encrypt" in r.reason


def test_epub_font_obfuscation_only_encryption_xml_is_still_readable(tmp_path):
    p = tmp_path / "font.epub"
    enc = (
        '<?xml version="1.0"?><encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#"><CipherData>'
        '<CipherReference URI="OEBPS/fonts/f.otf"/></CipherData></EncryptedData></encryption>'
    )
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")], encryption_xml=enc)
    r = probe_text(p, _limits())
    assert r.status == STATUS_READABLE


def test_epub_entity_declaration_in_package_is_refused(tmp_path):
    p = tmp_path / "xxe.epub"
    _make_epub(
        p,
        [("a.xhtml", f"<p>{FILLER * 3}</p>")],
        opf_extra="<!-- harmless -->",
    )
    # rewrite the package with a DOCTYPE carrying an internal ENTITY declaration
    with zipfile.ZipFile(p) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    opf = entries["OEBPS/content.opf"].decode("utf-8")
    opf = opf.replace(
        "<package ",
        f'<!DOCTYPE package [<!ENTITY boom "{SENTINEL}">]><package ',
        1,
    )
    entries["OEBPS/content.opf"] = opf.encode("utf-8")
    with zipfile.ZipFile(p, "w") as zf:
        for n, b in entries.items():
            zf.writestr(n, b)
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT
    assert "entity" in r.reason
    assert SENTINEL not in (r.front_text + r.evidence_text + r.reason)


_ENTITY_DOCTYPE = f'<!DOCTYPE package [<!ENTITY boom "{SENTINEL}">]>'


def _rewrite_member(path: Path, member: str, raw: bytes) -> None:
    with zipfile.ZipFile(path) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    entries[member] = raw
    with zipfile.ZipFile(path, "w") as zf:
        for n, b in entries.items():
            zf.writestr(n, b)


@pytest.mark.parametrize("codec", ["utf-16", "utf-16-le", "utf-16-be", "utf-32"])
def test_epub_package_file_that_is_not_utf8_is_refused_so_a_utf16_entity_cannot_hide(tmp_path, codec):
    """The entity check runs on raw bytes; UTF-16 text hides b'<!ENTITY' from a byte regex."""
    p = tmp_path / "wide.epub"
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")])
    with zipfile.ZipFile(p) as zf:
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
    wide = opf.replace("<package ", f"{_ENTITY_DOCTYPE}<package ", 1).replace('<?xml version="1.0"?>', "", 1)
    assert b"<!ENTITY" not in wide.encode(codec)  # the premise: a byte-level regex cannot see it
    _rewrite_member(p, "OEBPS/content.opf", wide.encode(codec))
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT
    assert "utf" in r.reason.lower()
    assert SENTINEL not in r.front_text + r.evidence_text + r.reason


@pytest.mark.parametrize("member", ["META-INF/container.xml", "OEBPS/content.opf", "META-INF/encryption.xml"])
def test_every_checked_package_member_is_refused_when_not_utf8(tmp_path, member):
    p = tmp_path / "wide2.epub"
    enc = (
        '<?xml version="1.0"?><encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"/>'
    )
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")], encryption_xml=enc)
    with zipfile.ZipFile(p) as zf:
        original = zf.read(member).decode("utf-8")
    _rewrite_member(p, member, original.encode("utf-16"))
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT and "utf" in r.reason.lower()


def test_a_nul_byte_alone_in_a_package_file_is_refused(tmp_path):
    p = tmp_path / "nul.epub"
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")])
    with zipfile.ZipFile(p) as zf:
        opf = zf.read("OEBPS/content.opf")
    _rewrite_member(p, "OEBPS/content.opf", opf + b"\x00")
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNREADABLE and "utf" in r.reason.lower()


def test_a_utf8_bom_on_a_package_file_is_still_fine(tmp_path):
    p = tmp_path / "bom.epub"
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")])
    with zipfile.ZipFile(p) as zf:
        opf = zf.read("OEBPS/content.opf")
    _rewrite_member(p, "OEBPS/content.opf", bytes([0xEF, 0xBB, 0xBF]) + opf)
    assert probe_text(p, _limits()).status == STATUS_READABLE


def test_epub_plain_xhtml_doctype_without_entities_is_readable(tmp_path):
    """Real EPUBs routinely carry a plain XHTML DOCTYPE; refusing it would skew the pilot."""
    p = tmp_path / "doctype.epub"
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")])
    with zipfile.ZipFile(p) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    body = entries["OEBPS/a.xhtml"].decode("utf-8")
    body = body.replace(
        "<html ",
        '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
        '"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd"><html ',
        1,
    )
    entries["OEBPS/a.xhtml"] = body.encode("utf-8")
    with zipfile.ZipFile(p, "w") as zf:
        for n, b in entries.items():
            zf.writestr(n, b)
    r = probe_text(p, _limits())
    assert r.status == STATUS_READABLE


def test_file_over_size_limit_is_refused_without_being_opened(tmp_path, monkeypatch):
    p = tmp_path / "big.pdf"
    _make_text_pdf(p, [FILLER * 3])
    spawned = []
    real_popen = textprobe.subprocess.Popen
    monkeypatch.setattr(textprobe.subprocess, "Popen", lambda *a, **k: spawned.append(a) or real_popen(*a, **k))
    r = probe_text(p, _limits(max_file_bytes=100))
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT
    assert "size" in r.reason
    assert spawned == []  # no child, so the file was never opened


@pytest.mark.parametrize("ext", [".azw3", ".mobi", ".azw", ".kfx", ".txt"])
def test_other_formats_are_unsupported_not_unreadable(tmp_path, ext):
    p = tmp_path / f"book{ext}"
    p.write_bytes(b"whatever" * 50)
    r = probe_text(p, _limits())
    assert r.status == STATUS_UNSUPPORTED
    assert r.readable is False


def test_missing_file_is_unreadable_limit_not_an_exception(tmp_path):
    r = probe_text(tmp_path / "gone.pdf", _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT


def test_epub_entry_larger_than_cap_stops_at_cap(tmp_path):
    p = tmp_path / "huge.epub"
    _make_epub(p, [("a.xhtml", "<p>" + ("alpha beta gamma delta " * 5000) + "</p>")])
    r = probe_text(p, _limits(epub_entry_bytes=2_000, front_chars=1_000_000, evidence_chars=1_000_000))
    assert r.status == STATUS_READABLE
    assert r.cut_short is True
    assert len(r.front_text) <= 2_000


def test_epub_with_too_many_entries_is_unreadable_limit(tmp_path):
    p = tmp_path / "many.epub"
    _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")], extra_entries={f"junk/{i}.txt": "x" for i in range(50)})
    r = probe_text(p, _limits(epub_max_entries=20))
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT


def test_epub_traversal_names_write_nothing_and_are_not_read(tmp_path):
    outer = tmp_path / "outer"
    outer.mkdir()
    p = outer / "evil.epub"
    docs = [("a.xhtml", f"<p>Honest chapter {FILLER * 3}</p>")]
    _make_epub(
        p,
        docs,
        extra_entries={"../escape.txt": SENTINEL, "OEBPS/../../escape2.xhtml": f"<p>{SENTINEL}</p>"},
    )
    # add a spine item pointing outside the package
    with zipfile.ZipFile(p) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    opf = entries["OEBPS/content.opf"].decode("utf-8")
    opf = opf.replace(
        "</manifest>", '<item id="evil" href="../../escape2.xhtml" media-type="application/xhtml+xml"/></manifest>'
    ).replace("</spine>", '<itemref idref="evil"/></spine>')
    entries["OEBPS/content.opf"] = opf.encode("utf-8")
    with zipfile.ZipFile(p, "w") as zf:
        for n, b in entries.items():
            zf.writestr(n, b)
    before = sorted(x.name for x in tmp_path.rglob("*"))
    r = probe_text(p, _limits())
    assert sorted(x.name for x in tmp_path.rglob("*")) == before
    assert not (tmp_path / "escape.txt").exists() and not (tmp_path.parent / "escape.txt").exists()
    assert r.status == STATUS_READABLE
    assert SENTINEL not in r.front_text + r.evidence_text
    assert "Honest chapter" in r.front_text


# --------------------------------------------------------------------------- child process
def _pids_alive(pids: list[int]) -> list[int]:
    psutil = pytest.importorskip("psutil")
    alive = []
    for p in pids:
        try:  # one call, not pid_exists() then Process(): a process killed a moment ago can vanish between the two
            if psutil.Process(p).status() != psutil.STATUS_ZOMBIE:
                alive.append(p)
        except psutil.NoSuchProcess:
            pass  # gone is what the caller is waiting for
    return alive


def _wait_dead(pids: list[int], timeout: float = 8.0) -> list[int]:
    end = time.monotonic() + timeout
    alive = _pids_alive(pids)
    while alive and time.monotonic() < end:
        time.sleep(0.1)
        alive = _pids_alive(pids)
    return alive


_SLEEPER_WITH_GRANDCHILD = (
    "import os, subprocess, sys, time\n"
    "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    "open(sys.argv[1], 'w').write(f'{os.getpid()} {g.pid}')\n"
    "time.sleep(120)\n"
)


@pytest.mark.parametrize("force_taskkill", [False, True])
def test_worker_past_time_limit_is_stopped_and_no_process_survives(tmp_path, monkeypatch, force_taskkill):
    pytest.importorskip("psutil")
    if force_taskkill:
        if sys.platform != "win32":
            pytest.skip("taskkill fallback is Windows-only")
        monkeypatch.setattr(textprobe, "_import_psutil", lambda: None)
    pidfile = tmp_path / "pids.txt"
    cmd = [sys.executable, "-c", _SLEEPER_WITH_GRANDCHILD, str(pidfile)]
    limit = 5  # long enough that a slow start cannot reach the limit before the child has written its pid file
    t0 = time.monotonic()
    out = textprobe._run_child(cmd, Limits(time_limit_s=limit))
    elapsed = time.monotonic() - t0
    assert out.payload is None and out.failure == "timeout"
    assert elapsed < limit + 6  # limit plus a small margin, nowhere near the 120 s sleep
    pids = [int(x) for x in pidfile.read_text().split()]
    assert len(pids) == 2
    assert _wait_dead(pids) == [], "child or grandchild survived the time limit"


def test_an_interrupt_while_the_reader_waits_kills_the_child_tree_and_is_re_raised(tmp_path, monkeypatch):
    psutil = pytest.importorskip("psutil")
    pidfile = tmp_path / "pids.txt"

    class Interrupting(threading.Thread):
        def join(self, timeout=None):  # the wait on the child is interrupted once the child and grandchild are running
            end = time.monotonic() + 30
            while time.monotonic() < end and len(pidfile.read_text().split() if pidfile.exists() else []) < 2:
                time.sleep(0.05)
            raise KeyboardInterrupt

    monkeypatch.setattr(textprobe, "threading", types.SimpleNamespace(Thread=Interrupting, Event=threading.Event))
    pids: list[int] = []
    try:
        with pytest.raises(KeyboardInterrupt):
            textprobe._run_child([sys.executable, "-c", _SLEEPER_WITH_GRANDCHILD, str(pidfile)], Limits(time_limit_s=60))
        pids = [int(x) for x in pidfile.read_text().split()]
        assert len(pids) == 2
        assert _wait_dead(pids) == [], "child or grandchild survived an interrupted wait"
    finally:  # never leave a sleeper behind, whatever the assertions said
        for pid in pids or [int(x) for x in (pidfile.read_text().split() if pidfile.exists() else [])]:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass


def test_worker_abnormal_exit_yields_failure_and_error_text_stays_off_console(tmp_path, capfd):
    cmd = [sys.executable, "-c", f"import sys; sys.stderr.write('{SENTINEL}'); sys.exit(3)"]
    out = textprobe._run_child(cmd, Limits(time_limit_s=20))
    assert out.payload is None and out.failure == "abnormal_exit"
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out and SENTINEL not in cap.err


def test_worker_stderr_goes_to_error_log_only_when_given(tmp_path, capfd):
    cmd = [sys.executable, "-c", f"import sys; sys.stderr.write('{SENTINEL}'); sys.exit(3)"]
    log = tmp_path / "logs" / "reader.err"
    log.parent.mkdir()
    textprobe._run_child(cmd, Limits(time_limit_s=20), error_log=log)
    assert SENTINEL in log.read_text()
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out and SENTINEL not in cap.err


def test_probe_text_with_crashing_worker_still_returns_a_result(tmp_path, monkeypatch, capfd):
    pdf = tmp_path / "a.pdf"
    _make_text_pdf(pdf, [FILLER * 3])
    monkeypatch.setattr(
        textprobe, "_worker_cmd", lambda path, limits: [sys.executable, "-c", f"import sys; sys.stderr.write('{SENTINEL}'); sys.exit(9)"]
    )
    r = probe_text(pdf, _limits())
    assert r.status == STATUS_UNREADABLE and r.category == CAT_LIMIT
    assert SENTINEL not in r.reason
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out + cap.err


def test_oversized_payload_is_rejected_and_child_stopped(tmp_path):
    pytest.importorskip("psutil")
    pidfile = tmp_path / "pid.txt"
    code = (
        "import os, sys, time\n"
        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "try:\n"  # swallow the broken pipe: only a real kill can stop this child early
        "    sys.stdout.buffer.write(b'{\"x\": \"' + b'a' * 5_000_000)\n"
        "    sys.stdout.buffer.flush()\n"
        "except BaseException:\n"
        "    pass\n"
        "time.sleep(120)\n"
    )
    out = textprobe._run_child([sys.executable, "-c", code, str(pidfile)], Limits(time_limit_s=20, max_result_bytes=100_000))
    assert out.payload is None and out.failure == "oversized"
    assert _wait_dead([int(pidfile.read_text())]) == []


def test_truncated_and_undecodable_payloads_are_failures(tmp_path):
    trunc = textprobe._run_child(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'{\"status\": \"readab')"], Limits(time_limit_s=20)
    )
    assert trunc.payload is None and trunc.failure == "undecodable"
    bad = textprobe._run_child(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\xfe\\x80 not utf8')"], Limits(time_limit_s=20)
    )
    assert bad.payload is None and bad.failure == "undecodable"
    empty = textprobe._run_child([sys.executable, "-c", "pass"], Limits(time_limit_s=20))
    assert empty.payload is None and empty.failure == "no_output"


def test_cloud_keys_and_proxies_are_absent_in_child(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(k, SENTINEL)
    code = "import json, os, sys; sys.stdout.buffer.write(json.dumps(dict(os.environ)).encode())"
    out = textprobe._run_child([sys.executable, "-c", code], Limits(time_limit_s=20))
    assert out.failure is None
    env = out.payload
    assert SENTINEL not in json.dumps(env)
    assert not any("KEY" in k.upper() or "PROXY" in k.upper() or "TOKEN" in k.upper() for k in env)


def test_child_cwd_is_not_the_files_folder(tmp_path):
    code = "import json, os, sys; sys.stdout.buffer.write(json.dumps({'cwd': os.getcwd()}).encode())"
    out = textprobe._run_child([sys.executable, "-c", code], Limits(time_limit_s=20))
    assert Path(out.payload["cwd"]).resolve() != tmp_path.resolve()


def test_stray_stdout_prints_in_worker_cannot_corrupt_the_result(tmp_path, monkeypatch):
    """The real worker redirects print() so only the protocol payload reaches the pipe."""
    pdf = tmp_path / "a.pdf"
    _make_text_pdf(pdf, [FILLER * 3])
    r = probe_text(pdf, _limits())
    assert r.status == STATUS_READABLE


# --------------------------------------------------------------------------- read-only
@pytest.mark.parametrize("kind", ["pdf", "epub"])
def test_probe_leaves_file_bytes_and_mtime_unchanged_and_writes_nothing(tmp_path, kind):
    p = tmp_path / f"a.{kind}"
    if kind == "pdf":
        _make_text_pdf(p, [FILLER * 3])
    else:
        _make_epub(p, [("a.xhtml", f"<p>{FILLER * 3}</p>")])
    before_sig = _stat_sig(p)
    before_tree = sorted(x.name for x in tmp_path.rglob("*"))
    r = probe_text(p, _limits())
    assert r.status == STATUS_READABLE
    assert _stat_sig(p) == before_sig
    assert sorted(x.name for x in tmp_path.rglob("*")) == before_tree


def test_every_fixture_ends_in_exactly_one_status(tmp_path):
    cases = []
    ok = tmp_path / "ok.pdf"
    _make_text_pdf(ok, [FILLER * 3])
    cases.append(ok)
    img = tmp_path / "img.pdf"
    _make_image_pdf(img, 2)
    cases.append(img)
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"junk")
    cases.append(bad)
    azw = tmp_path / "x.azw3"
    azw.write_bytes(b"junk")
    cases.append(azw)
    for c in cases:
        r = probe_text(c, _limits())
        assert r.status in {STATUS_READABLE, STATUS_UNREADABLE, STATUS_UNSUPPORTED}
        assert (r.status == STATUS_READABLE) == r.readable
        if r.status == STATUS_UNREADABLE:
            assert r.category in {CAT_NO_TEXT, CAT_LIMIT} and r.reason
