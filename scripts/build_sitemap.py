#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_sitemap.py — write the sitemap.xml of the website after a build.

The web root holds much more than the catalog: the rest of
byzantinorossica.ponomar.net is kept by hand and is not in this repository.
So the sitemap is made of two parts:

  * the entries of the hand-kept sitemap.xml at the top of the repository
    that are NOT built here are copied over unchanged;
  * every page the build wrote into the site tree (sof-catalog.html,
    sof-catalog-en.html, sof-index.html and everything under sof-catalog/)
    gets a fresh entry.  A PDF is listed only when no page of the same name
    holds its text (520_t9.pdf has 520_t9.html, so it is left out).

The <lastmod> of a built page is the date of the last commit that changed its
source: the .md for a page, the file itself for a PDF.  The three main pages
are regenerated from the whole catalog, so theirs is the date of the last
commit that changed original/ or the page.  This needs the full history: a
shallow clone (actions/checkout's default) would date every page to the last
commit, so the script warns when it finds one.

Only the Python standard library is used.

Usage:
    python3 scripts/build_sitemap.py [SITE] [--hand sitemap.xml] [-o OUT]
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import urllib.parse
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_URL = "https://byzantinorossica.ponomar.net/"
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"

CATALOG_DIR = "sof-catalog"      # built from original/ by md2html.py
SOURCE_DIR = "original"
MAIN_PAGES = ("sof-catalog.html", "sof-catalog-en.html", "sof-index.html")
PAGE_EXT = (".html",)
ASSET_EXT = (".pdf",)


def natural_key(text: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]


def git_dates() -> tuple[dict[str, str], bool]:
    """Last commit date (YYYY-MM-DD) of every file in the history, and whether
    the clone is shallow."""
    shallow = subprocess.run(
        ["git", "-C", ROOT, "rev-parse", "--is-shallow-repository"],
        capture_output=True, text=True).stdout.strip() == "true"
    log = subprocess.run(
        ["git", "-C", ROOT, "-c", "core.quotepath=off", "log",
         "--format=%x00%cs", "--name-only", "--no-renames"],
        capture_output=True, text=True, encoding="utf-8", check=True).stdout
    dates: dict[str, str] = {}
    for chunk in log.split("\0")[1:]:
        lines = chunk.strip("\n").split("\n")
        date = lines[0]
        for name in lines[1:]:
            if name:
                dates.setdefault(name, date)   # newest commit comes first
    return dates, shallow


def source_of(rel: str) -> str:
    """Repository path of the file a built page was made from."""
    if not rel.startswith(CATALOG_DIR + "/"):
        return rel
    inner = rel[len(CATALOG_DIR) + 1:]
    stem, ext = os.path.splitext(inner)
    if ext in PAGE_EXT:
        if os.path.basename(stem) == "index":
            return os.path.join(SOURCE_DIR, os.path.dirname(stem), "README.md")
        return os.path.join(SOURCE_DIR, stem + ".md")
    return os.path.join(SOURCE_DIR, inner)


def built_files(site: str) -> list[str]:
    found = []
    for dirpath, dirnames, filenames in os.walk(site):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        names = set(filenames)
        for name in filenames:
            stem, ext = os.path.splitext(name)
            ext = ext.lower()
            if ext in ASSET_EXT and stem + ".html" in names:
                continue
            if ext in PAGE_EXT or ext in ASSET_EXT:
                rel = os.path.relpath(os.path.join(dirpath, name), site)
                found.append(rel.replace(os.sep, "/"))
    found.sort(key=lambda r: (r.startswith(CATALOG_DIR + "/"), natural_key(r)))
    return found


def hand_entries(path: str, base: str, built: set[str]) -> list[tuple[str, str]]:
    """(loc, lastmod) of the hand-kept sitemap's entries the build does not
    replace."""
    if not os.path.exists(path):
        # Without it the sitemap would list the catalog alone and drop the
        # rest of the website, so this stops the build.
        sys.exit("error: no hand-kept sitemap at %s" % path)
    kept = []
    for url in ET.parse(path).getroot().iter("{%s}url" % NS):
        loc = (url.findtext("{%s}loc" % NS) or "").strip()
        lastmod = (url.findtext("{%s}lastmod" % NS) or "").strip()
        rel = loc[len(base):] if loc.startswith(base) else None
        if rel is not None and (rel in built or rel in MAIN_PAGES
                                or rel.startswith(CATALOG_DIR + "/")):
            continue
        kept.append((loc, lastmod))
    return kept


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Write sitemap.xml for the built website.")
    parser.add_argument("site", nargs="?", default=os.path.join(ROOT, "site"),
                        help="the built web root (default: site/)")
    parser.add_argument("--hand", default=os.path.join(ROOT, "sitemap.xml"),
                        help="hand-kept sitemap of the whole website, whose "
                             "entries for pages not built here are kept "
                             "(default: sitemap.xml)")
    parser.add_argument("-o", "--output",
                        help="where to write it (default: SITE/sitemap.xml)")
    parser.add_argument("--base-url", default=BASE_URL)
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/") + "/"
    site = os.path.abspath(args.site)
    if not os.path.isdir(site):
        parser.error("no such directory: %s" % site)
    output = args.output or os.path.join(site, "sitemap.xml")

    dates, shallow = git_dates()
    if shallow:
        print("warning: shallow clone; every page will carry the date of the "
              "last commit (check out with fetch-depth: 0)", file=sys.stderr)
    newest_source = max((d for f, d in dates.items()
                         if f.startswith(SOURCE_DIR + "/")), default="")

    files = built_files(site)
    entries = hand_entries(args.hand, base, set(files))
    undated = 0
    for rel in files:
        date = dates.get(source_of(rel), "")
        if rel in MAIN_PAGES:
            date = max(date, newest_source)
        undated += not date
        entries.append((base + urllib.parse.quote(rel), date))

    with open(output, "w", encoding="utf-8") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        fh.write('<urlset xmlns="%s">\n' % NS)
        for loc, lastmod in entries:
            fh.write("<url><loc>%s</loc>%s</url>\n" % (
                escape(loc),
                "<lastmod>%s</lastmod>" % lastmod if lastmod else ""))
        fh.write("</urlset>\n")

    print("sitemap: %d built file(s), %d kept from %s, %d without a date -> %s"
          % (len(files), len(entries) - len(files),
             os.path.relpath(args.hand, ROOT), undated,
             os.path.relpath(output, ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
