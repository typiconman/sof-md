#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pdf2md.py — convert the LaTeX full-text PDFs (*_p<N>.pdf) to Markdown.

The PDFs under original/ that the descriptions link to as full texts were
typeset with LaTeX in the legacy 8-bit KirillicaWincyr font, and their source
is lost.  No text extractor reads them, so this script rebuilds the text from
the positions of the glyphs (read by pdf_glyphs.py) and the glyph-to-Unicode
table in font_mapping.xlsx, and writes 518_p1.md next to 518_p1.pdf.

How the page is read:

  * Overprinted copies of a glyph (the ·:· divider is drawn three times over,
    a poor man's bold) count once.
  * Marks — the codes the table maps to a combining character, i.e. the titlo
    and the pokrytie — are always set over a letter.  Superscript letters are
    told by their geometry: a glyph at least 12% smaller than a glyph of the
    line 0.3–1.0 em below it.  Size alone will not do, since bracketed
    passages are set smaller too, with their own smaller superscripts.
  * The rest are grouped into lines by baseline and read left to right.  A gap
    of more than 0.15 em is a space (the PDFs have no space glyphs); a line
    gap of more than 1.85 em, or a new page, starts a paragraph.  A hyphen
    ending a line (LaTeX hyphenation) is dropped and the word rejoined.
  * A superscript or a mark goes after the letter it stands over; one set
    over the boundary of two letters goes after the left one (г҃и, млⷭтва).
    Superscript letters come before marks, so ⷭ҇ is с + pokrytie.
  * Letters hatched over with AntiquaPSCyr slashes are crossed out in the
    PDF: they are wrapped in <span class="cu-struck">, the slashes dropped.
  * Color becomes a class: cu-red (kinovar), cu-blue, cu-deep-blue, cu-gray.
  * The text is put in NFC and wrapped in <span class="cu-text">, as the
    transcriptions odt2md.py makes from the ODTs.

A code whose Notes in the table ask to flag it (KirillicaWincyr 91 and 93,
brackets in the wrong font) is converted as mapped and listed in the report
with its context.  A glyph the table does not map stops the file.

The OpenOffice PDFs (*_t<N>.pdf) are not converted: odt2md.py already made
their Markdown from the ODT sources, which are better than the PDFs.

A .md that already exists is left alone, since it may have been corrected
by hand; --force replaces it.  To redo one page after a change to the
table, delete its .md or name its PDF with --force.

Usage:
    ./pdf2md.py [PDF or DIR ...] [--table font_mapping.xlsx] [--report FILE]
                [--force] [--dry-run] [-q]
"""

from __future__ import annotations

import argparse
import collections
import datetime
import glob
import os
import re
import sys
import unicodedata

import openpyxl

import pdf_glyphs as pg

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_TABLE = os.path.join(HERE, "font_mapping.xlsx")
DEFAULT_SRC = os.path.join(ROOT, "original")
ME = "scripts/pdf2md.py"

PDF_NAME = re.compile(r"^(\d+)_p\d+\.pdf$")
SLASH = ("AntiquaPSCyr-Regular", 47)

SPACE_GAP = 0.15        # em: wider gaps between glyphs are word spaces
PARAGRAPH_GAP = 1.85    # em: lines are 1.6 em apart, paragraphs 2.1-2.2
SUP_RATIO = 1.12        # a superscript is this much smaller than its line ...
SUP_RISE = (0.3, 1.0)   # ... and stands this high above it, in em of the line
ROW_TOLERANCE = 0.25    # em: baselines this close share a line (the colon is 1pt up)
BOUNDARY = 0.25         # a raised glyph centered in the first quarter of a
                        # letter sits on its boundary with the letter before

# CMYK as the PDFs give it -> class
COLORS = {
    (0.0,): None,
    (0.0, 0.0, 0.0, 1.0): None,
    (0.0, 0.89, 0.94, 0.28): "cu-red",
    (0.94, 0.54, 0.0, 0.0): "cu-blue",
    (1.0, 1.0, 0.0, 0.0): "cu-deep-blue",
    (0.0, 0.0, 0.0, 0.5): "cu-gray",
}


# --------------------------------------------------------------------------
# the mapping table
# --------------------------------------------------------------------------

PASS_THROUGH = object()
U_PLUS = re.compile(r"U\+([0-9A-Fa-f]{4,6})")


def cell_text(value) -> str | None:
    """A cell of the table as text: None if empty, U+XXXX spelled out."""
    if value is None:
        return None
    text = str(value)
    if not text.strip():
        return None
    if text.strip() == "—":
        return PASS_THROUGH
    if re.fullmatch(r"\s*(U\+[0-9A-Fa-f]{4,6}[\s,]*)+", text):
        return "".join(chr(int(h, 16)) for h in U_PLUS.findall(text))
    return U_PLUS.sub(lambda m: chr(int(m.group(1), 16)), text)


class Table:
    """font_mapping.xlsx: (font, code) -> Unicode on the line and raised."""

    def __init__(self, path: str):
        book = openpyxl.load_workbook(path, read_only=True)
        self.line: dict[tuple, str] = {}
        self.raised: dict[tuple, str] = {}
        self.flagged: dict[tuple, str] = {}
        for row in self._rows(book["KirillicaWincyr"]):
            key = (pg.KIRILLICA, int(row["Code"]))
            self._add(key, row.get("Unicode"), row.get("Unicode when raised"), row.get("Notes"))
        for row in self._rows(book["Other fonts"]):
            if str(row.get("Code")).isdigit():
                key = (row["Font"], int(row["Code"]))
                self._add(key, row.get("Unicode"), None, row.get("Notes"))

    @staticmethod
    def _rows(sheet):
        rows = sheet.iter_rows(values_only=True)
        header = next(rows)
        for values in rows:
            yield dict(zip(header, values))

    def _add(self, key, line, raised, notes):
        line, raised = cell_text(line), cell_text(raised)
        if line is not None and line is not PASS_THROUGH:
            self.line[key] = line
            self.raised[key] = raised if isinstance(raised, str) else line
        if notes and re.search(r"\bflag", str(notes), re.I):
            self.flagged[key] = str(notes)

    def is_mark(self, key) -> bool:
        text = self.line.get(key)
        return bool(text) and all(unicodedata.category(c).startswith("M") for c in text)


class Unmapped(Exception):
    pass


# --------------------------------------------------------------------------
# reading a page
# --------------------------------------------------------------------------

def key_of(glyph) -> tuple:
    return (glyph["font"], glyph["code"])


def cx(glyph) -> float:
    return (glyph["x0"] + glyph["x1"]) / 2


def drop_overprints(glyphs: list[dict]) -> tuple[list[dict], int]:
    """Count a glyph drawn several times over at the same spot once.

    The copies of the ·:· divider are under 1pt apart; anything further off
    is a glyph of its own.
    """
    kept, dropped = [], 0
    seen = collections.defaultdict(list)
    for glyph in glyphs:
        copies = seen[key_of(glyph)]
        if any(abs(glyph["x0"] - other["x0"]) <= 1.5
               and abs(glyph["baseline"] - other["baseline"]) < 1
               and glyph["size"] == other["size"] for other in copies):
            dropped += 1
            continue
        copies.append(glyph)
        kept.append(glyph)
    return kept, dropped


def is_superscript(glyph, others) -> bool:
    if glyph["font"] != pg.KIRILLICA:
        return False
    for other in others:
        if other is glyph or other["size"] < SUP_RATIO * glyph["size"]:
            continue
        rise = (glyph["baseline"] - other["baseline"]) / other["size"]
        if SUP_RISE[0] <= rise <= SUP_RISE[1] and abs(cx(glyph) - cx(other)) <= other["size"]:
            return True
    return False


class Row:
    def __init__(self, glyph):
        self.glyphs = [glyph]
        self.baseline = glyph["baseline"]

    @property
    def em(self) -> float:
        return max(g["size"] for g in self.glyphs)


def make_rows(glyphs: list[dict]) -> list[Row]:
    rows: list[Row] = []
    for glyph in sorted(glyphs, key=lambda g: -g["baseline"]):
        if rows and rows[-1].baseline - glyph["baseline"] <= ROW_TOLERANCE * rows[-1].em:
            rows[-1].glyphs.append(glyph)
        else:
            rows.append(Row(glyph))
    for row in rows:
        row.glyphs.sort(key=lambda g: g["x0"])
    return rows


def row_under(glyph, rows: list[Row]) -> Row | None:
    """The nearest line under a raised glyph (or level with it, for a mark)."""
    best = None
    for row in rows:
        rise = (glyph["baseline"] - row.baseline) / row.em
        if -0.15 <= rise <= 1.2 and row.glyphs[0]["x0"] - row.em <= cx(glyph) <= row.glyphs[-1]["x1"] + row.em:
            if best is None or row.baseline > best.baseline:
                best = row
    return best


def base_under(glyph, row: Row) -> dict:
    """The letter a raised glyph belongs after (see the module docstring)."""
    center = cx(glyph)
    letters = row.glyphs
    index = None
    for i, letter in enumerate(letters):
        if letter["x0"] <= center <= letter["x1"]:
            index = i
            break
    if index is None:   # over a gap: the letter to its left
        left = [i for i, letter in enumerate(letters) if letter["x1"] <= center]
        return letters[left[-1] if left else 0]
    letter = letters[index]
    width = letter["x1"] - letter["x0"] or 1
    if index > 0 and (center - letter["x0"]) / width < BOUNDARY:
        before = letters[index - 1]
        if letter["x0"] - before["x1"] < SPACE_GAP * row.em:
            return before
    return letter


def color_class(glyph, report) -> str | None:
    color = tuple(round(float(c), 2) for c in glyph["color"])
    if color in COLORS:
        return COLORS[color]
    report.note(glyph, "unknown color %s, left unmarked" % (color,))
    return None


# --------------------------------------------------------------------------
# a whole file
# --------------------------------------------------------------------------

class Report:
    def __init__(self):
        self.lines: list[str] = []
        self.current = ""

    def note(self, glyph, message, context=""):
        where = "%s p.%d" % (os.path.relpath(glyph["file"], ROOT), glyph["page"] + 1)
        self.lines.append("%s: %s%s" % (where, message, ("  …%s…" % context) if context else ""))


def convert(path: str, table: Table, report: Report) -> tuple[list[str], dict]:
    """The paragraphs of one PDF as Markdown, and the glyph accounting."""
    glyphs = pg.read_pdf(path)
    for seq, glyph in enumerate(glyphs):
        glyph["seq"] = seq
    stats = collections.Counter(glyphs=len(glyphs))
    paragraphs: list[list] = []         # of tokens: (text, style, glyph) or " "
    current: list = []
    joined = False                      # the last line ended in a hyphen

    def end_paragraph():
        nonlocal current
        while current and current[-1] == " ":
            current.pop()
        if current:
            paragraphs.append(current)
        current = []

    for number in sorted(set(g["page"] for g in glyphs)):
        page, dropped = drop_overprints([g for g in glyphs if g["page"] == number])
        stats["overprinted"] += dropped
        for glyph in page:
            key = key_of(glyph)
            if key != SLASH and key not in table.line:
                raise Unmapped("%s page %d: %s code %d has no Unicode in the table"
                               % (path, number + 1, glyph["font"], glyph["code"]))

        marks = [g for g in page if table.is_mark(key_of(g))]
        slashes = [g for g in page if key_of(g) == SLASH]
        rest = [g for g in page if not table.is_mark(key_of(g)) and key_of(g) != SLASH]
        sups = [g for g in rest if is_superscript(g, rest)]
        on_line = [g for g in rest if g not in sups]

        # hatching: slashes drawn over letters cross out the letters whose
        # middle they cover; a slash that touches no letter is a slash
        struck = set()
        for slash in slashes:
            level = [g for g in on_line if abs(g["baseline"] - slash["baseline"]) < 3]
            if any(g["x0"] < slash["x1"] and slash["x0"] < g["x1"] for g in level):
                struck.update(id(g) for g in level if slash["x0"] <= cx(g) <= slash["x1"])
                stats["strike marks"] += 1
            else:
                on_line.append(slash)

        rows = make_rows(on_line)
        attached = collections.defaultdict(lambda: ([], []))   # id(base) -> (sups, marks)
        sup_base = {}
        last_sup = None
        for sup in sorted(sups, key=lambda g: (-round(g["baseline"]), g["x0"])):
            # touching superscript letters (са over спти) are one cluster
            if (last_sup is not None and id(last_sup) in sup_base
                    and abs(sup["baseline"] - last_sup["baseline"]) < 1
                    and 0 <= sup["x0"] - last_sup["x1"] < SPACE_GAP * sup["size"]):
                base = sup_base[id(last_sup)]
                attached[id(base)][0].append(sup)
                sup_base[id(sup)] = base
                last_sup = sup
                continue
            last_sup = sup
            row = row_under(sup, rows)
            if row is None:
                report.note(sup, "superscript with no line under it, put on a line of its own")
                on_line.append(sup)
                rows = make_rows(on_line)
                stats["orphans"] += 1
                continue
            base = base_under(sup, row)
            attached[id(base)][0].append(sup)
            sup_base[id(sup)] = base
        for mark in marks:
            # a pokrytie over a superscript letter: its baseline is ~4pt under
            # the letter's, the ink above it
            over = [s for s in sups if id(s) in sup_base
                    and s["x0"] - 1 <= cx(mark) <= s["x1"] + 1
                    and -0.9 <= (mark["baseline"] - s["baseline"]) / s["size"] <= 0.25]
            if over:
                base = sup_base[id(over[0])]
            else:
                row = row_under(mark, rows)
                if row is None:
                    report.note(mark, "mark with no line under it, dropped")
                    stats["orphans"] += 1
                    stats["dropped"] += 1
                    continue
                base = base_under(mark, row)
            attached[id(base)][1].append(mark)

        # a new page starts a paragraph, unless it ends in a hyphenated word
        if not joined:
            end_paragraph()
        em = max((g["size"] for g in on_line if g["font"] == pg.KIRILLICA), default=12.0)
        previous = None
        for row in rows:
            if previous is not None and not joined:
                if (previous.baseline - row.baseline) / em > PARAGRAPH_GAP:
                    end_paragraph()
                elif current and current[-1] != " ":
                    current.append(" ")
            previous = row
            joined = False
            last = None
            for glyph in row.glyphs:
                if last is not None and glyph["x0"] - last["x1"] > SPACE_GAP * max(glyph["size"], last["size"]):
                    current.append(" ")
                last = glyph
                key = key_of(glyph)
                sups_, marks_ = attached.get(id(glyph), ([], []))
                text = table.line[key]
                if (sups_ or marks_) and not text.isalpha():
                    report.note(glyph, "%s set over «%s», which is not a letter"
                                % ("superscript" if sups_ else "mark", text))
                text += "".join(table.raised[key_of(s)] for s in sorted(sups_, key=lambda g: g["x0"]))
                text += "".join(table.line[key_of(m)] for m in sorted(marks_, key=lambda g: g["x0"]))
                stats["letters"] += 1
                stats["attached"] += len(sups_) + len(marks_)
                style = (color_class(glyph, report), id(glyph) in struck)
                current.append((text, style, glyph))
            # LaTeX hyphenation: drop a hyphen ending a line, rejoin the word
            if current and current[-1] != " " and key_of(current[-1][2]) == (pg.KIRILLICA, 45) \
                    and current[-1][0] == "-":
                current.pop()
                stats["hyphens"] += 1
                joined = True
    end_paragraph()
    accounted = sum(stats[k] for k in ("letters", "attached", "overprinted", "strike marks", "dropped"))
    if accounted != stats["glyphs"]:
        report.lines.append("%s: %d glyphs read but %d accounted for"
                            % (os.path.relpath(path, ROOT), stats["glyphs"], accounted))

    # flagged codes, with some context
    for paragraph in paragraphs:
        plain = [(t if t == " " else t[0]) for t in paragraph]
        for i, token in enumerate(paragraph):
            if token != " " and token[2] is not None and key_of(token[2]) in table.flagged:
                context = "".join(plain[max(0, i - 12):i]) + "⟦" + plain[i] + "⟧" + "".join(plain[i + 1:i + 12])
                report.note(token[2], "%s code %d (%s): %s" % (
                    token[2]["font"], token[2]["code"], plain[i],
                    table.flagged[key_of(token[2])]), unicodedata.normalize("NFC", context))
    return [render(p) for p in paragraphs], stats


def render(paragraph: list) -> str:
    """Tokens -> Markdown: spans for colour and strike-through, in NFC."""
    tokens = [t for t in paragraph if t == " " or t[0]]
    # a space takes the style of its neighbors when they agree
    styled = []
    for i, token in enumerate(tokens):
        if token == " ":
            before = tokens[i - 1][1] if i > 0 else None
            after = tokens[i + 1][1] if i + 1 < len(tokens) and tokens[i + 1] != " " else None
            styled.append((" ", before if before == after else (None, False)))
        else:
            styled.append((token[0], token[1]))
    out = []
    for style, run in _runs(styled):
        text = escape(unicodedata.normalize("NFC", "".join(run)))
        classes = [c for c in (style[0], "cu-struck" if style[1] else None) if c]
        out.append('<span class="%s">%s</span>' % (" ".join(classes), text) if classes else text)
    body = re.sub(" +", " ", "".join(out)).strip()
    return '<span class="cu-text">%s</span>' % body


def _runs(styled):
    run, style = [], None
    for text, st in styled:
        if run and st != style:
            yield style, run
            run = []
        style = st
        run.append(text)
    if run:
        yield style, run


def escape(text: str) -> str:
    """Escape what md2html would read as Markdown or HTML."""
    return re.sub(r"([\\*\[\]<>_`])", r"\\\1", text)


# --------------------------------------------------------------------------
# titles from the descriptions that link to the PDFs
# --------------------------------------------------------------------------

# a link to a full text: to the PDF, or to the page made from it
LINK = re.compile(r"\[((?:[^\[\]\\]|\\.)*)\]\(([^)\s]*\d+_p\d+)\.(?:pdf|md)\)")


def link_titles(src_root: str) -> dict[str, str]:
    titles: dict[str, str] = {}
    for md in sorted(glob.glob(os.path.join(src_root, "*", "*.md")), key=natural_key):
        with open(md, encoding="utf-8") as fh:
            text = fh.read()
        for label, href in LINK.findall(text):
            target = os.path.normpath(os.path.join(os.path.dirname(md), href + ".pdf"))
            titles.setdefault(target, plain_text(label))
    return titles


def plain_text(markdown: str) -> str:
    text = re.sub(r"<[^>]*>", "", markdown)
    text = re.sub(r"\\(.)", r"\1", text.replace("*", ""))
    return re.sub(r"\s+", " ", text).strip()


def natural_key(text: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def pdf_date(path: str) -> str:
    from pdfminer.pdfparser import PDFParser
    from pdfminer.pdfdocument import PDFDocument
    with open(path, "rb") as fh:
        info = PDFDocument(PDFParser(fh)).info
    for entry in info:
        for field in ("ModDate", "CreationDate"):
            raw = entry.get(field)
            if isinstance(raw, bytes):
                m = re.search(rb"(\d{4})(\d\d)(\d\d)", raw)
                if m:
                    return "%s-%s-%s" % tuple(x.decode() for x in m.groups())
    return datetime.date.fromtimestamp(os.path.getmtime(path)).isoformat()


def quote(value: str) -> str:
    return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')


def page_markdown(path: str, src_root: str, paragraphs: list[str], titles: dict) -> str:
    shelfmark = PDF_NAME.match(os.path.basename(path)).group(1)
    label = titles.get(os.path.normpath(path))
    title = "Соф. %s: %s" % (shelfmark, label) if label else \
        "Соф. %s, %s" % (shelfmark, os.path.splitext(os.path.basename(path))[0])
    head = [
        "---",
        "title: " + quote(title),
        "source: " + quote(os.path.relpath(path, src_root).replace(os.sep, "/")),
        "updated: " + quote(pdf_date(path)),
        "converted-by: " + quote(ME),
        "---",
        "",
        "# " + escape(title),
        "",
    ]
    return "\n".join(head + [p + "\n" for p in paragraphs])


# --------------------------------------------------------------------------

def find_pdfs(paths: list[str]) -> list[str]:
    found = []
    for path in paths:
        if os.path.isdir(path):
            for dirpath, _, names in os.walk(path):
                found += [os.path.join(dirpath, n) for n in names if PDF_NAME.match(n)]
        elif PDF_NAME.match(os.path.basename(path)):
            found.append(path)
        else:
            print("skipped %s: not a *_p<N>.pdf full text" % path, file=sys.stderr)
    return sorted(set(os.path.abspath(p) for p in found), key=natural_key)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Convert the LaTeX full-text PDFs to Markdown next to them.")
    parser.add_argument("paths", nargs="*", default=[DEFAULT_SRC],
                        help="PDFs or directories (default: original/)")
    parser.add_argument("--table", default=DEFAULT_TABLE,
                        help="glyph mapping table (default: scripts/font_mapping.xlsx)")
    parser.add_argument("--src-root", default=DEFAULT_SRC,
                        help="the Markdown tree, for titles and source paths (default: original/)")
    parser.add_argument("--report", help="write the flagged spots and problems here")
    parser.add_argument("--force", action="store_true",
                        help="overwrite .md files that already exist (by default they "
                             "are left alone, as they may have been corrected by hand)")
    parser.add_argument("--dry-run", action="store_true", help="convert, but write nothing")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)

    table = Table(args.table)
    src_root = os.path.abspath(args.src_root)
    titles = link_titles(src_root)
    report = Report()
    totals = collections.Counter()
    failed = skipped = 0
    for path in find_pdfs(args.paths):
        md_path = os.path.splitext(path)[0] + ".md"
        if os.path.exists(md_path) and not args.force:
            if not args.quiet:
                print("kept %s: it exists (use --force to replace it)"
                      % os.path.relpath(md_path, ROOT), file=sys.stderr)
            skipped += 1
            continue
        try:
            paragraphs, stats = convert(path, table, report)
        except Unmapped as exc:
            print("error: %s" % exc, file=sys.stderr)
            failed += 1
            continue
        totals.update(stats)
        totals["files"] += 1
        if not args.dry_run:
            with open(md_path, "w", encoding="utf-8") as fh:
                fh.write(page_markdown(path, src_root, paragraphs, titles))
        if not args.quiet:
            print(os.path.relpath(md_path, ROOT), file=sys.stderr)

    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write("\n".join(report.lines) + ("\n" if report.lines else ""))
    print("%d files, %d glyphs: %d letters on the line, %d raised and attached, "
          "%d overprinted copies, %d strike marks, %d hyphens rejoined, %d orphans; "
          "%d spots reported%s; %d existing .md files kept"
          % (totals["files"], totals["glyphs"], totals["letters"], totals["attached"],
             totals["overprinted"], totals["strike marks"], totals["hyphens"],
             totals["orphans"], len(report.lines),
             " (see %s)" % args.report if args.report and report.lines else "", skipped),
          file=sys.stderr)
    if not args.report:
        for line in report.lines:
            print("  " + line, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
