# Changelog

All notable changes to mdformat-sembr.
Numbers such as #7 refer to GitHub issues; #1–#11 came over from Codeberg with the same numbers.

## 0.3.0 – 2026-12-14

### Upgrade note

Existing documents may reformat on upgrade (ADR-007):

- sentence ends that 0.2.0 missed now get their line break, for example after an emphasis closer or before a code span, link, or non-ASCII capital
- some lines that 0.2.0 broke are joined again, for example after `ie.` or inside a `[...]` pair
- paragraphs with a line that starts with `|` but have no table delimiter row are now formatted
- a new line can start with an escape such as `1\.`

### Changed

- GitHub is now the project's home; the Codeberg repository is archived (ADR-010)
- The publish workflow runs the tests on Python 3.10 to 3.13 and publishes only if they pass; the tests also run on every pull request and push to `main`
- The undotted `eg` and `ie` are default abbreviations, so `ie. Number` no longer breaks after `ie.`

### Fixed

- A sentence that opens with a link, image, code span, or non-ASCII capital now starts a new line (#1)
- A sentence ends at an emphasis or strikethrough closer: `**A bold lead-in.** The rest.` breaks after the `**`.
  `closing_punct` now also accepts curly closing quotes and any mix of closers (#2).
- The plugin keeps hard line breaks and the whitespace around them.
  Before, a single hard break made mdformat refuse to format the whole file (#3).
- A new line break no longer turns the rest of a paragraph into a list, heading, quote, code block, or HTML block.
  The plugin escapes block syntax at the start of the lines it creates (`1\.`), as mdformat does (#7, #8).
- Formatting twice gives the same result:
  - when a joined line carried one of mdformat's line-start escapes (#9)
  - when a plain `[...]` pair would be split across lines; the plugin no longer breaks inside one
  - when a line starts with `|`; the table guard now needs a delimiter row, so such a paragraph is no longer skipped
- The plugin changes only the whitespace between words.
  Code spans, inline HTML, link titles, image alt text, and non-ASCII spaces stay as mdformat writes them (#10).
- Masking of links, references, and footnotes runs in linear time; 80 KB of unclosed `[` took about 47 s before (#11)
- `mdformat_sembr.__version__` reports the installed version; 0.2.0 reported 0.1.0 (replaces #6)

### Documentation

- `docs/arch-decisions.md` records the design decisions (ADR-001 to ADR-010)
- `docs/edge-cases.md` lists known edge cases, handled and open
- The README documents `closing_punct`, the default abbreviations, hard breaks, and line-start escapes

Thanks to [flungo](https://codeberg.org/flungo) for the reports and pull requests #1–#9.

## 0.2.0 – 2026-07-02

### Added

- `closing_punct` option: also end a sentence after closing quotes or brackets

### Fixed

- Tables are exempt from SemBr formatting

## 0.1.0 – 2026-07-02

- First release
