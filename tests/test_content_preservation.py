"""The plugin changes line-break whitespace, never content (issue #10, ADR-002).

mdformat's validator folds whitespace before it compares, so it cannot catch
a plugin that rewrites whitespace inside a code span, a link title or an HTML
attribute, or that turns a non-breaking space into a plain one. These tests
compare the plugin's output with vanilla mdformat's instead: apart from where
the soft breaks sit, the two must be identical.
"""

from __future__ import annotations

import re

import mdformat
import pytest
from mdformat._util import is_md_equal

from mdformat_sembr._sembr import _mask, _unmask, insert_breaks

# Linear time on unclosed spans and inline HTML: tests/test_linear_masking.py.


def _sembr(src: str, **opts: object) -> str:
    return mdformat.text(
        src, extensions={"sembr"}, options={"plugin": {"sembr": opts}}
    )


def _check(src: str, **opts: object) -> str:
    """Format ``src`` with the plugin and check it against vanilla mdformat.

    Valid, idempotent, and equal to vanilla once the soft breaks are folded
    to spaces and the line-start escapes dropped. Spans that hold a newline
    keep it in both outputs, so folding every newline is enough here; the
    span tests check them verbatim.
    """
    out = _sembr(src, **opts)
    assert is_md_equal(src, out, extensions={"sembr"})
    assert _sembr(out, **opts) == out, "not idempotent"
    assert _fold(out) == _fold(mdformat.text(src))
    return out


def _fold(text: str) -> str:
    """Fold newlines to spaces and drop escapes a line start may need."""
    return re.sub(r"\\(?=[#>\-*+~=_.)])", "", text.replace("\n", " "))


# Each row is (input, a span vanilla mdformat writes verbatim).
CONTENT_ROWS = pytest.mark.parametrize(
    ("src", "kept"),
    [
        ("Use `printf '%s  %s'` to print both values.\n", "`printf '%s  %s'`"),
        ("Tabs `a\tb` stay in code spans too.\n", "`a\tb`"),
        ("See ![two  spaces](i.png) in the alt text here.\n", "![two  spaces]"),
        (
            'See [a link](https://example.com "two  spaces") for more.\n',
            '"two  spaces"',
        ),
        ("The distance is Ten&nbsp;km from the station.\n", "Ten km"),
        ("Before &nbsp; after the entity here.\n", "Before   after"),
        ("A narrow no-break space between words.\n", "narrow no-break"),
        ("An ideographic　space between words.\n", "ideographic　space"),
        (
            'Click <abbr title="End of one. Next one here">this</abbr> to go on.\n',
            '<abbr title="End of one. Next one here">',
        ),
        (
            'An <span  class="a"   id="b">HTML tag</span> keeps its spaces.\n',
            '<span  class="a"   id="b">',
        ),
        (
            "A comment <!-- two  spaces. Here --> stays as written.\n",
            "<!-- two  spaces. Here -->",
        ),
    ],
    ids=[
        "code-double-space",
        "code-tab",
        "alt-text",
        "link-title",
        "nbsp-between-words",
        "nbsp-between-spaces",
        "narrow-nbsp",
        "ideographic-space",
        "sentence-in-attribute",
        "spaces-between-attributes",
        "html-comment",
    ],
)


@CONTENT_ROWS
def test_content_is_kept_like_vanilla(src: str, kept: str) -> None:
    assert kept in mdformat.text(src)  # the premise: vanilla keeps it
    assert kept in _check(src, min_chars=1)


@CONTENT_ROWS
def test_content_is_kept_with_clause_breaks(src: str, kept: str) -> None:
    assert kept in _check(src, min_chars=1, break_clauses=True, closing_punct=True)


def test_content_rows_still_break_between_sentences() -> None:
    """Protecting a span does not stop the sentences around it breaking."""
    src = (
        "Use `printf '%s  %s'` to print both values. "
        'Then <abbr title="End of one. Next one">hover</abbr> here. Done now.\n'
    )
    out = _check(src)
    assert out == (
        "Use `printf '%s  %s'` to print both values.\n"
        'Then <abbr title="End of one. Next one">hover</abbr> here.\n'
        "Done now.\n"
    )


# ---------------------------------------------------------------------------
# Non-ASCII whitespace is content: never a break point, never collapsed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("space", [" ", " ", "　", " "])
def test_no_break_at_non_ascii_space_after_a_sentence(space: str) -> None:
    src = f"This is the end of it.{space}Next sentence starts here.\n"
    out = _check(src, min_chars=1)
    assert out == src


@pytest.mark.parametrize("space", [" ", " "])
def test_no_break_at_non_ascii_space_after_a_clause(space: str) -> None:
    src = f"A first clause,{space}then a second clause here.\n"
    assert _check(src, min_chars=1, break_clauses=True) == src


def test_non_ascii_space_next_to_a_break_is_kept() -> None:
    """No break next to a U+00A0: it would end or start a line, where
    mdformat strips it on the next run. The ASCII space stays a space.
    """
    src = "The first sentence ends here.  Next sentence starts here.\n"
    assert _check(src, min_chars=1) == src
    assert insert_breaks("End here.  Next one.", min_chars=1) == (
        "End here.  Next one."
    )


def test_ascii_whitespace_between_words_is_still_normalized() -> None:
    assert insert_breaks("One\t two\n  three.  Four", min_chars=1) == (
        "One two three.\nFour"
    )


# ---------------------------------------------------------------------------
# Protected spans that contain a newline
# ---------------------------------------------------------------------------

MULTILINE_SPANS = pytest.mark.parametrize(
    ("src", "kept"),
    [
        (
            'Click <abbr title="End of one.\nNext one here">this</abbr> to go on. '
            "Another sentence follows here.\n",
            'title="End of one.\nNext one here"',
        ),
        (
            'See [a link](https://example.com "title\nsecond line") for more. '
            "Another sentence follows.\n",
            '"title\nsecond line"',
        ),
        (
            "See ![alt\ntext](i.png) for more. Another sentence follows.\n",
            "![alt\ntext](i.png)",
        ),
        (
            "A comment <!-- one.\nTwo --> here. Another sentence follows.\n",
            "<!-- one.\nTwo -->",
        ),
    ],
    ids=[
        "html-attribute",
        "link-title",
        "alt-text",
        "comment",
    ],
)


@MULTILINE_SPANS
def test_newline_inside_a_span_is_kept(src: str, kept: str) -> None:
    assert kept in mdformat.text(src)  # the premise: vanilla keeps it
    out = _check(src, min_chars=1)
    assert kept in out
    assert "\nAnother sentence follows" in out


@MULTILINE_SPANS
def test_newline_inside_a_span_survives_rejoining(src: str, kept: str) -> None:
    """Joined from one sentence per line, the span still keeps its newline."""
    once = _sembr(src, min_chars=1)
    joined = _sembr(once, min_chars=1000)
    assert kept in joined
    assert _sembr(joined, min_chars=1000) == joined


def test_newline_inside_a_span_is_never_moved() -> None:
    """A space inside a span is not turned into a break, nor a newline into one."""
    src = 'A <abbr title="x\ny  z">tag</abbr> here. Next.'
    assert insert_breaks(src, min_chars=1) == src.replace(". ", ".\n")


def test_line_inside_a_span_keeps_its_escape() -> None:
    """A line that starts inside a span stays a line start, escape and all."""
    src = 'Read <abbr title="the notes\n1\\. here">x</abbr> first. Then go on.'
    assert insert_breaks(src, min_chars=1) == src.replace("t. ", "t.\n")


def test_line_inside_a_span_gets_no_new_escape() -> None:
    src = 'A <abbr title="one\n- two">tag</abbr> here. Next.'
    assert insert_breaks(src, min_chars=1) == src.replace(". ", ".\n")


# ---------------------------------------------------------------------------
# A soft break inside a link label is a soft break like any other: joined
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        (
            "See [a\nlink](https://example.com) for more. Another sentence.\n",
            "See [a link](https://example.com) for more.\nAnother sentence.\n",
        ),
        (
            "A label [that ends.\n\\- Here](u) is joined. Another sentence.\n",
            "A label [that ends. - Here](u) is joined.\nAnother sentence.\n",
        ),
        (
            "Read [the notes\n1\\. here](u) first. Then go on.\n",
            "Read [the notes 1. here](u) first.\nThen go on.\n",
        ),
        (
            "Ref [a\nb][r] here. Next one.\n\n[r]: u\n",
            "Ref [a b][r] here.\nNext one.\n\n[r]: u\n",
        ),
        (
            'See [a <b title="x\ny">b\nc</b>](u) here. Next.\n',
            'See [a <b title="x\ny">b c</b>](u) here.\nNext.\n',
        ),
        (
            "See [!important\nnote](u) here. Next.\n",
            "See [!important note](u) here.\nNext.\n",
        ),
    ],
    ids=[
        "plain",
        "escaped-bullet",
        "escaped-ordered",
        "reference",
        "html-inside",
        "bang-in-label",
    ],
)
def test_soft_break_inside_a_link_label_is_joined(src: str, expected: str) -> None:
    assert _check(src, min_chars=1) == expected


def test_hard_break_inside_a_link_label_is_kept() -> None:
    src = "See [a\\\nb](u) here. Next.\n"
    assert _check(src, min_chars=1) == "See [a\\\nb](u) here.\nNext.\n"


# ---------------------------------------------------------------------------
# Masking follows CommonMark closely enough not to change content
# ---------------------------------------------------------------------------


def test_html_inside_a_link_title_does_not_cross_the_link() -> None:
    """mdformat writes "<" raw in a title; a tag must not start there."""
    src = "See [x](u \"End. Next <b c='\") rest. Next ' d> end.\n"
    assert _check(src, min_chars=1) == (
        "See [x](u \"End. Next <b c='\") rest.\nNext ' d> end.\n"
    )


@pytest.mark.parametrize(
    ("src", "kept"),
    [
        (
            "Type `` ` `` to start a span. Then run `ls  -l. Now` here. Next one.\n",
            "`ls  -l. Now`",
        ),
        (
            "A \\` tick, then `code.  Two spaces` here. Next one.\n",
            "`code.  Two spaces`",
        ),
        ("Two ``a ` b`` and `c.  D` here. Next one.\n", "`c.  D`"),
    ],
    ids=["unequal-runs", "escaped-backtick", "inner-backtick"],
)
def test_code_spans_pair_like_commonmark(src: str, kept: str) -> None:
    out = _check(src, min_chars=1)
    assert kept in out
    assert "\nNext one." in out


def test_escaped_bracket_does_not_freeze_wraps() -> None:
    src = (
        "Use [ to open a bracket.\nMore text here. Yet more\n"
        "text. See [docs](u). Next one.\n"
    )
    assert _check(src, min_chars=1) == (
        "Use \\[ to open a bracket.\nMore text here.\nYet more text.\n"
        "See [docs](u).\nNext one.\n"
    )


def test_link_after_a_literal_backslash_is_masked() -> None:
    """``\\\\[`` is a literal backslash and a real link: its title is kept."""
    src = 'See \\\\[a](u "t  x") here. Next one.\n'
    assert '"t  x"' in _check(src, min_chars=1)


# ---------------------------------------------------------------------------
# Inline HTML is text: never a reason to break, and never broken inside
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        'Hover <abbr title="End of one. Next one here">this</abbr> word.\n',
        "Hover <abbr title='End of one! Next one here'>this</abbr> word.\n",
        "Hover <img alt=\"First. Second\" src=x> here.\n",
        "Before <?php echo 'One. Two'; ?> after.\n",
        "Before <!-- One. Two --> after.\n",
    ],
    ids=["double-quoted", "single-quoted", "void-tag", "processing", "comment"],
)
def test_no_break_inside_inline_html(src: str) -> None:
    assert _check(src, min_chars=1) == mdformat.text(src)


def test_no_break_before_inline_html() -> None:
    """A tag after a sentence end is not a sentence start (as before #10)."""
    src = "The first sentence ends here. <b>Bold</b> text continues here.\n"
    assert _check(src, min_chars=1) == src


def test_escaped_tag_is_text() -> None:
    """``\\<`` is a literal "<"; what follows it is prose, broken as usual."""
    assert insert_breaks(r"See \<b title='One. Two'> here.", min_chars=1) == (
        "See \\<b title='One.\nTwo'> here."
    )


def test_html_counts_its_full_length_for_min_chars() -> None:
    """As before #10, a tag counts with its full length, not as a placeholder."""
    src = '<span class="long-class-name">x</span> ends here. Next sentence here.'
    assert insert_breaks(src, min_chars=40) == (
        '<span class="long-class-name">x</span> ends here.\nNext sentence here.'
    )


def test_html_inside_a_link_label_is_one_span() -> None:
    src = 'See [a <b title="x. Y">b</b>](u). Next.'
    masked, store = _mask(src)
    assert re.fullmatch(r"See \x00LINK\d+\x00\. Next\.", masked)
    assert _unmask(masked, store) == src


# ---------------------------------------------------------------------------
# Spans bind left to right, as in CommonMark; link targets are always masked
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        'Hover <abbr title="One. Two `x">this</abbr> and a \\` tick. Next one.\n',
        'A <abbr title="[x\ny. Z">t</abbr> and](u) more. Next one.\n',
        'See [a [b] c](u "T. U") end. Next one.\n',
        'See [a \\] b](u "T. U") end. Next one.\n',
        'See [a <b c="]">x</b>](u "T. U") end. Next one.\n',
        'Badge [![a](i "X. Y")](u "T. U") end. Next one.\n',
        "Badge [![a\nb](i)](u) end. Next one.\n",
        "Code `a <b c='` then <i title=\"x. Y\">i</i> here. Next one.\n",
        "Open [ bracket ![a\nb](i.png) here. Next one.\n",
        "Use [ to open ![a\nb](i.png) and](u) here. Next one.\n",
    ],
    ids=[
        "backtick-in-attribute",
        "bracket-in-attribute",
        "nested-brackets-in-label",
        "escaped-bracket-in-label",
        "bracket-in-tag-in-label",
        "badge-title",
        "badge-alt-newline",
        "tag-in-code-span",
        "image-after-open-bracket",
        "image-in-link-label",
    ],
)
def test_only_the_sentence_break_is_added(src: str) -> None:
    """Every span is kept as vanilla writes it; only " Next" moves."""
    expected = mdformat.text(src).replace(" Next one.", "\nNext one.")
    assert _check(src, min_chars=1) == expected


def test_min_chars_does_not_depend_on_how_many_spans_came_before() -> None:
    """A masked span counts the same whatever its placeholder's number."""
    tail = "Unix, [macOS](u), and Windows here."
    for before in ("", "See [a](u) and [b](u) and [c](u) and [d](u) and [e](u). "):
        out = insert_breaks(before + tail, break_clauses=True)
        assert out.endswith("\nUnix, [macOS](u), and Windows here.") or (
            out == tail
        )
