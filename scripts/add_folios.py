#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""add_folios.py — mark the folios of Соф. 518 and 519 in their full texts.

The full texts (518_p1.md …, converted from the PDFs by pdf2md.py) say
nothing of where in the manuscript they stand.  The original typing of the
two manuscripts (scripts/mns/518_03.mns and 519_03.mns, from A. S. Slutsky)
marks every new page: <PAGE>1v</PAGE> between words, <PAGE1>1v</PAGE1> when
the page begins inside a word.  This script carries those marks over:

  * The typing is cut into its liturgical units (<LITCOMMENT2 ID="…">), and
    every page is paired with the unit whose letters it shares: the texts
    agree letter for letter where both have them.  Short units that recur
    («Яко подобает…») are told apart by order: the one that follows the unit
    of the page before wins.
  * Each mark lands before the same letter in the page, found by aligning
    the two letter sequences; it is placed only where a few letters on both
    sides agree, and reported otherwise.  It is written as an empty
    <span class="folio" data-folio="л. 1 об."></span>: the ‖ and the label are
    drawn by CSS, so a word broken by a new page is still found whole by a
    search, and copying the text does not pick the mark up.
  * The title gets the range of folios the page covers:
    «Соф. 518, л. 1–1 об.: молитва 1 …».

Only titlos, superscripts, colors and the like differ between the two
sources, so the letters are compared with those stripped, and the special
letters folded to plain ones (ѣ → е, ꙗ → я, ѿ → от, …).

The pages are edited in place, so corrections made by hand survive; marks
and title ranges from an earlier run are replaced, not doubled.  Run it again
after pdf2md.py has rewritten a page.  Pages that cannot be paired with a unit
(519_p59, whose text the typing lacks) are left alone and listed in the
report; their folios are set by hand and kept.

Usage:
    ./add_folios.py [--mns-dir DIR] [--report FILE] [--dry-run] [-q]
"""

from __future__ import annotations

import argparse
import difflib
import glob
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC_ROOT = os.path.join(ROOT, "original")
DEFAULT_MNS_DIR = os.path.join(ROOT, "scripts", "mns")
MANUSCRIPTS = {"518": "518_03.mns", "519": "519_03.mns"}

MIN_RATIO = 0.9         # letter similarity below which a page is not paired
SHORT = 15              # units shorter than this (letters) must match exactly
CONTEXT = 3             # letters that must agree on each side of a placed mark
TIE = 0.02              # candidates this close to the best count as a tie

FOLIO_SPAN = re.compile(r'<span class="folio" data-folio="[^"]*"></span>')


# --------------------------------------------------------------------------
# letters
# --------------------------------------------------------------------------

FOLD = str.maketrans({"ѣ": "е", "і": "и", "ї": "и", "ꙗ": "я", "ѥ": "е", "ꙋ": "у",
                      "ѡ": "о", "ꙑ": "ы", "ѧ": "я", "ꙁ": "з", "ѻ": "о", "є": "е",
                      "ѳ": "ф", "ѵ": "и", "ё": "е"})


def fold(ch: str) -> str:
    """A letter folded to the plain alphabet both sources share ('' if none)."""
    if ch == "ѿ":
        return "от"
    ch = ch.lower().translate(FOLD)
    return ch if "а" <= ch <= "я" else ""


# --------------------------------------------------------------------------
# the typing (.MNS)
# --------------------------------------------------------------------------

class Unit:
    def __init__(self, service: str, ident: str):
        self.service, self.ident = service, ident
        self.letters: list[str] = []
        self.marks: list[tuple[int, str, str]] = []   # (letter index, kind, folio)
        self.start_folio = ""                         # in effect where it begins

    @property
    def text(self) -> str:
        return "".join(self.letters)

    def __repr__(self) -> str:
        return "%s/%s" % (self.service, self.ident)


MNS_ESCAPES = {"т": "от", "о": "у", "а": "я", "е": "е"}   # \т = ѿ, \о = ꙋ, \а = ꙗ, \е = ѥ
MNS_LATIN = {"h": "е", "i": "и", "w": "о", "э": "е"}      # ѣ (h and э alike), і, ѡ


def read_mns(path: str) -> list[Unit]:
    text = open(path, encoding="cp1251").read().replace("\r", "")
    # marginalia are printed apart (in brackets) in the PDFs, or not at all
    text = re.sub(r"<(EMOT)?MARGIN>.*?</(EMOT)?MARGIN>", " ", text, flags=re.S)
    # a superscript is {letters over}{letters under}: keep the line
    text = re.sub(r"\{[^{}]*\}(\{[^{}]*\})", r"\1", text)
    units: list[Unit] = []
    unit = None
    service = ""
    folio = ""
    pos = 0
    token = re.compile(r"<LITCOMMENT(2?) ID=\"([^\"]*)\">|<(PAGE1?)>\s*([^<]*?)\s*</PAGE1?>"
                       r"|<[^>]*>|\\(.)|(.)", re.S)
    for m in token.finditer(text):
        if m.group(2) is not None:
            if m.group(1) == "":
                service = m.group(2)
                unit = None
            else:
                unit = Unit(service, m.group(2))
                unit.start_folio = folio
                units.append(unit)
        elif m.group(3):
            folio = m.group(4)
            if unit is not None:
                unit.marks.append((len(unit.letters), m.group(3), folio))
        elif m.group(5) is not None:
            if unit is not None:
                unit.letters.extend(MNS_ESCAPES.get(m.group(5).lower(), fold(m.group(5))))
        elif m.group(6) is not None and unit is not None:
            ch = m.group(6)
            unit.letters.extend(MNS_LATIN.get(ch, fold(ch)) if ch in MNS_LATIN or ch.isalpha() else "")
    return units


# --------------------------------------------------------------------------
# a converted page
# --------------------------------------------------------------------------

class Page:
    def __init__(self, path: str):
        self.path = path
        self.name = os.path.basename(path)[:-3]
        self.number = int(re.search(r"_p(\d+)$", self.name).group(1))
        raw = open(path, encoding="utf-8").read()
        self.original = raw
        raw = FOLIO_SPAN.sub("", raw)                 # marks of an earlier run
        head, sep, body = raw.partition("\n# ")
        heading, nl, rest = body.partition("\n")
        self.head = head + sep + heading + nl          # front matter + heading
        self.body = rest
        self.letters: list[str] = []
        self.offsets: list[int] = []                   # in self.body, per letter
        i = 0
        bracket = 0             # marginalia, printed in brackets: not in the typing's text
        while i < len(rest):
            ch = rest[i]
            if ch == "<":
                i = rest.index(">", i) + 1
                continue
            if ch == "\\":
                bracket += {"[": 1, "]": -1}.get(rest[i + 1:i + 2], 0)
                bracket = max(bracket, 0)
                i += 2
                continue
            if not bracket and not unicodedata.category(ch).startswith("M"):
                for letter in fold(unicodedata.normalize("NFD", ch)[0]):
                    self.letters.append(letter)
                    self.offsets.append(i)
            i += 1

    @property
    def text(self) -> str:
        return "".join(self.letters)


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if len(b) < SHORT or len(a) < SHORT:
        return 1.0 if a == b else 0.0
    if a in b:
        return 1.0      # the page is a piece of the unit (the PDF split it)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < MIN_RATIO or matcher.quick_ratio() < MIN_RATIO:
        return 0.0
    return matcher.ratio()


def pair(pages: list[Page], units: list[Unit]) -> dict[str, tuple[Unit, float]]:
    """Each page's unit; recurring short units are told apart by order."""
    paired: dict[str, tuple[Unit, float]] = {}
    previous = -1
    for page in pages:
        scores = [similarity(page.text, unit.text) for unit in units]
        best = max(scores, default=0.0)
        if best < MIN_RATIO:
            continue
        candidates = [i for i, s in enumerate(scores) if s >= best - TIE]
        # the first candidate after the previous page's unit, else the nearest
        after = [i for i in candidates if i > previous]
        index = min(after) if after else min(candidates, key=lambda i: abs(i - previous))
        paired[page.name] = (units[index], scores[index])
        previous = index
    return paired


# --------------------------------------------------------------------------
# placing the marks
# --------------------------------------------------------------------------

def folio_label(folio: str) -> str:
    m = re.fullmatch(r"(\d+)\s*([rv])", folio.strip())
    if not m:
        return folio
    return "л. %s%s" % (m.group(1), " об." if m.group(2) == "v" else "")


def folio_range(first: str, last: str) -> str:
    a, b = folio_label(first), folio_label(last)
    return a if a == b else "%s–%s" % (a, b[len("л. "):])


def place(page: Page, unit: Unit, report: list[str]) -> tuple[list[tuple[int, str]], str, str, int]:
    """Where the unit's marks go in the page, the folio range, and how many
    marks fall within the part of the unit the page holds."""
    matcher = difflib.SequenceMatcher(None, page.text, unit.text, autojunk=False)
    blocks = matcher.get_matching_blocks()
    # the part of the unit the page holds: all of it, or a piece if the PDF
    # split the unit between files
    solid = [b for b in blocks if b.size >= CONTEXT] or blocks[:1]
    low, high = solid[0].b, solid[-1].b + solid[-1].size
    if solid[0].a > CONTEXT or len(page.letters) - (solid[-1].a + solid[-1].size) > CONTEXT:
        low, high = 0, len(unit.letters)
    inserts: list[tuple[int, str]] = []
    first = unit.start_folio
    considered = 0
    for index, kind, folio in unit.marks:
        if index <= low:
            first = folio       # in effect where the page's text begins
    last = first
    for index, kind, folio in unit.marks:
        if index >= high or index < low or (index == low and low > 0):
            continue            # outside the page's text, or where it begins
        considered += 1
        if index == 0:
            first = last = folio
        spot = None
        edge = False
        for a, b, size in blocks:
            if b <= index < b + size:
                before, after = index - b, b + size - index
                if (before >= CONTEXT or index in (0, low)) and after >= CONTEXT:
                    spot = a + before
                elif (after >= CONTEXT or before >= CONTEXT) and size >= 2 * CONTEXT:
                    spot, edge = a + before, True
                break
        if spot is None:
            # the texts differ right at the mark: put it where the letters
            # agreeing on one side of it end
            for a, b, size in blocks:
                if size >= CONTEXT and b + size == index and a + size < len(page.letters):
                    spot, edge = a + size, True
                    break
                if size >= CONTEXT and b == index:
                    spot, edge = a, True
                    break
        if edge:
            report.append("%s: %s (%s) placed where the texts begin to differ; please check  …%s|%s…"
                          % (page.name, folio_label(folio), unit,
                             unit.text[max(0, index - 12):index], unit.text[index:index + 12]))
        if spot is None:
            report.append("%s: %s (%s) not placed: the texts disagree around it  …%s|%s…"
                          % (page.name, folio_label(folio), unit,
                             unit.text[max(0, index - 12):index], unit.text[index:index + 12]))
            last = folio
            continue
        offset = page.offsets[spot]
        if kind == "PAGE" and index > 0:
            # between words: before any tag that opens the word
            while offset > 0 and page.body[offset - 1] == ">":
                start = page.body.rfind("<", 0, offset - 1)
                if page.body.startswith("</", start):
                    break
                offset = start
        inserts.append((offset, folio))
        last = folio
    return inserts, first, last, considered


def apply(page: Page, inserts: list[tuple[int, str]], first: str, last: str) -> str:
    body = page.body
    for offset, folio in sorted(inserts, reverse=True):
        body = body[:offset] + '<span class="folio" data-folio="%s"></span>' % folio_label(folio) + body[offset:]
    head = page.head
    if first:
        rng = folio_range(first, last)

        def retitle(m: re.Match) -> str:
            return m.group(1) + ", " + rng + m.group(3)

        # «Соф. 518[, л. …]: …» or «Соф. 518[, л. …], 518_p27»
        pattern = re.compile(r"(Соф\.\s*\d+)(, л\. [^:\"\n]*?)?((?::|, \d+_p\d+|\")|$)", re.M)
        lines = head.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("title: ") or line.startswith("# "):
                lines[i] = pattern.sub(retitle, line, count=1)
        head = "\n".join(lines)
    return head + body


# --------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Mark the folios of Соф. 518 and 519 in their full texts.")
    parser.add_argument("--mns-dir", default=DEFAULT_MNS_DIR,
                        help="where 518_03.mns and 519_03.mns are (default: scripts/mns/)")
    parser.add_argument("--report", help="write the pages and marks that could not be placed here")
    parser.add_argument("--dry-run", action="store_true", help="write nothing")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)

    report: list[str] = []
    totals = dict(pages=0, paired=0, changed=0, marks=0, placed=0)
    for shelfmark, mns in MANUSCRIPTS.items():
        units = read_mns(os.path.join(args.mns_dir, mns))
        pages = sorted((Page(p) for p in glob.glob(os.path.join(SRC_ROOT, shelfmark, shelfmark + "_p*.md"))),
                       key=lambda p: p.number)
        paired = pair(pages, units)
        totals["pages"] += len(pages)
        for page in pages:
            if page.name not in paired:
                report.append("%s: no unit of %s matches it; left as it is (set its folios by hand)" % (page.name, mns))
                continue
            unit, score = paired[page.name]
            totals["paired"] += 1
            inserts, first, last, considered = place(page, unit, report)
            totals["marks"] += considered
            totals["placed"] += len(inserts)
            new = apply(page, inserts, first, last)
            if new != page.original:
                totals["changed"] += 1
                if not args.dry_run:
                    with open(page.path, "w", encoding="utf-8") as fh:
                        fh.write(new)
            if not args.quiet:
                print("%s: %s, %s (%d of %d marks)" % (page.name, unit, folio_range(first, last) if first else "?",
                                                       len(inserts), considered), file=sys.stderr)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write("\n".join(report) + ("\n" if report else ""))
    print("%(pages)d pages, %(paired)d paired with the typing, %(changed)d changed; "
          "%(placed)d of %(marks)d folio marks placed" % totals, file=sys.stderr)
    if not args.report:
        for line in report:
            print("  " + line, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
