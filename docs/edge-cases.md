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
| Inline HTML in running text, e.g. `(alpha <br /> vs alpha<br />)` | Treated as text; it never causes a break | Checked by hand; no dedicated test yet |

## Open

### Content changes (violate ADR-002)

1. **Whitespace inside protected spans is collapsed.**
   This affects code spans, link titles and image alt text:
   `` `printf '%s  %s'` `` becomes `` `printf '%s %s'` ``.
   The output is valid, because mdformat's check folds whitespace, so the CLI writes it without a warning.
   Tracked by the issue "silent content change".
2. **Non-ASCII spaces become ASCII spaces.**
   This affects U+00A0, U+202F, U+3000 and others.
   `Before &nbsp; after` comes out as `Before after`: the non-breaking space vanishes.
   Same issue.
3. **A sentence end inside an HTML attribute gets a break.**
   `<abbr title="End of one. Next one here">` becomes `title="End of one.⏎Next one here"`.
   Same issue.
4. **Entities are decoded, but by mdformat itself, not by this plugin.**
   `&nbsp;` becomes U+00A0, `&copy;` becomes `©`, `&amp;` becomes `&`, `&lt;br&gt;` becomes `\<br>`.
   The rendering is the same, it happens with or without the plugin, and a plugin cannot undo it.
   Item 2 is what the plugin then does to U+00A0.

### Performance (violates ADR-005)

5. **Unclosed `[`, `![`, `[^` and `[a](` runs take quadratic time.**
   80 KB of `[` take about 47 s in `insert_breaks`.
   Through mdformat, 10 000 `[` take 1.7 s, against 0.15 s without the plugin.
   The cause is the link, reference and footnote masking patterns.
   Tracked by the issue "quadratic runtime on unclosed brackets".

### Stability

6. **A bracketed aside that the source splits across lines** reaches a fixed point only on the second run.
   Example: `… something. [NOTE: if practical` on one line and `use shows … things.]` on the next.
   mdformat escapes the split pair as `\[…\]`; the plugin joins the lines and the escapes stay; the next run drops them and breaks before `[NOTE`.
   The output is valid on both runs.
   A safe fix would need mdformat's knowledge of which link labels are in use (ADR-004).

### Break decisions

7. **Existing breaks are always collapsed and re-broken**, including clause breaks the author wrote by hand.
   Issue #4 asks for a keep-breaks mode.
8. **Initialisms and months** are treated as sentence ends:
   `9 a.m.⏎Monday`, `J.⏎R.⏎R.⏎Tolkien`, `Jan.⏎2026`.
   The `abbreviations` option replaces the default list instead of extending it.
   Issue #5.
9. **A number with a dot ends a sentence.**
   With `min_chars = 1`, `Steps: 1. First step here.` becomes `Steps: 1.⏎First step here.`.
   It is valid, but the enumerator is split from its item.
10. **Some sentence starts are not recognised:**
    titlecase letters (`ǅ`), the openers `„ ‚ » › ¿ ¡`, and scripts without case (CJK `。`, Hebrew, Arabic), which never get a sentence break.
11. **Undotted abbreviations other than `eg` and `ie`** break wrongly before a code span (`ex.`, `esp.`, `resp.`).
12. **Unicode digits count as sentence starts** (`²`, `①`, `٣`, `１`).
13. **`min_chars` counts a masked span by its placeholder length** (about 8 characters), not by the visible text of the link or code span.
14. **A literal backslash right before `[`** (written `\\[`) is taken for an escaped bracket, so that pair can be split.
    The result is stable only on the second run.
15. **With `closing_punct`, `»` counts as a closing quote**, although it opens quotes in German typography.
    `«` is not handled.

### Outside the plugin

These are mdformat's own bugs or limits.
Per ADR-009 they are fixed upstream, not worked around here.

16. **mdformat drops a source escape of `~~~` at the start of a paragraph or after a hard break.**
    The line then opens a fenced code block, and the CLI refuses the file.
    Vanilla mdformat does the same.
    The plugin escapes `~~~` only on the lines it creates.
    A fix is proposed upstream.
17. **Some hard breaks are invalid in vanilla mdformat too.**
    This covers image alt text containing a hard break, and a literal backslash before a soft break.
    These are mdformat bugs.
18. **The Python API does not validate.**
    Where the CLI refuses a file, `mdformat.text()` returns the changed document.
19. **Direct `insert_breaks()` calls with NUL characters in the input** can corrupt text:
    the literal placeholder text `\x00CODE0\x00` gets replaced.
    `` "`\x00CODE0\x00`" `` loops forever.
    This cannot happen through mdformat, which turns NUL into U+FFFD.
20. **Other mdformat plugins are untested** (gfm strikethrough and tables, footnote, myst, dollarmath, admonitions, deflist).
    Block syntax that only such plugins define (`$$`, `:::`, `!!!`, a `: ` definition line) is not escaped when a break moves it to the start of a line.
