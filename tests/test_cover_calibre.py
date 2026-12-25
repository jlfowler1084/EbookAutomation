"""Calibre as the cover change uses it (``tools/cover_calibre.py``, EB-496 stage 2, Unit 2).

The first part needs no Calibre: the unpacked form, the reading of an OPF and of an EPUB, and what the adapter
makes of its programs' answers, all on invented books. The second part runs with ``EB496_LIVE=1`` on a machine
with Calibre, the KFX plugins and Kindle Previewer: it builds an invented Kindle file and puts a cover into it.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_calibre  # noqa: E402
import cover_file  # noqa: E402
import kfx_cover_only  # noqa: E402
from cover_file_fakes import picture  # noqa: E402

LIVE = os.environ.get("EB496_LIVE") == "1"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------------------------------------------
# An invented EPUB, as ebook-convert writes one and as ebook-polish writes it again
# ---------------------------------------------------------------------------------------------------------------

CONTAINER = (b'<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
             b'<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')


def opf(*, date: str = "2001-05-01", author: str = "Ann Probe Jr.", cover: bool = True, polished: bool = False,
        unpacked_at: str | None = None, spine: tuple[str, ...] = ("titlepage", "one", "two")) -> bytes:
    items = {
        "cover": '<item id="cover" href="cover.jpg" media-type="image/jpeg"/>',
        "titlepage": '<item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>',
        "one": '<item id="one" href="text/one.xhtml" media-type="application/xhtml+xml"/>',
        "two": '<item id="two" href="text/two.xhtml" media-type="application/xhtml+xml"/>',
        "ncx": '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    }
    order = ["one", "two", "ncx", "cover", "titlepage"] if polished else ["cover", "titlepage", "one", "two", "ncx"]
    if not cover:
        order = [name for name in order if name not in ("cover", "titlepage")]
        spine = tuple(name for name in spine if name != "titlepage")
    guide = ('<reference type="cover" title="Cover" href="titlepage.xhtml"/>' if polished
             else '<reference type="cover" href="titlepage.xhtml" title="Cover"/>')
    return "\n".join([
        "<?xml version='1.0' encoding='utf-8'?>",
        '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uuid_id" version="2.0">',
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">',
        "    <dc:title>An Invented Title</dc:title>",
        f'    <dc:creator opf:role="aut">{author}</dc:creator>',
        f"    <dc:date>{date}</dc:date>",
        '    <dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>',
        "    <dc:language>en</dc:language>",
        "    <dc:publisher>Probe Press</dc:publisher>",
        *([f'    <meta property="dcterms:modified">{unpacked_at}</meta>'] if unpacked_at else []),
        *(['    <meta name="cover" content="cover"/>'] if cover else []),
        "  </metadata>",
        "  <manifest>",
        *("    " + items[name] for name in order),
        "  </manifest>",
        '  <spine toc="ncx">',
        *(f'    <itemref idref="{name}"/>' for name in spine),
        "  </spine>",
        *(["  <guide>", "    " + guide, "  </guide>"] if cover else []),
        "</package>",
    ]).encode()


def titlepage(size: tuple[int, int], *, polished: bool = False) -> bytes:
    if polished:        # ebook-polish writes the page again from its own pattern
        return f'''<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
    <head>
        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />
        <title>Cover</title>
    </head>
    <body>
        <div>
            <svg version="1.1" xmlns="http://www.w3.org/2000/svg"
                xmlns:xlink="http://www.w3.org/1999/xlink"
                width="100%" height="100%" viewBox="0 0 {size[0]} {size[1]}"
                preserveAspectRatio="none">
                <image width="{size[0]}" height="{size[1]}" xlink:href="cover.jpg"/>
            </svg>
        </div>
    </body>
</html>'''.encode()
    return f'''<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
    <head>
        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8"/>
        <title>Cover</title>
    </head>
    <body>
        <div>
            <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%" height="100%" viewBox="0 0 {size[0]} {size[1]}" preserveAspectRatio="none">
                <image width="{size[0]}" height="{size[1]}" xlink:href="cover.jpg"/>
            </svg>
        </div>
    </body>
</html>'''.encode()


PAGE_ONE = b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>The first page. <a href="two.xhtml">On.</a></p></body></html>'
PAGE_TWO = b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>The second page.</p></body></html>'
NCX = b'<ncx><navMap><navPoint><content src="text/one.xhtml"/></navPoint></navMap></ncx>'
OLD = picture(9, (400, 600))
NEW = picture(2, (600, 900))


def epub(path: Path, *, cover: bytes | None = OLD, page_size: tuple[int, int] | None = None, order: list[str] | None = None,
         extra: dict[str, bytes] | None = None, **opf_options) -> Path:
    polished = opf_options.get("polished", False)
    members = {"mimetype": b"application/epub+zip", "META-INF/container.xml": CONTAINER,
               "content.opf": opf(cover=cover is not None, **opf_options),
               "text/one.xhtml": PAGE_ONE, "text/two.xhtml": PAGE_TWO, "toc.ncx": NCX}
    if cover is not None:
        with Image.open(io.BytesIO(cover)) as image:
            size = image.size
        members["cover.jpg"] = cover
        members["titlepage.xhtml"] = titlepage(page_size or size, polished=polished)
    members.update(extra or {})
    with zipfile.ZipFile(path, "w") as archive:
        for name in order or list(members):
            archive.writestr(name, members[name])
    return path


def form(path: Path, folder: Path) -> Path:
    assert cover_calibre.write_normal_form(path, folder)
    return folder


def difference(tmp_path: Path, one: Path, two: Path, *, old: bytes = OLD, new: bytes = NEW) -> str | None:
    forms = Path(tempfile.mkdtemp(prefix="forms_", dir=tmp_path))       # new folders for every comparison
    return cover_file.content_difference(form(one, forms / "one"), form(two, forms / "two"),
                                         old_cover=old, new_cover=new)


# ---------------------------------------------------------------------------------------------------------------
# The unpacked form
# ---------------------------------------------------------------------------------------------------------------

def test_a_book_polished_with_a_new_cover_differs_by_its_cover_alone(tmp_path):
    before = epub(tmp_path / "before.epub")
    after = epub(tmp_path / "after.epub", cover=NEW, polished=True,
                 order=["mimetype", "META-INF/container.xml", "text/one.xhtml", "text/two.xhtml", "toc.ncx", "content.opf",
                        "cover.jpg", "titlepage.xhtml"])
    assert before.read_bytes() != after.read_bytes()
    assert difference(tmp_path, before, after) is None


def test_the_form_of_one_book_is_the_same_twice(tmp_path):
    book = epub(tmp_path / "book.epub")
    one, two = form(book, tmp_path / "one"), form(book, tmp_path / "two")
    names = sorted(str(path.relative_to(one)) for path in one.rglob("*") if path.is_file())
    assert names == sorted(str(path.relative_to(two)) for path in two.rglob("*") if path.is_file())
    assert all((one / name).read_bytes() == (two / name).read_bytes() for name in names)
    assert {"content.opf.details", "content.opf.structure"} <= set(names) and "content.opf" not in names


def test_the_time_of_the_unpacking_is_no_difference(tmp_path):
    one = epub(tmp_path / "one.epub", unpacked_at="2026-12-24T20:00:00Z")
    two = epub(tmp_path / "two.epub", unpacked_at="2026-12-24T20:00:07Z")
    assert difference(tmp_path, one, two) is None


@pytest.mark.parametrize("changed, code", [
    ({"date": "2001-05-02"}, "details_changed"),            # what ebook-meta --cover did to 7 Kindle files of 7
    ({"author": "Ann Jr. Probe"}, "details_changed"),       # and to the author of 1
    ({"spine": ("titlepage", "two", "one")}, "contents_changed"),
])
def test_a_stored_detail_or_the_order_of_the_pages_that_changed_is_found(tmp_path, changed, code):
    before = epub(tmp_path / "before.epub")
    after = epub(tmp_path / "after.epub", cover=NEW, **changed)
    assert difference(tmp_path, before, after) == code


def test_a_cover_page_whose_sizes_are_not_its_covers_is_another_page(tmp_path):
    before = epub(tmp_path / "before.epub")
    left_as_it_was = epub(tmp_path / "after.epub", cover=NEW, page_size=(400, 600))       # ebook-meta leaves it so
    assert difference(tmp_path, before, left_as_it_was) == "text_changed"


def test_a_page_that_does_not_show_the_cover_is_compared_as_it_is(tmp_path):
    before = epub(tmp_path / "before.epub")
    after = epub(tmp_path / "after.epub", cover=NEW, extra={"text/two.xhtml": PAGE_TWO.replace(b"<p>", b"<p >")})
    assert difference(tmp_path, before, after) == "text_changed"


def test_a_member_added_or_dropped_is_found(tmp_path):
    before = epub(tmp_path / "before.epub")
    after = epub(tmp_path / "after.epub", cover=NEW, extra={"images/plate.png": b"\x89PNG an invented plate"})
    assert difference(tmp_path, before, after) == "pictures_changed"
    assert difference(tmp_path, after, before, old=NEW, new=OLD) == "pictures_changed"


def test_another_picture_in_the_covers_place_is_found(tmp_path):
    before = epub(tmp_path / "before.epub")
    after = epub(tmp_path / "after.epub", cover=picture(5, (600, 900)))
    assert difference(tmp_path, before, after) == "pictures_changed"


def test_a_member_name_that_leaves_the_folder_is_refused(tmp_path):
    for name in ("../outside.txt", "/rooted.txt", "c:/drive.txt"):
        book = epub(tmp_path / "book.epub", extra={name: b"x"})
        assert cover_calibre.write_normal_form(book, tmp_path / "form") is False
    assert not (tmp_path / "outside.txt").exists()


def test_a_form_is_never_written_into_a_folder_that_holds_something(tmp_path):
    book = epub(tmp_path / "book.epub")
    used = form(book, tmp_path / "form")
    assert cover_calibre.write_normal_form(book, used) is False         # what an earlier unpacking left would count
    (tmp_path / "empty").mkdir()
    assert cover_calibre.write_normal_form(book, tmp_path / "empty") is True


def test_a_file_that_is_no_epub_has_no_form(tmp_path):
    (tmp_path / "not.epub").write_bytes(b"not a zip")
    assert cover_calibre.write_normal_form(tmp_path / "not.epub", tmp_path / "form") is False
    assert cover_calibre.write_normal_form(tmp_path / "missing.epub", tmp_path / "form") is False


# ---------------------------------------------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------------------------------------------

CALIBRES_OPF = b'''<?xml version='1.0' encoding='utf-8'?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uuid_id" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:identifier opf:scheme="calibre" id="calibre_id">7</dc:identifier>
    <dc:identifier opf:scheme="uuid" id="uuid_id">0000-1111</dc:identifier>
    <dc:title>TITLE</dc:title>
    <dc:creator opf:file-as="Unknown" opf:role="aut">AUTHOR</dc:creator>
    <dc:date>2001-05-02T00:00:00+00:00</dc:date>
    <dc:publisher>Probe Press</dc:publisher>
    <dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>
    <dc:language>eng</dc:language>
    <meta name="calibre:title_sort" content="Invented Title, An"/>
  </metadata>
</package>'''


def details(title: str = "An Invented Title", author: str = "A. Writer", stem: str = "ab12cd") -> dict[str, str]:
    data = CALIBRES_OPF.replace(b"TITLE", title.encode()).replace(b"AUTHOR", author.encode())
    return dict(cover_calibre.opf_details(data, stem))


def test_the_details_are_everything_a_cover_change_must_leave_alone():
    assert details() == {
        "title": "An Invented Title", "creator:aut": "A. Writer", "date": "2001-05-02T00:00:00+00:00",
        "publisher": "Probe Press", "identifier:isbn": "9780000000002", "identifier:uuid": "0000-1111",
        "language": "eng", "meta:calibre:title_sort": "Invented Title, An",
    }


def test_a_title_calibre_made_from_the_file_name_and_its_word_for_none_are_no_details():
    assert "title" not in details(title="ab12cd") and "title" not in details(title="Unknown")
    assert "creator:aut" not in details(author="Unknown")
    assert details(title="Unknown Pleasures")["title"] == "Unknown Pleasures"


def test_the_identifier_calibre_invents_at_every_reading_is_left_out():
    assert not any(key.startswith("identifier:calibre") for key in details())


def test_an_epub_is_read_from_its_own_opf(tmp_path):
    read = cover_calibre.read_epub(epub(tmp_path / "book.epub"))
    assert read.opens and read.cover == OLD
    assert dict(read.details)["date"] == "2001-05-01" and dict(read.details)["creator:aut"] == "Ann Probe Jr."


def test_an_epub_that_declares_no_cover_has_none_whatever_calibre_would_draw(tmp_path):
    read = cover_calibre.read_epub(epub(tmp_path / "book.epub", cover=None, extra={"images/plate.jpg": OLD}))
    assert read.opens and read.cover is None                            # not its first picture either


def test_the_adapter_reads_an_epub_itself_and_never_asks_calibre_for_its_cover(tmp_path):
    programs = Programs(tmp_path, cover=picture(7, (500, 750)))         # what ebook-meta would give: a drawn page
    assert programs.calibre().read(epub(tmp_path / "with.epub")).cover == OLD
    assert programs.calibre().read(epub(tmp_path / "without.epub", cover=None)).cover is None
    assert programs.calls == []


@pytest.mark.parametrize("declared, member", [
    ('<meta name="cover" content="c"/><item id="c" href="cover.jpg"/>', "OEBPS/cover.jpg"),                 # EPUB 2
    ('<item id="c" href="images/cover%20one.jpg" properties="cover-image"/>', "OEBPS/images/cover one.jpg"),  # EPUB 3
    ('<meta name="cover" content="c"/><item id="c" href="../cover.jpg#frag"/>', "cover.jpg"),
    ('<meta name="cover" content="gone"/><item id="c" href="cover.jpg"/>', None),
    ('<item id="c" href="cover.jpg"/>', None),                          # a picture named "cover" is not declared one
])
def test_the_cover_is_the_picture_the_opf_declares(declared, member):
    root = cover_calibre.ElementTree.fromstring(f'<package xmlns="http://www.idpf.org/2007/opf">{declared}</package>')
    assert cover_calibre._cover_member(root, "OEBPS/content.opf") == member


def test_a_file_that_is_no_epub_does_not_open(tmp_path):
    (tmp_path / "book.epub").write_bytes(b"not a zip")
    assert cover_calibre.read_epub(tmp_path / "book.epub").opens is False
    with zipfile.ZipFile(tmp_path / "bare.epub", "w") as archive:      # a zip, and no book in it
        archive.writestr("mimetype", "application/epub+zip")
    assert cover_calibre.read_epub(tmp_path / "bare.epub").opens is False


def deflated(path: Path) -> Path:
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def spoiled(path: Path, member: str, how: str) -> Path:
    """Spoil one member of a zip: bytes that are no packed stream, a mark that it is encrypted, a way of
    packing nobody knows. The zip's list of members stays whole."""
    raw = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(member)
    local, name = info.header_offset, member.encode()
    central = raw.find(b"PK\x01\x02")
    while raw[central + 46:central + 46 + len(name)] != name:
        central = raw.find(b"PK\x01\x02", central + 4)
        assert central != -1
    if how == "no_stream":
        start = local + 30 + int.from_bytes(raw[local + 26:local + 28], "little") + int.from_bytes(raw[local + 28:local + 30], "little")
        raw[start:start + info.compress_size] = b"\xff" * info.compress_size
    elif how == "encrypted":
        raw[local + 6] |= 1
        raw[central + 8] |= 1
    else:
        raw[local + 8:local + 10] = raw[central + 10:central + 12] = (99).to_bytes(2, "little")
    path.write_bytes(bytes(raw))
    return path


@pytest.mark.parametrize("how", ["no_stream", "encrypted", "unknown_packing"])
@pytest.mark.parametrize("member", ["content.opf", "cover.jpg"])
def test_an_epub_with_a_member_that_cannot_be_unpacked_does_not_open_and_has_no_form(tmp_path, how, member):
    book = spoiled(deflated(epub(tmp_path / "book.epub")), member, how)
    assert cover_calibre.read_epub(book).opens is False
    assert cover_calibre.write_normal_form(book, tmp_path / "form") is False


def test_an_epub_that_would_unpack_to_more_than_is_allowed_is_not_read(tmp_path, monkeypatch):
    book = epub(tmp_path / "book.epub")
    with zipfile.ZipFile(book) as archive:
        size, count = sum(info.file_size for info in archive.infolist()), len(archive.infolist())
    for limit, least in (("MAX_UNPACKED", size), ("MAX_MEMBERS", count)):
        with monkeypatch.context() as patch:
            patch.setattr(cover_calibre, limit, least - 1)
            assert cover_calibre.read_epub(book).opens is False
            assert cover_calibre.write_normal_form(book, tmp_path / f"{limit}-over") is False
            patch.setattr(cover_calibre, limit, least)
            assert cover_calibre.read_epub(book).opens is True
            assert cover_calibre.write_normal_form(book, tmp_path / f"{limit}-at") is True


# ---------------------------------------------------------------------------------------------------------------
# What the adapter asks of Calibre's programs, and what it makes of their answers
# ---------------------------------------------------------------------------------------------------------------

class Programs:
    """Stands in for the three programs: records each command line and answers as told."""

    def __init__(self, tmp_path: Path, *, says: str | None = '{"code": "ok"}', writes: bool = True,
                 title: str | None = "An Invented Title", author: str = "A. Writer", cover: bytes | None = OLD,
                 unpacks: Path | None = None) -> None:
        self.folder = tmp_path / "calibre"
        self.folder.mkdir(exist_ok=True)
        for name in ("ebook-meta", "ebook-polish", "calibre-debug"):
            (self.folder / (name + ".exe")).write_bytes(b"")
        self.says, self.writes, self.calls = says, writes, []
        self.title, self.author, self.cover, self.unpacks = title, author, cover, unpacks

    def __call__(self, argv, timeout_s, *, stdout=None):
        argv = [str(part) for part in argv]
        self.calls.append(argv)
        program = Path(argv[0]).stem
        if stdout is not None and self.says is not None:
            Path(stdout).write_text("a line that is no JSON\n" + self.says + "\n", encoding="utf-8")
        if program == "ebook-meta":
            if self.title is not None:      # None: a file Calibre makes nothing of
                opf_path = Path(argv[argv.index("--to-opf") + 1])
                opf_path.write_bytes(CALIBRES_OPF.replace(b"TITLE", self.title.encode()).replace(b"AUTHOR", self.author.encode()))
            if self.cover is not None:
                Path(argv[argv.index("--get-cover") + 1]).write_bytes(self.cover)
        elif "-r" in argv:                  # calibre-debug -r "KFX Input" -- IN.kfx OUT.epub
            if self.unpacks is not None:
                shutil.copyfile(self.unpacks, argv[-1])
        elif self.writes and program in ("ebook-polish", "calibre-debug") and "-c" not in argv:
            Path(argv[-1]).write_bytes(b"written")

    def calibre(self) -> cover_calibre.Calibre:
        return cover_calibre.Calibre(self.folder, run=self)


def test_a_kindle_file_is_read_without_the_option_that_makes_calibre_write(tmp_path):
    programs = Programs(tmp_path)
    book = tmp_path / "ab12cd.kfx"
    book.write_bytes(b"a kindle file")
    read = programs.calibre().read(book)

    assert read.opens and read.cover == OLD and dict(read.details)["title"] == "An Invented Title"
    (argv,) = programs.calls
    assert Path(argv[0]).stem == "ebook-meta" and argv[1] == str(book)
    assert not any("disallow" in part for part in argv)          # with it, ebook-meta writes the file it reads
    assert not any(part.startswith(("--cover", "--title", "--author", "--date")) for part in argv)


@pytest.mark.parametrize("said", [
    {"title": None, "cover": None},                                     # no OPF at all
    {"title": "ab12cd", "author": "Unknown", "cover": None},            # what Calibre makes up for a file it cannot read
])
def test_a_file_calibre_makes_nothing_of_does_not_open(tmp_path, said):
    book = tmp_path / "ab12cd.kfx"
    book.write_bytes(b"not a book")
    assert Programs(tmp_path, **said).calibre().read(book).opens is False


def test_a_kindle_file_with_a_cover_and_no_name_of_its_own_opens(tmp_path):
    book = tmp_path / "ab12cd.kfx"
    book.write_bytes(b"a kindle file")
    read = Programs(tmp_path, title="ab12cd", author="Unknown").calibre().read(book)
    assert read.opens and read.cover == OLD
    assert not any(key.split(":")[0] in ("title", "creator") for key, _ in read.details)


def test_a_kindle_file_is_unpacked_by_the_kfx_input_plugin_and_the_epub_between_is_not_left(tmp_path):
    programs = Programs(tmp_path, unpacks=epub(tmp_path / "inner.epub"))
    book = tmp_path / "ab12cd.kfx"
    book.write_bytes(b"a kindle file")
    folder = tmp_path / "work" / "one"
    folder.mkdir(parents=True)

    assert programs.calibre().unpack(book, folder, 30) is True
    (argv,) = programs.calls
    assert [Path(argv[0]).stem, *argv[1:5]] == ["calibre-debug", "-r", "KFX Input", "--", str(book)]
    assert (folder / "content.opf.details").is_file() and (folder / "cover.jpg").read_bytes() == OLD
    assert [path.name for path in folder.parent.iterdir()] == ["one"]


def test_a_kindle_file_the_plugin_makes_nothing_of_is_not_unpacked(tmp_path):
    book = tmp_path / "ab12cd.kfx"
    book.write_bytes(b"not a book")
    folder = tmp_path / "work" / "one"
    folder.mkdir(parents=True)
    assert Programs(tmp_path).calibre().unpack(book, folder, 30) is False
    not_an_epub = tmp_path / "not.epub"
    not_an_epub.write_bytes(b"not a zip")
    assert Programs(tmp_path, unpacks=not_an_epub).calibre().unpack(book, folder, 30) is False
    assert [path.name for path in folder.parent.iterdir()] == ["one"] and not any(folder.iterdir())


def test_an_epub_is_unpacked_without_calibre(tmp_path):
    programs = Programs(tmp_path)
    assert programs.calibre().unpack(epub(tmp_path / "book.epub"), tmp_path / "form", 30) is True
    assert programs.calls == [] and (tmp_path / "form" / "content.opf.structure").is_file()


def test_a_kindle_file_gets_its_cover_from_the_script_that_sets_the_cover_alone(tmp_path):
    programs = Programs(tmp_path)
    source, target, pic = tmp_path / "a.kfx", tmp_path / "b.kfx", tmp_path / "p.jpg"
    assert programs.calibre().set_cover(source, pic, target, 30) is None
    (argv,) = programs.calls
    assert Path(argv[0]).stem == "calibre-debug"
    assert argv[1:] == ["-e", str(cover_calibre.SCRIPT), "--", str(source), str(pic), str(target)]
    assert cover_calibre.SCRIPT.is_file()


@pytest.mark.parametrize("says, writes, code", [
    ('{"code": "no_cover_to_replace"}', False, "no_cover_to_replace"),
    ('{"code": "cover_kind"}', False, "no_cover_to_replace"),
    ('{"code": "first_page_kept"}', False, "cover_page_kept"),
    ('{"code": "cover_not_set"}', False, "writer_failed"),
    ('{"code": "ok"}', False, "writer_failed"),             # it says so and wrote nothing
    ("no JSON at all", True, "writer_failed"),
    (None, True, "writer_failed"),
])
def test_what_the_script_says_becomes_a_fixed_code_and_no_file_is_left(tmp_path, says, writes, code):
    programs = Programs(tmp_path, says=says, writes=writes)
    target = tmp_path / "b.kfx"
    assert programs.calibre().set_cover(tmp_path / "a.kfx", tmp_path / "p.jpg", target, 30) == code
    assert not target.exists()


def test_a_calibre_without_the_kfx_plugin_stops_the_command(tmp_path):
    programs = Programs(tmp_path, says='{"code": "no_plugin"}', writes=False)
    with pytest.raises(cover_file.Refused) as refused:
        programs.calibre().set_cover(tmp_path / "a.kfx", tmp_path / "p.jpg", tmp_path / "b.kfx", 30)
    assert refused.value.code == "no_kfx_output"


def test_an_epub_gets_its_cover_from_ebook_polish(tmp_path):
    programs = Programs(tmp_path)
    source, target, pic = tmp_path / "a.epub", tmp_path / "b.epub", tmp_path / "p.jpg"
    assert programs.calibre().set_cover(source, pic, target, 30) is None
    (argv,) = programs.calls
    assert [Path(argv[0]).stem, *argv[1:]] == ["ebook-polish", "--cover", str(pic), str(source), str(target)]
    wrote_nothing = Programs(tmp_path, writes=False).calibre()
    assert wrote_nothing.set_cover(source, pic, tmp_path / "c.epub", 30) == "writer_failed"


def test_an_azw3_has_no_writer(tmp_path):
    programs = Programs(tmp_path)
    assert programs.calibre().set_cover(tmp_path / "a.azw3", tmp_path / "p.jpg", tmp_path / "b.azw3", 30) == "not_a_kfx"
    assert programs.calls == []


@pytest.mark.parametrize("says, code", [
    ('{"kfx_input": true, "kfx_output": true}', None),
    ('{"kfx_input": true, "kfx_output": false}', "no_kfx_output"),
    ('{"kfx_input": false, "kfx_output": true}', "no_kfx_input"),
    ("{}", "no_kfx_output"),
])
def test_what_a_cover_change_needs_of_calibre_is_asked_once(tmp_path, says, code):
    assert Programs(tmp_path, says=says).calibre().missing() == code


def test_a_folder_without_calibres_programs_is_no_calibre(tmp_path):
    assert cover_calibre.Calibre(tmp_path).missing() == "no_calibre"


# ---------------------------------------------------------------------------------------------------------------
# The script that runs under Calibre's own Python
# ---------------------------------------------------------------------------------------------------------------

def said(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_the_script_wants_three_paths(capsys):
    assert kfx_cover_only.main(["only.kfx"]) == 3
    assert said(capsys)["code"] == "usage"


def test_the_script_never_writes_over_a_file(tmp_path, capsys):
    target = tmp_path / "there.kfx"
    target.write_bytes(b"already there")
    assert kfx_cover_only.main([str(tmp_path / "in.kfx"), str(tmp_path / "p.jpg"), str(target)]) == 3
    assert said(capsys)["code"] == "target_exists" and target.read_bytes() == b"already there"


def test_the_script_without_calibre_says_so_and_writes_nothing(tmp_path, capsys):
    target = tmp_path / "out.kfx"
    assert kfx_cover_only.main([str(tmp_path / "in.kfx"), str(tmp_path / "p.jpg"), str(target)]) == 3
    assert said(capsys)["code"] == "no_plugin" and not target.exists()


def test_the_scripts_logger_keeps_what_the_library_says_and_prints_nothing(capsys):
    log = kfx_cover_only.Counted()
    log.info("a title")
    log("a title")
    log.warning("The first page cannot be replaced by the new cover: a title")
    log.error("Cannot replace cover image containing tiles")
    assert (len(log.errors), len(log.warnings)) == (1, 1)
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------------------------------------------
# With Calibre installed (EB496_LIVE=1): an invented Kindle file takes a cover
# ---------------------------------------------------------------------------------------------------------------

live = pytest.mark.skipif(not LIVE, reason="needs Calibre, its KFX plugins and Kindle Previewer; set EB496_LIVE=1")
STORED_DATE = re.compile(rb"issue_date[^0-9]{0,8}(\d{4}-\d\d-\d\d)")


@pytest.fixture(scope="module")
def calibre():
    found = cover_calibre.Calibre.find()
    assert found is not None, "config/settings.json names no Calibre"
    assert found.missing() is None
    return found


@pytest.fixture(scope="module")
def invented(calibre, tmp_path_factory):
    """An invented book as an EPUB and as the Kindle file made of it (about 20 s, by Kindle Previewer).

    Its date is the first of a month and its first author has a name Calibre sorts and reads back in
    another order: the two things ``ebook-meta --cover`` was found to change in real Kindle files.
    """
    folder = tmp_path_factory.mktemp("invented")
    (folder / "page.html").write_text("<html><body><h1>One</h1><p>The first page of an invented book.</p>"
                                      "<h1>Two</h1><p>Its second page.</p></body></html>", encoding="utf-8")
    (folder / "first.jpg").write_bytes(OLD)
    convert = calibre.folder / "ebook-convert.exe"
    subprocess.run([str(convert), str(folder / "page.html"), str(folder / "book.epub"), "--cover", str(folder / "first.jpg"),
                    "--title", "An Invented Title", "--authors", "Ann Probe Jr. & Bo de la Probe", "--publisher", "Probe Press",
                    "--pubdate", "2001-05-01", "--language", "en", "--isbn", "9780000000002"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
    subprocess.run([str(convert), str(folder / "book.epub"), str(folder / "book.kfx")],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)
    assert STORED_DATE.findall((folder / "book.kfx").read_bytes()) == [b"2001-05-01"]
    return folder


def copy_of(source: Path, folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copyfile(source, folder / name))


@live
def test_live_reading_a_kindle_file_leaves_it_as_it_is(calibre, invented, tmp_path):
    book = copy_of(invented / "book.kfx", tmp_path, "ab12cd34.kfx")
    before = sha(book.read_bytes())
    read = calibre.read(book)
    assert read.opens and read.cover == OLD
    assert dict(read.details)["title"] == "An Invented Title"
    assert sha(book.read_bytes()) == before


@live
def test_live_the_cover_alone_is_set_in_a_kindle_file(calibre, invented, tmp_path):
    source = copy_of(invented / "book.kfx", tmp_path, "ab12cd34.kfx")
    pic = tmp_path / (sha(NEW) + ".jpg")
    pic.write_bytes(NEW)
    target = tmp_path / "ef56ab78.kfx"
    before = calibre.read(source)

    assert calibre.set_cover(source, pic, target, 300) is None
    after = calibre.read(target)
    assert after.cover == NEW and after.details == before.details
    assert source.read_bytes() == (invented / "book.kfx").read_bytes()
    stored = target.read_bytes()
    assert STORED_DATE.findall(stored) == [b"2001-05-01"]                    # ebook-meta --cover stores 2001-05-02
    assert b"Probe, Ann Jr." in stored
    assert calibre.unpack(source, tmp_path / "one", 300) and calibre.unpack(target, tmp_path / "two", 300)
    assert cover_file.content_difference(tmp_path / "one", tmp_path / "two", old_cover=OLD, new_cover=NEW) is None


@live
def test_live_the_unpacked_form_of_one_kindle_file_is_the_same_twice(calibre, invented, tmp_path):
    book = copy_of(invented / "book.kfx", tmp_path, "ab12cd34.kfx")
    assert calibre.unpack(book, tmp_path / "one", 300) and calibre.unpack(book, tmp_path / "two", 300)
    assert cover_file.content_difference(tmp_path / "one", tmp_path / "two", old_cover=OLD, new_cover=OLD) is None


@live
def test_live_the_checks_find_what_ebook_meta_does_to_a_kindle_file(calibre, invented, tmp_path):
    """Why ``ebook-meta --cover`` is not the writer: the reader shows the same details, and the file's are others."""
    source = copy_of(invented / "book.kfx", tmp_path, "ab12cd34.kfx")
    changed = copy_of(invented / "book.kfx", tmp_path, "ef56ab78.kfx")
    pic = tmp_path / (sha(NEW) + ".jpg")
    pic.write_bytes(NEW)
    subprocess.run([str(calibre.folder / "ebook-meta.exe"), str(changed), "--cover", str(pic)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)

    assert calibre.read(changed).details == calibre.read(source).details
    assert STORED_DATE.findall(changed.read_bytes()) == [b"2001-05-02"]
    assert calibre.unpack(source, tmp_path / "one", 300) and calibre.unpack(changed, tmp_path / "two", 300)
    assert cover_file.content_difference(tmp_path / "one", tmp_path / "two", old_cover=OLD, new_cover=NEW) == "details_changed"


@live
def test_live_a_book_and_its_mail_copy_take_a_cover_and_give_it_back(calibre, invented, tmp_path):
    kindle = tmp_path / "kindle"
    book = copy_of(invented / "book.kfx", kindle, "An Invented Title - Ann Probe Jr.kfx")
    mail = copy_of(invented / "book.epub", kindle, "An Invented Title - Ann Probe Jr.epub")
    first, first_mail = book.read_bytes(), mail.read_bytes()
    stamps = (book.stat().st_mtime_ns, mail.stat().st_mtime_ns)
    store = cover_file.Store(tmp_path / "work")

    outcome = cover_file.change(store, book, NEW, expected=sha(first), calibre=calibre)
    assert (outcome.code, outcome.done, outcome.epub) == ("changed", True, "changed")
    assert calibre.read(book).cover == NEW and calibre.read(mail).cover == NEW
    assert STORED_DATE.findall(book.read_bytes()) == [b"2001-05-01"]
    assert (book.stat().st_mtime_ns, mail.stat().st_mtime_ns) == stamps
    assert sorted(path.name for path in kindle.iterdir()) == sorted([book.name, mail.name])
    with zipfile.ZipFile(io.BytesIO(first_mail)) as was, zipfile.ZipFile(mail) as now:
        files = sorted(name for name in was.namelist() if not name.endswith("/"))   # polish drops the folder entries
        assert sorted(name for name in now.namelist() if not name.endswith("/")) == files
        changed = sorted(name for name in files if was.read(name) != now.read(name))
        assert len(changed) == 3 and all(name.endswith((".opf", ".jpg", "titlepage.xhtml")) for name in changed)
        assert len(files) > 6                                                # the rest is byte for byte the same

    back = cover_file.put_back(store, book, calibre=calibre)
    assert (back.code, back.done, back.epub) == ("put_back", True, "put_back")
    assert book.read_bytes() == first and mail.read_bytes() == first_mail
    assert (book.stat().st_mtime_ns, mail.stat().st_mtime_ns) == stamps


@live
def test_live_a_picture_that_is_no_jfif_jpeg_is_not_put_in(calibre, invented, tmp_path):
    source = copy_of(invented / "book.kfx", tmp_path, "ab12cd34.kfx")
    pic = tmp_path / "plain.jpg"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n not a jpeg")
    target = tmp_path / "ef56ab78.kfx"
    assert calibre.set_cover(source, pic, target, 300) == "writer_failed"
    assert not target.exists()
