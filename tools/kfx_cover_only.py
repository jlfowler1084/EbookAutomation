"""Set the cover of a KFX file, and nothing else (EB-496). Runs under Calibre's own Python, not this project's:

    calibre-debug -e tools/kfx_cover_only.py -- IN.kfx COVER.jpg OUT.kfx

OUT.kfx is IN.kfx with COVER.jpg as its cover. IN.kfx is only read, and OUT.kfx must not exist yet.

Why not ``ebook-meta --cover``: Calibre hands the KFX Output plugin every detail it read, and the plugin stores
them all again. A date on the first of a month comes back as the second (Calibre reads a date without a time that
way), and an author comes back as Calibre sorts the name. This script calls the plugin's own library with the cover
alone, the same three calls its writer makes (``YJ_Book``, ``decode_book(set_metadata=...)``,
``convert_to_single_kfx``).

Stdout is one JSON line of fixed codes and counts. The library's own log may name the book, so it is counted and
never printed. Exit 0: written. Exit 2: refused, nothing written. Exit 3: usage, or an error.
"""
import json
import os
import sys

REFUSALS = (  # the plugin's own fixed words, and the code each gives
    ("Adding a cover to a KFX book that does not already have one", "no_cover_to_replace"),
    ("Cannot set KFX cover image format", "not_a_jpeg"),
    ("Cannot a replace cover that has", "cover_kind"),
    ("Cannot replace old style magazine cover", "cover_kind"),
    ("Cannot replace cover image containing tiles", "cover_kind"),
    ("Failed to change cover image", "not_a_jfif_jpeg"),
)
FIRST_PAGE = "The first page cannot be replaced by the new cover"
JFIF = b"\xff\xd8\xff\xe0"


class Counted(object):
    """The library's logger: keeps what it says and prints none of it."""

    def __init__(self):
        self.errors, self.warnings = [], []

    def debug(self, *said):
        pass

    info = __call__ = debug

    def warn(self, said, *more):
        self.warnings.append(str(said))

    warning = warn

    def error(self, said, *more):
        self.errors.append(str(said))

    exception = error


def finish(code, status, **more):
    print(json.dumps(dict({"event": "kfx_cover_only_finished", "code": code}, **more), sort_keys=True))
    return status


def main(argv):
    if len(argv) != 3:
        return finish("usage", 3)
    source, picture, target = argv
    if os.path.exists(target):
        return finish("target_exists", 3)
    try:
        import calibre.customize.ui  # noqa: F401 - loads the plugins, which makes calibre_plugins importable
        from calibre_plugins.kfx_output import KFXOutput
        from calibre_plugins.kfx_output.kfxlib import YJ_Book, YJ_Metadata, set_logger
    except Exception as error:  # noqa: BLE001 - Calibre without the KFX Output plugin
        return finish("no_plugin", 3, error=type(error).__name__)
    versions = {"plugin": ".".join(str(part) for part in KFXOutput.version)}

    with open(picture, "rb") as handle:
        data = handle.read()
    if not data.startswith(JFIF):
        return finish("not_a_jfif_jpeg", 2, **versions)

    said = Counted()
    set_logger(said)
    try:
        details = YJ_Metadata()
        details.authors = None  # a new YJ_Metadata holds [], and [] takes every author out of the book
        details.cover_image_data = ("jpg", data)
        book = YJ_Book(source)
        book.decode_book(set_metadata=details)
        counts = dict(versions, errors=len(said.errors), warnings=len(said.warnings))
        for words, code in REFUSALS:
            if any(words in line for line in said.errors):
                return finish(code, 2, **counts)
        if any(FIRST_PAGE in line for line in said.warnings):
            return finish("first_page_kept", 2, **counts)
        now = book.get_cover_image_data()
        if now is None or bytes(now[1]) != data:
            return finish("cover_not_set", 2, **counts)
        result = book.convert_to_single_kfx()
        if not result:
            return finish("not_written", 2, **counts)
        counts.update(errors=len(said.errors), warnings=len(said.warnings))
        with open(target, "xb") as handle:
            handle.write(result)
        return finish("ok", 0, bytes=len(result), **counts)
    except Exception as error:  # noqa: BLE001 - the message may name the book
        return finish("error", 3, error=type(error).__name__, **versions)
    finally:
        set_logger()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
