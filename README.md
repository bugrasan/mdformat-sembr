# mdformat-sembr

> **Home:** [github.com/bugrasan/mdformat-sembr](https://github.com/bugrasan/mdformat-sembr) – code, issues, pull requests, and releases.
> The project moved here from Codeberg in December 2026, because Codeberg's
> [Terms of Use, § 2 (1) 7](https://codeberg.org/Codeberg/org/src/branch/main/TermsOfUse.md) state:
>
> > You must not share projects that mostly consist of code written by "generative AI"-tools (including services such as *Claude*, *OpenAI Codex*).
>
> This project is built with agentic coding (see the disclaimer below).
> The [Codeberg repository](https://codeberg.org/bugrasan/mdformat-sembr) is archived.
> Its issues and pull requests #1–#11 continue here as issues with the same numbers.

> **⚠️ Disclaimer**: This project was built using **vibe-/agentic-coding**

An [mdformat](https://mdformat.readthedocs.io) parser-extension plugin that inserts
[Semantic Line Breaks](https://sembr.org) (SemBr) as CommonMark **soft breaks**.

SemBr is a convention for adding line breaks in Markdown source at sentence and
clause boundaries. Because the breaks are CommonMark *soft* breaks (a bare `\n`
inside a paragraph), they render to a single space – the rendered HTML output is
unchanged, only the source becomes more diff-friendly.

The plugin is fully deterministic: no ML, no network, no LLM calls. The same input
always produces the same output.

## Why

Moving SemBr logic out of an LLM/agent loop into a token-free, reproducible
formatter pass makes authored Markdown consistent and cheap to maintain.

## Install

```bash
# uv (recommended) – --with is repeatable (or comma-separate the plugins)
uv tool install mdformat --with mdformat-sembr --with mdformat-frontmatter

# pipx – install the app, then inject the plugins into its environment
pipx install mdformat
pipx inject mdformat mdformat-sembr mdformat-frontmatter

# local development
pip install -e .
```

`mdformat-frontmatter` is optional: install it only if your Markdown uses
YAML/TOML frontmatter and you want mdformat to preserve/format it. It composes
with `mdformat-sembr` (frontmatter is a separate node type and is never broken).

## Usage

```bash
mdformat --version          # should list "mdformat-sembr"
echo "First sentence. Second sentence." | mdformat -
```

From Python:

```python
import mdformat

mdformat.text("First sentence. Second sentence.\n", extensions={"sembr"})
# 'First sentence.\nSecond sentence.\n'
```

## How it works

The plugin registers a **postprocessor** on the `paragraph` node type. At that point
inline formatting (emphasis, links, inline code) is already resolved into the string,
so it operates on the final rendered text and only protects a few inline constructs by
regex. Block-level elements (headings, code blocks, tables, frontmatter, HTML blocks)
are separate node types and are never touched.

`CHANGES_AST = False`: soft breaks are AST-safe by design, so mdformat's built-in
`is_md_equal` validator gates correctness. If validation ever fails, the break logic is
wrong – it is never worked around with `--no-validate` or hard breaks.

The plugin changes only the whitespace between words, and the line-start escapes
described below. Code spans, inline HTML, link titles, image alt text and non-breaking
spaces stay exactly as mdformat writes them
(rare exceptions: [docs/edge-cases.md](docs/edge-cases.md)). A soft break inside a link label is joined
like any other.

Hard breaks are kept as they are. If a new break would start a line with block syntax
(`1.`, `-`, `#`, `>`, …), the plugin escapes it the way mdformat escapes its own lines
(`1\.`), so the document's structure never changes. Design decisions and known edge cases:
[docs/arch-decisions.md](docs/arch-decisions.md), [docs/edge-cases.md](docs/edge-cases.md).

## Configuration

Configure via `[plugin.sembr]` in `.mdformat.toml`, or via CLI flags. CLI values merge
over TOML.

| Option          | Type        | Default   | Meaning                                                        |
| --------------- | ----------- | --------- | -------------------------------------------------------------- |
| `min_chars`     | int         | `15`      | Minimum length of the segment before a break is allowed.       |
| `abbreviations` | list[str]   | see below | Tokens after which no sentence break is inserted.              |
| `break_clauses` | bool        | `false`   | Enable clause-level breaks (SemBr "SHOULD"). Off by default.   |
| `clause_chars`  | str         | `",;:—"`  | Clause punctuation set (only used when `break_clauses` true).  |
| `closing_punct` | bool        | `false`   | Also end a sentence after closing quotes or brackets.          |

Default `abbreviations` include `eg`, `ie`, `etc`, `Dr`, `Fig` and common English
month and weekday abbreviations such as `Jan` and `Thurs`
(see [the full list](./src/mdformat_sembr/_sembr.py)). Setting the option replaces
that list rather than extending it.
Single initials (`J.`) and dotted initialisms (`a.m.`, `U.S.`) are recognized
by their shape, even when a custom abbreviation list is used.

`closing_punct` lets `He said "Bye." Then…` break after the quote. Emphasis closers
(`**Bold.** Then…`) always end a sentence.

CLI flags: `--sembr-min-chars`, `--sembr-abbreviations`, `--sembr-break-clauses`,
`--sembr-clause-chars`, `--sembr-closing-punct`.

`.mdformat.toml` example:

```toml
[plugin.sembr]
min_chars = 20
break_clauses = true
```

## License

MIT
