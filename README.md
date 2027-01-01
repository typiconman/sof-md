# sof-md

Descriptions of the Sluzhebnik (Служебник) manuscripts in the Collection of
Novgorod's St Sophia Cathedral (Соф.) at the National Library of Russia, as a browsable Markdown repository. This repository is used as the source code for the [HTML website](https://byzantinorossica.ponomar.net/sof-catalog.html).

## Layout

- [original/](original/) — the descriptions, one directory per shelfmark,
  each with a `.md` file and a `README.md` index. This is the tracked
  deliverable.
- [scripts/](scripts/) — the conversion tooling.
  [odt2md.py](scripts/odt2md.py) converts the legacy OpenOffice (`.odt`)
  catalog to the Markdown in `original/`; see its docstring for details.
  [cyrillica_bg_epigraph_mod_to_unicode.json](scripts/cyrillica_bg_epigraph_mod_to_unicode.json)
  is the font-decoding table it relies on, based on the obsolete CyrillicaBgEpigraphMod font.
  [md2html.py](scripts/md2html.py) builds the HTML website from `original/`,
  taking over from the legacy `SOF/convert_i.pl`; it warns about links to
  files that do not exist, without stopping the build.
  [build_sitemap.py](scripts/build_sitemap.py) writes the website's
  `sitemap.xml` after a build.
  [add_manuscript.py](scripts/add_manuscript.py) converts one loose ODT into
  the catalogue, for descriptions not yet filed under `SOF/`.
  [update_catalog.py](scripts/update_catalog.py) fills the manuscript lists of
  the two front pages from the `century` and `paleography` front matter.
  [build_index.py](scripts/build_index.py) builds `sof-index.html` from the
  underlined liturgical units of the descriptions.
  [pdf_glyphs.py](scripts/pdf_glyphs.py) reads the glyphs of the full-text
  PDFs under `original/`, which are set in legacy 8-bit fonts
  (KirillicaWincyr, CyrillicaBgEpigraphMod) that no text extractor reads.
  [build_font_table.py](scripts/build_font_table.py) builds from them
  [font_mapping.xlsx](scripts/font_mapping.xlsx), the table that maps every
  glyph the PDFs use to Unicode.
  [pdf2md.py](scripts/pdf2md.py) uses that table to convert the LaTeX
  full-text PDFs (`*_p<N>.pdf`) to Markdown, written next to each PDF
  (`518_p1.md`); see its docstring for how the page is read.
  [add_folios.py](scripts/add_folios.py) then marks the folios of Соф. 518
  and 519 in those pages, and puts the range of folios into each title,
  taking them from the original typing of the two manuscripts in
  [scripts/mns/](scripts/mns/) (`518_03.mns`, `519_03.mns`; see the
  [README](scripts/mns/README.md) there for their format).
- `SOF/` — the legacy `.odt` source tree and the old Perl/HTML conversion
  pipeline it replaces. Kept locally only; not tracked in this repository.
- `encoding.ods` — a spreadsheet that was used to make scripts/cyrillica_bg_epigraph_mod_to_unicode.json, will be deleted eventually.

## Running the tools

The catalog scripts need only the Python standard library (3.9+). The PDF
font tooling needs the packages in `requirements-fonts.txt` and `pdftoppm`
(poppler-utils).

Convert the legacy ODT catalog to Markdown:

```sh
python3 scripts/odt2md.py SOF -o original
```

Build the website from the Markdown:

```sh
python3 scripts/md2html.py original -o original-html
```

The sitemap covers the whole of byzantinorossica.ponomar.net, most of which
is not in this repository. [sitemap.xml](sitemap.xml) at the top of the
repository is kept by hand for those other pages; `build_sitemap.py` copies its
entries and adds one for every page of the catalog that was built, dated by
the last commit that changed the page's source. Edit `sitemap.xml` only when
the rest of the website changes: its entries for the catalog are ignored.
The deploy workflow runs it after the build, as follows:

```sh
python3 scripts/md2html.py original -o site/sof-catalog
cp sof-catalog.html sof-catalog-en.html sof-index.html site/
python3 scripts/build_sitemap.py site
```

Add a single manuscript that is not yet in the ODT tree, setting the two
fields that cannot be read off the document itself:

```sh
python3 scripts/add_manuscript.py new-odt/652_0.ODT -o original \
    --century 16 --paleography
```

Rebuild the manuscript lists on `sof-catalog.html` and `sof-catalog-en.html`
after adding descriptions or editing their `century` / `paleography` fields:

```sh
python3 scripts/update_catalog.py
```

Rebuild the index of liturgical units, together with a report of what was
merged and what nearly was:

```sh
python3 scripts/build_index.py --report index-report.txt
```

Rebuild the font mapping table from the PDFs (what has been typed into its
yellow columns is kept):

```sh
pip install -r requirements-fonts.txt
python3 scripts/build_font_table.py
```

Convert the full-text PDFs to Markdown (problems and the spots the table
asks to flag go to the report). A `.md` that already exists is kept, since it
may have been corrected by hand; `--force` replaces it, e.g. to redo some
pages after changing the table:

```sh
python3 scripts/pdf2md.py --report pdf2md-report.txt
python3 scripts/pdf2md.py --force original/518/518_p1.pdf
```

Mark the folios of Соф. 518 and 519 (rerun after `pdf2md.py --force`, which
writes the pages without them). Each mark is an empty
`<span class="folio" data-folio="л. 1 об."></span>`; md2html.py's stylesheet
draws the ‖ and the label, so a search still finds a word split by a new
folio. Rerunning replaces the marks and title ranges, it does not double them:

```sh
python3 scripts/add_folios.py --report folios-report.txt
```

See `--help` for the available options (`--only`, `--no-assets`, `--clean`,
etc). `md2html.py` reproduces the look of the pages the old `convert_i.pl`
generated, rewrites `.md` links to `.html`, and puts every
`<span class="cu-text">` run — the Church Slavonic that `odt2md.py` decoded
from the obsolete CyrillicaBgEpigraphMod font — into the
[Shafarik](https://sci.ponomar.net/) webfont, where the old pipeline could
only render it to a JPEG. The output tree is a build artifact and is not
tracked.

## License and authorship

The `LICENSE` file (MIT) covers the code in `scripts/` only. The manuscript
descriptions in `original/` are copyrighted by their authors and are not
covered by that license.

The cataloguing project was supported by grant N 06-01-12102v of the
Russian Foundation for the Humanities. Project team: T.I. Afanasyeva,
E.V. Krushelnitskaya, O.V. Motygin, A.S. Slutsky (director).

The catalog is presently maintained by Aleksandr Andreev (pipeline engineer and technical lead).
