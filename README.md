# finnish-liftingstones

A sourced database of Finnish lifting stones (väkikivet, lyftstenar) and the
website that shares it: **Väkikivien juurilla – Suomen väkikivet ja
kivennostoperinne**, published at https://mantypet.github.io/finnish-liftingstones/

```
data/      the database: CSV tables, schema and original source files (see data/README.md)
tools/     Python scripts that check, build and export the database
site/      website templates, translations (i18n.json), CSS, JavaScript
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

Interface words live in `site/i18n.json`. Stones with `access = private` are
published only at the centre point of their village or parish
(`place.centre_easting`/`centre_northing`).

## Licence

The data is licensed CC BY 4.0, see [data/LICENSE.md](data/LICENSE.md).
