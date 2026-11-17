"""Deterministic Semantic Line Break (sembr.org) insertion.

This module holds the pure, rule-based break logic. It is intentionally free of
any mdformat imports so it can be unit-tested in isolation and reused by the
plugin's paragraph postprocessor. The one import from markdown-it-py (the parser
mdformat is built on, so always installed with it) is its list of HTML-block
start conditions, so that line starts are escaped exactly as mdformat does.

The sentence-boundary regex, abbreviation list, inline-code masking and
abbreviation guard are ported from the project's original
``.github/hooks/markdown-format/markdown-format.py`` script.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable, Mapping

from markdown_it.rules_block.html_block import HTML_SEQUENCES

__all__ = [
    "DEFAULT_MIN_CHARS",
    "DEFAULT_CLAUSE_CHARS",
    "DEFAULT_ABBREVIATIONS",
    "insert_breaks",
]

# ---------------------------------------------------------------------------
# Defaults (ported from the original markdown-format.py hook script)
# ---------------------------------------------------------------------------

#: Minimum length of the segment preceding a break. Prevents splitting short
#: enumerations and fragments.
DEFAULT_MIN_CHARS = 15

#: Clause punctuation used by Iteration 2 (only when ``break_clauses`` is on).
DEFAULT_CLAUSE_CHARS = ",;:\u2014"  # comma, semicolon, colon, em dash

#: Common abbreviations whose trailing dot must NOT end a sentence.
DEFAULT_ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "e.g", "i.e", "etc", "vs", "cf", "viz", "al", "approx", "incl", "excl",
        "eg", "ie",  # undotted e.g./i.e., common in technical prose
        "Mr", "Mrs", "Ms", "Dr", "Prof", "Sr", "Jr", "St",
        "Inc", "Ltd", "Co", "Corp", "U.S", "U.K", "U.N", "E.U",
        "Fig", "fig", "no", "No", "vol", "Vol", "ch", "Ch",
        "p", "pp", "para", "sec", "Sect",
    }
)

# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

# Sentence-terminator (. ! ?) — including "?!"/"!?" runs — followed by
# whitespace and then something. The negative lookbehind avoids breaking
# inside an ellipsis ("..."). Whether what follows actually starts a sentence
# is decided by `_starts_sentence`, not by the regex: the text has been masked
# by then, so a sentence opening with a link or a code span begins with a
# placeholder, and a capital letter outside ASCII is a capital too.
#
# Emphasis and strikethrough closers (`*`, `_`, `~`) may sit between the
# terminator and the whitespace: "**A bold lead-in.** The rest." ends a
# sentence at the `**`, and there is no punctuation style in which it does
# not. They are consumed by the match and kept on the preceding line.
_SENTENCE_BOUNDARY = re.compile(r'(?<=[.!?])(?<!\.\.\.)[*_~]*\s+(?=\S)')

# Extended variant that also consumes closing quotes and brackets immediately
# after the terminator (American-English punctuation style, e.g. `"goodbye."`
# or `[sic.]`), in any combination with the emphasis closers above. Only used
# when ``closing_punct=True``.
_SENTENCE_BOUNDARY_CLOSING = re.compile(
    r'(?<=[.!?])(?<!\.\.\.)["\')\]*_~\u2019\u201d\u00bb]*\s+(?=\S)'
)

# Markup that may sit between the whitespace and the first letter of the next
# sentence: an opening quote, bracket, emphasis or code marker.
_OPENERS = "\"'([`*_\u201c\u2018\u00ab"

# A hard line break as mdformat renders it: a backslash, then the newline.
# (The two-trailing-spaces form has already been normalised to this by the
# time a paragraph postprocessor runs.)
#
# Backslashes before a newline pair up into literal backslashes, so the whole
# run has to be counted rather than only its last character inspected: an odd
# run ends in a hard break, an even one is literal backslashes followed by a
# soft break. (In a run of three, the backslash before the last one is itself
# half of an escaped pair.) The counting happens in _split_on_hard_breaks.
#
# Why ``(?<!\\)\\+\n`` rather than the simpler-looking ``\\+\n``: both find
# exactly the same runs, but Python's ``re`` backtracks. On n backslashes that
# are NOT followed by a newline, ``\\+\n`` is retried from every position inside
# the run, and each attempt backtracks through every shorter run before it
# fails: about n*n/2 steps (40 000 backslashes take ~1 s, a crafted 1 MB file
# several minutes). The negative lookbehind lets a match start only at the
# first backslash of a run, so each run is scanned once: linear time. No match
# is lost, because a match of ``\\+\n`` always starts at the beginning of a run
# anyway: if any tail of the run reaches the newline, the whole run does.
# (The possessive ``\\++\n`` would read better, but it needs Python 3.11 and
# this package supports 3.10.)
_BACKSLASH_RUN_RE = re.compile(r"(?<!\\)\\+\n")
_HARD_BREAK = "\\\n"

# Placeholder markers use NUL bytes which never occur in Markdown source text.
_PLACEHOLDER = "\x00{kind}{index}\x00"
_PLACEHOLDER_RE = re.compile(r"\x00([A-Z]+)(\d+)\x00")

# Protected inline constructs. Order matters: images/links before bare code so
# a link label containing backticks is masked as one unit.
# Everything after the opener is optional, so an unclosed "[" consumes the
# stretch it scanned instead of rescanning it from the next "[" (quadratic,
# issue #11); _mask masks a span only if "close" matched. Same output as the
# plain patterns (`!?\[[^\]\n]*\]\(…\)` etc.); proof in ADR-005.
_PROTECTED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Inline code spans: one or more backticks, no embedded newline.
    ("CODE", re.compile(r"`+[^`\n]*(?P<close>`+)")),
    # Images and links: optional leading '!', label in [...], target in (...).
    ("LINK", re.compile(r"!?\[[^\]\n]*(?:\](?:\([^)\n]*(?P<close>\))?)?)?")),
    # Reference-style links / footnote references: [text][id] or [^id].
    ("REF", re.compile(r"!?\[[^\]\n]*(?:\](?:\[[^\]\n]*(?P<close>\])?)?)?")),
    ("FOOT", re.compile(r"\[\^(?:[^\]\n]+(?P<close>\])?)?")),
)

# Plain square brackets left in the masked text, e.g. "[2016, 2022]" (links,
# references and footnotes are placeholders by then). mdformat leaves such a
# pair unescaped only while both brackets share a line; a break between them
# makes it escape both on the next run. So no break is placed inside one --
# the pair is not masked, because a sentence may still end at it ("[sic.]").
# The class excludes "[", so unclosed brackets cost linear time, not quadratic.
_RE_PLAIN_BRACKETS = re.compile(r"(?<!\\)\[[^\[\]\n\x00]*(?<!\\)\]")


# ---------------------------------------------------------------------------
# Masking of protected regions
# ---------------------------------------------------------------------------

def _mask(text: str) -> tuple[str, dict[str, str]]:
    """Replace protected inline spans with opaque NUL-delimited tokens.

    Returns the masked text and a mapping of token -> original span, so the
    break regex can never match inside code, links, images or footnote refs.
    """
    store: dict[str, str] = {}
    counter = 0

    for kind, pattern in _PROTECTED_PATTERNS:

        def repl(m: re.Match[str], _kind: str = kind) -> str:
            nonlocal counter
            # An unclosed span: give the scanned text back unchanged.
            if m.group("close") is None:
                return m.group(0)
            token = _PLACEHOLDER.format(kind=_kind, index=counter)
            store[token] = m.group(0)
            counter += 1
            return token

        text = pattern.sub(repl, text)

    return text, store


def _unmask(text: str, store: dict[str, str]) -> str:
    """Reverse :func:`_mask`, restoring original spans from placeholder tokens."""
    if not store:
        return text

    def repl(m: re.Match[str]) -> str:
        return store.get(m.group(0), m.group(0))

    # Repeat until stable in case a restored span contained another token
    # (protected spans never nest in practice, but this keeps it robust).
    prev = None
    while prev != text:
        prev = text
        text = _PLACEHOLDER_RE.sub(repl, text)
    return text


# ---------------------------------------------------------------------------
# Abbreviation guard
# ---------------------------------------------------------------------------

def _is_abbreviation_before(text: str, idx: int, abbreviations: frozenset[str]) -> bool:
    """Return True if the period just before ``idx`` belongs to an abbreviation."""
    j = idx - 1
    if j < 0 or text[j] != ".":
        return False
    start = j
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "."):
        start -= 1
    token = text[start:j]  # word chars before the trailing dot
    return token in abbreviations


# ---------------------------------------------------------------------------
# Core break logic
# ---------------------------------------------------------------------------

def _split_on_hard_breaks(text: str) -> list[str]:
    """Split ``text`` into runs separated by hard breaks."""
    segments: list[str] = []
    start = 0
    for match in _BACKSLASH_RUN_RE.finditer(text):
        if (len(match.group(0)) - 1) % 2 == 0:
            continue  # even run: literal backslashes and a soft break
        # End the segment before the backslash that forms the hard break.
        segments.append(text[start : match.end() - 2])
        start = match.end()
    segments.append(text[start:])
    return segments


def _collapse_whitespace(text: str) -> str:
    """Collapse all runs of whitespace (including newlines) to single spaces.

    Collapse-then-rebreak is what makes the transform deterministic and
    idempotent regardless of any existing soft breaks in the input.
    """
    return re.sub(r"\s+", " ", text).strip()


def _starts_sentence(masked: str, i: int, store: Mapping[str, str]) -> bool:
    """True if ``masked[i:]`` reads as the start of a new sentence.

    That is an uppercase letter or a digit, optionally behind opening markup.
    A masked construct is judged by what it stands for: a code span routinely
    opens a sentence in technical prose, a link or image by the first letter
    of its label, and a footnote reference never does.
    """
    n = len(masked)
    while i < n and masked[i] in _OPENERS:
        i += 1
    if i >= n:
        return False
    if masked[i] == "\x00":
        m = _PLACEHOLDER_RE.match(masked, i)
        if m is None:
            return False
        kind, original = m.group(1), store.get(m.group(0), "")
        if kind == "CODE":
            return True
        if kind == "FOOT":
            return False
        # LINK / REF: strip the image bang and the opening bracket, then look
        # at the label the same way as plain text.
        return _starts_sentence(original.lstrip("!")[1:], 0, {})
    return masked[i].isupper() or masked[i].isdigit()


def _split_points(
    masked: str,
    abbreviations: frozenset[str],
    closing_punct: bool = False,
    store: Mapping[str, str] | None = None,
) -> list[int]:
    """Return sorted cut indices for sentence boundaries in ``masked`` text.

    Each index is the position of the whitespace run following a sentence
    terminator and any emphasis closers.  When ``closing_punct`` is True the
    extended regex is used, which also matches closing quotes and brackets
    before the whitespace (American-English punctuation style); closing
    characters of either kind stay on the preceding line.
    ``store`` is the placeholder mapping from :func:`_mask`, consulted when the
    text after the boundary is a masked construct.
    """
    pattern = _SENTENCE_BOUNDARY_CLOSING if closing_punct else _SENTENCE_BOUNDARY
    points: list[int] = []
    for m in pattern.finditer(masked):
        if _is_abbreviation_before(masked, m.start(), abbreviations):
            continue
        if not _starts_sentence(masked, m.end(), store or {}):
            continue
        # Advance past any closing characters the match consumed so the cut
        # lands on the first whitespace character and they stay on the
        # preceding line.
        prefix = m.group(0)
        ws_offset = 0
        while ws_offset < len(prefix) and not prefix[ws_offset].isspace():
            ws_offset += 1
        points.append(m.start() + ws_offset)
    return points


def _outside_plain_brackets(masked: str, points: list[int]) -> list[int]:
    """Drop cut points that fall inside a plain ``[...]`` pair."""
    spans = [m.span() for m in _RE_PLAIN_BRACKETS.finditer(masked)]
    if not spans:
        return points
    starts = [start for start, _ in spans]
    kept = []
    for point in points:
        k = bisect.bisect_right(starts, point) - 1
        if k >= 0 and spans[k][0] < point < spans[k][1]:
            continue
        kept.append(point)
    return kept


def _clause_split_points(masked: str, clause_chars: str) -> list[int]:
    """Return cut indices after independent-clause punctuation."""
    if not clause_chars:
        return []
    escaped = re.escape(clause_chars)
    # Clause punctuation followed by whitespace and a non-space continuation.
    pattern = re.compile(rf"(?<=[{escaped}])\s+(?=\S)")
    return [m.start() for m in pattern.finditer(masked)]


def _apply_breaks(masked: str, cut_points: Iterable[int], min_chars: int) -> str:
    """Insert newlines at ``cut_points`` subject to the ``min_chars`` threshold.

    The threshold is measured against the current line segment: a break is only
    inserted if the text since the previous break is at least ``min_chars`` long.
    """
    unique_points = sorted(set(cut_points))
    if not unique_points:
        return masked

    out: list[str] = []
    last = 0
    line_start = 0
    for point in unique_points:
        segment_len = len(masked[line_start:point].strip())
        if segment_len < min_chars:
            continue
        out.append(masked[last:point].rstrip())
        out.append("\n")
        # Skip the whitespace run that followed the boundary.
        next_start = point
        while next_start < len(masked) and masked[next_start].isspace():
            next_start += 1
        last = next_start
        line_start = next_start
    out.append(masked[last:])
    return "".join(out)


def insert_breaks(
    text: str,
    *,
    min_chars: int = DEFAULT_MIN_CHARS,
    abbreviations: Iterable[str] | None = None,
    break_clauses: bool = False,
    clause_chars: str = DEFAULT_CLAUSE_CHARS,
    closing_punct: bool = False,
) -> str:
    """Insert SemBr soft breaks into a single rendered paragraph string.

    Sentence boundaries (``.``/``!``/``?``) always break (Iteration 1). When
    ``break_clauses`` is true, clause punctuation in ``clause_chars`` also breaks
    (Iteration 2). Protected inline regions (code, links, images, footnote refs)
    and abbreviations are never split.

    Only bare ``\\n`` soft breaks are emitted — never hard breaks. Rendered HTML
    output is therefore unchanged. The transform is deterministic and idempotent.

    A hard break already in the paragraph (``\\`` before a newline) renders to
    ``<br>``, so it is kept exactly where it is: the text on either side of it
    is broken independently and the hard break itself is never collapsed.
    Whitespace touching a hard break is kept verbatim too (see below).
    """
    abbrev = (
        DEFAULT_ABBREVIATIONS
        if abbreviations is None
        else frozenset(abbreviations)
    )

    segments = _split_on_hard_breaks(text)
    last = len(segments) - 1
    out: list[str] = []
    for i, segment in enumerate(segments):
        # Whitespace touching a hard break is part of what the paragraph
        # renders to, so it is set aside before the run is collapsed and put
        # back afterwards: a space before the backslash renders as "x <br>"
        # (mdformat's validator rejects "x<br>" as different HTML), a
        # non-breaking space is content, and mdformat indents a line that
        # starts with HTML after a hard break so that it cannot open an HTML
        # block. Only the whitespace inside a run is collapsed and re-broken.
        lead = trail = ""
        if i > 0:
            body = segment.lstrip()
            lead, segment = segment[: len(segment) - len(body)], body
        if i < last:
            body = segment.rstrip()
            trail, segment = segment[len(body) :], body
        broken = _insert_breaks_between_hard_breaks(
            segment,
            min_chars=min_chars,
            abbreviations=abbrev,
            break_clauses=break_clauses,
            clause_chars=clause_chars,
            closing_punct=closing_punct,
        )
        out.append(lead + broken + trail)
    return _HARD_BREAK.join(out)


def _insert_breaks_between_hard_breaks(
    text: str,
    *,
    min_chars: int,
    abbreviations: frozenset[str],
    break_clauses: bool,
    clause_chars: str,
    closing_punct: bool,
) -> str:
    """:func:`insert_breaks` for one run of text containing no hard break."""
    abbrev = abbreviations

    # The lines after the first are about to be joined: drop the line-start
    # escapes mdformat gave them (see "Line-start escapes"). The first line
    # stays a line start and keeps its own.
    first, *rest = text.split("\n")
    text = "\n".join([first, *(_unescape_line_start(line.lstrip(" \t")) for line in rest)])

    collapsed = _collapse_whitespace(text)
    if not collapsed:
        return collapsed

    masked, store = _mask(collapsed)

    cut_points = _split_points(masked, abbrev, closing_punct, store)
    if break_clauses:
        cut_points += _clause_split_points(masked, clause_chars)
    cut_points = _outside_plain_brackets(masked, cut_points)

    broken = _unmask(_apply_breaks(masked, cut_points, min_chars), store)

    # Escape block syntax at the start of every line the breaks have created.
    first, *rest = broken.split("\n")
    return "\n".join([first, *map(_escape_line_start, rest)])


# ---------------------------------------------------------------------------
# Line-start escapes
#
# A paragraph line that starts with block syntax ("1. ", "- ", "# ", "> ", a
# fence, a thematic break, a setext underline, an HTML block tag) turns the rest
# of the paragraph into a list, heading, quote, code or HTML block. mdformat's
# paragraph renderer escapes such line starts, but it runs before this plugin,
# for the line breaks the paragraph had *then*. Moving the breaks invalidates
# that in both directions:
#
# * a new break can put block syntax at the start of a line, where nothing
#   escapes it, so the document changes (issues #7 and #8);
# * a joined line strands mdformat's escape mid-line, where it is not needed,
#   so mdformat drops it on the next run and formatting is not idempotent
#   (issue #9).
#
# So the escapes on the lines being joined are removed first, and the lines the
# breaks create are escaped afterwards, with mdformat's own rules (ported from
# ``paragraph`` in mdformat/renderer/_context.py, mdformat 1.0.0, same order)
# plus one it lacks: a line starting with "~~~" would open a fenced code block.
# Escaping, rather than not breaking, keeps one sentence per line; the escape is
# what mdformat itself writes there, and it means the same in every parser.
# ---------------------------------------------------------------------------

_RE_ATX_HEADING = re.compile(r"#{1,6}( |\t|$)")
_RE_BULLET = re.compile(r"[-*+]( |\t|$)")
_RE_ORDERED_PAREN = re.compile(r"[0-9]+\)( |\t|$)")
_RE_ORDERED_DOT = re.compile(r"[0-9]+\.( |\t|$)")
_RE_TILDE_FENCE = re.compile(r"~{3,}")
_RE_ESCAPED_ORDERED = re.compile(r"([0-9]+)\\([.)])( |\t|$)")
_RE_ESCAPED_PREFIX = re.compile(r"\\(?:#{1,6}(?: |\t|$)|>|[-*+](?: |\t|$)|~{3,})")


def _escape_line_start(line: str) -> str:
    """Escape block syntax at the start of a line the plugin has created."""
    if _RE_ATX_HEADING.match(line):
        line = f"\\{line}"
    if line.startswith(">"):
        line = f"\\{line}"
    if _RE_BULLET.match(line):
        line = f"\\{line}"
    if _RE_ORDERED_PAREN.match(line):
        line = line.replace(")", "\\)", 1)
    if _RE_ORDERED_DOT.match(line):
        line = line.replace(".", "\\.", 1)
    compact = line.replace(" ", "").replace("\t", "")
    if len(compact) >= 3:  # thematic break
        if all(c == "*" for c in compact):
            line = line.replace("*", "\\*", 1)
        elif all(c == "-" for c in compact):
            line = line.replace("-", "\\-", 1)
        elif all(c == "_" for c in compact):
            line = line.replace("_", "\\_", 1)
    stripped = line.strip(" \t")
    if all(c == "-" for c in stripped):  # setext heading underline
        line = line.replace("-", "\\-", 1)
    elif all(c == "=" for c in stripped):
        line = line.replace("=", "\\=", 1)
    if _RE_TILDE_FENCE.match(line):  # not in mdformat's rules
        line = f"\\{line}"
    for opening, _closing, can_interrupt_paragraph in HTML_SEQUENCES:
        if can_interrupt_paragraph and opening.search(line):
            line = f"    {line}"  # indented, it cannot start an HTML block
            break
    return line


def _unescape_line_start(line: str) -> str:
    """Remove the escape mdformat gave a line the plugin is about to join.

    Joined to the previous line, its start is mid-line, where none of these
    escapes is needed. mdformat would drop it on the next run. (The indent that
    keeps an HTML tag from opening a block is whitespace, and collapsed anyway.)
    Escapes mdformat writes everywhere, such as ``\\*\\*``, are left alone.
    """
    m = _RE_ESCAPED_ORDERED.match(line)
    if m:  # 1\. -> 1.
        return m.group(1) + line[m.end(1) + 1 :]
    if _RE_ESCAPED_PREFIX.match(line):  # \# \> \- \* \+ \~~~
        return line[1:]
    rest = line[1:].replace(" ", "").replace("\t", "")
    if line[:2] in ("\\-", "\\*", "\\_") and set(rest) == {line[1]} and (
        len(rest) >= 3 or line[1] == "-"
    ):
        return line[1:]  # escaped thematic break or setext underline
    if line.startswith("\\=") and set(line[1:].strip(" \t")) == {"="}:
        return line[1:]  # escaped setext underline
    return line
