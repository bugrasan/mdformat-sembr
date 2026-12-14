# Architecture decisions

Decisions that shape mdformat-sembr, with the reasons behind them.
New decisions are appended.
A decision that is replaced is marked *Superseded*, not deleted.

Each entry gives its status, the context that forced the decision, the decision itself, and its consequences.

## ADR-001: Soft breaks only; the rendered document never changes

- **Status:** Accepted (since the first release)
- **Context:**
  Semantic line breaks are a property of the Markdown source.
  A CommonMark soft break renders as a single space, so it can be added or removed without changing the output.
- **Decision:**
  The plugin only inserts and removes soft breaks inside paragraphs.
  It declares `CHANGES_AST = False`, so mdformat's own validator (`is_md_equal`) checks every file the CLI writes.
  When validation fails, the break logic is wrong;
  it is never worked around with `--no-validate` or by emitting hard breaks.
- **Consequences:**
  Every change to the break logic is tested through mdformat, for validity and idempotency (a second run changes nothing).

## ADR-002: The plugin changes line-break whitespace, never content

- **Status:** Accepted; implemented (issue #10)
- **Context:**
  `CHANGES_AST = False` alone does not guarantee this, because `is_md_equal` folds all whitespace before comparing.
  A rewrite that only changes whitespace inside a code span, a link title or an HTML attribute passes it unnoticed.
- **Decision:**
  The plugin may only:
  - turn whitespace between words into a soft break, or a soft break into a space;
  - add or remove the line-start escapes that mdformat requires (ADR-004).

  It must not alter any other character.
  HTML tags and their attributes, entities, code spans, link destinations and titles, image alt text, and non-ASCII spaces (U+00A0 and others) pass through untouched.
  Inline HTML such as `<br />` is text to the plugin, never a reason to break.

  mdformat itself decodes character references before any plugin runs (`&nbsp;` becomes U+00A0, `&copy;` becomes `©`).
  That is equivalent rendering, it happens with or without this plugin, and the plugin does not try to undo it.
  Keeping references as written is proposed to mdformat instead (ADR-009).
- **Fixed violations** (issue #10, "silent content change"):
  - Whitespace was collapsed before code spans and links were masked, so double spaces inside code spans, titles and alt text became single spaces.
    Spans are now masked first, on the text as mdformat rendered it, and only the text between them is collapsed.
  - Non-ASCII spaces became ASCII spaces: `Before &nbsp; after` came out as `Before after`.
    Only runs of ASCII spaces, tabs and newlines are collapsed now, and only an ASCII space becomes a break.
    A non-ASCII space after a sentence end is never a break point.
  - A sentence end inside an HTML attribute got a line break.
    Inline HTML is now masked too, with markdown-it-py's own patterns.
    A masked tag is still not a sentence start, and it counts with its full length for `min_chars`, as before.
- **How spans are masked** (issue #10):
  - First, one pass from left to right masks code spans, inline HTML and link targets.
    As in CommonMark, whichever starts first wins.
    A backtick or a `[` inside a tag is part of the tag.
    A `<` inside a code span is code, and a `<` inside a link title (mdformat writes it raw there) starts no tag.
  - A code span opens with a run of backticks and closes with the next run of the same length.
    A backslash escapes the first backtick of an opener.
  - A link target is `(` up to the next `)`, after an unescaped `]`.
    It is masked on its own, so its destination and title are protected whatever the label looks like (`[a [b] c](u "T. U")`).
  - Then links, references and footnotes are masked around the placeholders.
    A label skips escaped characters, so `\]` does not end it.
    It stops at `[` or `![`, so the innermost link or image wins, as in CommonMark.
    An opening `[` after an odd run of backslashes is escaped and opens nothing; an escaped `!` leaves a plain link.
  - A span may hold a newline: mdformat keeps one inside a link label, a link title, alt text or an HTML tag.
    In a link title, alt text or a tag, the newline is content and stays verbatim, inside the placeholder.
    The line it starts stays a line start, with its escape, on every run.
  - A soft break inside a link label renders as a space, like any soft break, so the plugin joins it.
    It also drops the line-start escape that mdformat gave the joined line.
    A hard break and the spans inside the label stay verbatim.
    An image is never joined, also not as a badge's label (`[![a⏎b](i)](u)`): its label is alt text.
  - The patterns treat a newline like a space wherever they allow either.
    So whether two words are a space or a newline apart never changes what is masked, which keeps a second run identical.
- **Consequences:**
  - `tests/test_content_preservation.py` compares the output with vanilla mdformat's, not only through `is_md_equal`.
  - The masking is close to CommonMark, not identical.
    For example, a label holding a nested `[...]` or an image (a badge) is not masked as one link: the inner part and the target are.
    The label's other words are then prose: no content changes, but a break may fall inside the link text.
  - A false span (a backtick or `<` that is not markup) can still pair up and end inside a real span.
    The rest of that real span is then treated as prose, so its content can change.
    Through mdformat this needs a raw backtick or `<` outside the masked spans, which mdformat escapes in text and percent-encodes in autolinks.

## ADR-003: Hard breaks are kept exactly, with the whitespace around them

- **Status:** Accepted (PR #3 and follow-ups `b7104da`, `83827f7`)
- **Context:**
  The plugin used to collapse a paragraph's whitespace before re-breaking it.
  That turned a hard break (`\` before a newline) into a literal `\` plus a space, so the CLI refused any file containing one.

  Whitespace touching a hard break matters too.
  `alpha \` followed by a newline is valid Markdown either way,
  but it renders as `alpha <br />`, and mdformat's validator rejects `alpha<br />` as different HTML.
  A non-breaking space there is content.
  The 4-space indent that mdformat puts before a line starting with HTML is what keeps that line from opening an HTML block.

  The two-trailing-spaces form of a hard break never reaches the plugin:
  mdformat rewrites it to the backslash form first.
- **Decision:**
  A paragraph is split on hard breaks, each run is broken on its own, and the hard breaks are put back verbatim, together with the whitespace touching them.
  The parity of a backslash run decides what it is:
  an odd run before a newline is a hard break, an even run is literal backslashes followed by a soft break.
- **Consequences:**
  `min_chars` restarts after each hard break.

## ADR-004: A moved line break must not change the structure; escape it, don't avoid it

- **Status:** Accepted (issues #7, #8 and #9; commit `18ff9d4`)
- **Context:**
  mdformat escapes block syntax at the start of a paragraph line (`1\.`, `\-`, `\#`, `\>`, …).
  It does so *before* this plugin runs, for the line breaks the paragraph had at that point.
  Moving the breaks invalidated that in both directions:
  - a new break could put `1. ` at the start of a line, where it becomes a list (#7, and PR #2's lead-in case), or put `- `, `#`, `>`, `~~~`, `---`, `===` or an HTML block tag there (#8);
  - a joined line stranded mdformat's escape mid-line, where the next run dropped it, so formatting was not idempotent (#9).

  How parsers read `**Follow these steps.**` followed by a new line `1. Do this first.`:
  markdown-it-py (mdformat's parser), commonmark.py, cmark-gfm (GitHub), marko, mistletoe and mistune 3 all read the second line as an ordered list.
  Only classic Python-Markdown keeps it a paragraph.
  The escaped `1\.` is a paragraph in all seven.
- **Decision:**
  When the plugin creates a line, it escapes block syntax at the line's start.
  It uses mdformat's own rules, ported from mdformat 1.0.0's paragraph renderer and applied in the same order, with HTML-block starts from markdown-it as in mdformat.
  It adds one rule mdformat lacks: a line it creates that starts with `~~~` is escaped too.
  Moving `~~~` to a line start is the plugin's own doing, so this is its job, not a workaround (ADR-009).
  When it joins lines, it first removes the escapes mdformat added for those line starts.

  Escaping is preferred to not breaking.
  It keeps one sentence per line (the one MUST rule of sembr.org), it is exactly what mdformat writes for its own lines, and it means the same in every parser above.
- **Consequences:**
  - The source can contain `1\.` or `\-` at the start of a line.
  - A paragraph's first line, and the first line after a hard break, stay line starts.
    They keep the escapes mdformat gave them.
    mdformat has no escape for `~~~` there.
    That is an mdformat bug, proposed upstream rather than worked around (ADR-009).
  - mdformat escapes square brackets that do not close on the same line.
    So the plugin never places a break inside a plain `[...]` pair, although a sentence may still end at one (`[sic.]`).
  - The table guard (a paragraph that is really a table, when no table plugin is active) requires a GFM delimiter row.
    A line that merely starts with `|` is prose.
  - Known residual: a bracketed aside that the *source* splits across lines is joined with mdformat's escapes still on it.
    It reaches a fixed point only on the second run.
    A safe fix would need mdformat's knowledge of which link labels are in use.

## ADR-005: Regular expressions run in linear time

- **Status:** Accepted (follow-up to PR #3, `b7104da`)
- **Context:**
  `\\+\n` took about 5 s on 100 000 backslashes that are not followed by a newline.
  Python's `re` backtracks, and that pattern was retried from every position inside the run.
- **Decision:**
  No pattern may make the engine rescan a run from every position.
  Ways to achieve that:
  - anchor a match to the start of a run with a lookbehind (`(?<!\\)\\+\n`);
  - exclude the opening delimiter from an "anything until the closer" class (`[^\[\]\n]*`);
  - avoid adjacent optional quantifiers;
  - use a small split-based check instead of one clever regex.

  Possessive quantifiers and atomic groups would read better but need Python 3.11, and the package supports 3.10.
  A pattern rewritten for speed gets a comment saying why, and a test on a large adversarial input.
- **Fixed violations:**
  the link, reference and footnote masking patterns took quadratic time on unclosed brackets (issue #11).
  Each pattern now makes every part after the opening `[` optional, so a match attempt never fails once it starts.
  An unclosed match consumes the stretch it scanned and is left unmasked.
  No real match starts inside that stretch, so the masking output is unchanged.
  `tests/test_linear_masking.py` checks the time and compares the output with the old patterns.

  Inline HTML (masked since issue #10) has the same trap.
  An unclosed comment, processing instruction, declaration or CDATA section is scanned to the end of the text, once per opener.
  So such a construct is tried only once its terminator is known to follow.
  For comments, one right-to-left pass computes where a comment body could close.
  A code span's closer is looked up in a list of backtick runs by length, not scanned for.
  A link target's `)` is found with the same memoised search as the HTML terminators.
  The same test file compares the masking with a plain, quadratic reference.

## ADR-006: No new dependencies unless the gain is over-proportional

- **Status:** Accepted (PR #6 declined; `811a13b`); its release steps are *Superseded* by ADR-010
- **Context:**
  PR #6 fixed a real but cosmetic drift (`__version__` said 0.1.0 while the package was 0.2.0) by deriving the version from git tags.
  That needed `uv-dynamic-versioning` and four packages it pulls in.
  The cost:
  - single-maintainer projects;
  - a version cap that would strand Python 3.10;
  - builds that fail from tarballs or shallow clones;
  - unpinned build code running in the CI job that can mint a PyPI token.
- **Decision:**
  A new dependency, runtime or build-time, is accepted only if it improves functionality over-proportionally.
  The version lives only in `pyproject.toml`, and `__version__` reads it back via `importlib.metadata` from the standard library.

  The plugin imports markdown-it-py's HTML-block patterns (ADR-004) and its inline-HTML patterns (ADR-002).
  That is mdformat's own parser and always installed with it, so it adds no package.
  It is not declared separately, because mdformat pins the versions that work together.
- **Consequences:**
  A release means:
  1. bump the version in `pyproject.toml`;
  2. once all its issues are closed on Codeberg, mirror the repository to GitHub by hand (the Codeberg–GitHub integration is broken, so there is no automatic mirroring);
  3. tag the release, so that the GitHub workflow publishes it to PyPI via Trusted Publishing.

## ADR-007: How a sentence start is recognised

- **Status:** Accepted (PR #1 and follow-up `0d31698`)
- **Context:**
  The sentence regex ran on masked text, so a sentence opening with a code span, link or image was never seen.
  `[A-Z]` missed non-ASCII capitals.
  Because paragraphs are collapsed before they are re-broken, breaks that authors had written there were joined away.
- **Decision:**
  A regex finds the candidate positions, and `_starts_sentence` decides at each one:
  - opening markup is skipped (quotes, brackets, emphasis and code markers, curly quotes, `«`);
  - a code span always starts a sentence;
  - a link or image starts one if its label would;
  - a footnote reference never does;
  - anything else starts one if it begins with `str.isupper()` or `str.isdigit()`.

  Emphasis and strikethrough closers (`*`, `_`, `~`) may sit between the terminator and the space: `**A bold lead-in.** The rest.` ends a sentence at the `**`, in every punctuation style.
  They stay on the line that ends.

  The last rule needs Python code rather than a regex, because `re` has no Unicode uppercase class without the third-party `regex` package.
  The undotted `eg` and `ie` are default abbreviations, because a code span often follows them in technical prose.
- **Consequences:**
  Existing documents reformat on upgrade: in the review, 79 of 378 real-world Markdown files changed, and 192 of the 233 changes were correct.
  The next release needs a note saying so.

## ADR-008: External contributions are merged locally, and their code runs in a sandbox

- **Status:** Accepted (2026-11-15); its Codeberg context ("autodetect manual merge", no CI) is *Superseded* by ADR-010
- **Context:**
  Codeberg's "autodetect manual merge" is enabled.
  PRs can be stacked (#2 on #1), and squashing or rebasing the lower one makes the upper one conflict.
  The repository has no CI on Codeberg.
- **Decision:**
  External PRs are merged locally with `--no-ff` merge commits, not squash or rebase.
  That way Codeberg marks them merged after the push, and stacked PRs reduce to their own commits.
  Fix-ups go in separate commits on top.

  A contributor's code is run only after its diff has been read, and only in a sandbox without network or credentials.
  Before a push, the full test suite runs on the oldest and newest supported Python.
  A change to the break logic is also checked differentially, over generated paragraphs and real-world Markdown, for validity and idempotency.

## ADR-009: Upstream bugs are fixed upstream, not worked around here

- **Status:** Accepted (2026-11-16)
- **Context:**
  Commit `c7cb5da` escaped `~~~` on every line start of a paragraph, including lines the plugin never touches.
  That patched a bug in mdformat:
  its paragraph renderer has no escape for a tilde fence, so it drops a source `\~~~` and the line opens a code block.
  Vanilla mdformat fails the same way.
  Similarly, mdformat decodes character references (`&nbsp;` becomes U+00A0), which the plugin cannot and should not undo.
- **Decision:**
  A bug in an upstream tool (mdformat, markdown-it-py) is reported and fixed in that tool's repository, with a proposed patch.
  This repository adds a workaround only when a human explicitly asks for one.
  Such a workaround is recorded here with a link to the upstream report and the condition for removing it.

  The test for "workaround or not": would vanilla mdformat, without this plugin, show the same bug on the same input?
  - If so, it is upstream's.
  - If the plugin's own changes cause it (lines it creates or joins, whitespace it moves), fixing it is the plugin's job.
- **Consequences:**
  - `c7cb5da` is reverted (`859d06b`).
  - The plugin still escapes `~~~` on the lines it creates (ADR-004).
  - Patches are being prepared for mdformat: the missing tilde-fence escape, and keeping character references as written.

## ADR-010: GitHub is the canonical home

- **Status:** Accepted (2026-12-14)
- **Context:**
  Codeberg's [Terms of Use, § 2 (1) 7](https://codeberg.org/Codeberg/org/src/branch/main/TermsOfUse.md) state:

  > You must not share projects that mostly consist of code written by "generative AI"-tools (including services such as *Claude*, *OpenAI Codex*).

  This project is built with agentic coding, so it cannot stay on Codeberg.
  GitHub already ran the PyPI publish workflow; the code reached it through a manual mirror (ADR-006).
- **Decision:**
  GitHub hosts the code, issues, pull requests, and releases; the Codeberg repository is archived.
  - The 25 Codeberg commits after v0.2.0 came over unchanged, with the same commit IDs.
  - GitHub issues #1–#11 recreate the Codeberg issues and pull requests with the same numbers.
    Each one links to its Codeberg original and names its original author.
    References such as `(#7, #8, #9)` in commit messages and `PR #6` in this file still point to the right item.
  - The tests run on GitHub Actions for every pull request and every push to `main`, on Python 3.10 to 3.13.
  - The publish workflow runs the same tests first and publishes only if they pass.
    Only the publish job can mint a PyPI token (`id-token: write`); the test job cannot.
  - Maintainers merge external pull requests with merge commits (locally with `--no-ff`, or with GitHub's "Create a merge commit"), never squash or rebase, for the reason in ADR-008.
  - Workflows on pull requests from forks run only after a maintainer approves them.
    For that, the repository setting "Approval for running fork pull request workflows from contributors" (Settings, Actions, General) must be "Require approval for all external contributors".
    So a contributor's code runs only after its diff has been read, as ADR-008 requires.
    Unlike ADR-008's sandbox, a GitHub-hosted runner has network access; it gets no repository secrets, only a read-only `GITHUB_TOKEN`.
- **Consequences:**
  A release means:
  1. bump the version in `pyproject.toml` and add its entry to `CHANGELOG.md`;
  2. merge to `main` through a pull request;
  3. push the tag `v<version>`, so that the workflow tests and then publishes it to PyPI via Trusted Publishing;
  4. create the GitHub release from the `CHANGELOG.md` entry.
