#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_font_table.py — build font_mapping.xlsx, the table that maps the legacy PDF fonts to Unicode.

The full texts under original/ are PDFs set in legacy 8-bit Church Slavonic
fonts (see pdf_glyphs.py).  This reads every glyph of every one of them and
writes a workbook with one row per glyph the PDFs use, showing the glyph as
the font draws it and a crop of a page where it occurs, for the Unicode to be
filled in by eye:

  * KirillicaWincyr — the LaTeX PDFs; one row per character code, with a
    second Unicode column for the glyph raised above the line;
  * CyrillicaBgEpigraph — the OpenOffice PDFs; one row per glyph, named by
    the byte it had in the font, and filled in from
    cyrillica_bg_epigraph_mod_to_unicode.json, the mapping odt2md.py uses;
  * Other fonts — the few glyphs of other fonts in the same PDFs.

The columns to fill in are kept when the workbook is rebuilt: what is typed
in them survives, matched by font and code.

Needs pdfminer.six, fontTools, Pillow and openpyxl (requirements-fonts.txt)
and pdftoppm (poppler-utils).

Usage:
    ./build_font_table.py [--catalog original] [-o scripts/font_mapping.xlsx]
"""

from __future__ import annotations

import argparse
import collections
import io
import json
import os
import subprocess
import sys
import tempfile

from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from PIL import Image, ImageChops, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pdf_glyphs as pg  # noqa: E402

DPI = 200               # resolution the page crops are cut at
CROP_SCALE = 0.55       # ... and shrunk by, to fit a cell
GLYPH_HEIGHT = 72       # height of the glyph pictures (the whole band), in pixels

THIN = Side(style="thin", color="BBBBBB")
BOX = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
HEAD = PatternFill("solid", fgColor="DDE4EE")
TO_FILL = PatternFill("solid", fgColor="FFF6D5")

# The columns that are typed in, per sheet; everything else is rebuilt.
INPUT_COLUMNS = {
    "KirillicaWincyr": ("Unicode", "Unicode when raised", "Notes"),
    "CyrillicaBgEpigraph": ("Unicode", "Notes"),
    "Other fonts": ("Unicode", "Notes"),
}


# --- pictures -------------------------------------------------------------

# Every glyph is drawn in the same band of the em, so that sizes and heights
# compare: a period stays small, a superscript stays high.
BAND_TOP, BAND_BOTTOM = 1.05, -0.35     # in ems, from the baseline


def draw_path(path, size: int) -> Image.Image | None:
    """Fill a Type 1 outline (pen operations in 1000 units per em), even-odd."""
    scale = size / 1000
    contours, current = [], []
    for operator, points in path[0]:
        if operator == "moveTo":
            current = [points[0]]
        elif operator == "lineTo":
            current.append(points[0])
        elif operator == "curveTo":
            (x0, y0), (a, b, c) = current[-1], points
            for i in range(1, 13):
                t = i / 12
                current.append(tuple((1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t * t * p2
                                     + t ** 3 * p3 for p0, p1, p2, p3 in zip((x0, y0), a, b, c)))
        elif operator in ("closePath", "endPath"):
            if len(current) > 2:
                contours.append(current)
            current = []
    if not contours:
        return None
    xs = [x for c in contours for x, _ in c]
    left = min(xs)
    width = int((max(xs) - left) * scale) + 3
    height = int((BAND_TOP - BAND_BOTTOM) * size)
    ink = Image.new("1", (width, height), 0)
    for contour in contours:
        shape = Image.new("1", (width, height), 0)
        ImageDraw.Draw(shape).polygon([((x - left) * scale + 1, BAND_TOP * size - y * scale) for x, y in contour],
                                      fill=1)
        ink = ImageChops.logical_xor(ink, shape)
    return ImageChops.invert(ink.convert("L"))


def draw_glyph(info: pg.Font, code: int, size: int = 96) -> Image.Image | None:
    """The glyph as the embedded font draws it, in the band, cropped at the sides."""
    if info.kind is None:
        return None
    if info.kind == "pfa":
        path = info.path(code)
        big = draw_path(path, 4 * size) if path else None      # drawn large, shrunk smooth
        return big.resize((max(1, big.width // 4), max(1, big.height // 4)), Image.LANCZOS) if big else None
    # A TrueType subset: look the glyph up by its code, through the subset's
    # own Mac table, not by Unicode.
    for encoding in ("armn", "symb", "unic"):
        try:
            font = ImageFont.truetype(io.BytesIO(info.program), size, encoding=encoding)
        except OSError:
            continue
        canvas = Image.new("L", (size * 4, size * 3), 255)
        baseline = size * 2
        ImageDraw.Draw(canvas).text((size * 2, baseline), chr(code), font=font, fill=0, anchor="ls")
        box = ImageChops.invert(canvas).getbbox()
        if box is not None:
            return canvas.crop((max(0, box[0] - 1), int(baseline - BAND_TOP * size),
                                box[2] + 1, int(baseline - BAND_BOTTOM * size)))
    return None                                             # a space, or not to be found


def draw_bitmap(bitmap) -> Image.Image:
    width, height, rows = bitmap
    image = Image.new("L", (width, height), 255)
    for y, row in enumerate(rows):
        for x, ink in enumerate(row):
            if ink:
                image.putpixel((x, y), 0)
    return image


def fit(image: Image.Image, height: int) -> Image.Image:
    """Scale the band to the height of the row."""
    scale = height / image.height
    return image.convert("RGB").resize((max(1, round(image.width * scale)), height), Image.LANCZOS)


def crop(glyph: dict, workdir: str, tag: str, box: bool = True) -> Image.Image:
    """A piece of the page around the glyph, the glyph boxed in red."""
    k = DPI / 72
    cx = (glyph["x0"] + glyph["x1"]) / 2
    left, right = cx - 75, cx + 75
    top, bottom = glyph["y1"] + 14, glyph["y0"] - 7
    out = os.path.join(workdir, tag)
    subprocess.run(["pdftoppm", "-r", str(DPI), "-f", str(glyph["page"] + 1), "-l", str(glyph["page"] + 1),
                    "-singlefile", "-x", str(int(left * k)), "-y", str(int((glyph["page_height"] - top) * k)),
                    "-W", str(int((right - left) * k)), "-H", str(int((top - bottom) * k)),
                    "-png", glyph["file"], out], check=True)
    image = Image.open(out + ".png").convert("RGB")
    if box:
        ImageDraw.Draw(image).rectangle(
            [(glyph["x0"] - left) * k - 2, (top - glyph["y1"]) * k - 2,
             (glyph["x1"] - left) * k + 2, (top - glyph["y0"]) * k + 2], outline=(220, 40, 40), width=2)
    return image.resize((int(image.width * CROP_SCALE), int(image.height * CROP_SCALE)), Image.LANCZOS)


def place(sheet, image: Image.Image, cell: str, workdir: str, offset: int = 4) -> None:
    path = os.path.join(workdir, "img%d.png" % len(os.listdir(workdir)))
    image.save(path)
    picture = XLImage(path)
    picture.width, picture.height = image.size
    column = sheet[cell].column - 1
    row = sheet[cell].row - 1
    marker = AnchorMarker(col=column, colOff=pixels_to_EMU(offset), row=row, rowOff=pixels_to_EMU(offset))
    picture.anchor = OneCellAnchor(_from=marker, ext=XDRPositiveSize2D(pixels_to_EMU(image.width),
                                                                        pixels_to_EMU(image.height)))
    sheet.add_image(picture)


# --- the workbook ---------------------------------------------------------

def header(sheet, columns) -> dict[str, int]:
    for i, (name, width) in enumerate(columns, 1):
        cell = sheet.cell(1, i, name)
        cell.font = Font(bold=True)
        cell.fill = HEAD
        cell.border = BOX
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        sheet.column_dimensions[get_column_letter(i)].width = width
    sheet.row_dimensions[1].height = 32
    return {name: i for i, (name, _) in enumerate(columns, 1)}


def write_row(sheet, row: int, columns: dict[str, int], values: dict, left=()) -> None:
    for name, index in columns.items():
        cell = sheet.cell(row, index, values.get(name))
        cell.border = BOX
        cell.alignment = Alignment(vertical="center", wrap_text=True,
                                   horizontal="left" if name in left else "center")
        if name in INPUT_COLUMNS.get(sheet.title, ()):
            cell.fill = TO_FILL
            if name.startswith("Unicode"):
                cell.font = Font(size=14)


def previous_input(path: str) -> dict:
    """What was typed in the input columns of an earlier build: {(sheet, key): {column: value}}."""
    if not os.path.exists(path):
        return {}
    kept = {}
    book = load_workbook(path)
    for title, wanted in INPUT_COLUMNS.items():
        if title not in book.sheetnames:
            continue
        sheet = book[title]
        names = [c.value for c in sheet[1]]
        for values in sheet.iter_rows(min_row=2, values_only=True):
            row = dict(zip(names, values))
            key = row_key(title, row)
            typed = {c: row.get(c) for c in wanted if row.get(c) not in (None, "", "—")}
            if typed:
                kept[(title, key)] = typed
    return kept


def row_key(title: str, row: dict):
    if title == "KirillicaWincyr":
        return row.get("Code")
    if title == "CyrillicaBgEpigraph":
        return row.get("Byte")
    return (row.get("Font"), row.get("Code"))


def example_rows(glyphs: list[dict]):
    """The first occurrence on the line and the first raised one."""
    ordered = sorted(glyphs, key=lambda g: (g["file"], g["page"], -g["y0"], g["x0"]))
    on_line = next((g for g in ordered if not g["raised"]), None)
    raised = next((g for g in ordered if g["raised"]), None)
    return on_line, raised


def where(glyph: dict) -> str:
    return "%s p.%d%s" % (os.path.basename(glyph["file"]), glyph["page"] + 1,
                          " (raised)" if glyph["raised"] else "")


def kirillica_sheet(book, glyphs, fonts, kept, workdir):
    sheet = book.create_sheet("KirillicaWincyr")
    columns = header(sheet, [
        ("Code", 7), ("Hex", 6), ("Glyph", 11), ("Read as cp1251", 9), ("Same glyph as", 9),
        ("Uses", 8), ("Files", 7), ("Raised uses", 8), ("Example on the line", 35),
        ("Example raised", 35), ("Example from", 22), ("Unicode", 14), ("Unicode when raised", 14),
        ("Notes", 30)])
    sheet.freeze_panes = "C2"
    by_code = collections.defaultdict(list)
    for glyph in glyphs:
        if glyph["font"] == pg.KIRILLICA:
            by_code[glyph["code"]].append(glyph)
    outline = {code: uses[0]["outline"] for code, uses in by_code.items()}
    same = collections.defaultdict(list)
    for code, drawn in outline.items():
        same[drawn].append(code)
    row = 2
    for code in sorted(by_code):
        uses = by_code[code]
        on_line, raised = example_rows(uses)
        picture = draw_glyph(*fonts[(pg.KIRILLICA, code)])
        twins = [c for c in same[outline[code]] if c != code]
        values = {"Code": code, "Hex": "%02X" % code, "Read as cp1251": bytes([code]).decode("cp1251"),
                  "Same glyph as": ", ".join(map(str, twins)), "Uses": len(uses),
                  "Files": len({g["file"] for g in uses}), "Raised uses": sum(g["raised"] for g in uses),
                  "Example from": "\n".join(where(g) for g in (on_line, raised) if g)}
        values.update(kept.get(("KirillicaWincyr", code), {}))
        write_row(sheet, row, columns, values, left=("Example from", "Notes"))
        shown = fit(picture, GLYPH_HEIGHT)
        place(sheet, shown, "C%d" % row, workdir, 8)
        height = shown.height + 16
        for column, glyph in (("Example on the line", on_line), ("Example raised", raised)):
            if glyph:
                image = crop(glyph, workdir, "k%d%s" % (code, column[8]))
                place(sheet, image, "%s%d" % (get_column_letter(columns[column]), row), workdir)
                height = max(height, image.height + 10)
        sheet.row_dimensions[row].height = height * 0.75
        row += 1
    sheet.auto_filter.ref = "A1:%s%d" % (get_column_letter(len(columns)), row - 1)


def epigraph_sheet(book, glyphs, fonts, kept, workdir, mapping_path):
    with open(mapping_path, encoding="utf-8") as fh:
        known = json.load(fh)["byte_mapping"]
    applied = 0
    sheet = book.create_sheet("CyrillicaBgEpigraph")
    columns = header(sheet, [
        ("Byte", 7), ("Hex", 6), ("Glyph", 11), ("Read as cp1251", 9), ("The PDF reads it as", 12),
        ("Also at byte", 8), ("Width", 7), ("Uses", 8), ("Files", 7), ("Example", 35),
        ("Example from", 22), ("Remark", 26), ("Unicode", 14), ("Unicode from", 18), ("Notes", 30)])
    sheet.freeze_panes = "C2"
    by_outline = collections.defaultdict(list)
    for glyph in glyphs:
        if glyph["font"] == pg.EPIGRAPH:
            by_outline[glyph["outline"]].append(glyph)

    def bytes_of(outline):
        return collections.Counter(pg.legacy_byte(g["unicode"]) for g in by_outline[outline]).most_common()

    row = 2
    for outline in sorted(by_outline, key=lambda o: bytes_of(o)[0][0] if bytes_of(o)[0][0] is not None else 999):
        uses = by_outline[outline]
        found = bytes_of(outline)
        byte = found[0][0]
        info, code = fonts[(pg.EPIGRAPH, outline)]
        name = info.tt["cmap"].tables[0].cmap[code]
        width = round(info.tt["hmtx"][name][0] * 1000 / info.tt["head"].unitsPerEm)
        readings = sorted({g["unicode"] for g in uses if g["unicode"]})
        target = known.get("0x%02X" % byte) if byte is not None else None
        source = None
        if target is not None:
            source = "cyrillica_bg_epigraph_mod_to_unicode.json"
        elif byte is not None:
            target, source = bytes([byte]).decode("cp1251"), "itself (not in the JSON, passed through)"
        on_line = example_rows(uses)[0] or uses[0]
        values = {"Byte": byte, "Hex": "%02X" % byte if byte is not None else "",
                  "Read as cp1251": bytes([byte]).decode("cp1251", "replace") if byte is not None else "",
                  "The PDF reads it as": " ".join(r if r.isprintable() else "U+%04X" % ord(r) for r in readings),
                  "Also at byte": ", ".join(str(b) for b, _ in found[1:]), "Width": width,
                  "Uses": len(uses), "Files": len({g["file"] for g in uses}),
                  "Example from": where(on_line), "Unicode": target, "Unicode from": source,
                  "Remark": "zero width: set over the letter before it (a titlo, or a superscript letter)"
                           if width < 30 and byte != 32 else None}
        typed = dict(kept.get(("CyrillicaBgEpigraph", byte), {}))
        # The value the script fills in itself is not input: it is filled in
        # afresh, so that a change to the JSON comes through.  Anything else
        # in the column was typed, and is kept.
        if typed.get("Unicode") == target:
            del typed["Unicode"]
        if "Unicode" in typed:
            values["Unicode from"] = "typed in"
        values.update(typed)
        applied += bool(typed)
        write_row(sheet, row, columns, values, left=("Example from", "Remark", "Unicode from", "Notes"))
        picture = draw_glyph(info, code)
        height = 30
        if picture is not None:
            shown = fit(picture, GLYPH_HEIGHT)
            place(sheet, shown, "C%d" % row, workdir, 8)
            height = shown.height + 16
            image = crop(on_line, workdir, "e%s" % outline)
            place(sheet, image, "%s%d" % (get_column_letter(columns["Example"]), row), workdir)
            height = max(height, image.height + 10)
        sheet.row_dimensions[row].height = height * 0.75
        row += 1
    sheet.auto_filter.ref = "A1:%s%d" % (get_column_letter(len(columns)), row - 1)
    return applied


PLAIN_FONTS = ("CourierNewPS-BoldMT", "CourierNewPSMT", "TimesNewRomanPSMT")


def other_sheet(book, glyphs, fonts, kept, workdir):
    sheet = book.create_sheet("Other fonts")
    columns = header(sheet, [
        ("Font", 22), ("Code", 7), ("The PDF reads it as", 12), ("Glyph", 11), ("Uses", 8), ("Files", 7),
        ("Raised uses", 8), ("Example", 35), ("Example from", 22), ("Remark", 36), ("Unicode", 14),
        ("Notes", 30)])
    groups = collections.defaultdict(list)
    for glyph in glyphs:
        if glyph["font"] in (pg.KIRILLICA, pg.EPIGRAPH):
            continue
        key = (glyph["font"], "all") if glyph["font"] in PLAIN_FONTS else (glyph["font"], glyph["code"])
        groups[key].append(glyph)
    row = 2
    for key in sorted(groups, key=lambda k: (k[0] in PLAIN_FONTS, k[0], str(k[1]))):
        font, code = key
        uses = groups[key]
        on_line = example_rows(uses)[0] or uses[0]
        readings = "".join(sorted({g["unicode"] for g in uses if g["unicode"] and g["unicode"].strip()}))
        values = {"Font": font, "Code": code, "The PDF reads it as": readings, "Uses": len(uses),
                  "Files": len({g["file"] for g in uses}), "Raised uses": sum(g["raised"] for g in uses),
                  "Example from": where(on_line)}
        if font in PLAIN_FONTS:
            values["Unicode"] = "—"
            values["Remark"] = ("Plain modern text (headings, editorial notes) in the OpenOffice PDFs; "
                               "the PDF reads it correctly, no mapping needed.")
        elif font == pg.TYPE3:
            values["Remark"] = ("One bitmap glyph, at two sizes, in all the Type 3 fonts (F1–F5). Viewers draw it "
                               "so small that it looks like a box; the Glyph column shows the bitmap itself. It "
                               "stands at the start of headings and in the middle of lines.")
        values.update(kept.get(("Other fonts", key), {}))
        write_row(sheet, row, columns, values,
                  left=("Font", "The PDF reads it as", "Example from", "Remark", "Notes"))
        height = 30
        if font not in PLAIN_FONTS:
            info, first = fonts[(font, code)]
            picture = (draw_bitmap(info.type3_bitmap(code)) if font == pg.TYPE3 else draw_glyph(info, first))
            if picture is not None:
                shown = fit(picture, GLYPH_HEIGHT)
                place(sheet, shown, "D%d" % row, workdir, 8)
                height = shown.height + 16
        if font == pg.TYPE3:    # pdfminer misplaces Type 3 glyphs: show the start of the glyph that follows
            on_line = dict(on_line)
            following = next_glyph(glyphs, on_line)
            if following:
                on_line.update(x0=following["x0"] - 14, x1=following["x0"] - 2,
                               y0=following["y0"], y1=following["y1"])
        image = crop(on_line, workdir, "o%s%s" % (font, code), box=font != pg.TYPE3)
        place(sheet, image, "%s%d" % (get_column_letter(columns["Example"]), row), workdir)
        sheet.row_dimensions[row].height = max(height, image.height + 10) * 0.75
        row += 1


def next_glyph(glyphs, glyph):
    seen = False
    for other in glyphs:
        if other["file"] != glyph["file"] or other["page"] != glyph["page"]:
            if seen:
                return None
            continue
        if seen and other["font"] != pg.TYPE3:
            return other
        if (other["x0"], other["y0"], other["font"]) == (glyph["x0"], glyph["y0"], glyph["font"]):
            seen = True
    return None


README = [
    "Mapping the legacy Church Slavonic fonts of the PDFs to Unicode",
    "",
    "Built by scripts/build_font_table.py from the PDFs under original/. Rebuilding keeps what is typed in the yellow columns.",
    "",
    'Sheet "KirillicaWincyr": the PDFs typeset with LaTeX (dvipdfm).',
    "  One row per character code. They all embed a subset of the same font, and every code draws the same glyph in all of them.",
    "  Glyph: the glyph as the font draws it. Example: a crop from a real page, the glyph boxed in red.",
    "  Read as cp1251: what the byte means in Windows-1251, which the font roughly follows. A hint, not the answer (104 «h» is ѣ, 139 «‹» is є).",
    "  Same glyph as: codes that draw an identical glyph, which should usually get the same mapping.",
    "  Raised uses: how often the glyph stands above the line, as a superscript letter or a titlo, judged from its position over a line of text.",
    "  Fill in: Unicode (on the line) and Unicode when raised, e.g. a raised с is ⷭ U+2DED COMBINING CYRILLIC LETTER ES. Leave the second empty to use the first.",
    "",
    'Sheet "CyrillicaBgEpigraph": the PDFs made with OpenOffice (520–531, files *_t*.pdf).',
    "  One row per glyph of the font CyrillicaBgEpigraphMod. These PDFs renumber the font in every file, so the row is named by the byte the glyph had in the font, read back from what the PDF says the glyph is.",
    "  The PDF reads it as: what copy-and-paste from the PDF gives. The same glyph comes out differently from file to file (Я, ß and ί are all byte DF), which is why it cannot be used as it is.",
    "  Unicode is filled in from scripts/cyrillica_bg_epigraph_mod_to_unicode.json, the mapping odt2md.py already uses for this font; bytes it leaves out pass through unchanged. Check it, and correct it where the glyph says otherwise.",
    "  Superscript letters and titlos are glyphs of their own here, of (nearly) zero width, set over the letter before them.",
    "  Width: in thousandths of an em.",
    "",
    "Write Unicode as the characters themselves, or as U+XXXX codes separated by spaces. Notes: anything the converter should know. (Remark is written by the script.)",
    "",
    'Sheet "Other fonts": the few glyphs in the same PDFs that come from other fonts (the · separator, brackets, the Type 3 glyph; Courier and Times text, which needs no mapping).',
]


def main(argv: list[str]) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    parser = argparse.ArgumentParser(description="Build the table that maps the legacy PDF fonts to Unicode.")
    parser.add_argument("--catalog", default=os.path.join(root, "original"),
                        help="where to look for the PDFs (default: ../original)")
    parser.add_argument("-o", "--output", default=os.path.join(here, "font_mapping.xlsx"),
                        help="the workbook to write (default: font_mapping.xlsx beside this script)")
    parser.add_argument("--epigraph-map", default=os.path.join(here, "cyrillica_bg_epigraph_mod_to_unicode.json"))
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)

    pdfs = sorted((os.path.join(d, f) for d, _, files in os.walk(args.catalog) for f in files
                   if f.lower().endswith(".pdf")),
                  key=lambda p: [int(t) if t.isdigit() else t for t in
                                 __import__("re").split(r"(\d+)", os.path.relpath(p, args.catalog))])
    glyphs, fonts = [], {}
    for path in pdfs:
        glyphs += pg.read_pdf(os.path.relpath(path), fonts)
    pg.mark_raised(glyphs)
    if not args.quiet:
        print("read %d glyphs from %d PDFs" % (len(glyphs), len(pdfs)))

    kept = previous_input(args.output)
    book = Workbook()
    readme = book.active
    readme.title = "Read me"
    for i, line in enumerate(README, 1):
        readme.cell(i, 1, line).alignment = Alignment(wrap_text=True, vertical="top")
    readme.cell(1, 1).font = Font(bold=True, size=13)
    readme.column_dimensions["A"].width = 120
    with tempfile.TemporaryDirectory() as workdir:
        kirillica_sheet(book, glyphs, fonts, kept, workdir)
        typed_in = epigraph_sheet(book, glyphs, fonts, kept, workdir, args.epigraph_map)
        other_sheet(book, glyphs, fonts, kept, workdir)
        typed_in += sum(1 for title, _ in kept if title != "CyrillicaBgEpigraph")
        book.active = 1
        book.save(args.output)
    if not args.quiet:
        print("wrote %s (%d typed-in rows kept)" % (os.path.relpath(args.output), typed_in))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
