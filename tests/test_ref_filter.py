from copy import deepcopy

import pytest

from ref_filter import mark_references


def paragraph(identifier, text, page=1, **extra):
    return {
        "id": identifier,
        "page": page,
        "text": text,
        "translationSource": text,
        "translationSourceHash": identifier,
        "translatable": True,
        "translationKind": "text",
        **extra,
    }


def test_marks_heading_entries_and_continuations_then_resumes_at_appendix():
    paragraphs = [
        paragraph("body", "Our references to prior work do not affect this result [12]."),
        paragraph("heading", "References", page=5),
        paragraph("ref-1", "[1] Smith, J. A method for testing systems. 2024.", page=5),
        paragraph("ref-1-tail", "Proceedings of the Testing Conference, pp. 1-8.", page=5),
        paragraph("ref-2", "[2] Doe, A. and Roe, B. Another method. 2023.", page=6),
        paragraph("appendix", "Appendix A: Additional Results", page=7),
        paragraph("appendix-body", "These additional results are part of the main prose.", page=7),
    ]

    result = mark_references(paragraphs)

    assert result is paragraphs
    assert [p["isReference"] for p in paragraphs] == [
        False, True, True, True, True, False, False
    ]
    for item in paragraphs[1:5]:
        assert item["translatable"] is False
        assert item["translationKind"] == "reference"
    assert paragraphs[0]["translatable"] is True
    assert paragraphs[-1]["translatable"] is True


@pytest.mark.parametrize("heading", ["7. REFERENCES", "Bibliography", "Works Cited"])
def test_accepts_common_reference_headings(heading):
    paragraphs = [
        paragraph("body", "A sufficiently long body paragraph."),
        paragraph("heading", heading),
        paragraph("entry", "1. Smith, A. Citation text from 2022."),
        paragraph("entry-two", "2. Jones, B. More citation text from 2021."),
    ]

    mark_references(paragraphs)

    assert all(p["isReference"] for p in paragraphs[1:])


def test_detects_contiguous_bracketed_entries_without_heading():
    paragraphs = [
        paragraph("body", "The proposed method improves accuracy."),
        paragraph("ref-1", "[1] Smith, J. A study. 2020."),
        paragraph("ref-2", "[2] Jones, K. A second study. 2021."),
    ]

    mark_references(paragraphs)

    assert [p["isReference"] for p in paragraphs] == [False, True, True]


def test_body_numbered_lists_and_inline_reference_mentions_are_not_references():
    paragraphs = [
        paragraph("intro", "See the references in Section 5 and [12] for details."),
        paragraph("item-1", "1. Train the first model."),
        paragraph("item-2", "2. Evaluate it on the validation set."),
        paragraph("references-body", "References to prior work are discussed throughout this paper."),
    ]

    original = deepcopy(paragraphs)
    mark_references(paragraphs)

    assert not any(p["isReference"] for p in paragraphs)
    assert [p["translatable"] for p in paragraphs] == [
        p["translatable"] for p in original
    ]


def test_include_keeps_references_marked_but_translatable():
    paragraphs = [
        paragraph("heading", "References"),
        paragraph("ref", "[1] Smith, J. A study. 2020."),
    ]

    mark_references(paragraphs, include=True)

    assert all(p["isReference"] for p in paragraphs)
    assert all(p["translatable"] for p in paragraphs)
    assert all(p["translationKind"] == "text" for p in paragraphs)


def test_include_can_restore_automatically_marked_references():
    paragraphs = [
        paragraph("heading", "References"),
        paragraph("ref", "[1] Smith, J. A study. 2020."),
    ]
    mark_references(paragraphs)

    mark_references(paragraphs, include=True)

    assert all(p["isReference"] for p in paragraphs)
    assert all(p["translatable"] for p in paragraphs)
    assert all(p["translationKind"] == "text" for p in paragraphs)


def test_manual_paragraphs_are_explicit_overrides():
    paragraphs = [
        paragraph("heading", "References"),
        paragraph(
            "manual",
            "[1] Keep this manually edited entry.",
            manual=True,
            isReference=True,
            translatable=True,
            translationKind="text",
        ),
        paragraph("automatic", "[2] Smith, J. A study. 2020."),
    ]

    mark_references(paragraphs)

    assert paragraphs[1]["isReference"] is True
    assert paragraphs[1]["translatable"] is True
    assert paragraphs[1]["translationKind"] == "text"
    assert paragraphs[2]["isReference"] is True
    assert paragraphs[2]["translatable"] is False
