"""EB-420: the eye check of headings that stands beside P (deviation 18). Listed only: it changes no verdict.

P counts every h1 to h3 beyond the one that opens each contents entry, so a printed section heading that the contents
does not list counts like a running head made a heading. This draws a sample of exactly those headings from each route
and has them judged against the page images, without the judge knowing the route.

    py -3.12 heading_eye_check.py draw  --book ID    # writes the sheet, the page images and the key (all local)
    py -3.12 heading_eye_check.py score --book ID    # reads answers.json, prints counts only

The draw: up to 12 headings a route, those with the lowest sha256("eb420-eye:<book>:<route>:<index>"), where index is
the heading's place in the route's book. The sheet lists both routes' headings together in the order of
sha256("eb420-eye-mix:<book>:<route>:<index>"). Sheets, images and answers hold book text and stay under
%LOCALAPPDATA%/EbookAutomation/eb420/eye/; the key of routes is kept apart, in eye-keys/.
"""
import argparse
import hashlib
import json
import logging
import os
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))
import text_layer_bench as bench  # noqa: E402
import text_layer_judge as judge  # noqa: E402

LOG = logging.getLogger("heading_eye_check")
WORK = Path(os.environ["LOCALAPPDATA"]) / "EbookAutomation" / "eb420"
ROUTES = ("ocr", "text")
PER_ROUTE = 12
DPI = 80
ANSWERS = ("heading", "running_head", "title_matter", "other", "not_on_page")
_MARK = re.compile(r'id="page_(\d+)"|<h([1-3])\b[^>]*>(.*?)</h\2>', re.IGNORECASE | re.DOTALL)


def digest(*parts: object) -> str:
    return hashlib.sha256(":".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def key_path(book: str) -> Path:
    """Which route each line came from: kept out of the folder the judge reads."""
    return WORK / "eye-keys" / f"{book}.json"


def route_html(book: str, route: str) -> str | None:
    """The HTML of the route's scored record: the first one, when it is ok."""
    for path in sorted((WORK / "runs").glob(f"*/{book}/{route}/record.json"), key=lambda p: p.parents[2].name):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("attempt") != 1 or record.get("outcome") != "ok":
            return None
        found = list((path.parent / "out" / ".intermediates").glob("*.html"))
        if len(found) != 1:
            raise SystemExit(f"{book} {route}: {len(found)} HTML files in the scored record")
        return found[0].read_text(encoding="utf-8")
    return None


def extra_headings(html: str, entries: list[str], similarity: float) -> list[dict]:
    """The headings P counts: every h1 to h3 left after each contents entry has taken its first match."""
    heads = judge.headings(html)
    pages, page = [], None
    for match in _MARK.finditer(html):
        if match.group(1):
            page = int(match.group(1))
        else:
            pages.append(page)
    if len(pages) != len(heads):
        raise SystemExit(f"{len(pages)} headings with a page, the judge reads {len(heads)}")
    used: set[int] = set()
    for entry in entries:
        for i, (_, text) in enumerate(heads):
            if i not in used and judge.heading_matches(text, entry, similarity):
                used.add(i)
                break
    return [{"index": i, "level": level, "text": text, "page": pages[i]}
            for i, (level, text) in enumerate(heads) if i not in used]


def draw(book: str) -> int:
    import fitz  # PyMuPDF

    folder = WORK / "eye" / book
    if (folder / "answers.json").exists():
        raise SystemExit(f"{book}: already judged; a second draw would let the sample be chosen by its result")
    set_data = json.loads((Path(__file__).parent / "set.json").read_text(encoding="utf-8"))
    entries = json.loads((WORK / "reference" / f"{book}.json").read_text(encoding="utf-8"))["contents_entries"]
    measured = json.loads((WORK / "measures" / f"{book}.json").read_text(encoding="utf-8"))["routes"]
    items, totals = [], {}
    for route in ROUTES:
        html = route_html(book, route)
        if html is None:
            continue
        extras = extra_headings(html, entries, set_data["marks"]["heading_similarity"])
        if entries and len(extras) != measured[route]["P"]:
            raise SystemExit(f"{book} {route}: {len(extras)} extra headings here, P is {measured[route]['P']}")
        totals[route] = len(extras)
        drawn = sorted(extras, key=lambda h: digest("eb420-eye", book, route, h["index"]))[:PER_ROUTE]
        items += [{**h, "route": route} for h in drawn]
    items.sort(key=lambda h: digest("eb420-eye-mix", book, h["route"], h["index"]))

    folder.mkdir(parents=True, exist_ok=True)
    source = next(b for b in bench.load_books(WORK / "books.json", REPO / bench.DEFAULT_MANIFEST) if b["id"] == book)
    path = Path(source["path"])
    with fitz.open(path if path.is_absolute() else REPO / path) as pdf:
        for page in sorted({h["page"] for h in items if h["page"]}):
            pdf[page - 1].get_pixmap(dpi=DPI).save(folder / f"p{page:04d}.png")
    sheet = [{"n": n, "page": h["page"], "image": f"p{h['page']:04d}.png" if h["page"] else None, "line": h["text"]}
             for n, h in enumerate(items, 1)]
    key = {"totals": totals, "items": [{"n": n, "route": h["route"], "level": h["level"], "index": h["index"]}
                                       for n, h in enumerate(items, 1)]}
    (folder / "sheet.json").write_text(json.dumps(sheet, ensure_ascii=False, indent=1), encoding="utf-8")
    key_path(book).parent.mkdir(exist_ok=True)
    key_path(book).write_text(json.dumps(key, indent=1), encoding="utf-8")
    print(json.dumps({"event": "eye_draw", "book": book, "extra_headings": totals,
                      "drawn": dict(Counter(h["route"] for h in items)), "folder": str(folder)}))
    return 0


def score(book: str) -> int:
    folder = WORK / "eye" / book
    key = json.loads(key_path(book).read_text(encoding="utf-8"))
    raw = (folder / "answers.json").read_bytes()
    answers = {int(n): a for n, a in json.loads(raw.decode("utf-8")).items()}
    wanted = {item["n"] for item in key["items"]}
    if set(answers) != wanted or not set(answers.values()) <= set(ANSWERS):
        raise SystemExit(f"{book}: answers.json must give one of {ANSWERS} for each of 1 to {len(wanted)}")
    out = {"event": "eye_score", "book": book, "answers_sha256": hashlib.sha256(raw).hexdigest(), "routes": {}}
    for route, total in key["totals"].items():
        got = Counter(answers[i["n"]] for i in key["items"] if i["route"] == route)
        out["routes"][route] = {"extra_headings": total, "judged": sum(got.values()), **{a: got[a] for a in ANSWERS}}
    print(json.dumps(out))
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("draw", "score"))
    parser.add_argument("--book", required=True)
    args = parser.parse_args()
    return draw(args.book) if args.command == "draw" else score(args.book)


if __name__ == "__main__":
    sys.exit(main())
