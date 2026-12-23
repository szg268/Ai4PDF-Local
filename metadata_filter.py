"""Mark automatically detected paper metadata without changing its source text."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any


_ABSTRACT = re.compile(r"^(?:abstract\b(?:\s|[.:：—–-]|$)|摘\s*要)", re.I)
_TOC_LINE = re.compile(r'(?:[.．·…]\s*){4,}(?:\d{1,5}|[ivxlcdm]{1,8})$', re.I)
_TOC_PART = re.compile(r'^(?:(?:part\s+)?[IVXLCDM]+\s+.{1,160}\s+\d{1,5}|(?:table of )?contents|目录)$',re.I)
_CAPTION = re.compile(r"^(?:fig(?:ure)?s?\.?|tables?|图|表)\s*\d", re.I)
_SECTION = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*(?:[.)]|\s)|[IVXLC]+[.)])\s*\S|"
    r"(?-i:[A-Z][.)]\s+[A-Z][A-Z\s-]{2,}$)|"
    r"(?:introduction|background|related work|methods?|results?|discussion|"
    r"conclusions?|acknowledg(?:e?ment)s?|append(?:ix|ices)|references?|"
    r"bibliography|works cited)\s*[.:]?$)",
    re.I,
)
_REFERENCES = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*|[IVXLC]+)[.)]?\s+)?"
    r"(?:references?|reference list|bibliography|works cited)\s*[.:]?$",
    re.I,
)
_ENTRY = re.compile(r"^\s*(?:\[\s*\d+\s*\]|\d+[.)])\s+\S")
_DOI = re.compile(
    r"^(?:(?:https?://(?:dx\.)?doi\.org/)|(?:doi\s*:\s*))?"
    r"10\.\d{4,9}/\S+\s*$",
    re.I,
)
_COPYRIGHT = re.compile(
    r"^(?:©|\(c\)|copyright\b|all rights reserved\b|"
    r"authorized licensed use limited to\b)", re.I
)
_JOURNAL = re.compile(
    r"^(?:\d+\s+)?(?:IEEE(?:/ACM)?\s+)?"
    r"(?:transactions|journal|proceedings|"
    r"ieee(?:/acm)?\s+[a-z ,&-]+)\b.*\b(?:vol(?:ume)?\.?|no\.?)\s*\d",
    re.I,
)
_NUMBER = re.compile(r"^(?:\d{1,6}[.)]?|[(（\[]\s*\d{1,6}[a-z]?\s*[)）\]])$")
_PUBLISHER = re.compile(
    r"^(?:Digital Object Identi[fﬁ]i?er\b|(?:Manuscript )?Received \d{1,2} [A-Za-z]+ \d{4}|"
    r"Manuscript received\b|The authors? (?:are|is) with\b|.{1,100} (?:is|are) with the (?:Department|School|University|College)\b|"
    r"Permission to make digital or hard copies|ACM Reference Format:|"
    r"\d{4}-\d{3}[\dX].{0,30}(?:©|c⃝)|See https?://www\.ieee\.org/publications/rights/|"
    r".{1,100} (?:is|are) with the .{0,60}(?:Laboratory|Institute|University)\b|"
    r"收稿日期|稿件于|作者单位|数字对象标识符)",re.I)
_PROSE = re.compile(
    r"\b(?:we|this (?:paper|study|work|article)|our (?:study|work|results)|"
    r"the (?:results|authors|study|paper))\s+"
    r"(?:show|shows|present|presents|propose|proposes|"
    r"describe|describes|demonstrate|demonstrates|"
    r"investigate|investigates|report|reports|find|finds|use|uses|is|are)\b",
    re.I,
)
_NUMBERED_PROSE = re.compile(
    r"\b(?:contains?|includes?|consists?|has|have|had|was|were|"
    r"measures?|measured|examines?|examined|collected|analy[sz]ed|"
    r"received|found|increased|decreased|improved|achieved|obtained|"
    r"yields?|produces?|indicates?|shows?|uses?|reports?)\b",
    re.I,
)


def _text(row: dict[str, Any]) -> str:
    return re.sub(r"\s+", " ", str(row.get("translationSource") or row.get("text") or "")).strip()


def _position(row: dict[str, Any], pages: list[dict[str, Any]]) -> tuple[float, float] | None:
    page = row.get("page")
    box = row.get("bbox")
    if not isinstance(page, int) or not 1 <= page <= len(pages):
        return None
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    size = pages[page - 1]
    height = size.get("width" if size.get("rotation") in (90,270) else "height")
    if not isinstance(height, (int, float)) or height <= 0:
        return None
    if not all(isinstance(value, (int, float)) for value in box):
        return None
    return box[1] / height, box[3] / height


def _margin_key(text: str) -> str:
    text = text.casefold()
    text = re.sub(r"^(?:page\s+)?\d+\s*[-–—|:]?\s*", "", text)
    text = re.sub(r"\s*[-–—|:]?\s+(?:page\s+)?\d+$", "", text)
    return text.strip()


def mark_metadata(rows: list[dict[str, Any]], pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mark front matter and identifiable margin metadata in place.

    Front matter is only inferred when a first-page abstract establishes its
    boundary. Repeated margins must occur on different pages.
    """
    if not isinstance(rows, list) or not isinstance(pages, list):
        raise TypeError("rows and pages must be lists")

    texts = [_text(row) for row in rows]
    leaders = [bool(_TOC_LINE.search(text)) for text in texts]
    toc_pages = defaultdict(int)
    for row, leader in zip(rows,leaders):
        if leader:
            toc_pages[row.get('page')] += 1
    positions = [_position(row, pages) for row in rows]
    abstracts = {}
    for i, row in enumerate(rows):
        page = row.get('page')
        if (page == 1 and _ABSTRACT.match(texts[i])) or (page == 2 and texts[i].startswith('摘要')):
            abstracts.setdefault(page, i)

    margins: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, row in enumerate(rows):
        pos = positions[i]
        text = texts[i]
        if not pos or not text or len(text) > 220:
            continue
        side = "top" if pos[1] <= .10 else "bottom" if pos[0] >= .90 else None
        key = _margin_key(text)
        if side and key:
            margins[(side, key)].append(i)

    repeated = set()
    for indices in margins.values():
        for i in indices:
            if any(rows[j].get("page") != rows[i].get("page")
                   and abs(positions[j][0] - positions[i][0]) <= .02
                   for j in indices):
                repeated.add(i)

    in_references = False
    for i, row in enumerate(rows):
        text = texts[i]
        if (not row.get('manual') and row.get('translatable',True)
                and (leaders[i] or (toc_pages[row.get('page')] >= 2 and _TOC_PART.fullmatch(text)))):
            row.update(translatable=False,translationKind='contents')
            continue
        if _REFERENCES.fullmatch(text):
            in_references = True
        elif in_references and _SECTION.match(text) and not _ENTRY.match(text):
            in_references = False

        if (row.get("manual") or row.get("isReference") or in_references
                or not row.get("translatable", True)
                or row.get("translationKind", "text") != "text"
                or not text or _ABSTRACT.match(text) or _CAPTION.match(text)):
            continue

        known = (i in repeated or _NUMBER.fullmatch(text) or _DOI.fullmatch(text)
                 or _COPYRIGHT.match(text) or _JOURNAL.match(text) or _PUBLISHER.match(text))
        abstract = abstracts.get(row.get("page"))
        front = False
        if (abstract is not None and i != abstract and not _SECTION.match(text)
                and not _ENTRY.match(text) and not _PROSE.search(text)
                and not (re.search(r"\d", text) and _NUMBERED_PROSE.search(text))):
            if positions[i] and positions[abstract]:
                front = positions[i][1] <= positions[abstract][0]
            else:
                front = i < abstract
        if front or known:
            row["translatable"] = False
            row["translationKind"] = "metadata"

    return rows
