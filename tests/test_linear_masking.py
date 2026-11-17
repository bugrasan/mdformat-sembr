"""Masking links, references and footnotes takes linear time (issue #11).

The masking patterns used to be applied with a plain ``re.sub``. On an
unclosed ``[`` the label scan ran to the end of the line, failed, and the
search restarted at the next ``[``: quadratic time. These tests pin the
linear behaviour and check that the output did not change.
"""

from __future__ import annotations

import random
import re
import time

import pytest

from mdformat_sembr._sembr import _PLACEHOLDER, _mask, insert_breaks

# The masking patterns as they were before issue #11. They define the
# expected output; the reference _mask below applies them the old way.
_OLD_PATTERNS = (
    ("CODE", re.compile(r"`+[^`\n]*`+")),
    ("LINK", re.compile(r"!?\[[^\]\n]*\]\([^)\n]*\)")),
    ("REF", re.compile(r"!?\[[^\]\n]*\]\[[^\]\n]*\]")),
    ("FOOT", re.compile(r"\[\^[^\]\n]+\]")),
)


def _old_mask(text: str) -> tuple[str, dict[str, str]]:
    """Reference implementation: the quadratic _mask before issue #11."""
    store: dict[str, str] = {}
    counter = 0
    for kind, pattern in _OLD_PATTERNS:

        def repl(m: re.Match[str], _kind: str = kind) -> str:
            nonlocal counter
            token = _PLACEHOLDER.format(kind=_kind, index=counter)
            store[token] = m.group(0)
            counter += 1
            return token

        text = pattern.sub(repl, text)
    return text, store


# Units that made the old patterns quadratic, plus other shapes that leave a
# label, a target or a footnote open.
ADVERSARIAL_UNITS = pytest.mark.parametrize(
    "unit",
    ["[", "![", "[^", "[a](", "![a](", "[^a", "[a](b", "[a][", "![[^", "[a]"],
)


@ADVERSARIAL_UNITS
def test_unclosed_bracket_runs_stay_fast(unit: str) -> None:
    """40 000 characters of an unclosed unit must not take quadratic time.

    The old patterns took about 1-12 s here, the current ones milliseconds,
    so the bound leaves a wide margin for slow machines.
    """
    src = "Start of the text. " + unit * (40_000 // len(unit))
    started = time.perf_counter()
    insert_breaks(src, min_chars=1)
    assert time.perf_counter() - started < 1.0


@ADVERSARIAL_UNITS
def test_masking_matches_old_patterns_on_adversarial_runs(unit: str) -> None:
    src = "Start. " + unit * 200 + " [a](b) [c][d] [^e] `f` end."
    assert _mask(src) == _old_mask(src)


def test_nested_badge_masking_is_unchanged() -> None:
    """``[![x](a)](b)`` masks ``[![x](a)`` and leaves ``](b)``, as before."""
    masked, store = _mask("See [![x](a)](b) here.")
    assert masked == "See \x00LINK0\x00](b) here."
    assert store == {"\x00LINK0\x00": "[![x](a)"}


def test_masking_matches_old_patterns_on_random_input() -> None:
    """Differential check against the old patterns on seeded random input.

    The alphabet holds every character the patterns look at, so random
    strings hit closed, unclosed and nested labels, targets and code spans.
    """
    rng = random.Random(11)
    alphabet = "[]()!^`a \n"
    for _ in range(20_000):
        src = "".join(rng.choices(alphabet, k=rng.randint(0, 24)))
        assert _mask(src) == _old_mask(src), repr(src)
