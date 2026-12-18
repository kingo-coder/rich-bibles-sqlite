#!/usr/bin/env python3
"""Imports a USFM translation into the source sqlite schema that
`tool/publish_translation.dart` reads.

Usage:
  python3 tool/import_usfm.py --id <translation-id> --source <usfm-dir-or-zip> \
      --out <source.sqlite>

The importer is deliberately limited to the 66-book protocanon: front
matter, glossaries, and apocryphal books are skipped, and the deuterocanonical
insertions embedded in the Vulgate Esther/Daniel chapters (present in DRA) are
removed too. Book codes are mapped to the app's book ids (MAT -> Matt,
PSA -> Ps, SNG -> Song, ...) in canonical order.

The source schema is the same one `tool/import_bab.py` writes:
`metadata(key, value_json)`, `books(code, sequence, title)`, and
`verses(id, book, chapter, verse_start, chapter_end, verse_end, text, heading)`.

Verse text carries inline markup. It keeps the BAB vocabulary and adds line
markers for poetry and lists (see `docs/translations/markup.md`):

  <J>…</J>        words of Jesus (USFM \\wj)
  <nd>…</nd>      divine name / small-caps text (USFM \\nd; kept for future styling)
  <i>…</i>        italics (USFM \\add supplied words, \\it, \\tl, \\qs, ...)
  <b>…</b>        bold (USFM \\bd)
  <w strong="H7225">…</w>
                  Strong's-numbered word (display text + original
                  Strong's code; USFM \\w / \\+w / \\wh / \\+wh)
  <sup>…</sup>    footnote / cross-reference marker letter
  <x>…</x>        cross-reference link inside a footnote
  <h>…</h>        inline heading (e.g. a speaker label inside a verse)
  <note>…</note>  chapter footnotes attached to their verse
  <p/>            a new prose paragraph begins with this verse
  <br/>           a line break within the current block
  <q1>…<q4>       a poetry line at indentation level 1–4
  <qr>…</qr>      a right-aligned poetry line (USFM \\qr)
  <li1>…<li4>     a list item at indentation level 1–4
  <lf>…</lf>      a flush-left line (USFM \\lf, used by the BSB source)
  <pc>…</pc>      a centered paragraph line (USFM \\pc)
  <pi1>…<pi3>     an indented paragraph line (USFM \\pi1–\\pi3)
  <mi>…</mi>      a margin-indented paragraph line (USFM \\mi)
  <blank/>        a stanza/blank line (USFM \\b)

Section headings, parallel references, psalm titles, acrostic letters and
speaker labels go into the per-verse `heading` column, joined with ' — '
(BAB's convention). Footnotes are lettered per chapter (a…z, aa…), and a note
keeps its USFM reference locator, alternate translations, verse numbers, and
cross-reference links.

Only the Python standard library is used.
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import zipfile

# (human title, app book code) in canonical order — matches tool/import_bab.py.
BOOKS = [
    ("Genesis", "Gen"),
    ("Exodus", "Exod"),
    ("Leviticus", "Lev"),
    ("Numbers", "Num"),
    ("Deuteronomy", "Deut"),
    ("Joshua", "Josh"),
    ("Judges", "Judg"),
    ("Ruth", "Ruth"),
    ("1 Samuel", "1Sam"),
    ("2 Samuel", "2Sam"),
    ("1 Kings", "1Kgs"),
    ("2 Kings", "2Kgs"),
    ("1 Chronicles", "1Chr"),
    ("2 Chronicles", "2Chr"),
    ("Ezra", "Ezra"),
    ("Nehemiah", "Neh"),
    ("Esther", "Esth"),
    ("Job", "Job"),
    ("Psalm", "Ps"),
    ("Proverbs", "Prov"),
    ("Ecclesiastes", "Eccl"),
    ("Song of Solomon", "Song"),
    ("Isaiah", "Isa"),
    ("Jeremiah", "Jer"),
    ("Lamentations", "Lam"),
    ("Ezekiel", "Ezek"),
    ("Daniel", "Dan"),
    ("Hosea", "Hos"),
    ("Joel", "Joel"),
    ("Amos", "Amos"),
    ("Obadiah", "Obad"),
    ("Jonah", "Jonah"),
    ("Micah", "Mic"),
    ("Nahum", "Nah"),
    ("Habakkuk", "Hab"),
    ("Zephaniah", "Zeph"),
    ("Haggai", "Hag"),
    ("Zechariah", "Zech"),
    ("Malachi", "Mal"),
    ("Matthew", "Matt"),
    ("Mark", "Mark"),
    ("Luke", "Luke"),
    ("John", "John"),
    ("Acts", "Acts"),
    ("Romans", "Rom"),
    ("1 Corinthians", "1Cor"),
    ("2 Corinthians", "2Cor"),
    ("Galatians", "Gal"),
    ("Ephesians", "Eph"),
    ("Philippians", "Phil"),
    ("Colossians", "Col"),
    ("1 Thessalonians", "1Thess"),
    ("2 Thessalonians", "2Thess"),
    ("1 Timothy", "1Tim"),
    ("2 Timothy", "2Tim"),
    ("Titus", "Titus"),
    ("Philemon", "Phlm"),
    ("Hebrews", "Heb"),
    ("James", "Jas"),
    ("1 Peter", "1Pet"),
    ("2 Peter", "2Pet"),
    ("1 John", "1John"),
    ("2 John", "2John"),
    ("3 John", "3John"),
    ("Jude", "Jude"),
    ("Revelation", "Rev"),
]

APP_CODE_TO_ORDER = {code: index + 1 for index, (_, code) in enumerate(BOOKS)}
APP_CODE_TO_TITLE = {code: name for name, code in BOOKS}

USFM_TO_APP = {
    "GEN": "Gen",
    "EXO": "Exod",
    "LEV": "Lev",
    "NUM": "Num",
    "DEU": "Deut",
    "JOS": "Josh",
    "JDG": "Judg",
    "RUT": "Ruth",
    "1SA": "1Sam",
    "2SA": "2Sam",
    "1KI": "1Kgs",
    "2KI": "2Kgs",
    "1CH": "1Chr",
    "2CH": "2Chr",
    "EZR": "Ezra",
    "NEH": "Neh",
    "EST": "Esth",
    "JOB": "Job",
    "PSA": "Ps",
    "PRO": "Prov",
    "ECC": "Eccl",
    "SNG": "Song",
    "ISA": "Isa",
    "JER": "Jer",
    "LAM": "Lam",
    "EZK": "Ezek",
    "DAN": "Dan",
    "HOS": "Hos",
    "JOL": "Joel",
    "AMO": "Amos",
    "OBA": "Obad",
    "JON": "Jonah",
    "MIC": "Mic",
    "NAM": "Nah",
    "HAB": "Hab",
    "ZEP": "Zeph",
    "HAG": "Hag",
    "ZEC": "Zech",
    "MAL": "Mal",
    "MAT": "Matt",
    "MRK": "Mark",
    "LUK": "Luke",
    "JHN": "John",
    "ACT": "Acts",
    "ROM": "Rom",
    "1CO": "1Cor",
    "2CO": "2Cor",
    "GAL": "Gal",
    "EPH": "Eph",
    "PHP": "Phil",
    "COL": "Col",
    "1TH": "1Thess",
    "2TH": "2Thess",
    "1TI": "1Tim",
    "2TI": "2Tim",
    "TIT": "Titus",
    "PHM": "Phlm",
    "HEB": "Heb",
    "JAS": "Jas",
    "1PE": "1Pet",
    "2PE": "2Pet",
    "1JN": "1John",
    "2JN": "2John",
    "3JN": "3John",
    "JUD": "Jude",
    "REV": "Rev",
}

assert len(USFM_TO_APP) == 66
assert set(USFM_TO_APP.values()) == set(APP_CODE_TO_ORDER)

# Vulgate chapters/verses that carry deuterocanonical additions inside books
# that are otherwise protocanonical (DRA Esther 10:4–13, 11–16; Daniel 3:24–90
# Song of the Three, 13–14 Susanna/Bel). The 66-book canon keeps the books and
# their protocanonical chapters but not these additions. No other source here
# carries verses in these ranges.
TRIM_CHAPTERS = {"Esth": 10, "Dan": 12}
TRIM_VERSES = {("Esth", 10): (4, 10**9), ("Dan", 3): (24, 90)}

PROFILES = {
    "bsb": {
        "title": "Berean Standard Bible (BSB)",
        "source_id": "publisher-bsb-usfm",
        "license": "Public domain — Berean Standard Bible is dedicated to the "
        "public domain (bereanbible.com).",
        "versification": "USFM (publisher BSB; 66-book canon; Psalm "
        "superscriptions and acrostic letters as headings)",
    },
    "web": {
        "title": "World English Bible (WEB)",
        "source_id": "ebible-engwebp",
        "license": "Public domain — eBible.org (engwebp).",
        "versification": "USFM (eBible engwebp; 66-book canon; Psalm "
        "superscriptions as headings)",
    },
    "kjv": {
        "title": "King James Version (KJV)",
        "source_id": "ebible-eng-kjv2006",
        "license": "Public domain — eBible.org (eng-kjv2006 protocanon edition).",
        "versification": "USFM (eBible eng-kjv2006; 66-book canon; Psalm "
        "superscriptions as headings)",
    },
    "asv": {
        "title": "American Standard Version (ASV)",
        "source_id": "ebible-eng-asv",
        "license": "Public domain — eBible.org (eng-asv).",
        "versification": "USFM (eBible eng-asv; 66-book canon; Psalm "
        "superscriptions as headings)",
    },
    "rv": {
        "title": "Revised Version (RV)",
        "source_id": "ebible-eng-rv",
        "license": "Public domain — eBible.org (eng-rv).",
        "versification": "USFM (eBible eng-rv; 66-book canon; Psalm "
        "superscriptions as headings)",
    },
    "ylt": {
        "title": "Young's Literal Translation (YLT)",
        "source_id": "ebible-engylt",
        "license": "Public domain — eBible.org (engylt).",
        "versification": "USFM (eBible engylt; 66-book canon)",
    },
    "dra": {
        "title": "Douay-Rheims 1899 American Edition (DRA)",
        "source_id": "ebible-engDRA",
        "license": "Public domain — eBible.org (engDRA).",
        "versification": "USFM (eBible engDRA; 66-book canon; "
        "deuterocanonical additions in Esther 10:4–13, 11–16 and Daniel "
        "3:24–90, 13–14 removed; Daniel 3 keeps Vulgate numbering 1–23, 91–100)",
    },
    "dby": {
        "title": "Darby Translation (DBY)",
        "source_id": "ebible-engDBY",
        "license": "Public domain — eBible.org (engDBY).",
        "versification": "USFM (eBible engDBY; 66-book canon; Psalm "
        "superscriptions as headings)",
    },
    "gnv": {
        "title": "Geneva Bible (GNV)",
        "source_id": "ebible-enggnv",
        "license": "Public domain — eBible.org (enggnv).",
        "versification": "USFM (eBible enggnv; 66-book canon)",
    },
}

BUILD_DATE = "2026-12-15"

MARKER_RE = re.compile(r"\\([+A-Za-z0-9]+)(\*?)")
STRONG_RE = re.compile(r'\|strong="[^"]*"')
SPACE_RE = re.compile(r"\s+")
MULTI_SPACE_RE = re.compile(r" {2,}")

# Structural line-leading markers.
HEADER_IGNORE = {
    "id",
    "ide",
    "h",
    "toc1",
    "toc2",
    "toc3",
    "mt1",
    "mt2",
    "mt3",
    "rem",
    "sts",
}
HEADING_MARKERS = {
    "s1": "section",
    "s2": "section",
    "s3": "section",
    "s4": "section",
    "ms": "section",
    "ms1": "section",
    "ms2": "section",
    "ms3": "section",
    "ms4": "section",
    "r": "ref",
    "d": "d",
    "sp": "sp",
    "cl": "cl",
    "qa": "qa",
    "qc": "qc",
}
# Block markers: tag -> line-marker vocabulary name (None = plain prose line).
BLOCK_MARKERS = {
    "p": None,
    "m": None,
    "nb": None,
    "q1": "q1",
    "q2": "q2",
    "q3": "q3",
    "q4": "q4",
    "qr": "qr",
    "li1": "li1",
    "li2": "li2",
    "li3": "li3",
    "li4": "li4",
    "lf": "lf",
    "pc": "pc",
    "pi1": "pi1",
    "pi2": "pi2",
    "pi3": "pi3",
    "mi": "mi",
}

# Inline character markers. Values are the markup mark they toggle; an entry
# of None means the marker is stripped while its text stays.
MARK_STYLES = {
    "wj": "J",
    "nd": "nd",
    "+nd": "nd",
    "add": "i",
    "+add": "i",
    "it": "i",
    "+it": "i",
    "em": "i",
    "+em": "i",
    "tl": "i",
    "+tl": "i",
    "qs": "i",
    "+qs": "i",
    "fqa": "i",
    "bd": "b",
    "+bd": "b",
    "ref": "x",
}
WORD_MARKERS = {"w", "+w", "wh", "+wh"}
NO_STYLE_MARKERS = {
    "sc",
    "+sc",
    "bk",
    "+bk",
    "sig",
    "+sig",
    "k",
    "+k",
    "qt",
    "+qt",
}
# Order of the static inline tags when tags overlap; the dynamic <w …> tag
# sits between <i> and <x>.
TAG_ORDER = [("J", "J"), ("nd", "nd"), ("b", "b"), ("i", "i"), ("x", "x")]
NOTE_TAG_ORDER = [("nd", "nd"), ("i", "i"), ("x", "x")]
STRONG_ATTR_RE = re.compile(r'strong="([^"]*)"')

# Note content markers. Non-star markers switch the current note style:
# 'locator' text is kept as the note's reference prefix, 'italic' text is
# wrapped in <i>, 'xref' text in <x>, and 'plain' text stays plain.
NOTE_SWITCH = {
    "fr": "locator",
    "xo": "locator",
    "ft": "plain",
    "fq": "plain",
    "fk": "plain",
    "fv": "plain",
    "xt": "xref",
    "xta": "xref",
    "fqa": "italic",
}
NOTE_PAIRED = {
    "ref": "xref",
    "nd": "divine",
    "+nd": "divine",
    "add": "italic",
    "+add": "italic",
    "it": "italic",
    "+it": "italic",
    "em": "italic",
    "+em": "italic",
    "tl": "italic",
    "+tl": "italic",
}
NOTE_IGNORED = NO_STYLE_MARKERS | {"fq", "fk"}


class ImportErrorWithContext(Exception):
    pass


def tokenize(line):
    """Splits one USFM line into ('t', text) and ('m', name, star) tokens."""
    tokens = []
    pos = 0
    for match in MARKER_RE.finditer(line):
        if match.start() > pos:
            tokens.append(("t", line[pos : match.start()]))
        tokens.append(("m", match.group(1), match.group(2) == "*"))
        pos = match.end()
    if pos < len(line):
        tokens.append(("t", line[pos:]))
    # USFM puts one space after an opening marker as a delimiter, not content.
    # Drop that single space so tags don't capture leading whitespace; a
    # closing marker's following space is real text and stays.
    for index in range(len(tokens) - 1):
        tok = tokens[index]
        nxt = tokens[index + 1]
        if tok[0] == "m" and not tok[2] and nxt[0] == "t" and nxt[1].startswith(" "):
            tokens[index + 1] = ("t", nxt[1][1:])
    return tokens


def annotate_numbers(tokens, where):
    """Folds `\\v N` / `\\c N` markers and their numbers into ('num', kind, N)."""
    out = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok[0] == "m" and not tok[2] and tok[1] in ("v", "c"):
            if i + 1 >= len(tokens) or tokens[i + 1][0] != "t":
                raise ImportErrorWithContext(f"{where}: \\{tok[1]} without a number")
            text = tokens[i + 1][1]
            match = re.match(r"^\s*(\d+)(.*)$", text, re.S)
            if not match:
                raise ImportErrorWithContext(
                    f"{where}: \\{tok[1]} has no numeric argument: {text[:40]!r}"
                )
            out.append(("num", tok[1], int(match.group(1))))
            rest = match.group(2)
            if rest:
                out.append(("t", rest))
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def skip_delimiter_space(tokens):
    """Drops the single space separating a line marker from what follows."""
    if tokens and tokens[0][0] == "t" and not tokens[0][1].strip():
        return tokens[1:]
    return tokens


def trim_items(items):
    """Trims outer whitespace from (text, marks, strong) items."""
    items = [(text, marks, strong) for text, marks, strong in items if text]
    while items and not items[0][0].strip():
        items.pop(0)
    if items:
        text, marks, strong = items[0]
        items[0] = (text.lstrip(), marks, strong)
    while items and not items[-1][0].strip():
        items.pop()
    if items:
        text, marks, strong = items[-1]
        items[-1] = (text.rstrip(), marks, strong)
    return items


def escape_attr(value):
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def escape_text(value):
    """Escapes display text for the markup vocabulary (tags stay literal)."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def emit_tagged(items, tag_order):
    """Emits (text, marks, strong) items as balanced tag markup.

    `<w strong="…">` wraps a word only when a Strong's number was present;
    unnumbered `\\w`/`\\+w` wrappers disappear and leave their display text.
    Edge whitespace is moved outside the tags it does not belong to, while
    spaces between two words inside the same style stay inside that style.
    """
    # Merge adjacent items sharing the same formatting so phrase-level styles
    # stay in one tag run.
    merged = []
    for text, marks, strong in items:
        if not text:
            continue
        if merged and merged[-1][1] == marks and merged[-1][2] == strong:
            merged[-1] = (merged[-1][0] + text, marks, strong)
        else:
            merged.append((text, marks, strong))

    expanded = []
    for index, (text, marks, strong) in enumerate(merged):
        prev = merged[index - 1] if index > 0 else None
        nxt = merged[index + 1] if index + 1 < len(merged) else None
        prev_marks = prev[1] if prev else frozenset()
        next_marks = nxt[1] if nxt else frozenset()
        if not text.strip():
            # A space between two runs keeps only the formatting both sides
            # share, so a nested tag closes before the space while an outer
            # style stays open across it.
            keep = prev_marks & next_marks if prev and nxt else frozenset()
            expanded.append((text, keep, None))
            continue
        leading = text[: len(text) - len(text.lstrip())]
        trailing = text[len(text.rstrip()) :]
        if not leading and not trailing:
            expanded.append((text, marks, strong))
            continue
        core = text.strip()
        if leading:
            lead_marks = (prev_marks & marks) if prev else frozenset()
            expanded.append((leading, lead_marks, None))
        expanded.append((core, marks, strong))
        if trailing:
            trail_marks = (marks & next_marks) if nxt else frozenset()
            expanded.append((trailing, trail_marks, None))

    out = []
    stack = []  # list of (tag_name, opener, closer)
    for text, marks, strong in expanded:
        wanted = []
        for tag, mark in tag_order:
            if mark in marks:
                if tag == "x":
                    if strong:
                        wanted.append(
                            ("w", f'<w strong="{escape_attr(strong)}">', "</w>")
                        )
                    wanted.append(("x", "<x>", "</x>"))
                else:
                    wanted.append((tag, f"<{tag}>", f"</{tag}>"))
        if strong and not any(tag == "w" for tag, _, _ in wanted):
            # Place <w> just before <x> (or at the end without <x>).
            insert_at = len(wanted)
            for index, (tag, _, _) in enumerate(wanted):
                if tag == "x":
                    insert_at = index
                    break
            wanted.insert(
                insert_at, ("w", f'<w strong="{escape_attr(strong)}">', "</w>")
            )
        common = 0
        while (
            common < len(stack)
            and common < len(wanted)
            and stack[common][0] == wanted[common][0]
            and stack[common][1] == wanted[common][1]
        ):
            common += 1
        for _, _, closer in reversed(stack[common:]):
            out.append(closer)
        for _, opener, _ in wanted[common:]:
            out.append(opener)
        stack = wanted
        out.append(text)
    for _, _, closer in reversed(stack):
        out.append(closer)
    markup = "".join(out)
    # A few eBible KJV word tags close mid-word ("afrai\w*d", "give\w*n").
    # Extend the word tag over the immediately adjacent letters so the tag
    # never splits a printed word while still carrying its Strong's number.
    while True:
        merged_markup = re.sub(
            r'(<w strong="[^"]+">[^<]*)</w>([A-Za-z]+)', r"\1\2</w>", markup
        )
        if merged_markup == markup:
            return markup
        markup = merged_markup


def base26_letters(number):
    """1 -> a, 26 -> z, 27 -> aa, ..."""
    letters = ""
    while number > 0:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("a") + remainder) + letters
    return letters


class NoteConverter:
    """Converts the tokens inside a \\f…\\f* or \\x…\\x block to note markup."""

    def __init__(self, tokens, where):
        self.tokens = tokens
        self.where = where

    def convert(self):
        locator = []
        chunks = []
        base = "plain"
        stack = []  # (marker-name, previous-base)
        active_words = []  # dicts with 'strong'
        seen_marker = False
        boundary = False
        last_char = ""

        def finish_plain(style, text, strong=None):
            nonlocal boundary, last_char
            if not text:
                return
            if boundary:
                if text.strip():
                    if (
                        last_char
                        and not last_char.isspace()
                        and not text[0].isspace()
                        and text[0].isalnum()
                    ):
                        # USFM style switches (`\fqa x\ft y`) have a delimiter
                        # space after the new marker that disappears; restore
                        # the word boundary when prose continues with a word,
                        # but not before punctuation (`\ft ;`, `\ft ,`).
                        text = " " + text
                boundary = False
            text = escape_text(text)
            if style == "locator":
                locator.append(text)
            elif style == "italic":
                chunks.append((text, frozenset({"i"}), strong))
            elif style == "divine":
                chunks.append((text, frozenset({"nd"}), strong))
            elif style == "xref":
                chunks.append((text, frozenset({"x"}), None))
            else:
                chunks.append((text, frozenset(), strong))
            last_char = text[-1]

        def pop_word():
            if active_words:
                active_words.pop()

        for tok in self.tokens:
            if tok[0] == "t":
                text = tok[1].replace("\u00a0", " ")
                strong = None
                word_active = bool(active_words)
                if word_active:
                    if "|" in text:
                        display, attrs = text.split("|", 1)
                        match = STRONG_ATTR_RE.search(attrs)
                        if match:
                            active_words[-1]["strong"] = match.group(1)
                        text = display
                    if base == "xref" or any(name == "ref" for name, _ in stack):
                        text = text.split("|", 1)[0]
                    strong = active_words[-1].get("strong")
                elif base == "xref" or any(name == "ref" for name, _ in stack):
                    text = text.split("|", 1)[0]
                if not seen_marker and text.strip() in ("", "+", "°", "*"):
                    continue
                text = SPACE_RE.sub(" ", text)
                if base == "locator" or base == "xref":
                    strong = None
                finish_plain(base, text, strong)
                continue
            _, name, star = tok
            if name in WORD_MARKERS:
                seen_marker = True
                if star:
                    pop_word()
                else:
                    active_words.append({"strong": None})
                continue
            if star:
                if name in NOTE_SWITCH:
                    # Unclosed switches usually stay until the next switch;
                    # an explicit closing marker returns to plain text.
                    if base == NOTE_SWITCH[name]:
                        base = "plain"
                    boundary = True
                    continue
                if name == "ref" or name in NOTE_PAIRED:
                    for index in range(len(stack) - 1, -1, -1):
                        if stack[index][0] == name:
                            base = stack[index][1]
                            del stack[index:]
                            break
                    continue
                # Closing marker of an ignored wrapper or an unclosed style.
                continue
            if name in NOTE_SWITCH:
                seen_marker = True
                base = NOTE_SWITCH[name]
                boundary = True
            elif name in NOTE_PAIRED:
                seen_marker = True
                stack.append((name, base))
                base = NOTE_PAIRED[name]
            elif name in NOTE_IGNORED or name in MARK_STYLES:
                seen_marker = True
                # Non-styled wrappers (\\bd, small-caps aliases, etc.) inside
                # a note leave their display text plain.
                continue
            elif name in ("f", "x"):
                raise ImportErrorWithContext(
                    f"{self.where}: nested note marker \\{name}"
                )
            else:
                raise ImportErrorWithContext(
                    f"{self.where}: unknown note marker \\{name}"
                )

        locator_text = MULTI_SPACE_RE.sub(" ", "".join(locator)).strip()
        content_items = trim_items(chunks)
        content = emit_tagged(content_items, NOTE_TAG_ORDER)
        content = MULTI_SPACE_RE.sub(" ", content).strip()
        if locator_text and content:
            return f"({locator_text}) {content}"
        if locator_text:
            return f"({locator_text})"
        return content


class BookParser:
    def __init__(self, book_code, book_title, text, diagnostics):
        self.book_code = book_code
        self.book_title = book_title
        self.text = text
        self.diagnostics = diagnostics
        self.chapters = []
        self.chapter = None
        self.verse = None
        self.note_index = 0
        self.current_line = None
        self.next_line_marker = None
        self.pending_block_marker = False
        self.pending_blank = False
        self.pending_headings = []  # dicts: kind, text, notes
        self.active_marks = {}  # mark -> depth
        self.active_words = []  # dicts: name, strong

    # -- diagnostics -------------------------------------------------------

    def log(self, message):
        self.diagnostics.append(f"{self.book_code} {message}")

    def where(self, line_number=None):
        chapter = self.chapter["number"] if self.chapter else "?"
        verse = self.verse["number"] if self.verse else "?"
        base = f"{self.book_code} {chapter}:{verse}"
        if line_number is not None:
            base += f" (line {line_number})"
        return base

    # -- structure ---------------------------------------------------------

    def parse(self):
        for line_number, raw_line in enumerate(self.text.splitlines(), 1):
            line = raw_line.strip()
            if not line:
                continue
            where = self.where(line_number)
            tokens = annotate_numbers(tokenize(line), where)
            if not tokens:
                continue
            first = tokens[0]
            if first[0] == "num":
                if first[1] == "c":
                    self.start_chapter(first[2])
                else:
                    self.start_verse(first[2])
                self.process_text_tokens(skip_delimiter_space(tokens[1:]), where)
                continue
            if first[0] != "m":
                raise ImportErrorWithContext(
                    f"{where}: line does not start with a marker: {line[:50]!r}"
                )
            tag, star = first[1], first[2]
            if star:
                raise ImportErrorWithContext(
                    f"{where}: line starts with closing marker \\{tag}*"
                )
            if tag in HEADER_IGNORE:
                continue
            if tag == "b":
                self.handle_blank()
                self.process_text_tokens(skip_delimiter_space(tokens[1:]), where)
                continue
            if tag in HEADING_MARKERS:
                self.flush_line()
                self.process_heading_tokens(
                    HEADING_MARKERS[tag], skip_delimiter_space(tokens[1:]), where
                )
                continue
            if tag in BLOCK_MARKERS:
                self.handle_block_marker(tag)
                self.process_text_tokens(skip_delimiter_space(tokens[1:]), where)
                continue
            raise ImportErrorWithContext(f"{where}: unknown line marker \\{tag}")

        self.finish_book()
        return self.chapters

    def start_chapter(self, number):
        self.flush_line()
        self.flush_verse()
        self.chapter = {"number": number, "verses": []}
        self.chapters.append(self.chapter)
        self.note_index = 0
        self.pending_block_marker = True
        self.pending_blank = False
        self.next_line_marker = None

    def start_verse(self, number):
        if self.chapter is None:
            raise ImportErrorWithContext(
                f"{self.book_code}: verse {number} before chapter"
            )
        if self.verse is not None and self.verse["number"] == number:
            raise ImportErrorWithContext(
                f"{self.book_code} {self.chapter['number']}: verse {number} repeated"
            )
        if any(v["number"] == number for v in self.chapter["verses"]):
            raise ImportErrorWithContext(
                f"{self.book_code} {self.chapter['number']}: verse {number} repeated"
            )
        self.flush_line()
        self.flush_verse()
        self.verse = {
            "number": number,
            "heading": "",
            "lines": [],
            "notes": [],
            "paragraph_start": bool(self.pending_block_marker),
        }
        self.pending_blank = False

    def flush_line(self):
        if self.current_line is None:
            return
        line = self.current_line
        self.current_line = None
        if not line["items"]:
            return
        if self.verse is None:
            return
        self.verse["lines"].append(line)

    def flush_verse(self):
        if self.verse is None:
            return
        verse = self.verse
        self.verse = None
        if not verse["lines"] and not verse["heading"] and not verse["notes"]:
            self.log(f"{verse['number']}: empty verse skipped")
            return
        self.chapter["verses"].append(verse)

    def finish_book(self):
        self.flush_line()
        if self.pending_headings and self.verse is not None:
            self.flush_pending_headings()
        if self.pending_headings:
            # Headings with no verse to attach to: drop with a warning.
            text = " / ".join(h["text"] for h in self.pending_headings if h["text"])
            if text:
                self.log(f"unattached headings dropped: {text!r}")
            self.pending_headings = []
        self.flush_verse()
        if self.chapter is not None:
            # Flush chapter into chapters already registered as dict.
            pass

    # -- block/line handling ----------------------------------------------

    def handle_block_marker(self, tag):
        self.flush_line()
        self.next_line_marker = BLOCK_MARKERS[tag]
        self.pending_block_marker = True

    def handle_blank(self):
        self.flush_line()
        self.pending_block_marker = True
        self.next_line_marker = None
        self.pending_blank = True

    def ensure_line(self):
        if self.current_line is not None:
            return
        if self.verse is None:
            if self.chapter is None:
                return
            raise ImportErrorWithContext(
                f"{self.book_code} {self.chapter['number']}: text before a verse marker"
            )
        if self.pending_blank and self.verse["lines"]:
            self.verse["lines"].append({"marker": "blank", "items": []})
        self.pending_blank = False
        marker = self.next_line_marker if self.pending_block_marker else None
        self.current_line = {"marker": marker, "items": []}
        self.pending_block_marker = False
        self.next_line_marker = None

    def verse_has_content(self):
        return self.current_line is not None or (
            self.verse is not None and bool(self.verse["lines"])
        )

    def flush_pending_headings(self):
        if not self.pending_headings or self.verse is None:
            return
        entries = self.pending_headings
        self.pending_headings = []
        notes = []
        for entry in entries:
            notes.extend(entry["notes"])
        # Heading text is attached to a verse that has not started its body
        # yet; otherwise the heading happened mid-verse and stays inline.
        if not self.verse_has_content() and not self.verse["heading"]:
            self.verse["heading"] = join_headings(entries)
            self.verse["notes"].extend(notes)
            return
        self.flush_line()
        for entry in entries:
            text = entry["text"].strip()
            if text:
                self.verse["lines"].append(
                    {"marker": "h", "items": [(text, frozenset(), None)]}
                )
        self.verse["notes"].extend(notes)

    # -- notes ------------------------------------------------------------

    def next_note_letter(self):
        if self.chapter is None:
            raise ImportErrorWithContext(f"{self.book_code}: note before chapter")
        self.note_index += 1
        return base26_letters(self.note_index)

    def parse_note(self, tokens, where):
        letter = self.next_note_letter()
        body = NoteConverter(tokens, where).convert()
        full = f"{letter} {body}".rstrip()
        return letter, full

    # -- text mode --------------------------------------------------------

    def current_marks(self):
        return frozenset(mark for mark, depth in self.active_marks.items() if depth > 0)

    def current_strong(self):
        if not self.active_words:
            return None
        return self.active_words[-1].get("strong")

    def append_text(self, text):
        if not text:
            return
        if self.verse is None and not text.strip():
            return
        # A heading that precedes the first content of a verse becomes the
        # verse heading; a heading met mid-verse flushes inline.
        if self.pending_headings:
            self.flush_pending_headings()
        if self.chapter is None:
            return
        if self.verse is None:
            raise ImportErrorWithContext(
                f"{self.book_code} {self.chapter['number']}: text before a verse marker"
            )
        text = text.replace("\u00a0", " ")
        strong = None
        if self.active_words:
            if "|" in text:
                display, attrs = text.split("|", 1)
                match = STRONG_ATTR_RE.search(attrs)
                if match:
                    self.active_words[-1]["strong"] = match.group(1)
                text = display
            strong = self.current_strong()
        marks = self.current_marks()
        if "x" in marks:
            text = text.split("|", 1)[0]
        text = escape_text(SPACE_RE.sub(" ", text))
        if not text:
            return
        self.ensure_line()
        self.current_line["items"].append((text, marks, strong))

    def process_text_tokens(self, tokens, where):
        i = 0
        after_note = False
        while i < len(tokens):
            tok = tokens[i]
            if tok[0] == "t":
                text = tok[1]
                if (
                    after_note
                    and text
                    and not text[0].isspace()
                    and text[0].isalnum()
                ):
                    # A closing note marker adjacent to the next word
                    # (`\f … \f*Then`, `\f … \f*\w God`) has no space in a
                    # few sources; the superscript anchor should still be
                    # followed by a space before prose continues.
                    text = " " + text
                after_note = False
                self.append_text(text)
                i += 1
                continue
            if tok[0] == "num":
                if tok[1] == "c":
                    self.start_chapter(tok[2])
                else:
                    self.start_verse(tok[2])
                i += 1
                continue
            _, name, star = tok
            if name in WORD_MARKERS:
                if star:
                    for index in range(len(self.active_words) - 1, -1, -1):
                        if self.active_words[index]["name"] == name:
                            del self.active_words[index:]
                            break
                else:
                    self.active_words.append({"name": name, "strong": None})
                i += 1
                continue
            if name in ("f", "x") and not star:
                close_index = None
                for j in range(i + 1, len(tokens)):
                    other = tokens[j]
                    if other[0] == "m" and other[1] == name and other[2]:
                        close_index = j
                        break
                if close_index is None:
                    raise ImportErrorWithContext(f"{where}: unclosed \\{name} note")
                if self.pending_headings:
                    self.flush_pending_headings()
                if self.verse is None:
                    raise ImportErrorWithContext(f"{where}: note before a verse marker")
                letter, full_note = self.parse_note(tokens[i + 1 : close_index], where)
                self.verse["notes"].append(full_note)
                self.ensure_line()
                anchor = f"<sup>{letter}</sup>"
                self.current_line["items"].append(
                    (anchor, self.current_marks(), self.current_strong())
                )
                after_note = True
                i = close_index + 1
                continue
            if name in ("f", "x") and star:
                raise ImportErrorWithContext(
                    f"{where}: stray closing note marker \\{name}*"
                )
            if name in BLOCK_MARKERS:
                self.handle_block_marker(name)
                i += 1
                continue
            if name == "b":
                self.handle_blank()
                i += 1
                continue
            if name in HEADING_MARKERS:
                self.flush_line()
                self.process_heading_tokens(
                    HEADING_MARKERS[name], tokens[i + 1 :], where
                )
                return
            if name in MARK_STYLES or name in NO_STYLE_MARKERS:
                mark = MARK_STYLES.get(name)
                if mark is not None:
                    if star:
                        depth = self.active_marks.get(mark, 0)
                        if depth <= 0:
                            self.log(f"stray closing \\{name}*")
                        else:
                            if depth == 1:
                                del self.active_marks[mark]
                            else:
                                self.active_marks[mark] = depth - 1
                    else:
                        self.active_marks[mark] = self.active_marks.get(mark, 0) + 1
                i += 1
                continue
            if name in ("r", "q", "d"):
                # `\q`/`\r` family are handled above via BLOCK/HEADING maps;
                # anything left here is an unexpected marker.
                pass
            raise ImportErrorWithContext(f"{where}: unknown marker \\{name}")

    # -- heading mode -----------------------------------------------------

    def process_heading_tokens(self, kind, tokens, where):
        items = []
        notes = []
        in_ref = False
        active_marks = {}
        active_words = []
        i = 0

        def push_text(raw):
            text = raw.replace("\u00a0", " ")
            if in_ref:
                text = text.split("|", 1)[0]
            strong = None
            if active_words:
                if "|" in text:
                    display, attrs = text.split("|", 1)
                    match = STRONG_ATTR_RE.search(attrs)
                    if match:
                        active_words[-1]["strong"] = match.group(1)
                    text = display
                strong = active_words[-1].get("strong")
            marks = frozenset(
                mark for mark, depth in active_marks.items() if depth > 0
            )
            text = escape_text(SPACE_RE.sub(" ", text))
            if text:
                items.append((text, marks, strong))

        while i < len(tokens):
            tok = tokens[i]
            if tok[0] == "t":
                push_text(tok[1])
                i += 1
                continue
            if tok[0] == "num":
                if tok[1] == "v":
                    self.start_verse(tok[2])
                else:
                    self.start_chapter(tok[2])
                i += 1
                continue
            _, name, star = tok
            if name == "ref":
                in_ref = not star
                i += 1
                continue
            if name in WORD_MARKERS:
                if star:
                    for index in range(len(active_words) - 1, -1, -1):
                        if active_words[index]["name"] == name:
                            del active_words[index:]
                            break
                else:
                    active_words.append({"name": name, "strong": None})
                i += 1
                continue
            if name in MARK_STYLES:
                mark = MARK_STYLES[name]
                if star:
                    depth = active_marks.get(mark, 0)
                    if depth <= 1:
                        active_marks.pop(mark, None)
                    else:
                        active_marks[mark] = depth - 1
                else:
                    active_marks[mark] = active_marks.get(mark, 0) + 1
                i += 1
                continue
            if name in ("f", "x") and not star:
                close_index = None
                for j in range(i + 1, len(tokens)):
                    other = tokens[j]
                    if other[0] == "m" and other[1] == name and other[2]:
                        close_index = j
                        break
                if close_index is None:
                    raise ImportErrorWithContext(
                        f"{where}: unclosed \\{name} in heading"
                    )
                letter, full_note = self.parse_note(
                    tokens[i + 1 : close_index], where
                )
                notes.append(full_note)
                items.append((f"<sup>{letter}</sup>", frozenset(), None))
                i = close_index + 1
                continue
            if name in ("f", "x") and star:
                raise ImportErrorWithContext(
                    f"{where}: stray closing note marker \\{name}* in heading"
                )
            if name in WORD_MARKERS:
                i += 1
                continue
            if name in NO_STYLE_MARKERS:
                i += 1
                continue
            if name in NOTE_SWITCH or name in NOTE_PAIRED or name in NOTE_IGNORED:
                i += 1
                continue
            raise ImportErrorWithContext(f"{where}: unknown heading marker \\{name}")

        text = emit_tagged(trim_items(items), TAG_ORDER)
        text = MULTI_SPACE_RE.sub(" ", text).strip()
        if text or notes:
            self.pending_headings.append({"kind": kind, "text": text, "notes": notes})

    # -- rendering --------------------------------------------------------

    def render(self):
        rows = []
        for chapter in self.chapters:
            for verse in chapter["verses"]:
                body = render_verse(verse)
                rows.append(
                    {
                        "book": self.book_code,
                        "chapter": chapter["number"],
                        "verse": verse["number"],
                        "text": body,
                        "heading": verse["heading"],
                    }
                )
        return rows


def join_headings(entries):
    out = ""
    prev_kind = None
    for entry in entries:
        text = entry["text"].strip()
        if not text:
            continue
        kind = entry["kind"]
        if not out:
            out = text
        elif kind == "ref" or (kind in ("qa", "qc") and prev_kind in ("qa", "qc")):
            out = f"{out} {text}"
        else:
            out = f"{out} — {text}"
        prev_kind = kind
    return out


def render_verse(verse):
    rendered_lines = []
    for line in verse["lines"]:
        marker = line["marker"]
        if marker == "h":
            inner = emit_tagged(trim_items(line["items"]), TAG_ORDER)
            inner = MULTI_SPACE_RE.sub(" ", inner).strip()
            if inner:
                rendered_lines.append(f"<h>{inner}</h>")
            continue
        inner = emit_tagged(trim_items(line["items"]), TAG_ORDER)
        inner = MULTI_SPACE_RE.sub(" ", inner).strip()
        if marker is None:
            rendered_lines.append(inner)
        elif marker == "blank":
            rendered_lines.append("<blank/>")
        else:
            rendered_lines.append(f"<{marker}>{inner}</{marker}>")
    body = "<br/>".join(rendered_lines)
    body = MULTI_SPACE_RE.sub(" ", body)
    if verse["paragraph_start"] and body:
        body = f"<p/>{body}"
    if verse["notes"]:
        note_body = "<br/>".join(verse["notes"])
        if body:
            body = f"{body}<br/><note>{note_body}</note>"
        else:
            body = f"<note>{note_body}</note>"
    return body


def trim_canon_rows(chapters, diagnostics, enabled):
    """Drops deuterocanonical chapters/verses embedded in canon books."""
    if not enabled:
        return chapters
    kept = []
    for chapter in chapters:
        code = chapter["book"]
        number = chapter["chapter"]
        if code in TRIM_CHAPTERS and number > TRIM_CHAPTERS[code]:
            continue
        verses = []
        for row in chapter["verses"]:
            key = (code, number)
            low, high = TRIM_VERSES.get(key, (None, None))
            if low is not None and low <= row["verse"] <= high:
                continue
            verses.append(row)
        kept.append({"book": code, "chapter": number, "verses": verses})
    return kept


def load_usfm_sources(source_path):
    """Reads all USFM files in a directory or zip, keyed by USFM book code."""
    files = []
    if os.path.isdir(source_path):
        for root, _dirs, names in os.walk(source_path):
            for name in sorted(names):
                if name.lower().endswith((".usfm", ".sfm")):
                    files.append((name, open(os.path.join(root, name), "rb").read()))
    else:
        with zipfile.ZipFile(source_path) as archive:
            for name in archive.namelist():
                if name.lower().endswith((".usfm", ".sfm")) and not name.startswith(
                    "__MACOSX"
                ):
                    files.append((name, archive.read(name)))

    books = {}
    for name, raw in files:
        text = (
            raw.decode("utf-8-sig", errors="replace")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )
        match = re.search(r"\\id\s+([A-Za-z0-9]+)", text[:400])
        if not match:
            continue
        usfm_code = match.group(1).upper()
        if usfm_code not in USFM_TO_APP:
            continue  # front matter, glossary, apocrypha
        app_code = USFM_TO_APP[usfm_code]
        if app_code in books:
            raise ImportErrorWithContext(f"duplicate book {usfm_code} ({name})")
        books[app_code] = text
    missing = [code for _, code in BOOKS if code not in books]
    if missing:
        raise ImportErrorWithContext(f"missing canonical books: {', '.join(missing)}")
    return books


def write_source(rows, profile, out_path, diagnostics):
    if os.path.exists(out_path):
        os.remove(out_path)
    conn = sqlite3.connect(out_path)
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.executescript(
            """
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
            CREATE TABLE books (
              code TEXT PRIMARY KEY, sequence INTEGER NOT NULL, title TEXT NOT NULL
            );
            CREATE TABLE verses (
              id INTEGER PRIMARY KEY,
              book TEXT NOT NULL,
              chapter INTEGER NOT NULL,
              verse_start INTEGER NOT NULL,
              chapter_end INTEGER NOT NULL,
              verse_end INTEGER NOT NULL,
              text TEXT NOT NULL,
              heading TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO books (code, sequence, title) VALUES (?, ?, ?)",
            [
                (code, APP_CODE_TO_ORDER[code], APP_CODE_TO_TITLE[code])
                for _, code in BOOKS
            ],
        )
        conn.executemany(
            "INSERT INTO verses (id, book, chapter, verse_start, chapter_end, "
            "verse_end, text, heading) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    index + 1,
                    row["book"],
                    row["chapter"],
                    row["verse"],
                    row["chapter"],
                    row["verse"],
                    row["text"],
                    row["heading"],
                )
                for index, row in enumerate(rows)
            ],
        )
        metadata = {
            "id": profile["source_id"],
            "title": profile["title"],
            "language": "eng",
            "versification": profile["versification"],
            "rights": {"basis": profile["license"]},
            "build_date": BUILD_DATE,
        }
        conn.executemany(
            "INSERT INTO metadata (key, value_json) VALUES (?, ?)",
            [
                (key, json.dumps(value, ensure_ascii=False))
                for key, value in metadata.items()
            ],
        )
        conn.commit()
    finally:
        conn.close()


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--id", required=True, choices=sorted(PROFILES))
    parser.add_argument("--source", required=True, help="USFM directory or zip")
    parser.add_argument("--out", required=True, help="output source sqlite")
    args = parser.parse_args(argv)

    profile = PROFILES[args.id]
    diagnostics = []
    sources = load_usfm_sources(args.source)

    all_rows = []
    chapter_count = 0
    for title, code in BOOKS:
        book_parser = BookParser(code, title, sources[code], diagnostics)
        chapters = book_parser.parse()
        rendered = book_parser.render()
        rows_by_chapter = {}
        for row in rendered:
            rows_by_chapter.setdefault(row["chapter"], []).append(row)
        chapter_objs = [
            {
                "book": code,
                "chapter": chapter["number"],
                "verses": rows_by_chapter.get(chapter["number"], []),
            }
            for chapter in chapters
        ]
        trimmed = trim_canon_rows(chapter_objs, diagnostics, args.id == "dra")
        chapter_count += len(trimmed)
        for chapter in trimmed:
            all_rows.extend(chapter["verses"])

    # Validate books/chapters/verses.
    problems = []
    seen_books = set()
    for row in all_rows:
        seen_books.add(row["book"])
    if len(seen_books) != 66:
        problems.append(f"expected 66 books, got {len(seen_books)}")
    # Contiguity of chapter numbers and verse numbers.
    by_book_chapter = {}
    for row in all_rows:
        by_book_chapter.setdefault((row["book"], row["chapter"]), []).append(
            row["verse"]
        )
    for (code, chapter), numbers in sorted(by_book_chapter.items()):
        if numbers != sorted(numbers) or len(set(numbers)) != len(numbers):
            problems.append(
                f"{code} {chapter}: verse numbers out of order or duplicated"
            )
            continue
        # Verse-number gaps are legitimate: some editions omit disputed verses
        # (BSB/WEB omit e.g. Mark 7:16), and DRA's protocanon trim leaves
        # Daniel 3:24–90 absent. Chapter/book order is still enforced below.
    chapters_by_book = {}
    for code, chapter in by_book_chapter:
        chapters_by_book.setdefault(code, []).append(chapter)
    for _, code in BOOKS:
        numbers = sorted(chapters_by_book.get(code, []))
        expected = list(range(1, len(numbers) + 1))
        if numbers != expected:
            problems.append(
                f"{code}: chapter numbers not contiguous ({len(numbers)} chapters)"
            )
    if problems:
        raise ImportErrorWithContext("validation failed: " + "; ".join(problems[:10]))

    write_source(all_rows, profile, args.out, diagnostics)
    print(
        f"wrote {args.id}: {len(all_rows)} verses across {chapter_count} chapters "
        f"→ {args.out} ({len(diagnostics)} diagnostics)"
    )
    for line in diagnostics[:20]:
        print("  diag:", line)
    if len(diagnostics) > 20:
        print(f"  … and {len(diagnostics) - 20} more diagnostics")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except ImportErrorWithContext as error:
        sys.stderr.write(f"import_usfm: {error}\n")
        raise SystemExit(1)
