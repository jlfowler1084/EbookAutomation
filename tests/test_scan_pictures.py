"""Pictures cut from the page scans of a book read by OCR (EB-414).

Every page here is invented and drawn at about 100 dpi: a letter is a small mark in a line of
text, an engraving is a framed area of hatching. No book text or scan is used.
"""

import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from scan_pictures import cut_scan_pictures, find_pictures, whole_page_pictures  # noqa: E402

W, H = 742, 935                                         # a page of 534 x 673 pt at 100 dpi
LETTER = 8                                              # height of a small letter
PITCH = 14                                              # from one line of text to the next


def blank() -> np.ndarray:
    return np.full((H, W), 255, np.uint8)


def text(page, top, bottom, left=70, right=670, seed=1):
    """Lines of words whose letters are separate small marks, some with an ascender."""
    rng = np.random.default_rng(seed + top * 7 + left)
    for y in range(top, bottom - LETTER - 3, PITCH):
        x = left
        while x < right - 12:
            for _ in range(int(rng.integers(2, 8))):
                width, tall = int(rng.integers(4, 7)), LETTER + (3 if rng.random() < 0.3 else 0)
                if x + width > right:
                    break
                page[y + LETTER + 3 - tall:y + LETTER + 3, x:x + width] = 0
                x += width + 2
            x += 7


def engraving(page, x0, y0, x1, y1, step=5):
    """A framed picture filled with diagonal hatching: one large connected mark."""
    page[y0:y1, x0:x0 + 2] = page[y0:y1, x1 - 2:x1] = 0
    page[y0:y0 + 2, x0:x1] = page[y1 - 2:y1, x0:x1] = 0
    for y in range(y0, y1):
        page[y, [x for x in range(x0 + (y - y0) % step, x1, step)]] = 0


def caption(page, y, x0, x1):
    text(page, y, y + PITCH + LETTER + 3, x0, x1, seed=5)


def touching_word(page, x, y, width):
    """A word whose letters touch in the scan: one wide mark, a letter high."""
    page[y:y + LETTER + 1, x:x + width] = 0
    for hole in range(x + 2, x + width - 2, 4):
        page[y + 2:y + LETTER - 1, hole:hole + 2] = 255


def boxes_cover(found, wanted, slack=6):
    """Each wanted box is found, its edges within a few pixels."""
    return len(found) == len(wanted) and all(
        all(abs(a - b) <= slack for a, b in zip(box, want)) for box, want in zip(found, wanted))


def test_a_page_of_text_has_no_picture():
    page = blank()
    text(page, 60, 880)
    assert find_pictures(page) == []


def test_an_engraving_in_the_text_is_found_without_its_caption_or_the_text_beside_it():
    page = blank()
    text(page, 60, 400)
    engraving(page, 80, 420, 330, 640)
    caption(page, 646, 120, 300)
    text(page, 420, 680, 350, 670)                      # the text runs on beside the picture
    text(page, 690, 880)
    assert boxes_cover(find_pictures(page), [(80, 420, 330, 640)])


def test_a_caption_whose_letters_touch_stays_out_of_the_picture():
    page = blank()
    text(page, 60, 400)
    engraving(page, 80, 420, 330, 640)
    touching_word(page, 120, 646, 70)                    # "Egyptian", its letters run together
    touching_word(page, 196, 646, 40)
    text(page, 670, 880)
    assert boxes_cover(find_pictures(page), [(80, 420, 330, 640)])


def test_a_drop_capital_is_no_picture():
    page = blank()
    page[60:100, 70:104] = 0                            # a capital three lines high...
    page[68:100, 80:94] = 255                           # ...with its counter
    text(page, 60, 102, 112, 670)
    text(page, 102, 880)
    assert find_pictures(page) == []


def test_rules_that_nearly_meet_are_no_picture():
    page = blank()
    engraving(page, 80, 60, 330, 250)                    # the page's one picture
    text(page, 260, 400)
    page[410:412, 70:400] = 0                           # the rule above the notes
    page[418:600, 300:302] = 0                          # a column rule that runs down to it
    text(page, 430, 600, 320, 670)
    text(page, 610, 880)
    assert boxes_cover(find_pictures(page), [(80, 60, 330, 250)])


def test_the_dark_edge_of_the_scan_is_no_picture():
    page = blank()
    page[:, :28] = 40                                   # the binding's shadow, out to the edge
    page[905:, :] = 30                                  # the edge of the next leaf
    text(page, 60, 880)
    assert find_pictures(page) == []


def test_a_plate_that_runs_to_the_edge_of_the_scan_is_a_picture():
    page = blank()
    text(page, 40, 200)
    engraving(page, 0, 220, W, 520)                      # cut tight: the picture reaches both sides
    text(page, 540, 880)
    assert boxes_cover(find_pictures(page), [(0, 220, W, 520)])


def test_two_pictures_whose_corners_meet_do_not_take_in_the_text_beside_them():
    page = blank()
    engraving(page, 80, 60, 230, 170)                    # a small woodcut at the top...
    caption(page, 174, 100, 210)
    text(page, 200, 620, 70, 220)                        # ...the text below it...
    engraving(page, 236, 176, 670, 620)                  # ...and a large one, its corner just below
    text(page, 640, 880)
    assert boxes_cover(find_pictures(page), [(80, 60, 230, 170), (236, 176, 670, 620)])


def test_a_picture_with_scattered_marks_in_its_sky_is_not_split():
    page = blank()
    text(page, 40, 100)
    engraving(page, 100, 110, 300, 330)                  # a building at the left...
    engraving(page, 100, 340, 650, 800)                  # ...the scene below it...
    rng = np.random.default_rng(3)
    for x, y in zip(rng.integers(320, 640, 120), rng.integers(115, 320, 120)):
        page[y:y + 4, x:x + 5] = 0                       # ...and a sky of small strokes, no text
    caption(page, 810, 250, 500)
    assert boxes_cover(find_pictures(page), [(100, 110, 650, 800)])


def test_a_nearly_empty_page_of_yellowed_paper_beside_the_white_of_the_page_is_no_picture():
    page = blank()
    text(page, 300, 330, 200, 540)                       # a half title: two lines on an empty page
    page[page == 255] = 192                              # paper gone grey with age
    page[:, 650:] = 255                                  # the scan ends before the page does
    assert find_pictures(page) == []


def test_the_dark_binding_of_the_book_is_no_picture():
    page = np.full((H, W), 50, np.uint8)                 # a board or endpaper, scanned
    page[300:380, 200:520] = 230                         # a bookplate pasted on it
    text(page, 320, 360, 230, 490)
    assert find_pictures(page) == []


def test_a_relief_beside_its_framed_inscription_is_one_picture():
    page = blank()
    text(page, 60, 300)
    engraving(page, 80, 320, 300, 562)                   # the relief...
    page[320:322, 306:640] = page[560:562, 306:640] = 0  # ...and beside it, the inscription's frame
    page[320:562, 306:308] = page[320:562, 638:640] = 0
    text(page, 340, 540, 330, 610)                       # the inscription cut in it
    text(page, 580, 880)
    assert boxes_cover(find_pictures(page), [(80, 320, 640, 562)])


def test_a_mark_wholly_outside_the_text_is_no_picture():
    page = blank()
    text(page, 60, 880)
    yy, xx = np.ogrid[:H, :W]
    page[((xx - 34) / 26.0) ** 2 + ((yy - 760) / 55.0) ** 2 <= 1] = 0   # a thumb in the margin
    assert find_pictures(page) == []


def line(page, start, end):
    """A fine line, one pixel wide."""
    (x0, y0), (x1, y1) = start, end
    for t in np.linspace(0, 1, 2 * max(abs(x1 - x0), abs(y1 - y0)) + 1):
        page[round(y0 + t * (y1 - y0)), round(x0 + t * (x1 - x0))] = 0


def test_a_line_drawing_of_separate_strokes_is_one_picture():
    page = blank()
    text(page, 60, 300)
    engraving(page, 330, 380, 410, 560)                  # the figure in the middle
    for x in range(250, 500, 30):                       # rays from above its head, none touching
        line(page, (370 + (x - 370) // 5, 372), (x, 324))
    page[320:600, 240:242] = 0                          # a frame of separate sides
    page[320:600, 500:502] = 0
    page[606:608, 246:496] = 0
    text(page, 640, 880)
    found = find_pictures(page)
    assert len(found) == 1
    x0, y0, x1, y1 = found[0]
    assert x0 <= 242 and y0 <= 322 and x1 >= 500 and y1 >= 606


def test_a_small_symbol_is_a_picture():
    page = blank()
    text(page, 60, 880, 150, 670)
    text(page, 60, 480, 70, 140)
    engraving(page, 76, 500, 116, 572, step=4)           # a hand of 40 x 72 at the side of the text
    text(page, 590, 880, 70, 140)
    assert boxes_cover(find_pictures(page), [(76, 500, 116, 572)])


def test_two_pictures_side_by_side_are_two_pictures_in_reading_order():
    page = blank()
    text(page, 60, 300)
    engraving(page, 330, 322, 600, 500)
    engraving(page, 80, 330, 300, 500)
    text(page, 540, 880)
    assert boxes_cover(find_pictures(page), [(80, 330, 300, 500), (330, 322, 600, 500)])


def test_a_dark_dense_picture_is_found():
    page = blank()
    text(page, 60, 300)
    engraving(page, 100, 320, 600, 600, step=2)          # a mosaic: hardly any white left
    text(page, 620, 880)
    assert boxes_cover(find_pictures(page), [(100, 320, 600, 600)])


def test_a_page_of_many_small_pictures_is_one_plate():
    page = blank()
    text(page, 20, 42, 200, 540)                         # the running header
    for y in (90, 340, 590):
        for x in (110, 320):
            engraving(page, x, y, x + 130, y + 150)
    for y in range(120, 800, 12):                       # the plate's title, set up the side
        page[y:y + 6, 690:698] = 0
    assert boxes_cover(find_pictures(page), [(110, 90, 450, 740)])


def frame(page, x0, y0, x1, y1, width=2):
    """A ruled frame: four rules joined at the corners, one mark round whatever it holds."""
    page[y0:y0 + width, x0:x1] = page[y1 - width:y1, x0:x1] = 0
    page[y0:y1, x0:x0 + width] = page[y0:y1, x1 - width:x1] = 0


def reprinted_page():
    """A page of an older book reprinted in a later one: set in a ruled frame, the later book's head above."""
    page = blank()
    text(page, 40, 62, 200, 540)                         # the later book's running head, outside the frame
    frame(page, 50, 80, 692, 910)
    return page


def test_the_ruled_frame_round_a_reprinted_page_is_no_picture():
    page = reprinted_page()
    text(page, 95, 895, 70, 670)                         # the page of text it holds
    assert find_pictures(page) == []                     # EB-424: the frame was cut as a picture of the whole page


def test_a_map_inside_the_frame_of_a_reprinted_page_is_the_one_picture():
    page = reprinted_page()
    text(page, 95, 290, 70, 670)
    engraving(page, 140, 300, 600, 600)                  # the map...
    caption(page, 606, 200, 540)
    text(page, 640, 895, 70, 670)                        # ...and the text runs on below it
    assert boxes_cover(find_pictures(page), [(140, 300, 600, 600)])


def test_an_outline_map_whose_names_are_most_of_the_page_is_no_page_frame():
    page = blank()
    frame(page, 30, 30, 712, 905)                        # the reprint's frame, round a fold-out map...
    points = [(90, 120), (200, 90), (330, 160), (420, 100), (560, 170), (650, 120),
              (610, 330), (660, 520), (520, 600), (380, 540), (240, 610), (110, 520), (150, 330)]
    for a, b in zip(points, points[1:]):                  # ...its coast one fine open line...
        line(page, a, b)
    text(page, 180, 470, 180, 560)                       # ...its names, most of the page's letters...
    caption(page, 650, 200, 540)                         # ...and the caption under it
    found = find_pictures(page)
    assert len(found) == 1                               # the coast holds the names in its box, round none of them
    assert boxes_cover(found, [(90, 90, 660, 610)])      # the map, not the frame round it


def test_an_engraved_border_round_an_inscription_is_still_one_picture():
    page = blank()
    text(page, 40, 110)
    engraving(page, 100, 130, 640, 820)                  # a cartouche: a band of hatching three letters wide...
    page[154:796, 124:616] = 255
    frame(page, 124, 154, 616, 796)                      # ...closed on its inner side...
    text(page, 164, 786, 134, 606)                       # ...round an inscription, most of the page's letters
    text(page, 840, 900)
    assert boxes_cover(find_pictures(page), [(100, 130, 640, 820)])


def test_a_framed_plate_on_a_page_of_few_letters_is_still_a_picture():
    page = blank()
    frame(page, 90, 80, 650, 860)                        # a plate: a line drawing in a ruled frame...
    for x in range(150, 600, 40):                        # ...of separate strokes, none touching the frame...
        line(page, (x, 150), (x + 30, 700))
    caption(page, 760, 250, 500)                         # ...its caption inside the frame
    found = find_pictures(page)
    assert len(found) == 1
    x0, y0, x1, y1 = found[0]
    assert x0 <= 92 and y0 <= 82 and x1 >= 648 and y1 >= 858


# ── Two book pages on one scan (EB-470) ────────────────────────────────────


FOLD = W                                                # where the two pages of a double page meet


def double_page(left, right):
    """Two book pages scanned side by side, the fold between them a shadow from top to bottom."""
    page = np.hstack([left, right])
    rows = np.arange(H)
    for x in range(FOLD - 24, FOLD + 24):                # darkest in the middle, ragged at its sides
        page[rows % 36 >= abs(x - FOLD), x] = 0
    return page


def shifted(box):
    """The box of a picture on the right-hand page."""
    return box[0] + FOLD, box[1], box[2] + FOLD, box[3]


def test_the_dark_fold_between_two_pages_is_no_picture():
    assert find_pictures(double_page(text_page(), text_page())) == []


def test_a_fold_that_runs_into_the_dark_edge_of_the_scan_is_no_picture():
    page = double_page(text_page(), text_page())
    page[905:, :] = 0                                   # the next leaf below both pages
    page[:, :28] = 0                                    # and the shadow at the left
    assert find_pictures(page) == []


def test_a_picture_on_one_of_two_pages_is_the_one_picture():
    left, right = (80, 420, 330, 640), shifted((80, 420, 330, 640))
    assert boxes_cover(find_pictures(double_page(picture_page(), text_page())), [left])
    assert boxes_cover(find_pictures(double_page(text_page(), picture_page())), [right])


def test_the_pictures_of_the_left_page_come_before_those_of_the_right():
    right = blank()
    engraving(right, 80, 80, 330, 300)                   # higher on its page than the one on the left
    text(right, 320, 880)
    assert boxes_cover(find_pictures(double_page(picture_page(), right)),
                       [(80, 420, 330, 640), shifted((80, 80, 330, 300))])


def test_a_picture_across_the_fold_is_one_picture():
    page = np.hstack([blank(), blank()])
    text(page, 60, 300), text(page, 60, 300, 812, 1412)
    engraving(page, 300, 330, 1200, 620)                 # a map over both pages...
    engraving(page, 800, 315, 1200, 640)                 # ...a little higher and lower on the right
    text(page, 660, 880), text(page, 660, 880, 812, 1412)
    page = double_page(page[:, :FOLD], page[:, FOLD:])
    assert boxes_cover(find_pictures(page), [(300, 315, 1200, 640)])


def test_pictures_at_the_fold_that_do_not_meet_stay_two():
    left, right = blank(), blank()
    engraving(left, 400, 80, 722, 300)
    text(left, 320, 880)
    text(right, 60, 600)
    engraving(right, 20, 620, 340, 860)                  # the other page's, far below
    assert boxes_cover(find_pictures(double_page(left, right)), [(400, 80, 722, 300), shifted((20, 620, 340, 860))])


def test_a_small_picture_at_the_fold_beside_a_tall_one_stays_on_its_own():
    left, right = blank(), blank()
    text(left, 60, 600)
    engraving(left, 400, 620, 722, 760)
    engraving(right, 20, 60, 680, 840)
    assert boxes_cover(find_pictures(double_page(left, right)), [(400, 620, 722, 760), shifted((20, 60, 680, 840))])


@pytest.mark.parametrize("on_the_left, on_the_right", [(330, 20), (722, 80)])
def test_pictures_beside_each_other_that_do_not_both_reach_the_fold_stay_two(on_the_left, on_the_right):
    left, right = blank(), blank()
    engraving(left, 80, 420, on_the_left, 640)
    engraving(right, on_the_right, 420, 340, 640)
    for page in (left, right):
        text(page, 60, 400), text(page, 660, 880)
    assert boxes_cover(find_pictures(double_page(left, right)),
                       [(80, 420, on_the_left, 640), shifted((on_the_right, 420, 340, 640))],
                       slack=10)                        # the shadow's ragged edge touches the one at the fold


def test_a_rule_between_the_columns_of_a_wide_page_is_no_fold():
    page = np.hstack([blank(), blank()])
    page[180:740, 741:744] = 0                          # over 60% of the height, as a table's or a column's is
    engraving(page, 80, 420, 400, 640), text(page, 180, 400, 80, 700), text(page, 660, 740, 80, 700)
    engraving(page, 822, 180, 1142, 400), text(page, 420, 740, 800, 1400)
    assert boxes_cover(find_pictures(page), [(822, 180, 1142, 400), (80, 420, 400, 640)])   # top to bottom


def test_a_dark_line_far_from_the_middle_of_a_wide_page_is_no_fold():
    page = np.hstack([blank(), blank()])
    page[:, 400:404] = 0                                 # a scratch down the scan, from top to bottom
    engraving(page, 80, 420, 330, 640), text(page, 60, 400, 70, 380), text(page, 660, 880, 70, 380)
    engraving(page, 480, 60, 1100, 280), text(page, 300, 880, 430, 1400)
    assert boxes_cover(find_pictures(page), [(480, 60, 1100, 280), (80, 420, 330, 640)])    # top to bottom


def test_a_wide_plate_with_a_dark_middle_is_one_picture():
    page = np.hstack([blank(), blank()])
    engraving(page, 200, 150, 1300, 720)                 # a plate printed along the page, no fold...
    page[180:700, 730:752] = 0                           # ...a dark pillar in its middle...
    text(page, 760, 800, 500, 1000)                      # ...and its caption
    assert boxes_cover(find_pictures(page), [(200, 150, 1300, 720)])


def beside_the_scanners_bed(page, at_the_right=False):
    """The same scan with a black strip of the scanner's bed at one side, 15% of its width, and the book's edge."""
    strip = np.zeros((H, 260), np.uint8)
    page = page.copy()
    page[6:9, :700] = page[6:9, -700:] = 0              # the book's upper edge runs into the strip
    return np.hstack([page, strip] if at_the_right else [strip, page])


@pytest.mark.parametrize("at_the_right", [False, True])
def test_a_strip_of_the_scanners_bed_beside_two_pages_is_no_picture(at_the_right):
    pages = np.hstack([text_page(), text_page()])        # no dark fold here, only the strip
    assert find_pictures(beside_the_scanners_bed(pages, at_the_right)) == []


def test_a_picture_beside_the_scanners_bed_is_the_one_picture():
    pages = np.hstack([picture_page(), text_page()])
    assert boxes_cover(find_pictures(beside_the_scanners_bed(pages)), [(340, 420, 590, 640)])
    assert boxes_cover(find_pictures(beside_the_scanners_bed(pages, at_the_right=True)), [(80, 420, 330, 640)])


@pytest.mark.parametrize("at_the_right, moved", [(False, 260), (True, 0)])
def test_the_scanners_bed_and_the_dark_fold_of_one_scan(at_the_right, moved):
    page = beside_the_scanners_bed(double_page(picture_page(), picture_page()), at_the_right)
    assert boxes_cover(find_pictures(page), [(moved + 80, 420, moved + 330, 640),
                                             (moved + FOLD + 80, 420, moved + FOLD + 330, 640)])


def test_a_dark_side_of_a_plate_on_a_single_page_stays_in_the_picture():
    page = blank()
    engraving(page, 0, 40, 600, 880)                    # a plate cut tight, a dark curtain at its left
    page[40:880, :100] = 0
    caption(page, 890, 250, 500)
    assert boxes_cover(find_pictures(page), [(0, 40, 600, 880)])


def test_a_wide_page_that_is_dark_all_over_has_no_picture():
    assert find_pictures(np.zeros((H, 2 * W), np.uint8)) == []
    assert find_pictures(np.full((H, 2 * W), 50, np.uint8)) == []


def test_a_dark_line_down_a_single_page_is_no_fold():
    page = blank()
    page[:, 370:374] = 0                                 # a scratch down the scan of a page higher than wide
    engraving(page, 80, 420, 330, 640), text(page, 60, 400, 70, 350), text(page, 660, 880, 70, 350)
    engraving(page, 420, 60, 670, 280), text(page, 300, 880, 400, 670)
    assert boxes_cover(find_pictures(page), [(420, 60, 670, 280), (80, 420, 330, 640)])     # top to bottom


# ── Cutting them out of a PDF ──────────────────────────────────────────────


def scan_pdf(path, pages, stamp=False):
    """A PDF whose pages are page scans, as a scanner makes them; optionally with its stamp."""
    import pymupdf
    from PIL import Image
    import io

    doc = pymupdf.open()
    for gray in pages:
        page = doc.new_page(width=534, height=673)
        buffer = io.BytesIO()
        Image.fromarray(gray).save(buffer, format="PNG")
        page.insert_image(page.rect, stream=buffer.getvalue())
        if stamp:                                       # "Digitized by", a picture of its own
            mark = np.full((60, 300), 255, np.uint8)
            engraving(mark, 0, 0, 300, 60, step=3)
            buffer = io.BytesIO()
            Image.fromarray(mark).save(buffer, format="PNG")
            page.insert_image(pymupdf.Rect(80, 560, 280, 600), stream=buffer.getvalue())
    doc.save(path)


def picture_page():
    page = blank()
    text(page, 60, 400)
    engraving(page, 80, 420, 330, 640)
    text(page, 660, 880)
    return page


def text_page():
    page = blank()
    text(page, 60, 880)
    return page


def plate_page():
    page = blank()
    engraving(page, 60, 60, 680, 880)                    # a plate that fills the page
    return page


def logged():
    lines = []
    return lines, lines.append


def test_the_pictures_are_cut_out_and_saved(tmp_path):
    scan_pdf(tmp_path / "book.pdf", [text_page(), picture_page(), text_page()])
    lines, log = logged()
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), log)
    assert list(found) == [2]
    (picture,) = found[2]
    assert (tmp_path / picture["path"]).is_file()
    assert picture["path"].startswith("images/")
    assert picture["width"] > 200 and picture["height"] > 180
    assert 0.05 < picture["page_share"] < 0.15           # 250 x 220 of a 742 x 935 page
    assert any("1 picture" in line for line in lines)


def test_pictures_that_cover_most_of_their_page_on_most_pages_are_named(tmp_path):
    scan_pdf(tmp_path / "book.pdf", [text_page(), plate_page(), plate_page(), plate_page()])
    lines, log = logged()
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), log)
    assert whole_page_pictures(found, 4) == [2, 3, 4]    # EB-424: a page frame cut as a picture looks like this
    assert any("WARNING" in line and "3 of 4 pages" in line for line in lines)


def test_a_small_picture_on_most_pages_is_not_named(tmp_path):
    scan_pdf(tmp_path / "book.pdf", [text_page(), picture_page(), picture_page(), picture_page()])
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1])
    assert sorted(found) == [2, 3, 4] and whole_page_pictures(found, 4) == []


def test_a_plate_or_two_in_a_book_of_text_are_not_named(tmp_path):
    scan_pdf(tmp_path / "book.pdf", [text_page(), plate_page(), text_page(), plate_page(), text_page()])
    lines, log = logged()
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), log)
    assert sorted(found) == [2, 4]
    assert whole_page_pictures(found, 5) == []
    assert not any("WARNING" in line for line in lines)


def test_the_first_page_is_the_kindle_cover_and_no_picture(tmp_path):
    cover = blank()
    engraving(cover, 90, 80, 650, 800)
    scan_pdf(tmp_path / "book.pdf", [cover, picture_page()])
    assert list(cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1])) == [2]


def test_the_scanners_stamp_is_no_picture(tmp_path):
    scan_pdf(tmp_path / "book.pdf", [text_page(), text_page()], stamp=True)
    assert cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1]) == {}


def test_a_small_mark_before_the_text_begins_is_no_picture(tmp_path):
    title = blank()
    text(title, 100, 130, 250, 500)
    engraving(title, 300, 300, 420, 400)                 # a library's stamp on the title page
    scan_pdf(tmp_path / "book.pdf", [text_page(), title, text_page(), picture_page()])
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1], first_text_page=3)
    assert list(found) == [4]


def test_a_plate_before_the_text_begins_is_kept(tmp_path):
    plate = blank()
    engraving(plate, 90, 80, 650, 800)                   # the frontispiece, facing the title
    scan_pdf(tmp_path / "book.pdf", [text_page(), plate, text_page()])
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1], first_text_page=3)
    assert list(found) == [2]


def test_pages_that_have_their_own_pictures_are_left_alone(tmp_path):
    scan_pdf(tmp_path / "book.pdf", [text_page(), picture_page(), picture_page()])
    found = cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1], skip_pages={2})
    assert list(found) == [3]


def test_a_page_that_is_no_scan_is_left_alone(tmp_path):
    import pymupdf

    doc = pymupdf.open()
    doc.new_page(width=534, height=673).insert_text((72, 72), "Set in type, not scanned.")
    doc.save(tmp_path / "book.pdf")
    assert cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), logged()[1]) == {}


@pytest.mark.parametrize("missing", ["numpy", "scipy"])
def test_without_the_image_libraries_nothing_is_cut(tmp_path, monkeypatch, missing):
    import builtins

    scan_pdf(tmp_path / "book.pdf", [picture_page()])
    real_import = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name == missing or name.startswith(missing + "."):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refuse)
    lines, log = logged()
    assert cut_scan_pictures(str(tmp_path / "book.pdf"), str(tmp_path), log) == {}
    assert any("not installed" in line for line in lines)
