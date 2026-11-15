"""Moving a line break must not change the document or the next run.

mdformat escapes some syntax per line -- block syntax at the start of a
paragraph line (``1\\.``, ``\\-``, ``\\#``, ``\\>``, ...) and square brackets
that do not close on the same line -- but it does so before this plugin runs,
for the line breaks the paragraph had then. These tests pin how the plugin
handles the lines it creates (issues #7 and #8) and the lines it joins
(issue #9): every result must render like the input and be a fixed point after
one run.
"""

from __future__ import annotations

from typing import Any

import mdformat
import pytest
from mdformat._util import is_md_equal

from mdformat_sembr import insert_breaks


def _fmt(src: str, **opts: Any) -> str:
    return mdformat.text(src, extensions={"sembr"}, options={"plugin": {"sembr": opts}})


def _assert_safe(src: str, **opts: Any) -> str:
    """Formatting keeps the document's structure and reaches a fixed point."""
    out = _fmt(src, **opts)
    options = {"plugin": {"sembr": opts}}
    assert is_md_equal(src, out, options=options, extensions={"sembr"}), out
    assert _fmt(out, **opts) == out, out
    return out


# --- issue #7: a sentence break before "1." or "1)" --------------------------


@pytest.mark.parametrize("marker", ["1.", "1)"])
def test_sentence_break_before_an_ordered_list_marker_is_escaped(marker: str) -> None:
    out = _assert_safe(f"Consider the following. {marker} First item here in the list.\n")
    escaped = f"{marker[0]}\\{marker[1]}"
    assert out == f"Consider the following.\n{escaped} First item here in the list.\n"


def test_break_before_a_year_reaches_a_fixed_point_in_one_run() -> None:
    # "2026." cannot interrupt a paragraph, but mdformat escapes it at the start
    # of a line, so without the escape the second run would add it.
    out = _assert_safe("The treaty was signed in the spring. 2026. A year that mattered a lot.\n")
    assert out == "The treaty was signed in the spring.\n2026\\. A year that mattered a lot.\n"


def test_insert_breaks_escapes_the_lines_it_creates() -> None:
    assert insert_breaks("Consider the following. 1. First item here in the list.") == (
        "Consider the following.\n1\\. First item here in the list."
    )


# --- issue #8: a clause break before block syntax ----------------------------


@pytest.mark.parametrize(
    "fragment",
    [
        "- a dash",
        "* a star",
        "+ a plus",
        "> a quote",
        "# a hash",
        "1. a number",
        "1) a number",
        "~~~ tildes",
        "<div>a block tag</div>",
        "<!-- a comment -->",
        "\\- an escaped dash",
    ],
)
def test_clause_break_before_block_syntax_keeps_the_paragraph(fragment: str) -> None:
    out = _assert_safe(
        f"A clause long enough here, {fragment} starts this fragment.\n", break_clauses=True
    )
    assert out.startswith("A clause long enough here,\n"), out


@pytest.mark.parametrize("rule", ["---", "***", "___", "===", "- - -"])
def test_clause_break_before_a_rule_or_underline_keeps_the_paragraph(rule: str) -> None:
    out = _assert_safe(f"A clause long enough here, {rule}\n", break_clauses=True)
    assert out.startswith("A clause long enough here,\n"), out


# --- issue #9: a joined line strands mdformat's escape ------------------------


def test_joining_an_escaped_continuation_line_is_idempotent() -> None:
    out = _assert_safe("A first line of prose here.\n    - looks like a bullet.\n")
    assert out == "A first line of prose here. - looks like a bullet.\n"


@pytest.mark.parametrize(
    "continuation",
    [
        "\\- dash and more words.",
        "\\+ plus and more words.",
        "\\* star and more words.",
        "\\> quote and more words.",
        "\\# hash and more words.",
        "2026\\. year and more words.",
        "1\\) paren and more words.",
        "\\~~~ tildes and more words.",
        "\\---",
        "\\===",
        "\\- - -",
    ],
)
def test_escaped_continuation_line_reaches_a_fixed_point(continuation: str) -> None:
    _assert_safe(f"Some words on the first line here\n{continuation}\n")


# --- lines that stay line starts keep mdformat's escape -----------------------


def test_escaped_first_line_keeps_its_escape() -> None:
    out = _assert_safe("\\- not a list item. Second sentence here.\n")
    assert out.startswith("\\- not a list item.\n"), out


def test_escaped_line_after_a_hard_break_keeps_its_escape() -> None:
    out = _assert_safe("First line here.\\\n\\- not a list item. Second sentence here.\n")
    assert "\\\n\\- not a list item.\n" in out, out


@pytest.mark.parametrize(
    "src",
    [
        "\\~~~ not a fence. Second sentence here.\n",
        "First line here.\\\n\\~~~ not a fence here.\n",
    ],
    ids=["first-line", "after-hard-break"],
)
def test_tilde_fence_is_escaped_at_every_line_start(src: str) -> None:
    # mdformat itself drops this escape (vanilla mdformat output is invalid).
    _assert_safe(src)


# --- square brackets: mdformat escapes a pair that is split across lines ------


@pytest.mark.parametrize(
    "src",
    [
        "Released in the years [2016, 2022] as planned before.\n",
        "Hash names like ['SHA-256', 'crc32'] are accepted here.\n",
        "The note [First sentence inside. Second one inside.] ends it.\n",
    ],
)
def test_a_bracket_pair_is_never_split(src: str) -> None:
    out = _assert_safe(src, min_chars=1, break_clauses=True)
    for line in out.splitlines():
        assert line.count("[") == line.count("]"), out


# --- a line that starts with "|" is prose, not a table -------------------------


def test_a_pipe_at_a_line_start_does_not_switch_the_plugin_off() -> None:
    # The clause break puts "| ..." at a line start. On the next run the table
    # guard used to skip the whole paragraph, so the tilde escape on the later
    # line was lost and "~~~" opened a code block.
    src = "First clause of this paragraph; | a pipe starts this part, ~~~ then tildes here.\n"
    out = _assert_safe(src, min_chars=1, break_clauses=True)
    assert "\n| a pipe" in out and "\n\\~~~ then" in out, out


def test_a_real_table_is_still_left_alone() -> None:
    table = "| A | B |\n| :-- | --: |\n| one. Two. | three |\n"
    assert _fmt(table, min_chars=1) == table
