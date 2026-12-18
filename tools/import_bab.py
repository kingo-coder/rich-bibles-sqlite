#!/usr/bin/env python3
"""Imports the Berean Annotated Bible (BAB) from its source .docx into the
source sqlite schema that `tool/publish_translation.dart` reads.

Usage:
  python3 tool/import_bab.py <bab.docx> <out-source.sqlite>

The BAB is published as a Word document (plus a flat spreadsheet that drops
the colour information). The .docx carries everything the app needs: verse
text with inline annotations, section headings, footnotes, and the words of
Jesus in red. This tool extracts that structure and encodes the
character-level formatting as inline tags in the verse text:

  <J>…</J>       words of Jesus (red letter)
  <i>…</i>       italics
  <b>…</b>       bold
  <sup>…</sup>   footnote marker letters
  <ann>…</ann>   annotations (the brown inline names / Hebrew / Greek /
                 literal / manuscript / cross-reference notes)
  <x>…</x>       cross-reference links inside footnotes
  <note>…</note> chapter footnotes attached to their verse
  <h>…</h>       speaker / section headings that occur mid-verse
  <p/>           a new paragraph begins with this verse (folded reading
                 keeps the previous paragraph's verses continuous)
  <br/>          a line break within the current paragraph (poetry lines,
                 responses, and the break before attached footnotes)

Section and psalm headings are stored per verse in the `heading` column;
`tool/publish_translation.dart` carries them into the canonical file.

Only the Python standard library is used: the .docx is a zip of XML and
ElementTree streams it without holding the whole document tree.
"""

import json
import re
import sqlite3
import sys
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# (docx book heading name, canonical USFM code) in canonical order.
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
BOOK_BY_NAME = {name: code.lower() for name, code in BOOKS}
BOOK_ORDER = {name: index + 1 for index, (name, _) in enumerate(BOOKS)}
BOOK_TITLE = {code.lower(): name for name, code in BOOKS}

HEADING_STYLES = {"hdg", "subhdg", "pshdg", "suphdg", "ihdg", "acrostic"}

ANNOTATION_COLOR = "AA4400"
RED_COLORS = {"880000", "920000", "A80000"}
BLUE_COLORS = {"0062A4"}
HEADING_COLOR = "001320"

# Canonical tag order inside a run's marks (outermost first).
TAG_ORDER = [
    ("J", "J"),
    ("b", "b"),
    ("i", "i"),
    ("sup", "sup"),
    ("ann", "ann"),
    ("x", "x"),
    ("h", "h"),
]

WHITESPACE_TRANSLATION = str.maketrans(
    {
        "\u00a0": " ",
        "\u202f": " ",
        "\u2009": " ",
        "\u2007": " ",
        "\u2028": " ",
        "\u2029": " ",
    }
)


def toggle(rpr, tag):
    """Whether the on/off run property [tag] is switched on."""
    if rpr is None:
        return False
    el = rpr.find(W + tag)
    if el is None:
        return False
    return el.get(W + "val") not in ("0", "false", "off")


def run_style(rpr):
    if rpr is None:
        return None
    el = rpr.find(W + "rStyle")
    return el.get(W + "val") if el is not None else None


def run_color(rpr):
    if rpr is None:
        return None
    el = rpr.find(W + "color")
    if el is None:
        return None
    val = el.get(W + "val")
    return val.upper() if val else None


def run_is_raised(rpr):
    if rpr is None:
        return False
    el = rpr.find(W + "position")
    if el is None:
        return False
    val = el.get(W + "val")
    if val is None:
        return False
    try:
        return int(val) != 0
    except ValueError:
        return False


def marks_for(rpr, para_red, text):
    """The tag set for one run of text."""
    rs = run_style(rpr)
    color = run_color(rpr)
    if color == ANNOTATION_COLOR:
        marks = {"ann"}
        red = False
        blue = False
    else:
        red = (color in RED_COLORS) or (rs == "red1") or para_red
        marks = set()
        blue = (color in BLUE_COLORS) or (rs == "cross1")
    italic = toggle(rpr, "i") or rs in ("cross1", "fn1")
    bold = toggle(rpr, "b") or rs == "fn1"
    raised = run_is_raised(rpr)
    stripped = text.strip()
    if raised and len(stripped) == 1 and stripped.isalpha() and stripped.islower():
        # A footnote marker: raised single lowercase letter.
        if red:
            marks.add("J")
        marks.add("sup")
        return marks
    if red:
        marks.add("J")
    if bold:
        marks.add("b")
    if italic:
        marks.add("i")
    if blue:
        marks.add("x")
    return marks


def parse_paragraph(p):
    """(style, tokens) for one w:p element in document order.

    Each token is a dict: either {"br": True} or
    {"t": text, "marks": frozenset, "rs": rStyle-or-None, "color": hex-or-None}.
    """
    ppr = p.find(W + "pPr")
    style = ""
    if ppr is not None:
        ps = ppr.find(W + "pStyle")
        if ps is not None:
            style = ps.get(W + "val") or ""
    para_red = "red" in style.lower()

    tokens = []
    for r in p.iter(W + "r"):
        rpr = r.find(W + "rPr")
        rs = run_style(rpr)
        color = run_color(rpr)
        pieces = []
        run_text_chars = []
        for child in r:
            tag = child.tag
            if tag == W + "t":
                text = child.text or ""
                if text:
                    pieces.append(("t", text))
                    run_text_chars.append(text)
            elif tag in (W + "br", W + "cr"):
                pieces.append(("br", None))
            elif tag == W + "tab":
                pieces.append(("t", " "))
                run_text_chars.append(" ")
            elif tag == W + "noBreakHyphen":
                pieces.append(("t", "-"))
                run_text_chars.append("-")
        if not pieces:
            continue
        run_text = "".join(run_text_chars)
        marks = (
            frozenset(marks_for(rpr, para_red, run_text)) if run_text else frozenset()
        )
        for kind, text in pieces:
            if kind == "br":
                tokens.append({"br": True})
            else:
                tokens.append(
                    {
                        "br": False,
                        "t": text.translate(WHITESPACE_TRANSLATION),
                        "marks": marks,
                        "rs": rs,
                        "color": color,
                    }
                )
    return style, tokens


def plain_heading_text(tokens):
    """Heading text: run text, breaks -> space, whitespace collapsed."""
    parts = []
    for tok in tokens:
        if tok["br"]:
            parts.append(" ")
        elif "sup" in tok["marks"]:
            # Footnote marker letters are moved to the verse's notes.
            continue
        else:
            parts.append(tok["t"])
    text = "".join(parts).translate(WHITESPACE_TRANSLATION)
    return re.sub(r"\s+", " ", text).strip()


def emit_tagged(items):
    """Emit (text, marks) items as tag markup with balanced nesting."""
    out = []
    stack = []
    for text, marks in items:
        wanted = [tag for tag, mark in TAG_ORDER if mark in marks]
        common = 0
        while (
            common < len(stack)
            and common < len(wanted)
            and stack[common] == wanted[common]
        ):
            common += 1
        for tag in reversed(stack[common:]):
            out.append(f"</{tag}>")
        for tag in wanted[common:]:
            out.append(f"<{tag}>")
        stack = wanted
        out.append(text)
    for tag in reversed(stack):
        out.append(f"</{tag}>")
    return "".join(out)


def trim_items(items):
    """Trim whitespace from the ends of an item list, dropping empties."""
    items = [(text, marks) for text, marks in items if text]
    while items and not items[0][0].lstrip():
        items.pop(0)
    if items:
        text, marks = items[0]
        items[0] = (text.lstrip(), marks)
    while items and not items[-1][0].rstrip():
        items.pop()
    if items:
        text, marks = items[-1]
        items[-1] = (text.rstrip(), marks)
    return items


def parse_footnotes(tokens):
    """Parse a Footnotes: paragraph into (verse, letter, items) entries."""
    lines = []
    current = []
    for tok in tokens:
        if tok["br"]:
            lines.append(current)
            current = []
        else:
            current.append(tok)
    if current:
        lines.append(current)

    entries = []
    for line in lines:
        if not line:
            continue
        text = "".join(tok["t"] for tok in line).strip()
        if not text or text.startswith("Footnotes:"):
            continue
        verse = None
        letter = None
        items = []
        for tok in line:
            rs = tok["rs"]
            t = tok["t"]
            if rs in ("thin1", "thinv1", "thin2") and not t.strip():
                continue
            if verse is None and rs == "fnverse1":
                digits = re.sub(r"\D", "", t)
                if digits:
                    verse = int(digits)
                continue
            if letter is None and rs == "footnotesbot1":
                stripped = t.strip()
                if stripped:
                    letter = stripped
                continue
            if verse is not None and letter is not None:
                marks = frozenset(tok["marks"] & {"i", "b", "x"})
                items.append((t, marks))
        if verse is None or letter is None:
            continue
        items = trim_items(items)
        if items:
            entries.append((verse, letter, items))
    return entries


class ChapterParser:
    """Accumulates one chapter: verses with headings, footnotes, markers."""

    def __init__(self, book_id, chapter):
        self.book_id = book_id
        self.chapter = chapter
        self.verses = []  # [{verse, lines, heading, notes, paragraph_start}]
        self.current = None
        self.expected = 1
        self.pending_headings = []
        self.footnotes = []  # [(verse, letter, items)]
        self.marker_letters = {}  # letter -> verse (from verse text)
        self.notes = []

    # -- verse bookkeeping -------------------------------------------------

    def _new_verse(self, number, paragraph_start=False):
        self._flush_verse()
        heading = ""
        if self.pending_headings:
            heading = " — ".join(text for text, _ in self.pending_headings)
            for _, letters in self.pending_headings:
                for letter in letters:
                    self.marker_letters.setdefault(letter, number)
            self.pending_headings = []
        self.current = {
            "verse": number,
            "lines": [],
            "heading": heading,
            "notes": [],
            "paragraph_start": paragraph_start,
        }
        self.expected = number + 1

    def _flush_verse(self):
        if self.current is None:
            return
        self.verses.append(self.current)
        self.current = None

    def add_heading(self, text, letters=()):
        if not text:
            return
        self.pending_headings.append((text, tuple(letters)))

    def _flush_pending_inline(self):
        """Headings met mid-verse stay in reading order as inline lines."""
        if not self.pending_headings:
            return
        if self.current is None:
            return
        for text, letters in self.pending_headings:
            self.current["lines"].append([(text, frozenset({"h"}))])
            for letter in letters:
                self.marker_letters.setdefault(letter, self.current["verse"])
        self.pending_headings = []

    # -- paragraph intake --------------------------------------------------

    def add_paragraph(self, tokens, log):
        if not tokens:
            return
        # Flatten tokens to a character buffer with mark ranges and breaks.
        buf_parts = []
        ranges = []  # (start, end, marks-or-None-for-break)
        flat = []  # (start, end, token) for non-break tokens
        pos = 0
        for tok in tokens:
            if tok["br"]:
                buf_parts.append("\n")
                ranges.append((pos, pos + 1, None))
                pos += 1
            else:
                text = tok["t"]
                if not text:
                    continue
                buf_parts.append(text)
                ranges.append((pos, pos + len(text), tok["marks"]))
                flat.append((pos, pos + len(text), tok))
                pos += len(text)
        buf = "".join(buf_parts)
        if not buf.strip():
            return

        leading = self._leading_verse_number(buf, flat, self.expected)
        if leading is not None:
            if leading != self.expected:
                log(
                    f"{self.book_id} {self.chapter}: paragraph starts at verse "
                    f"{leading}, expected {self.expected}"
                )
            self._new_verse(leading, paragraph_start=True)
            cursor = self._number_end(buf, 0)
            next_expected = self.expected
        else:
            if self.current is None:
                if self.expected != 1:
                    log(
                        f"{self.book_id} {self.chapter}: text before verse "
                        f"{self.expected}: {buf[:60]!r}"
                    )
                    return
                log(
                    f"{self.book_id} {self.chapter}: no verse number at "
                    "chapter start; implicit verse 1"
                )
                self._new_verse(1, paragraph_start=True)
            else:
                # A heading followed by unnumbered text belongs inside the
                # current verse (e.g. speaker labels in Song of Solomon).
                if self.pending_headings:
                    self._flush_pending_inline()
            cursor = 0
            next_expected = self.current["verse"] + 1

        # Locate verse boundaries inside the paragraph.
        spans = []  # (verse_number_or_None, start, end)
        target = None
        while True:
            match = self._find_next_boundary(buf, cursor, ranges, flat, next_expected)
            if match is None:
                spans.append((target, cursor, len(buf)))
                break
            boundary_start, boundary_end, value = match
            spans.append((target, cursor, boundary_start))
            if value != next_expected:
                log(
                    f"{self.book_id} {self.chapter}: verse {value} follows "
                    f"{next_expected - 1} (verses {next_expected}–{value - 1} "
                    "absent)"
                )
            target = value
            next_expected = value + 1
            cursor = boundary_end

        for verse_number, start, end in spans:
            if verse_number is not None:
                # A boundary found inside the paragraph continues the same
                # paragraph rather than starting a new one.
                self._new_verse(verse_number, paragraph_start=False)
            self._append_span(buf, start, end, ranges)

    def _leading_verse_number(self, buf, flat, expected):
        """The verse number that opens this paragraph, if it has one."""
        match = re.match(r"(\d{1,3}) ", buf)
        if not match:
            return None
        value = int(match.group(1))
        if value == expected:
            return value
        # A styled verse number is authoritative even across a gap.
        for start, end, tok in flat:
            if start != 0:
                continue
            if tok["rs"] == "reftext1" and tok["t"].strip().isdigit():
                if value >= expected:
                    return value
        return None

    def _number_end(self, buf, start):
        match = re.match(r"\d{1,3} *", buf[start:])
        return start + match.end()

    def _find_next_boundary(self, buf, cursor, ranges, flat, expected):
        candidates = []  # (offset, verse_number)
        # Verse numbers are the runs in the `reftext1` character style
        # (orange, bold, raised numbers); any next value is a boundary so
        # editions that fold a verse into another still align.
        for start, end, tok in flat:
            if start < cursor or tok["rs"] != "reftext1":
                continue
            digits = tok["t"].strip()
            if not digits.isdigit():
                continue
            value = int(digits)
            if value < expected:
                continue
            offset = start + tok["t"].index(digits[0])
            if offset < cursor:
                continue
            candidates.append((offset, value))
        # Unstyled numbers: at paragraph start or after sentence punctuation,
        # outside annotations and footnote markers.
        for match in re.finditer(r"(?<![0-9A-Za-z,.:])(\d{1,3}) ", buf):
            start = match.start()
            if start < cursor:
                continue
            if int(match.group(1)) != expected:
                continue
            if not self._looks_like_verse_start(buf, start):
                continue
            if self._is_marked_region(ranges, start):
                continue
            candidates.append((start, expected))
        if not candidates:
            return None
        start, value = min(candidates, key=lambda item: item[0])
        return start, self._number_end(buf, start), value

    def _is_marked_region(self, ranges, index):
        for start, end, marks in ranges:
            if start <= index < end:
                return marks is not None and bool(marks & {"ann", "sup", "x"})
        return False

    @staticmethod
    def _looks_like_verse_start(buf, index):
        if index == 0:
            return True
        prev = buf[index - 1]
        if prev == "\n":
            return True
        if prev != " ":
            return False
        if index >= 2 and buf[index - 2] == "\n":
            return True
        return index >= 2 and buf[index - 2] in ".!?;:,…”’\"'’)]"

    def _append_span(self, buf, start, end, ranges):
        """Append one verse span; newlines inside it split lines."""
        line_start = start
        for index in range(start, end):
            if buf[index] == "\n":
                self._append_line(buf, line_start, index, ranges)
                line_start = index + 1
        self._append_line(buf, line_start, end, ranges)

    def _append_line(self, buf, start, end, ranges):
        items = trim_items(self._slice_items(buf, start, end, ranges))
        if not items:
            return
        for text, marks in items:
            if "sup" in marks:
                stripped = text.strip()
                if len(stripped) == 1 and stripped.isalpha():
                    self.marker_letters.setdefault(stripped, self.current["verse"])
        line = list(items)
        self.current["lines"].append(line)

    def _slice_items(self, buf, start, end, ranges):
        items = []
        for r_start, r_end, marks in ranges:
            if marks is None:
                continue
            lo = max(start, r_start)
            hi = min(end, r_end)
            if lo < hi:
                items.append((buf[lo:hi], marks))
        return items

    # -- finalization ------------------------------------------------------

    def finish(self, log):
        if self.pending_headings and self.current is not None:
            # Trailing rubrics (e.g. Habakkuk 3:19) belong to the last verse.
            self._flush_pending_inline()
        self._flush_verse()
        self._attach_footnotes(log)
        if self.pending_headings:
            log(
                f"{self.book_id} {self.chapter}: headings never attached: "
                f"{[text for text, _ in self.pending_headings]!r}"
            )
        rows = []
        for verse in self.verses:
            body = "<br/>".join(
                emit_tagged(trim_items(line)) for line in verse["lines"]
            )
            if verse["paragraph_start"] and body:
                body = f"<p/>{body}"
            note_count = len(verse["notes"])
            if verse["notes"]:
                note_body = "<br/>".join(
                    emit_tagged(trim_items(note)) for note in verse["notes"]
                )
                if body:
                    body = f"{body}<br/><note>{note_body}</note>"
                else:
                    body = f"<note>{note_body}</note>"
            if not body:
                log(f"{self.book_id} {self.chapter}:{verse['verse']}: empty verse")
                continue
            rows.append(
                {
                    "book": self.book_id,
                    "chapter": self.chapter,
                    "verse": verse["verse"],
                    "heading": verse["heading"],
                    "body": body,
                    "notes": note_count,
                }
            )
        return {
            "book": self.book_id,
            "chapter": self.chapter,
            "rows": rows,
            "warnings": self.notes,
        }

    def _attach_footnotes(self, log):
        by_verse = {verse["verse"]: verse for verse in self.verses}
        for verse_number, letter, items in self.footnotes:
            verse = by_verse.get(verse_number)
            if verse is None:
                log(
                    f"{self.book_id} {self.chapter}: footnote {letter!r} "
                    f"points at missing verse {verse_number}"
                )
                continue
            marker_verse = self.marker_letters.get(letter)
            if marker_verse is None:
                log(
                    f"{self.book_id} {self.chapter}:{verse_number}: footnote "
                    f"{letter!r} has no marker in verse text"
                )
            elif marker_verse != verse_number:
                log(
                    f"{self.book_id} {self.chapter}: footnote {letter!r} "
                    f"entry says verse {verse_number}, marker is at verse "
                    f"{marker_verse}"
                )
            note_items = [(f"{letter} ", frozenset())] + list(items)
            verse["notes"].append(note_items)
        used = {letter for _, letter, _ in self.footnotes}
        for letter, verse_number in sorted(self.marker_letters.items()):
            if letter not in used:
                log(
                    f"{self.book_id} {self.chapter}:{verse_number}: marker "
                    f"{letter!r} has no footnote entry"
                )


def _starts_with_verse_number(tokens):
    """Whether the paragraph opens with a `reftext1`-styled verse number."""
    for tok in tokens:
        if tok["br"]:
            continue
        text = tok["t"].strip()
        if not text:
            continue
        return tok["rs"] == "reftext1" and text.isdigit()
    return False


def parse_docx(docx_path):
    chapters = []
    diagnostics = []
    log = diagnostics.append
    parser = None
    started = False

    with zipfile.ZipFile(docx_path) as archive:
        with archive.open("word/document.xml") as stream:
            for _, elem in ET.iterparse(stream, events=("end",)):
                if elem.tag != W + "p":
                    continue
                style, tokens = parse_paragraph(elem)
                elem.clear()

                text = "".join(tok["t"] for tok in tokens if not tok["br"]).strip()
                is_heading_color = any(
                    not tok["br"] and tok["color"] == HEADING_COLOR for tok in tokens
                )
                chapter_match = None
                if is_heading_color and text and text[-1].isdigit():
                    m = re.match(r"^(.*) (\d+)$", text)
                    if m and m.group(1) in BOOK_BY_NAME:
                        chapter_match = (m.group(1), int(m.group(2)))

                if chapter_match is not None:
                    if parser is not None:
                        chapters.append(parser.finish(log))
                    started = True
                    name, number = chapter_match
                    parser = ChapterParser(BOOK_BY_NAME[name], number)
                    continue
                if not started:
                    continue
                if is_heading_color and text.startswith("BAB"):
                    continue
                if text.startswith("Footnotes:"):
                    parser.footnotes.extend(parse_footnotes(tokens))
                    continue
                if style in HEADING_STYLES and not _starts_with_verse_number(tokens):
                    letters = [
                        tok["t"].strip()
                        for tok in tokens
                        if not tok["br"]
                        and "sup" in tok["marks"]
                        and len(tok["t"].strip()) == 1
                    ]
                    parser.add_heading(plain_heading_text(tokens), letters)
                    continue
                if not text:
                    continue
                parser.add_paragraph(tokens, log)
            if parser is not None:
                chapters.append(parser.finish(log))
    return chapters, diagnostics


def write_source(chapters, diagnostics, out_path):
    log = diagnostics.append
    import os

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
            [(code, BOOK_ORDER[name], name) for name, code in BOOKS],
        )

        rows = []
        verse_id = 0
        prev_book = None
        prev_chapter = 0
        seen_books = []
        for chapter in chapters:
            book = chapter["book"]
            number = chapter["chapter"]
            # Validate chapter sequencing.
            if book != prev_book:
                if book in seen_books:
                    log(f"book {book} appears again out of order")
                seen_books.append(book)
                if number != 1:
                    log(f"{book}: first chapter is {number}, not 1")
                prev_chapter = 0
                prev_book = book
            elif number != prev_chapter + 1:
                log(f"{book}: chapter {number} follows {prev_chapter}")
            prev_chapter = number

            rows_in_chapter = chapter["rows"]
            expected = 1
            for row in rows_in_chapter:
                if row["verse"] != expected:
                    log(
                        f"{book} {number}: verse {row['verse']} where "
                        f"{expected} was expected"
                    )
                expected = row["verse"] + 1
                verse_id += 1
                rows.append(
                    (
                        verse_id,
                        row["book"],
                        row["chapter"],
                        row["verse"],
                        row["chapter"],
                        row["verse"],
                        row["body"],
                        row["heading"],
                    )
                )
        conn.executemany(
            "INSERT INTO verses (id, book, chapter, verse_start, chapter_end, "
            "verse_end, text, heading) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        metadata = {
            "id": "annotatedbible-bab",
            "title": "Berean Annotated Bible (BAB)",
            "language": "eng",
            "versification": "BAB (docx edition; Psalm superscriptions as headings)",
            "rights": {
                "basis": "Public domain — dedicated to the public domain by AnnotatedBible.com"
            },
            "build_date": "2026-12-15",
        }
        conn.executemany(
            "INSERT INTO metadata (key, value_json) VALUES (?, ?)",
            [
                (key, json.dumps(value, ensure_ascii=False))
                for key, value in metadata.items()
            ],
        )
        conn.commit()
        return len(rows), len(rows_in_chapter)
    finally:
        conn.close()


def main(argv):
    if len(argv) != 3:
        sys.stderr.write(
            "usage: python3 tool/import_bab.py <bab.docx> <out-source.sqlite>\n"
        )
        return 2
    docx_path, out_path = argv[1], argv[2]
    chapters, diagnostics = parse_docx(docx_path)
    print(f"parsed {len(chapters)} chapters")
    for line in diagnostics[:60]:
        print("  diag:", line)
    if len(diagnostics) > 60:
        print(f"  … and {len(diagnostics) - 60} more diagnostics")
    verse_count, _ = write_source(chapters, diagnostics, out_path)
    for line in diagnostics[60:]:
        print("  diag:", line)
    total_notes = sum(row["notes"] for chapter in chapters for row in chapter["rows"])
    headings = sum(
        1 for chapter in chapters for row in chapter["rows"] if row["heading"]
    )
    print(
        f"wrote {verse_count} verses, {headings} headings, {total_notes} notes "
        f"→ {out_path} ({len(diagnostics)} diagnostics)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
