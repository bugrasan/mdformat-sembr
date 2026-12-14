"""Masking takes linear time (issues #11 and #10).

The masking patterns used to be applied with a plain ``re.sub``. On an
unclosed ``[`` the label scan ran to the end of the line, failed, and the
search restarted at the next ``[``: quadratic time (#11). Inline HTML,
masked since #10, has the same trap: an unclosed comment, processing
instruction, declaration or CDATA section is scanned to the end of the text
from every opener. These tests pin the linear behaviour and compare the
output with a plain, quadratic reference.
"""

from __future__ import annotations

import random
import re
import time

import pytest

from markdown_it.common import html_re

from mdformat_sembr._sembr import _PLACEHOLDER, _mask, insert_breaks

# The masking patterns as they were before issue #11, adapted by issue #10:
# a span may hold a newline, an escaped "[" opens nothing, a label skips
# escaped characters, and a link's target is masked on its own first. They
# define the expected output; the reference _mask below applies them plainly.
_LABEL = r"\[(?:[^\[\]\\!]|!(?!\[)|\\[\s\S])*"
_OLD_PATTERNS = (
    ("LINK", re.compile("!?" + _LABEL + r"\]\x00TARGET\d+\x00")),
    ("REF", re.compile("!?" + _LABEL + r"\]\[[^\]]*\]")),
    ("FOOT", re.compile(r"\[\^[^\]]+\]")),
)
_TARGET = re.compile(r"\([^)]*\)")

# markdown-it-py's inline HTML pattern, unanchored (3.x anchors it with "^").
_HTML = re.compile(
    "(?:"
    + "|".join(
        (
            html_re.open_tag,
            html_re.close_tag,
            html_re.comment,
            html_re.processing,
            html_re.declaration,
            html_re.cdata,
        )
    )
    + ")"
)


def _escaped(text: str, pos: int) -> bool:
    return (len(text[:pos]) - len(text[:pos].rstrip("\\"))) % 2 == 1


def _old_mask(text: str) -> tuple[str, dict[str, str]]:
    """Reference implementation: the plain, quadratic masking.

    One pass left to right; at each position, in this order: a backtick run
    (minus an escaped first backtick) scans forward for the next run of the
    same length; an unescaped "<" tries the HTML pattern; an unescaped "]"
    tries a "(...)" target. Then links, references and footnotes, re.sub.
    """
    store: dict[str, str] = {}

    def token(kind: str, span: str) -> str:
        placeholder = _PLACEHOLDER.format(kind=kind, index=len(store))
        store[placeholder] = span
        return placeholder

    out, last, pos = [], 0, 0
    while pos < len(text):
        char, escaped = text[pos], _escaped(text, pos)
        span = None
        if char == "`":
            end = re.match(r"`+", text[pos:]).end() + pos
            opener = end - pos - escaped
            closer = next(
                (m for m in re.finditer(r"`+", text[end:])
                 if len(m.group(0)) == opener),
                None,
            )
            if opener == 0 or closer is None:
                pos = end
                continue
            span = ("CODE", pos + escaped, end + closer.end())
        elif char == "<" and not escaped:
            m = _HTML.match(text, pos)
            span = m and ("HTML", pos, m.end())
        elif char == "]" and not escaped:
            m = _TARGET.match(text, pos + 1)
            span = m and ("TARGET", pos + 1, m.end())
        if not span:
            pos += 1
            continue
        kind, start, end = span
        out += (text[last:start], token(kind, text[start:end]))
        last = pos = end
    text = "".join(out) + text[last:]

    for kind, pattern in _OLD_PATTERNS:

        def repl(m: re.Match[str], _kind: str = kind) -> str:
            span = m.group(0)
            if not _escaped(m.string, m.start()):
                return token(_kind, span)
            if span.startswith("!"):
                return "!" + token(_kind, span[1:])
            return span

        text = pattern.sub(repl, text)
    return text, store


# Units that made the old patterns quadratic, plus other shapes that leave a
# label, a target or a footnote open.
ADVERSARIAL_UNITS = pytest.mark.parametrize(
    "unit",
    [
        "[", "![", "[^", "[a](", "![a](", "[^a", "[a](b", "[a][", "![[^", "[a]",
        "[a\n", "[a](u \"", "`a\n", "\\[a](", "`", "``a", "\\`a",
        "](", "a](b", "](`", "](<",
        # Inline HTML (issue #10).
        "<a ", "<a b=\"", "<a b='", "</a ", "<!--", "<!---", "<!-- --->",
        "<?", "<![CDATA[", "<!A ", "<!A", "\\<!--",
    ],
)


@ADVERSARIAL_UNITS
def test_unclosed_bracket_runs_stay_fast(unit: str) -> None:
    """40 000 characters of an unclosed unit must not take quadratic time.

    The plain patterns took about 1-12 s here, the current ones milliseconds,
    so the bound leaves a wide margin for slow machines.
    """
    src = "Start of the text. " + unit * (40_000 // len(unit))
    started = time.perf_counter()
    insert_breaks(src, min_chars=1)
    assert time.perf_counter() - started < 1.0


@ADVERSARIAL_UNITS
def test_masking_matches_old_patterns_on_adversarial_runs(unit: str) -> None:
    src = "Start. " + unit * 200 + " [a](b) [c][d] [^e] `f` <g h='i'> end."
    assert _mask(src) == _old_mask(src)


def test_nested_badge_masking() -> None:
    """In ``[![x](a)](b)`` the innermost link wins, as in CommonMark: the
    image is masked, and the outer link's target on its own.
    """
    masked, store = _mask("See [![x](a)](b) here.")
    assert masked == "See [\x00LINK2\x00]\x00TARGET1\x00 here."
    assert store == {
        "\x00TARGET0\x00": "(a)",
        "\x00TARGET1\x00": "(b)",
        "\x00LINK2\x00": "![x]\x00TARGET0\x00",
    }


def test_masking_matches_old_patterns_on_random_input() -> None:
    """Differential check against the old patterns on seeded random input.

    The alphabet holds every character the patterns look at, so random
    strings hit closed, unclosed and nested labels, targets and code spans.
    """
    rng = random.Random(11)
    alphabet = "[]()!^`a \n\\"
    for _ in range(20_000):
        src = "".join(rng.choices(alphabet, k=rng.randint(0, 24)))
        assert _mask(src) == _old_mask(src), repr(src)


def test_html_masking_matches_reference_on_random_input() -> None:
    """The same for inline HTML: the shortcuts that keep it linear (a
    terminator must follow, a comment must close) never change the output.
    """
    rng = random.Random(10)
    alphabet = "<>!?-[]()CDATA a=\"'/\\`\n"
    for _ in range(40_000):
        src = "".join(rng.choices(alphabet, k=rng.randint(0, 40)))
        assert _mask(src) == _old_mask(src), repr(src)
    for src in [
        "<!-- a ---> b -->", "<!-- a --->", "<!---->", "<!-->", "<!--->",
        "<![CDATA[x]]>", "<!DOCTYPE html>", "<?php x ?>", "\\<b>", "\\\\<b>",
        '<a title="x\ny">', "<a\n  b='c'\n>",
    ]:
        assert _mask(src) == _old_mask(src), repr(src)
