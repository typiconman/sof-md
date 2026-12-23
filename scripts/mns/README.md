# The original typing of Соф. 518 and Соф. 519

`518_03.mns` and `519_03.mns` are the electronic typing of the two
manuscripts. It was made in A. S. Slutsky's project, the one that also
produced the full-text PDFs under `original/518` and `original/519`.
Slutsky sent the files in December 2026.

The typing follows the manuscript page by page. It is the only source of the
folio numbers, which the PDFs and the pages converted from them
(`518_p1.md` …) do not give. [add_folios.py](../add_folios.py) reads these
two files to mark the folios in those pages and to put the folio range into
each title. Nothing else in the build uses them.

The typing is an earlier stage of the text than the PDFs. A few pages
(e.g. 519_p59) have text that is not typed here. add_folios.py leaves those
pages alone, so their folios are added by hand, from the manuscript, and a
rerun keeps them.

Keep the files as they are: they are the source, not a copy to be corrected.
Fix the text in the `.md` pages instead.

## Format

The files are plain text in Windows-1251 (cp1251), not UTF-8. To read one:

```sh
iconv -f cp1251 -t utf-8 scripts/mns/518_03.mns | less
```

The markup is Slutsky's own (his key is «Электронный набор текста», a LaTeX
table). The elements are:

| Typing | Meaning |
| --- | --- |
| `<BEGIN ID="Sof518">` … `<END ID="…">` | start and end of the manuscript |
| `<LITCOMMENT ID="…">` | service (e.g. `Vesp`) |
| `<LITCOMMENT2 ID="…">` | element of the service (a prayer, a litany …) |
| `<PAGE>1v</PAGE>` | a new folio side that begins with a new word |
| `<PAGE1>1v</PAGE1>` | a new folio side that begins inside a word |
| `*` | paragraph |
| `\|` | end of a line in the manuscript |
| `$` | boundary of a phrase (intonation unit) |
| `+` | middle dot |
| `%-` | line-end sign set by the scribe |
| `(…)` | text under a titlo |
| `{…}{…}` | superscript letters, set over the letters that follow |
| `[…]` | text in another color (kinovar) |
| `*[…]*` | initial |
| `*(…)*` | washed-out text |
| `*!…!*` | text written over washed-out text |
| `*--…--*` | text crossed out by the scribe |
| `*=…=*` | text crossed out later, not by the scribe |
| `[[…]]` | unreadable text |
| `%[…]%` | kinovar letter the scribe left out |
| `\|[…]\|` | text added to the manuscript |
| `<ADD ID="…">…</ADD>`, `%\|…\|%` | text written much later than the main text |
| `<DOUBT>…</DOUBT>` | doubtful reading |
| `<MARGIN>…</MARGIN>` | marginal or interlinear note (`<CODE>`, `<POS>`, `<COMM>`, `<TEXT>`) |
| `<EMOTMARGIN>…</EMOTMARGIN>` | marginal note that is not about the text |
| `%+…`, `++…`, `!+!…` | where a marginal note goes into the text |
| `\|%\|` | end of a quire |
| `<PICTURE>…</PICTURE>` | miniature |

Letters that cp1251 lacks are typed in the Latin alphabet or with a
backslash. Slutsky's key doesn't list these; they were worked out from the
text:

| Typing | Letter |
| --- | --- |
| `h`, `э` | ѣ |
| `i` | і |
| `w` | ѡ |
| `\а` | ꙗ |
| `\е` | ѥ |
| `\о` | ꙋ |
| `\т` | ѿ |
