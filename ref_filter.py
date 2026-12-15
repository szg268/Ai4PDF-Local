"""Mark bibliography paragraphs so they can be excluded from translation."""
from __future__ import annotations

import re
from collections.abc import MutableSequence
from typing import Any


_REFERENCE_HEADING = re.compile(
    r"^(?:(?:\d{1,2}|[IVXLC]+|[A-Z])\s*[\s.:-]\s*)?"
    r"(?:references?|reference\s+list|bibliography|works\s+cited|literature\s+cited)"
    r"(?:\s+and\s+notes)?\s*[.:]?$",
    re.IGNORECASE,
)
_REFERENCE_ENTRY = re.compile(
    r"^\s*(?:\[\s*(?:\d{1,4}|[A-Za-z]\d{1,3})\s*\]|"
    r"(?:\d{1,4})[.)])\s+(?=\S)"
)
_BRACKET_ENTRY = re.compile(
    r"^\s*\[\s*(\d{1,4}|[A-Za-z]\d{1,3})\s*\]\s+(?=\S)"
)
_CITATION_SIGNAL = re.compile(
    r"\b(?:19|20)\d{2}[a-z]?\b|"
    r"\b(?:doi|vol\.?|pp\.?|pages?|proc\.?|proceedings|journal|conference|"
    r"symposium|transactions?|arxiv|ed\.?|eds\.)\b|"
    r"https?://|www\.|[A-Z][A-Za-z'’-]+,\s*[A-Z]\.",
    re.IGNORECASE,
)
_SECTION_WORDS = re.compile(
    r"^(?:(?:\d{1,2}|[IVXLC]+|[A-Z])\s*[\s.:-]\s*)?"
    r"(?:append(?:ix|ices)|supplement(?:ary)?(?:\s+material|\s+information)?|"
    r"acknowledg(?:e?ment)s?|funding|data\s+availability|author\s+contributions|"
    r"competing\s+interests|conflicts?\s+of\s+interest|ethics(?:\s+statement)?|"
    r"conclusions?|discussion|methods?|online\s+methods)\s*[.:]?\s*"
    r"(?:[A-Z0-9][\s\S]{0,90})?$",
    re.IGNORECASE,
)


def _text(paragraph: dict[str, Any]) -> str:
    return str(paragraph.get("translationSource") or paragraph.get("text") or "").strip()


def _is_heading(paragraph: dict[str, Any]) -> bool:
    text = _text(paragraph)
    return bool(text) and len(text) <= 160 and bool(_REFERENCE_HEADING.fullmatch(text))


def _is_entry(text: str) -> bool:
    return bool(_REFERENCE_ENTRY.match(text))


def _entry_runs(paragraphs: list[dict[str, Any]]) -> dict[int, int]:
    """Find bracketed citation sequences when a heading was not extracted."""
    runs: dict[int, int] = {}
    index = 0
    while index < len(paragraphs):
        match = _BRACKET_ENTRY.match(_text(paragraphs[index]))
        if not match:
            index += 1
            continue

        first = index
        count = 0
        while index < len(paragraphs):
            current = _BRACKET_ENTRY.match(_text(paragraphs[index]))
            if not current:
                break
            count += 1
            index += 1

        entries = [_text(paragraphs[item]) for item in range(first, index)]
        supported = sum(bool(_CITATION_SIGNAL.search(entry)) for entry in entries)
        if count >= 3 or count >= 2 and supported:
            runs[first] = index
    return runs


def _is_new_section(text: str) -> bool:
    if not text or len(text) > 160 or _is_entry(text):
        return False
    return bool(_SECTION_WORDS.fullmatch(text))


def mark_references(
    paragraphs: MutableSequence[dict[str, Any]], include: bool = False
) -> MutableSequence[dict[str, Any]]:
    """Mark bibliography paragraphs in a translation paragraph list in place.

    Paragraphs manually regrouped or edited by the user are explicit overrides:
    their translation state and any existing ``isReference`` value are preserved.
    """
    if not isinstance(paragraphs, list):
        raise TypeError("paragraphs must be a list")

    # Make repeated calls reversible for automatically marked references.
    for paragraph in paragraphs:
        if not paragraph.get("manual") and paragraph.get("translationKind") == "reference":
            paragraph["translatable"] = True
            paragraph["translationKind"] = "text"

    heading_indices = {index for index, paragraph in enumerate(paragraphs) if _is_heading(paragraph)}
    entry_runs = _entry_runs(paragraphs)
    active = False
    loose_run_end: int | None = None
    for index, paragraph in enumerate(paragraphs):
        text = _text(paragraph)
        if active and _is_new_section(text):
            active = False
            loose_run_end = None
        if loose_run_end is not None and index >= loose_run_end:
            active = False
            loose_run_end = None

        if index in heading_indices:
            active = True
            loose_run_end = None
        elif not active and index in entry_runs:
            active = True
            loose_run_end = entry_runs[index]

        if paragraph.get("manual"):
            paragraph.setdefault("isReference", False)
            continue

        paragraph["isReference"] = bool(active)
        if active and not include:
            paragraph["translatable"] = False
            paragraph["translationKind"] = "reference"

    return paragraphs
