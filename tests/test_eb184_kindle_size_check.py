"""EB-184: batch_qa flags a Kindle file over 5 times the size of its source, and says what share of it is pictures.

Kass's PDF (15,451,616 bytes) became a Kindle file of 781,759,650 bytes, 50.6 times the PDF, 99.7% of it pictures.
The share is read from the KFX file itself: one container whose entity table gives each entity's type and size,
a picture being a raw-media entity ($417). The containers here are invented, laid out as Calibre's are.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import batch_qa

RAW_MEDIA, TEXT = 417, 145


def varuint(n: int) -> bytes:
    groups = [n & 0x7F]
    n >>= 7
    while n:
        groups.append(n & 0x7F)
        n >>= 7
    groups.reverse()
    groups[-1] |= 0x80
    return bytes(groups)


def ion_int(n: int) -> bytes:
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return bytes([0x20 | len(body)]) + body


def ion_struct(fields: dict[int, bytes]) -> bytes:
    body = b"".join(varuint(sid) + value for sid, value in fields.items())
    head = bytes([0xD0 | len(body)]) if len(body) < 14 else b"\xde" + varuint(len(body))
    return b"\xe0\x01\x00\xea" + head + body


def kfx(path: Path, entities: list[tuple[int, bytes]]) -> Path:
    """A KFX container: header, entity table, container info, then the entities, as Calibre writes them."""
    table, offset = b"", 0
    for n, (kind, payload) in enumerate(entities):
        table += struct.pack("<LLQQ", 1000 + n, kind, offset, len(payload))
        offset += len(payload)
    container_id = b"CR!INVENTED"
    info_fields = {409: bytes([0x80 | len(container_id)]) + container_id, 410: ion_int(0), 411: ion_int(0),
                   413: ion_int(18), 414: ion_int(len(table)), 412: ion_int(4096)}
    info = ion_struct(info_fields)
    header_len = 18 + len(table) + len(info)
    head = struct.pack("<4sHLLL", b"CONT", 2, header_len, 18 + len(table), len(info))
    path.write_bytes(head + table + info + b"".join(payload for _, payload in entities))
    return path


def test_the_pictures_of_a_kfx_file_are_its_raw_media(tmp_path):
    path = kfx(tmp_path / "book.kfx", [(TEXT, b"t" * 300), (RAW_MEDIA, b"\xff\xd8" + b"p" * 698),
                                        (RAW_MEDIA, b"\x89PNG" + b"q" * 196), (TEXT, b"t" * 40)])
    assert batch_qa.kfx_picture_bytes(path) == 900


def test_a_long_container_info_is_read(tmp_path):
    """Calibre's info is over 13 bytes, so its length follows the struct's type byte (a VarUInt)."""
    path = kfx(tmp_path / "book.kfx", [(RAW_MEDIA, b"p" * 5000)])
    blob = path.read_bytes()
    info_offset, info_length = struct.unpack("<LL", blob[10:18])
    assert blob[info_offset + 4] == 0xDE and info_length > 14
    assert batch_qa.kfx_picture_bytes(path) == 5000


@pytest.mark.parametrize("content", [b"", b"PK\x03\x04 a zip, not a container", b"BOOKMOBI" + b"\x00" * 64])
def test_a_file_that_is_not_a_kfx_container_gives_no_share(tmp_path, content):
    path = tmp_path / "book.kfx"
    path.write_bytes(content)
    assert batch_qa.kfx_picture_bytes(path) is None


def test_a_cut_short_container_gives_no_share(tmp_path):
    path = kfx(tmp_path / "book.kfx", [(TEXT, b"t" * 300), (RAW_MEDIA, b"p" * 700)])
    path.write_bytes(path.read_bytes()[:-50])
    assert batch_qa.kfx_picture_bytes(path) is None
    assert batch_qa.kfx_picture_bytes(tmp_path / "missing.kfx") is None


def test_the_size_facts(tmp_path):
    path = kfx(tmp_path / "book.kfx", [(TEXT, b"t" * 100), (RAW_MEDIA, b"p" * 900)])
    size = path.stat().st_size
    facts = batch_qa.kindle_size_facts(size // 4, path)
    assert facts["picture_bytes"] == 900
    assert facts["picture_share"] == round(900 / size, 4)
    assert facts["size_ratio"] == round(size / (size // 4), 2)


def diag(source_bytes, kfx_bytes, share=0.9966):
    return {
        "filename": "book.pdf", "format": "pdf", "file_size_bytes": source_bytes,
        "extraction": {"success": True, "duration_seconds": 1, "warnings": [], "errors": []},
        "source_classification": {"source_type": "digital_native"},
        "structure": {"chapter_count": 12, "headings_look_like_backmatter": False, "word_count": 50_000,
                      "heading_labels": ["Chapter 1"]},
        "text_quality": {"ligature_splits": 0, "footnotes_unlinked": 0, "footnotes_linked": 5,
                         "standalone_page_numbers": 0, "italic_tags": 10, "bold_tags": 5, "encoding_errors": 0,
                         "double_spaces": 0},
        "kindle_conversion": {"attempted": True, "success": True, "kfx_size_bytes": kfx_bytes,
                              "duration_seconds": 60, "picture_share": share},
        "visual_qa": {"attempted": False, "score": None, "pass_threshold": 70, "passed": False},
        "issues": [],
    }


def judged(d):
    batch_qa._detect_issues(d)
    batch_qa._classify_status(d)
    return d


def test_kass_is_flagged_with_its_share_of_pictures():
    d = judged(diag(15_451_616, 781_759_650))
    assert [i for i in d["issues"] if i["category"] == "kindle_file_oversized"] == [{
        "category": "kindle_file_oversized", "severity": "high",
        "description": "Kindle file 50.6 times its source; pictures are 99.7% of it"}]
    assert d["overall_status"] == "WARN"
    assert d["status_reason"].startswith("Kindle file 50.6 times its source")


@pytest.mark.parametrize("kfx_bytes, flagged", [(5_000_000, False), (5_000_001, True), (3_451_281, False)])
def test_over_5_times_is_the_line(kfx_bytes, flagged):
    d = judged(diag(1_000_000, kfx_bytes))
    assert any(i["category"] == "kindle_file_oversized" for i in d["issues"]) is flagged
    assert d["overall_status"] == ("WARN" if flagged else "PASS")


def test_an_unread_share_is_said_so():
    d = judged(diag(1_000_000, 7_200_000, share=None))
    assert [i["description"] for i in d["issues"]] == [
        "Kindle file 7.2 times its source; share of pictures unknown (not a KFX container it could read)"]


def test_no_kindle_file_no_flag():
    d = diag(1_000_000, 0, share=None)
    d["kindle_conversion"] = {"attempted": False, "success": False, "kfx_size_bytes": 0, "duration_seconds": 0}
    assert not any(i["category"] == "kindle_file_oversized" for i in judged(d)["issues"])


def test_the_report_lists_the_pattern_without_its_detail_function():
    clusters = batch_qa.analyze_patterns([judged(diag(1_000_000, 9_000_000))])
    assert "KINDLE_FILE_OVERSIZED" in dict(clusters)
    import json
    json.dumps([{"description": c["pattern"]["description"], "label": c["pattern"]["label"]} for _, c in clusters])


def test_a_full_run_records_the_size_and_the_share(tmp_path, monkeypatch):
    """collect_diagnostics, with its two child processes replaced: the KFX's facts reach the book's record."""
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    for _ in range(2):
        document.new_page().insert_text((72, 72), "The mill stood by the river.", fontsize=11)
    pdf = tmp_path / "book.pdf"
    document.save(pdf)
    out = tmp_path / "out"
    out.mkdir()
    html = out / "book.html"
    html.write_text("<html><body><h1>Chapter 1</h1><p>The mill stood by the river.</p></body></html>",
                    encoding="utf-8")
    book = kfx(tmp_path / "book.kfx", [(TEXT, b"t" * 1000), (RAW_MEDIA, b"p" * (pdf.stat().st_size * 6))])
    monkeypatch.setattr(batch_qa, "run_extraction_for_book", lambda *a, **k: (str(html), None, "", "", 0))
    monkeypatch.setattr(batch_qa, "run_kfx_conversion_for_book", lambda *a, **k: (True, str(book), 1.0))
    d = batch_qa.collect_diagnostics(pdf, str(out), "run-1", quick=False)
    kc = d["kindle_conversion"]
    assert kc["kfx_size_bytes"] == book.stat().st_size
    assert kc["picture_bytes"] == pdf.stat().st_size * 6
    assert kc["picture_share"] == round(kc["picture_bytes"] / kc["kfx_size_bytes"], 4)
    assert kc["size_ratio"] == round(kc["kfx_size_bytes"] / pdf.stat().st_size, 2)
    assert any(i["category"] == "kindle_file_oversized" for i in d["issues"])
