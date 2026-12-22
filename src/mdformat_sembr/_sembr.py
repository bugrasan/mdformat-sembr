"""Deterministic Semantic Line Break (sembr.org) insertion.

This module holds the pure, rule-based break logic. It is intentionally free of
any mdformat imports so it can be unit-tested in isolation and reused by the
plugin's paragraph postprocessor. The imports from markdown-it-py (the parser
mdformat is built on, so always installed with it) are its list of HTML-block
start conditions, so that line starts are escaped exactly as mdformat does, and
its inline-HTML patterns, so that inline HTML is protected exactly as parsed.

The sentence-boundary regex, abbreviation list, inline-code masking and
abbreviation guard are ported from the project's original
``.github/hooks/markdown-format/markdown-format.py`` script.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Iterable, Mapping

from markdown_it.common import html_re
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
        "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept",
        "Oct", "Nov", "Dec",
        "Mon", "Tue", "Tues", "Wed", "Thu", "Thur", "Thurs", "Fri", "Sat", "Sun",
    }
)

# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

# A sentence terminator (. ! ?, "?!" runs, no ellipsis), any emphasis closers
# (`*`, `_`, `~`, kept on the line), then the one ASCII space that may become
# the break; a non-ASCII space is content and never matches (ADR-002). Whether
# a sentence starts after it is for `_starts_sentence` to decide (ADR-007).
_SENTENCE_BOUNDARY = re.compile(r'(?<=[.!?])(?<!\.\.\.)[*_~]* (?=\S)')

# Extended variant that also consumes closing quotes and brackets immediately
# after the terminator (American-English punctuation style, e.g. `"goodbye."`
# or `[sic.]`), in any combination with the emphasis closers above. Only used
# when ``closing_punct=True``.
_SENTENCE_BOUNDARY_CLOSING = re.compile(
    r'(?<=[.!?])(?<!\.\.\.)["\')\]*_~\u2019\u201d\u00bb]* (?=\S)'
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

# Links, references and footnotes, masked after the left-to-right pass below
# (ADR-002). A label skips escaped characters and stops at "[" or "![", so the
# innermost link wins. Everything after the opener is optional, so an unclosed
# "[" consumes what it scanned (#11; ADR-005); _mask checks escaped openers.
_LABEL = r"\[(?:[^\[\]\\!]|!(?!\[)|\\[\s\S])*"
_PROTECTED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Images and links: optional '!', label in [...], then a masked target.
    ("LINK", re.compile(
        "!?" + _LABEL + r"(?:\](?P<close>\x00TARGET\d+\x00)?)?"
    )),
    # Reference-style links / footnote references: [text][id] or [^id].
    ("REF", re.compile(
        "!?" + _LABEL + r"(?:\](?:\[[^\]]*(?P<close>\])?)?)?"
    )),
    ("FOOT", re.compile(r"\[\^(?:[^\]]+(?P<close>\])?)?")),
)
_RE_LABEL = re.compile(_LABEL + r"\]")

# A run of backticks: a code span opens and closes with runs of equal length.
_RE_BACKTICKS = re.compile(r"`+")

# Where a code span, inline HTML or a link target ("](" ...) may start.
_RE_ATOM_START = re.compile(r"`+|<|\](?=\()")

# Inline HTML as markdown-it parses it (CommonMark "raw HTML"): open and close
# tags with their attributes, comments, processing instructions, declarations
# and CDATA. Joined from markdown-it-py's own parts, which 3.x and 4.x both
# define; its HTML_TAG_RE cannot be used as is, as 3.x anchors it with "^".
_HTML_RE = re.compile(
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

# Constructs that run to a terminator, with the length of their opener. If the
# terminator is missing, _HTML_RE scans to the end of the text and fails, once
# per opener: quadratic (ADR-005). So it is tried only once the terminator is
# known to follow. Most specific opener first; "<!" also covers "<!--", which
# needs more than a ">" to close (see _comment_closes).
_HTML_TERMINATORS = (("<![CDATA[", 9, "]]>"), ("<!", 2, ">"), ("<?", 2, "?>"))

# A plain "[...]" pair left after masking, e.g. "[2016, 2022]": no break goes
# inside one, as mdformat escapes a pair split across lines (ADR-004). The
# class excludes "[", so unclosed brackets cost linear time, not quadratic.
_RE_PLAIN_BRACKETS = re.compile(
    r"(?<!\\)\[(?:[^\[\]\n\x00]|\x00HTML\d+\x00)*(?<!\\)\]"
)


# ---------------------------------------------------------------------------
# Masking of protected regions
# ---------------------------------------------------------------------------

def _mask(text: str) -> tuple[str, dict[str, str]]:
    """Replace protected inline spans with opaque NUL-delimited tokens.

    Returns the masked text and a mapping of token -> original span, so the
    break regex can never match inside code, inline HTML, links, images or
    footnote refs, and whitespace inside them is never collapsed.
    """
    store: dict[str, str] = {}

    def token(kind: str, span: str) -> str:
        placeholder = _PLACEHOLDER.format(kind=kind, index=len(store))
        store[placeholder] = span
        return placeholder

    text = _mask_atoms(text, token)
    for kind, pattern in _PROTECTED_PATTERNS:

        def repl(m: re.Match[str], _kind: str = kind) -> str:
            # An unclosed span, or an escaped "[": give the text back. An
            # escaped "!" leaves a link: "\\![a](u)" is "!" and a link.
            span = m.group(0)
            if m.group("close") is None:
                return span
            if _backslashes_before(m.string, m.start()) % 2 == 0:
                return token(_kind, span)
            if span.startswith("!"):
                return "!" + token(_kind, span[1:])
            return span

        text = pattern.sub(repl, text)
    return text, store


def _backslashes_before(text: str, pos: int) -> int:
    """Length of the run of backslashes right before ``pos``."""
    run = pos
    while run > 0 and text[run - 1] == "\\":
        run -= 1
    return pos - run


def _mask_atoms(text: str, token: Callable[[str, str], str]) -> str:
    """Mask code spans, inline HTML and link targets, left to right.

    As in CommonMark, whichever starts first wins: a backtick inside a tag is
    part of the tag, and a "<" inside a code span or a link title is no tag.
    A link target runs from "(" to the next ")", after an unescaped "]".
    Each part is linear; the comments below say how.
    """
    # A code span closes at the next backtick run of its length: looked up by
    # length, so a run without a partner costs O(log n), not a scan.
    runs = [m.span() for m in _RE_BACKTICKS.finditer(text)]
    run_index = {start: i for i, (start, _) in enumerate(runs)}
    by_length: dict[int, list[int]] = {}
    for i, (start, end) in enumerate(runs):
        by_length.setdefault(end - start, []).append(i)

    found: dict[str, int] = {}
    closes: list[bool] | None = None

    def find(sub: str, start: int) -> int:
        # str.find with a memo; starts only grow, so each search resumes where
        # the last one stopped, or not at all once it found nothing.
        hit = found.get(sub)
        if hit is None or -1 < hit < start:
            hit = found[sub] = text.find(sub, start)
        return hit

    def may_close(pos: int) -> bool:
        # Without its terminator, a tag would be scanned to the end of the
        # text once per opener (ADR-005), so it is not tried at all.
        nonlocal closes
        for opener, length, terminator in _HTML_TERMINATORS:
            if text.startswith(opener, pos):
                if find(terminator, pos + length) == -1:
                    return False
                break
        if not text.startswith("<!--", pos) or text.startswith(
            ("<!-->", "<!--->"), pos
        ):
            return True
        if closes is None:
            closes = _comment_closes(text)
        return closes[pos + 4]

    out: list[str] = []
    last = pos = 0
    while (m := _RE_ATOM_START.search(text, pos)) is not None:
        start = m.start()
        escaped = _backslashes_before(text, start) % 2
        if text[start] == "`":
            # A backslash escapes the first backtick of an opener only.
            i = run_index[start]
            same = by_length.get(runs[i][1] - start - escaped, [])
            k = bisect.bisect_right(same, i)
            if runs[i][1] == start + escaped or k == len(same):
                pos = runs[i][1]
                continue
            kind, start, end = "CODE", start + escaped, runs[same[k]][1]
        elif escaped:
            pos = start + 1
            continue
        elif text[start] == "<":
            tag = _HTML_RE.match(text, start) if may_close(start) else None
            if tag is None:
                pos = start + 1
                continue
            kind, end = "HTML", tag.end()
        else:  # "](": the target, "(" to the next ")"
            close = find(")", start + 2)
            if close == -1:
                pos = start + 1
                continue
            kind, start, end = "TARGET", start + 1, close + 1
        out += (text[last:start], token(kind, text[start:end]))
        last = pos = end
    out.append(text[last:])
    return "".join(out)


def _join_label(span: str) -> str:
    """Join the soft breaks in the label of a masked link or reference.

    They render as spaces, like any soft break (ADR-002), so the plugin joins
    them, dropping mdformat's line-start escapes. Hard breaks and the spans
    in the label (masked) stay verbatim. Image alt text, including an image
    that is a badge's label, keeps its newlines as written.
    """
    if not span.startswith("[") or span.startswith(("[^", "[![")):
        return span
    m = _RE_LABEL.match(span)
    if m is None or "\n" not in m.group(0):
        return span
    first, *rest = m.group(0)[1:-1].split("\n")
    lines = [first]
    for line in rest:
        if _backslashes_before(lines[-1], len(lines[-1])) % 2:
            lines.append("\n" + line)  # after a hard break: a line start
        else:
            lines.append(" " + _unescape_line_start(line.lstrip(" \t")))
    return "[" + "".join(lines) + span[m.end() - 1 :]


def _comment_closes(text: str) -> list[bool]:
    """For each index, whether an HTML comment whose body starts there closes.

    The body pattern of markdown-it-py 4.x, ``(?:[^-]|-[^-]|--[^>])*-->``,
    reads the text in steps of 1 to 3 characters, and no step crosses a
    "-->". So a body closes iff it starts on "-->" or closes one step on.
    That is O(n) for all indexes; trying the pattern at each "<!--" is
    O(n*n) when none closes. markdown-it-py 3.x is stricter, and every
    comment it accepts closes here too.
    """
    n = len(text)
    closes = [False] * (n + 3)
    for i in range(n - 1, -1, -1):
        if text.startswith("-->", i):
            closes[i] = True
        elif text[i] != "-":
            closes[i] = closes[i + 1]
        elif i + 1 < n and text[i + 1] != "-":
            closes[i] = closes[i + 2]
        elif i + 2 < n:
            closes[i] = closes[i + 3]
    return closes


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
    if token in abbreviations:
        return True
    # Recognize single initials (J.) and dotted initialisms (a.m.)
    # without treating numbers or multi-letter fragments as initials.
    return all(len(part) == 1 and part.isalpha() for part in token.split("."))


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


_RE_ASCII_WHITESPACE = re.compile(r"[ \t\n]+")


def _collapse_whitespace(text: str) -> str:
    """Collapse runs of ASCII spaces, tabs and newlines to single spaces.

    The text is masked, so this never reaches inside a protected span.
    Collapse-then-rebreak makes the transform deterministic and idempotent,
    whatever soft breaks the prose between the spans had. Only the whitespace
    mdformat folds between words is collapsed: a non-ASCII space is content.
    """
    return _RE_ASCII_WHITESPACE.sub(" ", text).strip(" ")


def _starts_sentence(masked: str, i: int, store: Mapping[str, str]) -> bool:
    """True if ``masked[i:]`` reads as the start of a new sentence.

    That is an uppercase letter or a digit, optionally behind opening markup.
    A masked construct is judged by what it stands for: a code span routinely
    opens a sentence in technical prose, a link or image by the first letter
    of its label, and a footnote reference never does. Nor does inline HTML,
    which is text to the plugin (ADR-002), as it was before it was masked.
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
        if kind in ("FOOT", "HTML", "TARGET"):
            return False
        # LINK / REF: strip the image bang and the opening bracket, then look
        # at the label the same way as plain text.
        return _starts_sentence(original.lstrip("!")[1:], 0, store)
    return masked[i].isupper() or masked[i].isdigit()


def _split_points(
    masked: str,
    abbreviations: frozenset[str],
    closing_punct: bool = False,
    store: Mapping[str, str] | None = None,
) -> list[int]:
    """Return sorted cut indices for sentence boundaries in ``masked`` text.

    Each index is the position of the space following a sentence terminator
    and any emphasis closers.  When ``closing_punct`` is True the
    extended regex is used, which also matches closing quotes and brackets
    before the space (American-English punctuation style); closing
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
        # The match ends with the one space after the closing characters it
        # consumed; the cut lands on that space, so they stay on the line.
        points.append(m.end() - 1)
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
    # Clause punctuation followed by a space and a non-space continuation.
    # As for sentences, a non-ASCII space there is content, not a break.
    pattern = re.compile(rf"(?<=[{escaped}]) (?=\S)")
    return [m.start() for m in pattern.finditer(masked)]


def _apply_breaks(
    masked: str,
    cut_points: Iterable[int],
    min_chars: int,
    store: Mapping[str, str],
) -> str:
    """Insert newlines at ``cut_points`` subject to the ``min_chars`` threshold.

    The threshold is measured against the current line segment: a break is only
    inserted if the text since the previous break is at least ``min_chars`` long.
    Each cut point is a single space (the text is collapsed), which the newline
    replaces.
    """
    unique_points = sorted(set(cut_points))
    if not unique_points:
        return masked

    # Inline HTML and a lone link target count with their full length, as
    # they did before they were masked (issue #10); other spans as a one-digit
    # placeholder, whatever their number. extra[k] is what the first k
    # placeholders add to the plain length.
    starts: list[int] = []
    extra = [0]
    for m in _PLACEHOLDER_RE.finditer(masked):
        kind, placeholder = m.group(1), m.group(0)
        counted = len(kind) + 3
        if kind in ("HTML", "TARGET"):
            counted = len(store[placeholder])
        starts.append(m.start())
        extra.append(extra[-1] + counted - len(placeholder))

    def width(start: int, end: int) -> int:
        lo = bisect.bisect_left(starts, start)
        hi = bisect.bisect_left(starts, end)
        return end - start + extra[hi] - extra[lo]

    out: list[str] = []
    last = 0
    for point in unique_points:
        if width(last, point) < min_chars:
            continue
        out.append(masked[last:point])
        out.append("\n")
        last = point + 1  # the space the newline replaces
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
    (Iteration 2). Protected inline regions (code, inline HTML, links, images,
    footnote refs) and abbreviations are never split, and kept verbatim.

    Only bare ``\\n`` soft breaks are emitted — never hard breaks. Rendered HTML
    output is therefore unchanged. The transform is deterministic and idempotent.
    Only ASCII spaces, tabs and newlines between words are changed (ADR-002).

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

    # Mask first, on the text as mdformat rendered it, so that nothing below
    # can touch what a span holds, newlines included (issue #10). A "\\" and
    # newline inside a span (an HTML attribute, say) is not a hard break.
    masked, store = _mask(text)
    # Soft breaks in a link label are joined like any other (ADR-002).
    for key, span in store.items():
        if key.startswith(("\x00LINK", "\x00REF")):
            store[key] = _join_label(span)

    segments = _split_on_hard_breaks(masked)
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
            store,
            min_chars=min_chars,
            abbreviations=abbrev,
            break_clauses=break_clauses,
            clause_chars=clause_chars,
            closing_punct=closing_punct,
        )
        out.append(lead + broken + trail)
    return _unmask(_HARD_BREAK.join(out), store)


def _insert_breaks_between_hard_breaks(
    masked: str,
    store: Mapping[str, str],
    *,
    min_chars: int,
    abbreviations: frozenset[str],
    break_clauses: bool,
    clause_chars: str,
    closing_punct: bool,
) -> str:
    """:func:`insert_breaks` for one masked run containing no hard break.

    Every newline in ``masked`` lies outside the protected spans: a newline
    inside one is part of its placeholder. So only those lines are joined and
    re-broken, and only their starts are unescaped and escaped. A line that
    starts inside a span stays a line start, and keeps its escape.
    """
    abbrev = abbreviations

    # The lines after the first are about to be joined: drop the line-start
    # escapes mdformat gave them (see "Line-start escapes"). The first line
    # stays a line start and keeps its own.
    first, *rest = masked.split("\n")
    masked = "\n".join(
        [first, *(_unescape_line_start(line.lstrip(" \t")) for line in rest)]
    )

    masked = _collapse_whitespace(masked)
    if not masked:
        return masked

    cut_points = _split_points(masked, abbrev, closing_punct, store)
    if break_clauses:
        cut_points += _clause_split_points(masked, clause_chars)
    cut_points = _outside_plain_brackets(masked, cut_points)

    broken = _apply_breaks(masked, cut_points, min_chars, store)

    # Escape block syntax at the start of every line the breaks have created.
    # The rules read the line as written, so its spans are restored first.
    first, *rest = broken.split("\n")
    return "\n".join(
        [first, *(_escape_line_start(_unmask(line, store)) for line in rest)]
    )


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
