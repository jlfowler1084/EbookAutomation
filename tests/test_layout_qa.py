"""EB-411: the layout check. The model describes blocks; these rules decide. No model is called here."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import layout_qa as lq  # noqa: E402

TITLE = {"size": "larger", "all_bold": True, "reads_as": "title", "starts": "The Harbour Works"}


def block(**changes):
    return {"shows": "text", "starts": "The committee met in", "size": "ordinary", "all_bold": False,
            "reads_as": "text", "space_above": "normal", "continues_sentence": False, "cut_off": False,
            "overprinted": False, **changes}


def kinds(*blocks):
    return [c.kind for c in lq.judge_blocks(list(blocks))]


def test_an_ordinary_page_has_no_defects():
    assert kinds(block(**TITLE), block(), block(reads_as="caption", size="smaller"),
                 block(shows="picture", starts="", reads_as="none"), block(all_bold=True)) == []


@pytest.mark.parametrize("changes, kind", [
    ({**TITLE, "size": "ordinary", "all_bold": False}, "title_as_text"),
    ({"size": "larger"}, "text_as_title"),
    ({"size": "smaller"}, "small_type"),
    ({"shows": "empty_box", "starts": "", "reads_as": "none"}, "empty_box"),
    ({"space_above": "huge"}, "gap"),
    ({"continues_sentence": True, "starts": "was signed by all"}, "broken_paragraph"),
    ({"cut_off": True}, "cut_off"),
    ({"overprinted": True}, "overprinted"),
])
def test_each_rule(changes, kind):
    assert kinds(block(), block(**changes), block()) == [kind]
    assert kind in lq.KINDS


def test_a_bold_title_of_ordinary_size_is_a_title():
    assert kinds(block(**{**TITLE, "size": "ordinary"}), block()) == []


def test_the_first_block_has_nothing_above_it():
    assert kinds(block(space_above="huge", continues_sentence=True, starts="was signed")) == []


def test_a_list_introduced_in_mid_sentence_is_not_a_broken_paragraph():
    assert kinds(block(), block(continues_sentence=True, starts="Faster: any process")) == []


def answer(*blocks):
    return json.dumps({"pages": [{"type_sizes": "all the same", "blocks": list(blocks)}]})


def check(raw, page_text="The committee met in the spring."):
    def call(_request):
        if isinstance(raw, Exception):
            raise raw
        return SimpleNamespace(raw_text=raw)

    return lq.check_page(b"png", call=call, model="m", page_text=page_text, prompt="p")


def test_a_claim_about_words_that_are_not_on_the_page_is_dropped():
    result = check(answer(block(cut_off=True), block(cut_off=True, starts="Invented words here")))
    assert [c.starts for c in result.claims] == ["The committee met in"]
    assert result.rejected == {"words_not_on_page": 1} and result.blocks == 2


def test_quotation_marks_read_from_an_image_need_not_match():
    page = "296 \u201cif he loses\u201d: Ashley Parker"
    assert check(answer(block(size="larger", starts='296 "if he loses\u201c:')), page).claims


def test_an_empty_box_needs_no_words():
    assert check(answer(block(shows="empty_box", starts="", reads_as="none"))).claims


@pytest.mark.parametrize("raw", ["", "not json", "{}", '{"pages": []}', '{"pages": [{"blocks": []}]}',
                                 '{"pages": [{"blocks": [{"starts": "x"}]}]}', None,
                                 answer(block(size="enormous")), answer(block(starts=None)),
                                 answer(block(space_above="large")), answer(block(space_above=None)),
                                 answer(block(cut_off="false")), answer(block(overprinted=None)),
                                 answer(block(continues_sentence=1)), answer(block(all_bold="no"))])
def test_a_malformed_answer_is_a_failure_not_a_clean_page(raw):
    result = check(raw)
    assert (result.status, result.failure_class) == ("failed", "invalid_answer")


def test_truncation_is_a_failure_and_no_server_text_is_kept():
    from llm_providers.local_provider import OutputTruncatedError

    assert check(OutputTruncatedError("length", 10, 10)).failure_class == "truncated"
    assert check(RuntimeError("server words")).failure_class == "RuntimeError"


def test_the_request_fits_the_shared_transport():
    """LocalVisionProvider.call counts the images in the second message and wants one "pages" entry for each."""
    request = lq.build_request(b"png", "m", "p")
    assert [b["type"] for b in request["messages"][1]["content"]].count("image_url") == 1
    schema = request["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["pages"]["maxItems"] == 1


def test_the_prompt_explains_every_field_and_value():
    prompt = lq.load_prompt()
    assert all(f"- {name}:" in prompt for name in lq.BLOCK_SCHEMA["properties"])
    assert all(f'"{v}"' in prompt for v in lq.SHOWS + lq.SIZES + lq.READS_AS)
