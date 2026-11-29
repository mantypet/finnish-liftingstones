# finnish-liftingstones

A sourced database of Finnish lifting stones (väkikivet, lyftstenar) and a map
to share it.

```
data/      the database: CSV tables, schema and original source files (see data/README.md)
tools/     Python scripts that check, build and export the database
docs/      the map website (GitHub Pages ready); docs/stones.json is generated
```

## Data

The stone database lives in [`data/`](data/README.md): CSV tables with a
SQLite schema, where every fact links to its source. Build and check it with
`python tools/build_db.py`.

## Map

`docs/` is a static Leaflet map. Its data, `docs/stones.json`, is exported
from the database, so after changing the CSVs run:

```sh
python tools/export_map.py      # checks the database, then writes docs/stones.json
```

To view it locally, serve `docs/` with any static server, for example
`python -m http.server -d docs 3000`.
