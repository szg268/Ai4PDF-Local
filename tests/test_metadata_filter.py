from copy import deepcopy

import pytest

from metadata_filter import mark_metadata


PAGES = [{"width": 600, "height": 800}, {"width": 600, "height": 800}]


def row(text, y=100, page=1, **extra):
    return {
        "page": page,
        "text": text,
        "translationSource": text,
        "translationSourceHash": "unchanged",
        "bbox": [40, y, 560, y + 10],
        "translatable": True,
        "translationKind": "text",
        **extra,
    }


@pytest.mark.parametrize("abstract", [
    "Abstract", "ABSTRACT—We present 3 results.", "Abstract: We study 42 cases.",
    "摘要", "摘要：本文研究了42个样本。", "摘要本文研究了42个样本。",
])
def test_front_matter_before_abstract_is_marked(abstract):
    rows = [
        row("A New Approach to 3D Imaging", 100),
        row("with Improved Resolution", 120),
        row("Alice Smith, Bob Jones", 155),
        row("Department of Physics, Example University", 175),
        row(abstract, 240),
        row("We studied 42 samples in 2024.", 270),
    ]
    result = mark_metadata(rows, PAGES)
    assert result is rows
    assert all(r["translationKind"] == "metadata" and not r["translatable"] for r in rows[:4])
    assert all(r["translationKind"] == "text" and r["translatable"] for r in rows[4:])
    assert all(r["translationSourceHash"] == "unchanged" for r in rows)


def test_geometry_not_list_order_controls_front_boundary():
    rows = [
        row("Abstract: Our results are useful.", 250),
        row("Paper Title", 100),
        row("Alice Smith", 150),
        row("Body text with 2024 observations.", 300),
    ]
    mark_metadata(rows, PAGES)
    assert [r["translationKind"] for r in rows] == ["text", "metadata", "metadata", "text"]


def test_no_abstract_does_not_make_first_page_body_metadata():
    rows = [row("A paper about models", 100), row("Introduction", 140),
            row("A body paragraph containing 42 samples.", 160)]
    original = deepcopy(rows)
    mark_metadata(rows, PAGES)
    assert rows == original


def test_front_boundary_without_geometry_and_manual_override():
    rows = [row("Paper title"), row("Alice Smith", manual=True),
            row("Abstract"), row("Body")]
    for item in rows:
        del item["bbox"]
    before = deepcopy(rows[1])
    mark_metadata(rows, PAGES)
    assert rows[0]["translationKind"] == "metadata"
    assert rows[1] == before
    assert rows[2]["translatable"] and rows[3]["translatable"]


def test_author_initials_and_numbered_prose_before_abstract():
    rows = [
        row("A. Smith and B. Jones", 100),
        row("The dataset contains 42 samples.", 120),
        row("2.1 Methods", 140),
        row("Abstract", 200),
    ]
    mark_metadata(rows, PAGES)
    assert rows[0]["translationKind"] == "metadata"
    assert all(r["translationKind"] == "text" for r in rows[1:])


def test_running_margins_and_independent_metadata():
    rows = [
        row("1  Journal of Testing", 20),
        row("2  Journal of Testing", 21, page=2),
        row("IEEE TRANSACTIONS ON TESTING, VOL. 10, NO. 2", 40),
        row("© 2024 Example Society. All rights reserved.", 760),
        row("https://doi.org/10.1234/example.123", 700),
        row("doi: 10.12345/example", 710),
        row("37", 730, page=2),
        row("(38)", 750, page=2),
    ]
    mark_metadata(rows, PAGES)
    assert all(r["translationKind"] == "metadata" and not r["translatable"] for r in rows)


def test_single_margin_and_repeated_body_are_not_running_headers():
    rows = [
        row("A unique sentence in the margin.", 20),
        row("Repeated text", 300),
        row("Repeated text", 300, page=2),
        row("Same page only", 25),
        row("Same page only", 26),
    ]
    original = deepcopy(rows)
    mark_metadata(rows, PAGES)
    assert rows == original


def test_preserves_sections_captions_prose_references_and_other_policy_kinds():
    rows = [
        row("1. Introduction", 100),
        row("Figure 2. Results for 100 samples", 120),
        row("We present 3 results in this study.", 140),
        row("Abstract", 240),
        row("This section discusses doi: 10.1234/example in 2024.", 260),
        row("References", 300, page=2),
        row("[1] Smith. doi: 10.1234/example", 320, page=2),
        row("doi: 10.1234/continuation", 340, page=2),
        row("Appendix", 360, page=2),
        row("(42)", 380, page=2, translationKind="formula", translatable=False),
    ]
    original = deepcopy(rows)
    mark_metadata(rows, PAGES)
    assert rows == original


def test_marking_is_idempotent_and_manual_values_are_untouched():
    rows = [
        row("Paper title", 100),
        row("42", 120, manual=True, translationKind="text"),
        row("Abstract", 200),
        row("doi: 10.1234/example", 500, manual=True, translatable=False,
            translationKind="custom"),
    ]
    manual = [deepcopy(rows[1]), deepcopy(rows[3])]
    mark_metadata(rows, PAGES)
    once = deepcopy(rows)
    mark_metadata(rows, PAGES)
    assert rows == once
    assert [rows[1], rows[3]] == manual


@pytest.mark.parametrize("rows,pages", [(None, []), ([], None), ((), [])])
def test_invalid_container_type_is_explicit(rows, pages):
    with pytest.raises(TypeError):
        mark_metadata(rows, pages)
