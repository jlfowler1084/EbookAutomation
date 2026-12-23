"""Local vision OCR and explicit provider selection for conversion/remediation.

The public routing functions preserve the Gemini OCR result contracts. Local
inference is the default; selecting ``EBOOK_OCR_PROVIDER=gemini`` or
``llm.ocr.provider=gemini`` is required to use the paid backend. A failed local
request never causes a cloud request.
"""

from __future__ import annotations

import base64
import os
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from gemini_ocr import (
    _GEMINI_TRANSCRIPTION_PROMPT,
    _cleanup_safe_path,
    _ensure_safe_path,
    _get_page_count,
    _render_pages,
)
from llm_providers.local_provider import LocalVisionProvider, OutputTruncatedError
from ocr_page_store import open_store
from visual_qa import (
    default_n_ctx_from_env,
    load_settings_json,
    resolve_local_vqa_target,
)


def get_ocr_provider(settings: Mapping[str, Any] | None = None) -> str:
    """Resolve the OCR provider; API key presence never enables paid calls."""
    if settings is None:
        settings = load_settings_json()
    configured = settings.get("llm", {}).get("ocr", {}).get("provider", "local")
    provider = (os.environ.get("EBOOK_OCR_PROVIDER") or configured or "local").strip().lower()
    if provider not in {"local", "gemini"}:
        raise ValueError(
            f"Unknown OCR provider {provider!r}; choose local or gemini via "
            "EBOOK_OCR_PROVIDER or llm.ocr.provider"
        )
    return provider


ENV_TARGET = "EBOOK_OCR_TARGET"   # set by Convert-ToKindle -OcrTarget around the extraction child
WHOLE_BOOK_ATTEMPTS = 2           # per page, on top of the provider's own transport retries


class DirectedOcrFailed(RuntimeError):
    """EB-413: the job named its OCR machine and that machine did not produce the text.

    The conversion must stop. Callers that treat an OCR failure as "use another extractor" have to let
    this one through.
    """


def directed_target() -> str | None:
    """The machine this job was told to use (``-OcrTarget``), or ``None`` for an ordinary job."""
    return (os.environ.get(ENV_TARGET) or "").strip() or None


class EmptyOCRResponse(ValueError):
    """The model answered with no text at all (a ValueError, as before)."""


_TIMEOUT_CLASS_NAMES = frozenset({
    "Timeout", "ReadTimeout", "ConnectTimeout", "APITimeoutError", "TimeoutError", "TimeoutExpired",
})


def classify_page_failure(exc: BaseException) -> str:
    """EB-406: a short, fixed-vocabulary class for one failed OCR page.

    ``truncated`` (``finish_reason: length``), ``timeout``, ``http_<code>``, ``empty`` (a blank
    reply), or else the exception class name. The ``__cause__`` chain is followed because the
    provider wraps connection and timeout errors in a ``RuntimeError``. Only a class name or a
    status code is returned, never message text.
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    cursor: BaseException | None = exc
    while cursor is not None and id(cursor) not in seen:
        chain.append(cursor)
        seen.add(id(cursor))
        cursor = cursor.__cause__
    if any(isinstance(e, OutputTruncatedError) for e in chain):
        return "truncated"
    if any(isinstance(e, TimeoutError) or type(e).__name__ in _TIMEOUT_CLASS_NAMES for e in chain):
        return "timeout"
    for e in chain:
        code = getattr(e, "status_code", None)
        if isinstance(code, int) and not isinstance(code, bool) and 100 <= code <= 599:
            return f"http_{code}"
    if isinstance(exc, EmptyOCRResponse):
        return "empty"
    return type(exc).__name__


def _page_text(raw_text: str, page_number: int) -> str:
    """Normalize one page while rejecting wrong or repeated page markers."""
    text = raw_text.strip()
    if not text:
        raise EmptyOCRResponse(f"Empty OCR response for page {page_number}")
    if text.startswith("```") and text.endswith("```"):
        text = re.sub(r"^```[^\n]*\n", "", text)
        text = text[:-3].strip()
    if not text:
        raise EmptyOCRResponse(f"Empty OCR response for page {page_number}")
    markers = re.findall(r"<<PAGE:(\d+)>>", text)
    if markers and markers != [str(page_number)]:
        raise ValueError(f"OCR page markers {markers} do not match page {page_number}")
    if markers:
        marker = f"<<PAGE:{page_number}>>"
        if not text.startswith(marker):
            raise ValueError(f"Unexpected commentary before OCR page {page_number}")
        text = text[len(marker):].strip()
    return text


# EB-412: a printed contents line can send the model into hundreds of dots, after which it stops
# and the rest of the page is missing. A real line of leaders has some 60 at most.
_RUNAWAY_DOTS = re.compile(r"(?:[ \t]*[.·…]){150,}")
_WITHOUT_DOTS = (" Where rows of dots lead to a page number, leave the dots out and write one space "
                 "instead; transcribe every line of the page.")
# The sentence is enough for the Spark's model, not for the R9700's: there the same page ran to the
# output limit again, and came back whole with this penalty. On both machines, only on a second try.
_AGAINST_REPEATS = 0.2


def lost_in_dots(text: str) -> bool:
    """Whether a transcribed page breaks down into dots, so that part of it is missing."""
    return bool(_RUNAWAY_DOTS.search(text))


def _page_request(
    safe_pdf: str, page_number: int, model: str, max_tokens: int, dpi: int, poppler_path: str | None,
    without_dots: bool = False,
) -> dict[str, Any]:
    """Render one page and build its transcription request.

    The provider supplies the local transport, retry policy and finish_reason truncation guard,
    without VQA's JSON grading schema. ``without_dots`` (second try only) adds one sentence and a
    small penalty on repeats; every first try is the request that was measured.
    """
    images = _render_pages(safe_pdf, [page_number], dpi=dpi, poppler_path=poppler_path)
    if len(images) != 1 or images[0][0] != page_number:
        raise ValueError(f"Renderer did not return page {page_number}")
    image_data = base64.b64encode(images[0][1]).decode("ascii")
    return {
        "model": model,
        "temperature": 0,
        "max_tokens": max_tokens,
        **({"frequency_penalty": _AGAINST_REPEATS} if without_dots else {}),
        "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        "messages": [
            {"role": "system", "content": _GEMINI_TRANSCRIPTION_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": f"--- Page {page_number} ---"},
                {"type": "image_url", "image_url": {
                    "url": f"data:image/png;base64,{image_data}",
                }},
                {"type": "text", "text": (
                    f"Transcribe only this page. Begin with <<PAGE:{page_number}>>. "
                    "Return that marker alone if the page has no text."
                    + (_WITHOUT_DOTS if without_dots else "")
                )},
            ]},
        ],
    }


def _local_pages(
    pdf_path: str,
    page_numbers: Sequence[int],
    log: Callable[[str], None],
    poppler_path: str | None,
    dpi: int,
    require_complete: bool,
    failure_sink: dict[str, Any] | None = None,
    keep_pages: bool = False,
    reuse_pages: bool = True,
) -> dict[str, Any] | None:
    """Transcribe pages serially, preserving coverage and resolved identity.

    EB-406: each failed page also gets a ``failure_class`` (see ``classify_page_failure``), returned
    as ``result["failure_class"]`` (``{page: class}``). A caller that needs the classes even when no
    page succeeded (the result is then ``None``) passes ``failure_sink``; it is filled with
    ``failure_class`` and, once resolved, ``provider_resolved``. Nothing else changes.

    EB-413: ``keep_pages`` (whole-book OCR) saves each page as it is read and, unless ``reuse_pages`` is
    false, starts from the pages this same build already read. ``require_complete`` asks a failed page
    once more before giving up.
    """
    if dpi <= 0:
        raise ValueError("OCR DPI must be positive")
    requested_pages = list(dict.fromkeys(page_numbers))
    if not requested_pages:
        log("  Local OCR: no pages specified")
        return None
    if any(not isinstance(page, int) or isinstance(page, bool) or page < 1
           for page in requested_pages):
        raise ValueError("OCR page numbers must be positive integers")

    target = resolve_local_vqa_target(settings=load_settings_json())
    provider = LocalVisionProvider(
        base_url=target["base_url"], model=target["model"],
        n_ctx=default_n_ctx_from_env(),
    )
    resolved = provider.describe()
    model = target["model"] or resolved.get("model_served")
    if not model:
        raise RuntimeError("Local OCR could not resolve a served vision model")
    # The shared provider's image estimate is calibrated at 150 DPI. Keep
    # small-window nodes at that resolution; the upgraded 32K node uses 200.
    effective_dpi = min(dpi, 150) if resolved["n_ctx"] < 16384 else dpi
    max_tokens = min(8192, provider.output_budget_for(1))
    provider.batch_size_effective = 1
    provider.max_tokens_effective = max_tokens
    log(f"  Local OCR: {model} at {target['base_url']} "
        f"(n_ctx={resolved['n_ctx']}, {effective_dpi} DPI, one page/request; $0)")

    store = open_store(
        pdf_path, dpi=effective_dpi, prompt=_GEMINI_TRANSCRIPTION_PROMPT, model=model, resolved=resolved,
    ) if keep_pages else None
    saved = store.load() if store and reuse_pages else {}
    reused = {page: saved[page] for page in requested_pages
              if page in saved and not lost_in_dots(saved[page])}
    if reused:
        log(f"  Local OCR: {len(reused)} of {len(requested_pages)} pages already read by this build")
    save_failed = False
    attempts = WHOLE_BOOK_ATTEMPTS if require_complete else 1

    pages: dict[int, str] = {}
    failed_pages: list[int] = []
    failure_class: dict[int, str] = {}
    if failure_sink is not None:
        failure_sink["failure_class"] = failure_class
        failure_sink["provider_resolved"] = dict(resolved, dpi_effective=effective_dpi)
    input_tokens = output_tokens = 0
    safe_pdf, temporary_dir = _ensure_safe_path(str(pdf_path))
    try:
        for index, page_number in enumerate(requested_pages, start=1):
            if page_number in reused:
                pages[page_number] = reused[page_number]
                continue
            log(f"  Local OCR: page {page_number} ({index}/{len(requested_pages)})")
            without_dots = False
            for attempt in range(1, attempts + 1):
                provider.retry_timeouts = attempt == attempts
                try:
                    response = provider.call(_page_request(
                        safe_pdf, page_number, model, max_tokens, effective_dpi, poppler_path, without_dots))
                    input_tokens += response.input_tokens
                    output_tokens += response.output_tokens
                    text = _page_text(response.raw_text, page_number)
                    dotted = lost_in_dots(text)
                    if not dotted or page_number not in pages:
                        pages[page_number] = text
                    if not dotted or not keep_pages:
                        break
                    without_dots = True
                    log(f"  Local OCR: page {page_number} breaks down into dots; "
                        f"{'asking again without them' if attempt < attempts else 'part of it may be missing'}")
                except Exception as exc:
                    log(f"  Local OCR: page {page_number} failed"
                        f"{f' (attempt {attempt} of {attempts})' if attempts > 1 else ''}: {exc}")
                    failure = classify_page_failure(exc)
                    without_dots = without_dots or failure in ("truncated", "timeout")
            if page_number in pages:
                if store and not store.save(page_number, pages[page_number]) and not save_failed:
                    save_failed = True
                    log("  Local OCR: could not save this page; a later run would have to read it again")
                continue
            # Page remediation can preserve successful local pages while
            # leaving failures in their original form. Full-book OCR must
            # never replace a book with only a successful subset.
            failed_pages.append(page_number)
            failure_class[page_number] = failure
            if require_complete:
                log(f"  Local OCR: incomplete transcription rejected at page {page_number}; "
                    "paid fallback disabled")
                if failure_sink is not None:
                    failure_sink["pages_read"] = len(pages)
                return None
    finally:
        _cleanup_safe_path(temporary_dir)

    if not pages:
        log("  Local OCR: no usable pages; paid fallback disabled")
        return None
    resolved = provider.describe()
    resolved["dpi_effective"] = effective_dpi
    if failure_sink is not None:
        failure_sink["provider_resolved"] = resolved
    return {
        "pages": pages,
        "pages_processed": len(pages),
        "pages_reused": len(reused),
        "failed_pages": failed_pages,
        "failure_class": failure_class,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": 0.0,
        "provider": "local",
        "extraction_method": "local_vision",
        "provider_resolved": resolved,
    }


def _refuse_paid_provider(target: str) -> None:
    if get_ocr_provider() != "local":
        raise DirectedOcrFailed(f"OCR on {target} refused: a paid OCR provider is selected")


def _failed_list(sink: Mapping[str, Any]) -> str:
    return ", ".join(f"page {page} ({why})" for page, why in sink.get("failure_class", {}).items()) or "no page"


def _listed(numbers: Sequence[int]) -> str:
    return f"page{'' if len(numbers) == 1 else 's'} {', '.join(map(str, numbers))}"


def _leave_out_invented_text(
    pdf_path: str, result: dict[str, Any], log: Callable[[str], None], poppler_path: str | None,
) -> None:
    """EB-465: empty the pages that show no print, and name them in ``result["blank_pages"]``.

    The saved pages keep what the model said, so a book read before is judged the same way. A page is
    emptied only when two PDF readers agree: the first look is quick, the second is at the picture the
    model was given. When something cannot be checked, the text stays.
    """
    result["blank_pages"] = []
    try:
        import numpy  # noqa: F401
        import scipy.ndimage  # noqa: F401
    except ImportError:
        log("  Local OCR: numpy or scipy not installed; pages without print are not looked for")
        return
    import blank_pages

    pages = result["pages"]
    log("  Local OCR: looking for pages without print (up to a few minutes for a long book)")
    try:
        suspects = blank_pages.pages_without_print(str(pdf_path), pages)
        if not suspects:
            return
        safe_pdf, temporary_dir = _ensure_safe_path(str(pdf_path))
        try:
            drawn = dict(_render_pages(safe_pdf, suspects, dpi=result["provider_resolved"]["dpi_effective"],
                                       poppler_path=poppler_path))
        finally:
            _cleanup_safe_path(temporary_dir)
        blank = [n for n in suspects if n in drawn and blank_pages.is_without_print(
            blank_pages.gray_of_png(drawn[n]), blank_pages.letters_in(pages[n]))]
    except Exception as exc:
        log(f"  [WARN] Local OCR: could not check for pages without print, all text stays: {type(exc).__name__}: {exc}")
        return
    kept = [n for n in suspects if n not in blank]
    if kept:
        log(f"  [WARN] Local OCR: {_listed(kept)} may have no print, but a second look did not confirm it; the text stays")
    if blank:
        words = sum(len(pages[n].split()) for n in blank)
        log(f"  Local OCR: no print on {_listed(blank)}; the text the model gave there ({words} words) is left out")
        pages.update(dict.fromkeys(blank, ""))
        result["blank_pages"] = blank


def extract_text_ocr(
    pdf_path: str,
    log: Callable[[str], None],
    api_key: str | None = None,
    poppler_path: str | None = None,
    dpi: int = 200,
    batch_size: int = 5,
    cost_limit: float = 5.0,
    model: str | None = None,
    reuse_pages: bool = True,
) -> dict[str, Any] | None:
    """Extract a complete book locally, or with explicitly selected Gemini.

    ``model``, ``api_key``, ``batch_size`` and ``cost_limit`` retain their
    Gemini meanings. Local target selection shares the VQA resolver, and
    local inference always uses one page per request.

    EB-413: returns ``None`` for an incomplete book, except in a job that named its machine
    (``directed_target``), which raises ``DirectedOcrFailed`` instead.
    """
    target = directed_target()
    if target:
        _refuse_paid_provider(target)
    elif get_ocr_provider() == "gemini":
        from gemini_ocr import extract_text_gemini

        log("  OCR: explicitly selected paid Gemini provider")
        result = extract_text_gemini(
            pdf_path, log, api_key=api_key, poppler_path=poppler_path,
            dpi=dpi, batch_size=batch_size, cost_limit=cost_limit, model=model,
        )
        if result:
            result.update(provider="gemini", extraction_method="gemini_flash")
        return result

    total_pages = _get_page_count(pdf_path)
    if total_pages == 0:
        log("  Local OCR: PDF has no readable pages")
        if target:
            raise DirectedOcrFailed(f"OCR on {target} failed: the PDF has no readable pages")
        return None
    sink: dict[str, Any] = {}
    try:
        result = _local_pages(
            pdf_path, list(range(1, total_pages + 1)), log,
            poppler_path, dpi, require_complete=True, failure_sink=sink,
            keep_pages=True, reuse_pages=reuse_pages,
        )
    except Exception as exc:
        if target:
            raise DirectedOcrFailed(f"OCR on {target} failed: {type(exc).__name__}") from exc
        raise
    if result is None and target:
        raise DirectedOcrFailed(
            f"OCR on {target} failed at {_failed_list(sink)}; {sink.get('pages_read', 0)} of {total_pages} "
            "pages read and kept for the next run")
    if result is not None:
        result["total_pages"] = total_pages
        _leave_out_invented_text(pdf_path, result, log, poppler_path)
        result["text"] = "\n\n".join(
            f"<<PAGE:{page}>>\n{text}" for page, text in result["pages"].items()
        )
    return result


def remediate_pages_ocr(
    pdf_path: str,
    page_numbers: Sequence[int],
    log: Callable[[str], None],
    api_key: str | None = None,
    poppler_path: str | None = None,
    dpi: int = 200,
    model: str | None = None,
) -> dict[str, Any] | None:
    """Re-extract selected pages with the configured OCR provider."""
    target = directed_target()
    if target:
        _refuse_paid_provider(target)
    elif get_ocr_provider() == "gemini":
        from gemini_ocr import remediate_pages_gemini

        log("  OCR remediation: explicitly selected paid Gemini provider")
        result = remediate_pages_gemini(
            pdf_path, list(page_numbers), log, api_key=api_key,
            poppler_path=poppler_path, dpi=dpi, model=model,
        )
        if result:
            result.update(provider="gemini", extraction_method="gemini_flash")
        return result
    sink: dict[str, Any] = {}
    try:
        result = _local_pages(
            pdf_path, page_numbers, log, poppler_path, dpi, require_complete=False, failure_sink=sink,
        )
    except Exception as exc:
        if target:
            raise DirectedOcrFailed(f"OCR on {target} failed: {type(exc).__name__}") from exc
        raise
    if result is None and target:
        raise DirectedOcrFailed(f"OCR on {target} repaired no page; failed at {_failed_list(sink)}")
    return result
