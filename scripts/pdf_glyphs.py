#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pdf_glyphs.py — read the glyphs of the legacy PDFs, one by one, with where they stand.

The PDFs under original/ (the full texts linked from the descriptions) set
their Church Slavonic in two legacy 8-bit fonts that no text extractor reads
correctly:

  * KirillicaWincyr, a Type 1 font, in the PDFs typeset with LaTeX (dvipdfm).
    The character code is the key: it means the same glyph in every file,
    although the glyph names inside the font are Latin ones that mean nothing.
    Superscript letters and titlos are separate glyphs, raised by position.
  * CyrillicaBgEpigraphMod, a TrueType font, in the PDFs made with OpenOffice.
    Each file renumbers the font from 1, so the code means nothing across
    files; the PDF's own ToUnicode reading does, once it is turned back into
    the byte it was in the font (see legacy_byte).  Superscript letters and
    titlos are glyphs of their own, of zero width.

This reads every glyph drawn on every page, with its font, code, the PDF's
Unicode reading of it, its box, size and fill color, so that a converter can
rebuild the text from it.  As a script it writes them out as JSON.

Needs pdfminer.six and fontTools (see requirements-fonts.txt).

Usage:
    ./pdf_glyphs.py FILE.pdf... [-o glyphs.json] [--fonts DIR]
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import os
import sys

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import resolve1

KIRILLICA = "KirillicaWincyr"
EPIGRAPH = "CyrillicaBgEpigraphMod-Normal"
TYPE3 = "Type3"

# The code pages the OpenOffice files were saved under, in the order to try
# them: the same font byte surfaces as Я, ß or ί depending on the file.
CODEPAGES = ("cp1251", "cp1252", "cp1253", "cp1250", "latin-1")


def base_name(fontname) -> str:
    """The font's name without the subset prefix («GUZPYV+»)."""
    name = fontname if isinstance(fontname, str) else str(fontname or "")
    return name.split("+", 1)[-1] if name not in ("unknown", "") else TYPE3


def legacy_byte(text: str | None) -> int | None:
    """The 8-bit code a character of the OpenOffice PDFs had in the font."""
    if not text or len(text) != 1:
        return None
    for codepage in CODEPAGES:
        try:
            encoded = text.encode(codepage)
        except UnicodeEncodeError:
            continue
        if len(encoded) == 1:
            return encoded[0]
    return None


def type1_to_pfa(stream) -> bytes:
    """An embedded Type 1 font program (FontFile) as a .pfa FreeType can open."""
    data = stream.get_data()
    clear = int(resolve1(stream.attrs["Length1"]))
    secret = int(resolve1(stream.attrs["Length2"]))
    lines = [data[:clear].rstrip(b"\0")]
    hexed = data[clear:clear + secret].hex().encode()
    lines += [hexed[i:i + 64] for i in range(0, len(hexed), 64)]
    lines += [b"0" * 64] * 8 + [b"cleartomark"]
    return b"\n".join(lines) + b"\n"


def type1_charstrings(stream) -> tuple[dict[int, str], dict[str, bytes], list[bytes]]:
    """The built-in encoding (code -> glyph name), decrypted charstrings and Subrs of a FontFile."""
    import re
    from fontTools.misc.eexec import decrypt
    data = stream.get_data()
    clear = int(resolve1(stream.attrs["Length1"]))
    secret = data[clear:clear + int(resolve1(stream.attrs["Length2"]))]
    if re.fullmatch(rb"[0-9A-Fa-f\s]+", secret[:64]):       # stored in hex
        secret = bytes.fromhex(re.sub(rb"\s", b"", secret).decode())
    private = decrypt(secret, 55665)[0][4:]
    lenIV = re.search(rb"/lenIV (\d+)", private)
    skip = int(lenIV.group(1)) if lenIV else 4
    encoding = {int(code): name.decode() for code, name in re.findall(rb"dup (\d+) */(\S+) +put", data[:clear])}
    subrs = []
    for found in re.finditer(rb"dup (\d+) (\d+) (?:RD|-\|) ", private[:private.find(b"/CharStrings")]):
        at = found.end()
        subrs.append(decrypt(private[at:at + int(found.group(2))], 4330)[0][skip:])
    charstrings = {}
    start = private.find(b"/CharStrings")
    for found in re.finditer(rb"/(\S+) (\d+) (?:RD|-\|) ", private[start:]):
        at = start + found.end()
        charstrings[found.group(1).decode()] = decrypt(private[at:at + int(found.group(2))], 4330)[0][skip:]
    return encoding, charstrings, subrs


def type1_path(program: bytes, subrs: list[bytes]) -> list:
    """The path a Type 1 charstring draws, without its hints."""
    from fontTools.misc.psCharStrings import T1CharString
    from fontTools.pens.recordingPen import RecordingPen
    pen = RecordingPen()
    charstring = T1CharString(program, subrs=[T1CharString(s) for s in subrs])
    charstring.draw(pen)
    return [pen.value, charstring.width]


class Font:
    """What the PDF says about one font object, beyond what pdfminer keeps."""

    def __init__(self, pdffont, spec):
        self.name = base_name(pdffont.fontname)
        self.spec = spec or {}
        self.program = None     # bytes of the embedded font, as a usable file
        self.kind = None        # "pfa" or "ttf"
        self.tt = None          # fontTools view of a TrueType program
        self.bitmaps = self._type3_bitmaps() if self.spec.get("Subtype") is not None \
            and getattr(resolve1(self.spec.get("Subtype")), "name", "") == "Type3" else {}
        descriptor = resolve1(self.spec.get("FontDescriptor")) or {}
        if "FontFile2" in descriptor:
            self.kind = "ttf"
            self.program = resolve1(descriptor["FontFile2"]).get_data()
            from fontTools.ttLib import TTFont
            self.tt = TTFont(io.BytesIO(self.program))
        elif "FontFile" in descriptor:
            self.kind = "pfa"
            stream = resolve1(descriptor["FontFile"])
            self.program = type1_to_pfa(stream)
            self.t1_encoding, self.t1_charstrings, self.t1_subrs = type1_charstrings(stream)
            self.t1_encoding.update(self._differences())

    def outline(self, code: int) -> str | None:
        """A short hash of the glyph's outline, the same wherever the glyph is drawn."""
        if self.kind == "pfa":
            charstring = self.t1_charstrings.get(self.t1_encoding.get(code))
            if charstring is None:
                return None
            return hashlib.md5(repr(self.path(code)).encode()).hexdigest()[:8]
        if self.tt is None:
            return None
        name = self.tt["cmap"].tables[0].cmap.get(code)
        if name is None:
            return None
        glyf = self.tt["glyf"]
        coords = list(glyf[name].getCoordinates(glyf)[0]) if glyf[name].numberOfContours else []
        key = repr((coords, self.tt["hmtx"][name][0]))
        return hashlib.md5(key.encode()).hexdigest()[:8]

    def path(self, code: int):
        """[pen operations, advance width] of a Type 1 glyph, in font units."""
        charstring = self.t1_charstrings.get(self.t1_encoding.get(code))
        return type1_path(charstring, self.t1_subrs) if charstring is not None else None

    def _differences(self) -> dict[int, str]:
        """The glyph names the PDF's own /Encoding gives, over the font's built-in ones."""
        encoding = resolve1(self.spec.get("Encoding"))
        names, at = {}, 0
        if isinstance(encoding, dict):
            for item in resolve1(encoding.get("Differences")) or []:
                if isinstance(item, int):
                    at = item
                else:
                    names[at] = getattr(item, "name", str(item)).lstrip("/")
                    at += 1
        return names

    def type3_bitmap(self, code: int):
        """The 1-bit image a Type 3 glyph draws: (width, height, rows of 0/1)."""
        return self.bitmaps.get(code)

    def _type3_bitmaps(self) -> dict:
        """Decode the bitmap of every glyph of a Type 3 font, while the PDF is open.

        dvipdfm writes each glyph of a Metafont bitmap font as one inline
        image mask; a 0 bit is ink.
        """
        import re
        procs = resolve1(self.spec.get("CharProcs")) or {}
        encoding = resolve1(self.spec.get("Encoding")) or {}
        names = {}
        at = 0
        for item in resolve1(encoding.get("Differences")) or []:
            if isinstance(item, int):
                at = item
            else:
                names[getattr(item, "name", str(item)).lstrip("/")] = at
                at += 1
        bitmaps = {}
        for name, proc in procs.items():
            data = resolve1(proc).get_data()
            found_w, found_h = re.search(rb"/W (\d+)", data), re.search(rb"/H (\d+)", data)
            if not (found_w and found_h and b"ID " in data):
                continue
            width, height = int(found_w.group(1)), int(found_h.group(1))
            start = data.index(b"ID ") + 3
            per_row = (width + 7) // 8
            raw = data[start:start + per_row * height]
            rows = [[0 if (raw[y * per_row + x // 8] >> (7 - x % 8)) & 1 else 1
                     for x in range(width)] for y in range(height)]
            code = names.get(name, int(name[1:], 16) if re.fullmatch(r"x[0-9a-f]+", name) else None)
            if code is not None:
                bitmaps[code] = (width, height, rows)
        return bitmaps


class _Resources(PDFResourceManager):
    """Remembers the PDF dictionary behind every font pdfminer loads."""

    def __init__(self):
        super().__init__(caching=True)
        self.specs = {}

    def get_font(self, objid, spec):
        font = super().get_font(objid, spec)
        self.specs[id(font)] = spec
        return font


class _Collector(PDFPageAggregator):
    def __init__(self, rsrcmgr):
        super().__init__(rsrcmgr, laparams=None)
        self.fonts = {}

    def font(self, pdffont) -> Font:
        key = id(pdffont)
        if key not in self.fonts:
            self.fonts[key] = Font(pdffont, self.rsrcmgr.specs.get(key))
        return self.fonts[key]

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate):
        advance = super().render_char(matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate)
        item = self.cur_item._objs[-1]
        item.cid = cid
        item.origin_y = matrix[5]
        item.font_info = self.font(font)
        try:
            item.unicode = font.to_unichr(cid)
        except Exception:
            item.unicode = None
        return advance


def _color(graphicstate):
    color = getattr(graphicstate, "ncolor", None)
    if color is None:
        return None
    if isinstance(color, (int, float)):
        return [round(float(color), 3)]
    return [round(float(c), 3) for c in color]


def read_pdf(path: str, fonts: dict | None = None) -> list[dict]:
    """Every glyph drawn in the PDF, in the order it is drawn.

    If fonts is given, the embedded font programs are added to it, keyed by
    (font name, code) for the first file that has the glyph: what is needed
    to draw the glyph later.
    """
    glyphs = []
    rsrcmgr = _Resources()
    device = _Collector(rsrcmgr)
    interpreter = PDFPageInterpreter(rsrcmgr, device)
    with open(path, "rb") as fh:
        for number, page in enumerate(PDFPage.create_pages(PDFDocument(PDFParser(fh)))):
            interpreter.process_page(page)
            layout = device.get_result()
            for item in layout:
                if not isinstance(item, LTChar):
                    continue
                info = item.font_info
                glyph = {
                    "file": path, "page": number, "font": info.name, "code": item.cid,
                    "unicode": item.unicode, "x0": round(item.x0, 2), "y0": round(item.y0, 2),
                    "x1": round(item.x1, 2), "y1": round(item.y1, 2),
                    "baseline": round(item.origin_y, 2), "size": round(item.size, 2),
                    "page_height": layout.height, "color": _color(item.graphicstate),
                    "outline": info.outline(item.cid),
                }
                glyphs.append(glyph)
                if fonts is not None:
                    # TrueType subsets are renumbered in every file: key them by glyph
                    key = (info.name, glyph["outline"] if info.kind == "ttf" else item.cid)
                    if key not in fonts:
                        fonts[key] = (info, item.cid)
    return glyphs


def mark_raised(glyphs: list[dict], body_font: str = KIRILLICA) -> None:
    """Set "raised" on every glyph that stands above a line of text.

    A glyph is raised when, on the same page, a row of body-font glyphs with
    more glyphs than its own row runs at most 0.9 em below it: that tells a
    superscript letter or a titlo (9 pt and 3-4 pt above the line in the
    LaTeX PDFs) from a short line of its own.  Glyphs of other fonts are
    judged against the same rows.
    """
    pages = collections.defaultdict(list)
    for glyph in glyphs:
        pages[(glyph["file"], glyph["page"])].append(glyph)
    for page in pages.values():
        body = [g for g in page if g["font"] == body_font]
        rows = collections.Counter(round(g["y0"], 1) for g in body)
        sizes = collections.Counter(g["size"] for g in body)
        em = sizes.most_common(1)[0][0] if sizes else 12.0
        for glyph in page:
            y = round(glyph["y0"], 1)
            glyph["raised"] = glyph["font"] != TYPE3 and any(
                0.8 < y - row <= 0.9 * em and count >= 3 and count > rows.get(y, 0)
                for row, count in rows.items())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="List the glyphs of PDFs as JSON.")
    parser.add_argument("pdf", nargs="+")
    parser.add_argument("-o", "--output", help="write here instead of to stdout")
    args = parser.parse_args(argv)
    glyphs = []
    for path in args.pdf:
        glyphs += read_pdf(path)
    mark_raised(glyphs)
    out = open(args.output, "w", encoding="utf-8") if args.output else sys.stdout
    json.dump(glyphs, out, ensure_ascii=False)
    if args.output:
        out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
