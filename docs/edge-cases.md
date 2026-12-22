# Known edge cases

How mdformat-sembr behaves on unusual input.
**Handled** cases are pinned by tests.
**Open** cases come with a reproduction and a pointer to the issue or decision that covers them.
All behaviour was checked with mdformat 1.0.0 and markdown-it-py 3.0.0 and 4.3.0, on Python 3.10 and 3.13 (2026-11-16, after merging PR #2).

"Valid" means mdformat's own check passes: the output renders to the same HTML as the input, so the CLI writes the file.
"Stable" means a second run changes nothing.

## Handled

| Input | Behaviour | Pinned by |
| --- | --- | --- |
| Hard break, as `\` before a newline or as two trailing spaces | Kept; the text on each side is broken on its own | `tests/test_hard_breaks.py` |
| A run of backslashes before a newline | Odd run: hard break. Even run: literal backslashes and a soft break (checked against markdown-it) | `tests/test_hard_breaks.py` |
| Whitespace touching a hard break: space, tab, `&nbsp;`, mdformat's 4-space indent before HTML | Kept verbatim | `tests/test_hard_breaks.py` |
| 100 000 backslashes with no newline | Linear time | `tests/test_hard_breaks.py` |
| Long runs of unclosed `[`, `![`, `[^` or `[a](` | Linear time; masking output unchanged | `tests/test_linear_masking.py` |
| A new line starting with `1.`, `1)`, `2026.`, `- `, `* `, `+ `, `# `, `>`, `~~~`, `---`, `***`, `___`, `===`, `<div>` or `<!--` | Escaped as mdformat escapes its own lines (`1\.`, `\-`, `\#`, …); an HTML block tag is indented 4 spaces | `tests/test_line_start_escapes.py` |
| A joined line that mdformat had escaped (`\-`, `\>`, `2026\.`, …) | Escape removed; one run reaches a fixed point | `tests/test_line_start_escapes.py` |
| A sentence that ends inside emphasis or strikethrough, as in `**A bold lead-in.** The rest` | Ends at the closer; a break the author already wrote there is kept | `tests/test_closing_markup.py` |
| `**Follow these steps.** 1. Do this first.` | The break puts `1.` at a line start, so it is escaped: `1\. Do this first.` | `tests/test_line_start_escapes.py` |
| A plain `[...]` pair such as `[2016, 2022]` | Never split; a sentence may still end at it (`[sic.]`) | `tests/test_line_start_escapes.py`, `tests/test_break_sentence.py` |
| A GFM table with no table plugin active (it parses as a paragraph) | Left alone if it has a delimiter row (`\| --- \|`) | `tests/test_tables.py` |
| A prose line that merely starts with `\|` | Processed like any other line | `tests/test_line_start_escapes.py` |
| A sentence that opens with a code span, link, image, `**bold**`, a quote or a non-ASCII capital | Recognised as a sentence start | `tests/test_sentence_start.py` |
| A footnote reference after a sentence | Never starts a new sentence | `tests/test_sentence_start.py` |
| Listed abbreviations (`e.g.`, `Dr.`, undotted `eg.` and `ie.`, …) and ellipses | No break after them | `tests/test_break_sentence.py`, `tests/test_sentence_start.py` |
| Single initials and dotted initialisms (`J. R. R. Tolkien`, `9 a.m. Monday`), months and weekdays (`Jan. 2026`, `Thurs. 12 November`) | No break after the abbreviation; initialisms are recognized even with a custom abbreviation list | `tests/test_break_sentence.py` |
| Inline HTML in running text, e.g. `(alpha <br /> vs alpha<br />)` | Treated as text; it never causes a break | `tests/test_content_preservation.py` |
| Whitespace inside code spans, link titles, image alt text and inline HTML, e.g. `` `printf '%s  %s'` `` | Kept verbatim, as vanilla mdformat writes it | `tests/test_content_preservation.py` |
| Non-ASCII spaces (U+00A0, U+202F, U+3000, …), e.g. `Before &nbsp; after` | Kept; never a break point, not even after a sentence end | `tests/test_content_preservation.py` |
| A sentence end inside an HTML attribute, comment or processing instruction, e.g. `<abbr title="End of one. Next one">` | No break | `tests/test_content_preservation.py` |
| A newline inside a link title, alt text or HTML attribute | Kept verbatim; the line it starts keeps its escape | `tests/test_content_preservation.py` |
| A soft break inside a link label, e.g. a hard-wrapped `[mailing⏎list](u)` | Joined like any soft break; mdformat's line-start escape on the joined line is dropped; a hard break there is kept | `tests/test_content_preservation.py` |
| Code spans delimited by runs of different lengths, or after an escaped `` \` `` | Paired as in CommonMark; their content is kept verbatim | `tests/test_content_preservation.py` |
| An escaped `\[` | Opens no link, so text after it is broken as usual; `\\[a](u)` is still a link | `tests/test_content_preservation.py` |
| `<` inside a link title, e.g. `[x](u "a <b c='")` | Part of the link; no tag starts there | `tests/test_content_preservation.py` |
| A backtick or `[` inside an HTML attribute, e.g. `<abbr title="One. Two `x">` | Part of the tag, which starts first | `tests/test_content_preservation.py` |
| A link title after a label the masking cannot read as one link: `[a [b] c](u "T. U")`, `[a \] b](…)`, a badge `[![a](i)](u "T. U")` | The target is masked on its own, so the title is kept | `tests/test_content_preservation.py` |
| A badge whose image alt text holds a newline, `[![a⏎b](i)](u)` | The alt text keeps its newline | `tests/test_content_preservation.py` |
| Long runs of unclosed inline HTML (`<!--`, `<?`, `<![CDATA[`, `<!A`, `<a b="`) or of unpaired backticks | Linear time; masking output equals a plain reference | `tests/test_linear_masking.py` |

## Open

### Content changes

1. **Entities are decoded, but by mdformat itself, not by this plugin.**
   `&nbsp;` becomes U+00A0, `&copy;` becomes `©`, `&amp;` becomes `&`, `&lt;br&gt;` becomes `\<br>`.
   The rendering is the same, it happens with or without the plugin, and a plugin cannot undo it.
   The plugin keeps the U+00A0 that results (issue #10).

### Stability

2. **A bracketed aside that the source splits across lines** reaches a fixed point only on the second run.
   Example: `… something. [NOTE: if practical` on one line and `use shows … things.]` on the next.
   mdformat escapes the split pair as `\[…\]`; the plugin joins the lines and the escapes stay; the next run drops them and breaks before `[NOTE`.
   The output is valid on both runs.
   A safe fix would need mdformat's knowledge of which link labels are in use (ADR-004).
3. **A paragraph's first line keeps a thematic-break escape after a join.**
   Example: a paragraph whose first line is an escaped `\---`, followed by a line of text.
   The plugin joins the lines to `\--- text`, where the escape is no longer needed; the next run drops it.
   The output is valid on both runs.
   The pre-#10 code behaves the same.
4. **A paragraph line ending in an escape keeps it after a join.**
   Example: `Less than <` on one line, then `more text here. Next one.` on the next.
   mdformat escapes the `<` at the end of the line as `\<`; the plugin joins the lines to `Less than \< more text here.`, and the next run drops the escape, which a `<` before a space does not need.
   Another example: `| \*` on one line, then `< & [ref][r] + Two?` on the next; the joined `| \* < & …` keeps mdformat's escape of the `*`.
   The output is valid on both runs.
5. **`2)` before a hard break gets an escape it does not need.**
   With `min_chars = 1`, `Some text here. 2)\` followed by a newline and `more text.` breaks after `here.`, and the new line reads `2\)\`.
   `2)` followed by a backslash is no list marker, so the escape is not needed.
   The plugin's own runs keep it, but vanilla mdformat drops it.

### Break decisions

6. **Existing breaks are always collapsed and re-broken**, including clause breaks the author wrote by hand.
   Inside a link title, alt text or HTML tag, a newline is content and stays (ADR-002).
   Issue #4 asks for a keep-breaks mode.
7. **Abbreviations at an actual sentence end** may still keep the next
   sentence on the same line. The heuristic treats the period as part of the
   abbreviation in both positions.
8. **A number with a dot ends a sentence.**
   With `min_chars = 1`, `Steps: 1. First step here.` becomes `Steps: 1.⏎First step here.`.
   It is valid, but the enumerator is split from its item.
9. **Some sentence starts are not recognised:**
   titlecase letters (`ǅ`), the openers `„ ‚ » › ¿ ¡`, and scripts without case (CJK `。`, Hebrew, Arabic), which never get a sentence break.
10. **Undotted abbreviations other than `eg` and `ie`** break wrongly before a code span (`ex.`, `esp.`, `resp.`).
11. **Unicode digits count as sentence starts** (`²`, `①`, `٣`, `１`).
12. **`min_chars` counts a masked span by its placeholder length** (7 or 8 characters, whatever its number), not by the visible text of the link or code span.
    Inline HTML and a link target masked on its own count with their full length, as they did before they were masked.
13. **A literal backslash right before `[`** (written `\\[`) is taken for an escaped bracket, so a plain `[...]` pair after it can be split.
    The result is stable only on the second run.
14. **With `closing_punct`, `»` counts as a closing quote**, although it opens quotes in German typography.
    `«` is not handled.

### Outside the plugin

These are mdformat's own bugs or limits.
Per ADR-009 they are fixed upstream, not worked around here.

15. **mdformat drops a source escape of `~~~` at the start of a paragraph or after a hard break.**
    The line then opens a fenced code block, and the CLI refuses the file.
    Vanilla mdformat does the same.
    The plugin escapes `~~~` only on the lines it creates.
    A fix is proposed upstream.
16. **Some hard breaks are invalid in vanilla mdformat too.**
    This covers image alt text containing a hard break, and a literal backslash before a soft break.
    These are mdformat bugs.
17. **The Python API does not validate.**
    Where the CLI refuses a file, `mdformat.text()` returns the changed document.
18. **Direct `insert_breaks()` calls with NUL characters in the input** can corrupt text:
    the literal placeholder text `\x00CODE0\x00` gets replaced.
    `` "`\x00CODE0\x00`" `` loops forever.
    This cannot happen through mdformat, which turns NUL into U+FFFD.
19. **Other mdformat plugins are untested** (gfm strikethrough and tables, footnote, myst, dollarmath, admonitions, deflist).
    Block syntax that only such plugins define (`$$`, `:::`, `!!!`, a `: ` definition line) is not escaped when a break moves it to the start of a line.
