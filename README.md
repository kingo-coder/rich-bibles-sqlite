# rich-bibles-sqlite

Canonical rich-format, public-domain English Bible databases with structured
inline markup for red-letter words of Jesus, paragraphs and poetry line
breaks, italics, divine names, inline annotations, footnotes and
cross-references, plus Strong's-tagged words where the source supplies them.

Each translation is a standalone SQLite file in `sqlite/<id>.sqlite` using
the canonical schema version 4 described below. All ten editions carry the
66-book protocanon and no Apocrypha.

## Available databases

| File | id | Translation | Source | Red letter | Strong's | Notes / xrefs | Verses |
| --- | --- | --- | --- | --- | --- | --- | ---: |
| `sqlite/bab.sqlite` | `bab` | Berean Annotated Bible (BAB) | AnnotatedBible.com Word document (`bab.docx`) | yes | no | inline annotations, headings, 4,854 notes and crossrefs | 31,086 |
| `sqlite/kjv.sqlite` | `kjv` | King James Version (KJV, protocanon) | eBible `eng-kjv2006` | yes | yes (349,308 words) | 6,959 notes, divine names | 31,102 |
| `sqlite/bsb.sqlite` | `bsb` | Berean Standard Bible | BSB publisher USFM (`bereanbible.com/bsb_usfm.zip`) | yes | no source data | 4,854 notes, 1,582 xrefs | 31,086 |
| `sqlite/web.sqlite` | `web` | World English Bible | eBible `engwebp` | yes | yes (683,872 words) | 1,571 notes, 340 xrefs | 31,103 |
| `sqlite/asv.sqlite` | `asv` | American Standard Version | eBible `eng-asv` | no | yes (705,378 words) | 16 notes | 31,102 |
| `sqlite/rv.sqlite` | `rv` | Revised Version | eBible `eng-rv` | no | yes (714,786 words) | 16 notes | 31,102 |
| `sqlite/ylt.sqlite` | `ylt` | Young's Literal Translation | eBible `engylt` | no | no source data | plain text | 31,102 |
| `sqlite/dra.sqlite` | `dra` | Douay-Rheims 1899 American Edition | eBible `engDRA` | no | yes (662,465 words) | plain text | 31,156 |
| `sqlite/dby.sqlite` | `dby` | Darby Translation | eBible `engDBY` | no | yes (682,120 words) | 4,297 notes | 31,099 |
| `sqlite/gnv.sqlite` | `gnv` | Geneva Bible | eBible `enggnv` | no | no source data | plain text | 31,090 |

All sources are public domain; each database's `meta.license` records the
source-specific statement. Translations whose source has no `\wj` markup
(ASV, RV, YLT, DRA, DBY, GNV) carry no red-letter styling. BSB, YLT and GNV
carry no Strong's markup. KJV's `\nd` divine-name markings (`LORD`,
`JEHOVAH`) are preserved as `<nd>…</nd>` across body text, headings and notes.

DRA notes: the eBible DRA source uses Vulgate chapter/verse numbering and
contains deuterocanonical additions inside Esther and Daniel. Those additions
were removed to keep the 66-book canon: Esther 10:4–13 and 11–16, Daniel
13–14, and Daniel 3:24–90 (leaving Esther 10:1–3 and Daniel 3:1–23, 91–100).
The verse-number gap in Daniel 3 is deliberate. Other translations also
legitimately omit disputed verses; verse gaps are not treated as errors.

## Metadata manifest

`sqlite/metadata.json` lists every database for discovery and verification:

- `id`, `name` — translation id and display title
- `path` — file name relative to this `sqlite/` folder (`<id>.sqlite`)
- `created_at`, `updated_at` — publication and revision timestamps (ISO 8601 UTC)
- `size_bytes` — file size
- `sha256` — whole-file SHA-256 for download integrity
- `content_sha256` — verse-content hash from the database `meta` table

## Database schema

Every file is SQLite with three tables:

```sql
CREATE TABLE books (
  book_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  book_order INTEGER NOT NULL,
  usfm TEXT NOT NULL
);

CREATE TABLE verses (
  book_id TEXT NOT NULL,
  chapter INTEGER NOT NULL,
  verse_start INTEGER NOT NULL,
  verse_end INTEGER NOT NULL,
  body TEXT NOT NULL,
  heading TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (book_id, chapter, verse_start)
);

CREATE TABLE meta (
  meta_key TEXT PRIMARY KEY,
  meta_value TEXT NOT NULL
);
```

- `books.book_id` is the source's own code lowercased (`gen`, `1sam`,
  `john`); `book_order` is canonical order; `usfm` is the source code.
- A `verses` row is one text span: `verse_start..verse_end` usually matches a
  single verse, but a source may align one body span across several verses.
  Display text lives in `body` with inline tags; section headings, psalm
  titles, parallel references and speaker labels live in `heading`.
- `meta` keys: `id`, `source_id`, `title`, `language`, `versification`,
  `license`, `build_date`, `schema_version` (`4`), `content_sha256`, plus
  `verse_count` and `file_sha256` on published library copies.
- Display text is XML-escaped for `&`, `<` and `>` inside body/heading text;
  markup tags themselves remain literal. Unknown angle-bracket sequences in
  BAB annotations are literal reference text (e.g. `<Mat 19:4>`).

### Querying

```sh
sqlite3 sqlite/kjv.sqlite \
  "SELECT book_id, chapter, verse_start, body FROM verses
   WHERE book_id = 'john' AND chapter = 3 AND verse_start = 16;"

sqlite3 sqlite/bab.sqlite "SELECT meta_key, meta_value FROM meta;"
```

To turn a body/heading into plain text, strip the tags described in
[`docs/markup.md`](docs/markup.md), dropping footnote markers (`<sup>`) and
note blocks (`<note>…</note>`), and unescape the XML entities. Consumers that
want styled scripture should interpret the same tag vocabulary.

## Markup / tag system

See [`docs/markup.md`](docs/markup.md) for the complete tag vocabulary:

- inline character markup: `<J>`, `<nd>`, `<i>`, `<b>`,
  `<w strong="…">`, `<sup>`, `<x>`, `<h>`, and BAB `<ann>` annotations;
- paragraphs and lines: `<p/>`, `<br/>`, `<q1>`–`<q4>`, `<qr>`,
  `<li1>`–`<li4>`, `<lf>`, `<pc>`, `<pi1>`–`<pi3>`, `<mi>`, `<blank/>`;
- footnotes and cross-references: per-chapter letters, `<note>`, `<x>`,
  locators and alternate translations.

## Regenerating

`tools/import_usfm.py` accepts either a USFM directory or a zip of `.usfm`
files and emits the intermediate source schema. The eBible archives are
`https://ebible.org/Scriptures/<id>_usfm.zip` (`engwebp`, `eng-kjv2006`,
`eng-asv`, `eng-rv`, `engylt`, `engDRA`, `engDBY`, `enggnv`); BSB is
`https://bereanbible.com/bsb_usfm.zip`.

```sh
python3 tools/import_usfm.py --id web --source /path/to/engwebp_usfm.zip \
  --out /tmp/web-source.sqlite
```

The canonical `sqlite/<id>.sqlite` files are published from that source
schema with deterministic hashing (schema version 4); `tools/import_bab.py`
prepares the BAB from `bab.docx` (`python3 tools/import_bab.py bab.docx
out.sqlite`). The importer fails loudly on unknown markers/book codes and
validates 66 books, chapter contiguity, verse order and uniqueness, and note
markup.
