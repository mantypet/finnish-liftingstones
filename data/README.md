# Lifting stone database

Plain CSV files are the database. A small script loads them into SQLite to
check them and to query them.

```
data/
  csv/              the database: one CSV file per table (edit these)
  schema.sql        table definitions, allowed values and views
  sources/
    2026-01-09-finnish-stones-sources.xlsx           original sheet, unchanged
    2026-01-09-finnish-stones-sources_cleaned.xlsx   cleaned copy, with a `changes` tab
    2026-05-30-finstones_mun.geojson                 map points as placed by the researcher (TM35FIN)
    2026-05-30-map-stones.json                       the same points as the old map's stone list
tools/
  build_db.py       data/csv/ -> build/stones.sqlite, and checks every reference
  build_site.py     build_db.py, then build/stones.sqlite -> _site/ (the website, see ../README.md)
  coords.py         TM35FIN <-> WGS84 conversion
  archive/          the one-off scripts that made the first import (2026-11-27); not for re-running
    clean_sheet.py    original sheet -> cleaned sheet (every fix listed in the code and the changes tab)
    import_sheet.py   cleaned sheet + 2026-05-30 map points -> data/csv/
  digi_search.py    search digi.kansalliskirjasto.fi -> build/digi_candidates.csv
  add_digi_candidates.py  reviewed candidates (reviewed = add) -> new source + attestation rows
```

## Why CSV plus SQLite

- **Readable and diffable.** CSV opens in Excel, LibreOffice, R and Python, and
  every change shows up line by line in a pull request.
- **Real checks.** `python tools/build_db.py` loads the CSVs into SQLite with
  foreign keys and allowed-value lists, and fails if a fact has no source or a
  link points at something that does not exist.
- **Portable output.** The built `build/stones.sqlite` is one file that R
  (`RSQLite`), Python, DB Browser for SQLite or a static web page (sql.js) can
  read. It is not committed; rebuild it any time.
- **No server, no dependencies.** `build_db.py` needs only Python 3. The
  clean/import scripts also need `openpyxl`.

PostgreSQL/PostGIS would only pay off once there are many editors or heavy map
queries; the CSVs move there unchanged if that day comes.

## The model

Five kinds of record, and typed links between them:

| Record | What it is | Example |
| --- | --- | --- |
| `stone` | a physical stone, the fact | `alaveteli1` Tomasasstäinä |
| `person` | someone who lifted, carried, owned or named a stone | Tomas of Måsabacka |
| `story` | a story or legend, tagged with motifs in `story_motif` | Tomas carries the stone from the church |
| `custom` | a practice | confirmation test, marriage condition |
| `place` | parish, village, farm, church, museum | Nedervetil > Klockarbacken |

`link` connects any two records with a role, e.g. `person lifted stone`,
`story about stone`, `story features person`, `custom practised_at stone`,
`custom practised_in place`, `person lived_at place`. The allowed shapes are
listed in `tools/build_db.py` (`LINK_ROLES`).

Facts about a stone itself are `claim` rows (weight, dimensions, shape,
marking, dating ...). Where a stone is or was is in `location` (stones move:
Tomas' stone was carried, Mattilan mummu went to a museum). Names in every
spelling are in `stone_name`. Photos and figures are in `media`.
A current location whose point is known to be imprecise has
`point_imprecise = 1`: the point stays in the data, but the site shows the
stone at its village or parish centre as "location not precise".
A location of a stone on private land or with unknown access (`stone.access`
`private` or empty) never has coordinates here: they are left empty, with
`point_withheld = 1`, and the point is kept in the private repository
`finnish-liftingstones-private` (`points.csv`). When such a stone becomes
`public` or `museum`, copy its point back from there and clear
`point_withheld`; `tools/build_db.py` fails until that is done. The raw files
in `data/sources/` have those stones' coordinates blanked too; the originals
are in the private repository.

### Provenance

- `source` is a publication, archive record, photo record or dataset.
- `attestation` is one passage in a source, with the original excerpt and an
  English translation. It may be about one stone or only give context.
- Every claim, link and story telling points to an attestation; every location,
  name and stone record points to a source. Nothing is stored without one.
- Reprints point to the original with `source.reprint_of`, so a fact with two
  citations is not mistaken for two independent witnesses.
- A passage that copies an earlier passage points to it with
  `attestation.derived_from` (Stejskal 1954 repeats Budkavlen 1929 on Tomas'
  stone). The stone page says so, and `v_stone.n_independent_sources` leaves
  reprints and copies out of the count.
- `stone.status_checked` is the day the researcher last confirmed the stone's
  status. A book saying a stone "is" somewhere is not a sighting.
- The build fails if a stone's only evidence is fiction: fiction can show the
  custom, not a stone.

The sheet and the map are sources too (`sheet20260109`, `map20260530`): the
stone status, condition and coordinates come from the researcher's own work.

### Two labels on every statement

- `status`: what kind of statement it is.
  `measured` (a measurement or a calculation from one), `documented` (stated as
  fact by the source), `local_tradition` (oral history about real people and
  places), `legend` (implausible or supernatural), `fiction`.
- `confidence`: how sure we are of our own reading. `certain`, `probable`,
  `possible`. Anything not `certain` is a guess and says why in `note`.

`claim.method` adds how a number was obtained: `weighed`, `measured`,
`calculated`, `estimated`, `reported` (stated without saying how),
`traditional`.

## Working with it

```sh
python tools/build_db.py           # build and check
python tools/build_site.py         # build, check and write the website to _site/
```

Example queries (`sqlite3 build/stones.sqlite` or any SQLite tool):

```sql
SELECT * FROM v_stone;                                  -- one row per stone
SELECT * FROM v_claim WHERE field = 'weight';           -- every weight with its source
SELECT * FROM v_link WHERE id = 'perho1';               -- everything linked to a stone
SELECT s.title, m.motif FROM story s JOIN story_motif m USING (story_id);
```

From now on the CSVs are the master copy: add and fix data there and run
`build_db.py` before committing. It reports each problem with its file and line.
`tools/archive/import_sheet.py` would overwrite them and is kept only as a record.

### Id conventions

- Stones: `<historic parish or municipality><n>`, e.g. `teerijarvi1`.
- Sources: `<title><ddmmyyyy>` for dated issues, `<author><yyyy>` for books
  (the sheet's convention). Old ids are kept in `source.original_ids`.
- Attestations: `<source_id>:<stone_id>` or `<source_id>:context`, `-2` if repeated.

## Open questions in the data

- 109 sources added on 2026-11-29 from a Digi search were read in full the same day: 23 false hits were dropped, the Digi copy of *Suomenselän vieriltä* was merged into `paulaharju01011930`, and the rest carry real excerpts. Most are general context; 17 pages are linked to stones, people or customs.
- Four sources have an id and a date that disagree (`source.date_note`); check them on digi.kansalliskirjasto.fi.
- Kotiliesi 15.8.1929: the URL points to page 14, the excerpt says page 12.
- `sipoo1` Nilsfafas lyftån: Stejskal writes "Gästerby, Si."; read as Sibbo, not Sideby. Confirmed 2026-12-01: the stone is at the Sibbesgården museum in Gesterby, Sipoo (Sibbo hembygdsförening). When it was moved there from Boxvägen is not known.
- `alavus1` Tohnisen äijän kivi: the 1914 text tells of Kyrö church, but Vaasa 9.1.1913 puts the stone itself at Tohninmäki, Töysä (then part of Alavus), so the map is right. Confirmed 2026-12-01: the stone is a public sight on the slope of Tohninmäki (blog loytoretket05032015); the point now comes from OpenStreetMap node 1461219020, about 75 m from the old map point.
- Four map stones (`korsnas1`, `teerijarvi2`, and the sheet's `haapavesi2`, `haapavesi3`) have no source passage yet.
- `hyrynsalmi1` Nauris-Oskarin väkikivi (issue #11, 2026-11-30): the museum gives 116.6 kg, Kainuun museo's 2023 blog 113 kg. The eMuseo page needs JavaScript, so its text is the researcher's copy. Päivi Kemppainen's photos (sent by email, free to use) and Paulaharju's photo of Nauris-Oskari in *Hyrynsalmen historia* (1988) are not added yet. No coordinates for Peltola or Naurisaho.
- `mustasaari1` Karperö lyftsten: sources added 2026-11-30 from issue #9. Both read sources go back to Fransholm's 1986 article in *Karperö, byn vid fjärden 2*; the book itself has not been read.
- `kumlinge1` Enklinge lyftsten and `saarijarvi1` Joensuun Iso-Heikin väkikivi come from Finna archive metadata only (2026-11-29). Neither has coordinates; Iso-Heikki's stone may not be one specific stone until the 1949 SKS recording is heard.
- Åbo Akademi's 1984 questionnaire `Lyftstenar` (IF FR F1984/002) has about ten answers that may name more stones.
- Where the sheet and the map give different coordinates, the map point is current (it is newer); the sheet point is kept.
- New stones from the Digi pages (`kittila1`, `uusikaarlepyy2`, `impilahti1`, `hietama1`, `nurmes1`) have no coordinates. `nurmes1` has an impossible printed weight (47 leiviskä); `hietama1` needs today's municipality.
- `rantsila1` Varmoon väkikivi (added 2026-12-05 from observation issue #42): the 1958 and 1980 Rantsila home district books (Elsa Punkeri, *Rantsila kotiseutumme* 1958, and Punkeri & Junttila, *Rantsila kotiseutumme 2* 1980) were read from the researcher's photos; publication details come from their Finna records. Whether the stones still stand at the Punkeri church site, and whether the big one is the boulder that carries the 1935 church memorial plaque (the register's 'Varmsan kivi'), is not checked on site.
