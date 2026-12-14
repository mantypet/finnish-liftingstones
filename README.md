# finnish-liftingstones

A sourced database of Finnish lifting stones (väkikivet, lyftstenar) and the
website that shares it: **Väkikivien juurilla – Suomen väkikivet ja
kivennostoperinne**, published at https://mantypet.github.io/finnish-liftingstones/

```
data/      the database: CSV tables, schema and original source files (see data/README.md)
tools/     Python scripts that check, build and export the database
site/      website templates, translations (i18n.json), CSS, JavaScript
content/   the longer texts of the website as Markdown (see content/README.md)
```

## Data

The stone database lives in [`data/`](data/README.md): CSV tables with a
SQLite schema, where every fact links to its source. Build and check it with
`python tools/build_db.py`.

## Website

`tools/build_site.py` turns the database into a static website in `_site/`
(not committed): a page per stone, source and person in Finnish (`/fi/`) and
English (`/en/`), a map, a JSON API under `/api/v1/` and downloads of the data.
GitHub Actions (`.github/workflows/pages.yml`) builds it on every pull request
and builds and deploys it to GitHub Pages on every push to `master`.

```sh
pip install -r tools/requirements-site.txt
python tools/build_site.py              # checks the database, then writes _site/
python -m http.server -d _site 3000     # view it at http://localhost:3000/
```

Browser smoke tests of the built site (map markers, popups, stone list
search, language switch, downloads, phone width) run in GitHub Actions after
every build, and a failure stops the deploy. To run them locally:

```
pip install -r tests/requirements.txt
python -m playwright install --with-deps chromium
pytest tests/
```

Interface words live in `site/i18n.json`. The longer texts (front page
opening, about page, and optional texts per stone and person) are Markdown
files in `content/<language>/`; [content/README.md](content/README.md) explains
how to write and publish them.

**Private land.** Stones with `access = private` are published only at the
centre point of their village or parish (`place.centre_easting`/
`centre_northing`), or with no point if that place has no centre yet. A stone
with no `access` value is treated the same way until someone sets it to
`public`, `private` or `museum`; the build lists those stones as a note. After writing `_site/` the build searches every page,
JSON file and download for the real points of those stones and fails if it
finds one. Their location claims and the descriptions of their past locations
are not published in words either (shown as withheld, places moved up to the
village or parish), and the build fails if a note or claim about such a stone
gives a distance, a compass direction or a farm (`PLACE_WORDS` in
`tools/build_site.py`). Source excerpts are published as printed.

The exact points of those stones are not in this repository either. Their
location rows have empty coordinates and `point_withheld = 1`; the points are
in the private repository `finnish-liftingstones-private` (its README says how
to use it). With that repository cloned next to this one, `build_db.py` fills
the points into the local `build/stones.sqlite` and fails if any of them
appears in a file here. Without it the build works the same, and the site is
identical. `build_db.py` also fails if a private or undecided stone has
coordinates in `data/csv/location.csv`. Older commits of this repository still
hold the points; history was not rewritten (decision of 2026-12-14).

**JSON API** (`/api/v1/`): `stones.json`, `sources.json`, `people.json` and one
file per record (`stones/<id>.json`, `sources/<id>.json`, `people/<id>.json`).
In every record `pages` holds its pages on the site per language (relative to
the `site` address at the top of the file), `url` is an outside link and `page`
a page number.

**Moving the site.** Links inside the site are relative. The full address is
needed only for canonical links, the sitemap and the API's `site` field: set
the `SITE_URL` environment variable in the workflow, or change the default in
`tools/build_site.py`.

## Licence

The data is licensed CC BY 4.0, see [data/LICENSE.md](data/LICENSE.md).

<!-- Test change for checking the branch ruleset on master. Safe to discard. -->
