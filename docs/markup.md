# Rich translation tag system

The rich-format databases in `sqlite/` keep the BAB's inline tag vocabulary
and extend it for poetry/list indentation, line structure, divine names and
Strong's numbers. Tags are stored directly in the canonical `verses.body`
column; section headings, psalm titles and speaker labels stay in the
per-verse `verses.heading` column.

> **Status:** the canonical files here are the source of truth. Consumers can
> strip tags for search/plain text or render the markup; the Bowser app
> renders the full vocabulary below (Strong's numbers are preserved in the
> database but hidden in the UI for now).

## Inline character markup

| Markup | Meaning | USFM source |
| --- | --- | --- |
| `<J>…</J>` | Words of Jesus (red letter) | `\wj` |
| `<nd>…</nd>` | Divine name / small-caps text preserved for future highlighting | `\nd`, `\+nd` (KJV `LORD`, `JEHOVAH`) |
| `<i>…</i>` | Italics, including supplied words | `\add`, `\+add`, `\it`, `\em`, `\tl`, `\qs`, `\fqa` |
| `<b>…</b>` | Bold | `\bd`, `\+bd` |
| `<w strong="H7225">…</w>` | Strong's-numbered word/phrase; the display text is inside the tag | `\w`, `\+w`, `\wh`, `\+wh` when a `strong="…"` attribute is present |
| `<sup>a</sup>` | Footnote / cross-reference anchor letter | generated from `\f` / `\x` |
| `<x>…</x>` | Cross-reference display text inside a note | `\ref …\|code\ref*`, `\xt`, `\xta` |
| `<h>…</h>` | Inline heading / speaker label occurring mid-verse | generated from headings, `\sp` |
| `<ann>…</ann>` | BAB inline annotation (BAB only) | BAB docx import |

Notes about inline markup:

- **Strong's numbers** are preserved on the words that carry them, e.g.
  `<w strong="H7225">beginning</w>`. Multi-word source tags stay one `<w>`
  wrapper around the phrase. The Strong's code is omitted from the visible
  text and may be hidden by a future reader UI; it must not be stripped from
  the prepared files. Unnumbered `\w`/`\+w` wrappers are dropped and only
  their display text remains. BSB, YLT and GNV carry no Strong's markup in
  their sources; WEB, KJV, ASV, RV, DRA and DBY do, including inside notes.
- `<w>` can nest inside `<J>`, `<i>` or `<b>` (for example red-letter words
  in KJV) and can appear inside `<note>` content.
- `\nd` / `\+nd` divine names are kept as `<nd>…</nd>` (nesting around
  `<w strong="…">` where applicable) so a future reader can highlight them.
  Small caps (`\sc`), `\bk`, `\sig`, `\k`, `\qt` and similar non-styled
  character markers are stripped to plain display text.
- Display text is XML-escaped for `&`, `<` and `>` (`&amp;`, `&lt;`, `&gt;`).
  Markup tags themselves remain literal.
- Trailing letters that eBible's KJV source leaves just outside a `\w*`
  marker (`afrai\w*d`, `give\w*n`) are absorbed into the word tag so a tag
  never splits a printed word while retaining its Strong's code.

## Paragraphs, lines and indentation

| Markup | Meaning | USFM source |
| --- | --- | --- |
| `<p/>` | A new prose paragraph starts with this verse | generated at a block start (`\p`, `\m`, `\nb`, poetry/list lines when a verse starts there) |
| `<br/>` | Line break within the current block | generated between lines, and before attached notes |
| `<q1>…</q4>` | Poetry line at indentation level 1–4 | `\q1`–`\q4` |
| `<qr>…</qr>` | Right-aligned poetry line | `\qr` |
| `<li1>…<li4>` | List item at indentation level 1–4 | `\li1`–`\li4` |
| `<lf>…</lf>` | Flush-left line (BSB source uses this for many non-poetry lines) | `\lf` |
| `<pc>…</pc>` | Centered paragraph line | `\pc` |
| `<pi1>…<pi3>` | Indented paragraph line | `\pi1`–`\pi3` |
| `<mi>…</mi>` | Margin-indented paragraph line | `\mi` |
| `<blank/>` | Stanza / blank line inside a verse | `\b` |

Line markers are **paired tags wrapping each line's text**, with lines joined
by `<br/>`. For example Psalm 23:1 in WEB begins:

```xml
<p/><q1><w strong="H3068">The</w> <w strong="H3068">LORD</w> …</q1><br/><q2>…</q2>
```

A `<p/>` is emitted only when a verse begins at a fresh block/line marker;
continuing verses rely on the folded paragraph reader. A `\b` before any
verse content is ignored; inside existing verse content it becomes
`<blank/>`. `\nb` is treated like `\p`.

## Headings

Verse headings live in `verses.heading`, not in the body. Depending on the
source, the heading column carries a quoted section heading, parallel
reference, psalm title, acrostic letter, book division or speaker label:

- `\s1`–`\s4`, `\ms`/`\ms1`–`\ms4`, `\d`, `\sp`, `\cl`, `\qa`, `\qc`
  accumulate as pending headings joined with ` — ` (the BAB convention).
- `\r` joins to the previous heading with a space; `\ref` inside it becomes
  its display text (the `|code` target is omitted).
- Consecutive `\qa`/`\qc` lines join with a space.
- Notes attached to a heading are given normal per-chapter letters, their
  `<sup>` anchors appear in the heading, and their full note text is placed
  in the verse's `<note>` block with the body notes.
- A heading encountered after verse text has already begun becomes an inline
  `<h>…</h>` line inside the verse body.

## Footnotes and cross-references

`\f` (footnote) and `\x` (cross-reference) are lettered sequentially per
chapter: `a, b, …, z, aa, ab, …`. The anchor is `<sup>letter</sup>` at the
point of the marker, and the note text is appended to the verse body after
the text under a single `<note>…</note>` block:

```xml
<q1>The LORD is my shepherd;<sup>a</sup></q1><br/><q2>I shall not want.</q2>
<br/><note>a (23:1) See <x>Revelation 7:17</x>.</note>
```

- Each note keeps its locator from `\fr` / `\xo` in parentheses, e.g.
  `a (23:1) …`, and preserves footnote detail from `\ft`, `\fq`, `\fv`,
  alternate translations (`\fqa` → italics), cross-reference prose
  (`\xt`/`\xta` → `<x>`) and Strong's words.
- Several notes on one verse are joined with `<br/>` inside the one
  `<note>` block: `a (locator) …<br/>b (locator) …`.
- Note content uses `<i>`, `<x>` and `<w strong="…">` as needed; note text is
  plain otherwise.
- `\fq` and `\fk` are kept as plain text, `\fqa` is italic, and `\fr`/`\xo`
  are folded into the locator prefix.
- A few source sentences lack whitespace after a note/style switch
  (`\f*Then`, `\f*\w God`, `\fqa x\ft y`); the importer restores a word
  boundary before prose while keeping punctuation tight.

## Canon and versification scope

All nine prepared editions carry the 66-book protocanon and no Apocrypha.
DRA is Vulgate-numbered and was trimmed to remove deuterocanonical additions
embedded in protocanonical books: Esther 10:4–13 and 11–16 are absent
(Ezra/Esther retains 10:1–3), Daniel 13–14 are absent, and Daniel 3:24–90 is
absent while Daniel 3 keeps verses 1–23 and 91–100. The numbering gap in
Daniel 3 is intentional and is not renumbered.

Verse gaps are legitimate throughout: BSB/WEB omit some disputed verses (for
example Mark 7:16, Acts 8:37) and DRA keeps its Vulgate gaps. Validation
checks books, contiguous chapters, unique ordered verses, and markup/note
consistency, but does not require verse numbers to be gapless.
