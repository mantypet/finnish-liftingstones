"""Build build/stones.sqlite from data/csv/*.csv and check the data.

    python tools/build_db.py

Python standard library only. Fails (exit code 1) if any reference is broken,
a value is outside its allowed list, a date or coordinate is impossible, or a
record has no source. Each error names the file and line or the record.

Exact points of stones on private land or with unknown access are not in this
repository (location.point_withheld = 1). They are in the private repository
finnish-liftingstones-private. If that is cloned next to this one, or its
folder is given in the environment variable PRIVATE_DATA_DIR, its points.csv
is filled into build/stones.sqlite, and every file in this repository is
searched for those points: the build fails if one is found. Without it the
database simply has no point for those locations.
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
import zipfile
from datetime import date
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_DIR = ROOT / "data/csv"
SCHEMA = ROOT / "data/schema.sql"
DB = ROOT / "build/stones.sqlite"
PRIVATE_DIR = Path(os.environ.get("PRIVATE_DATA_DIR") or ROOT.parent / "finnish-liftingstones-private")
# Stones whose exact point is kept out of this repository (same rule as build_site.HIDDEN).
HIDDEN = "(s.access IS NULL OR s.access = 'private')"
# Where to look for withheld points that crept back in (build/ and _site/ are not in git).
SCAN_DIRS = ["data", "tools", "content", "site", ".github"]
SCAN_SUFFIXES = {".csv", ".json", ".geojson", ".md", ".py", ".sql", ".html", ".js", ".yml", ".yaml", ".txt", ".xlsx"}

# Load order respects foreign keys.
TABLES = ["source", "place", "stone", "attestation", "person", "story", "story_motif", "story_telling",
          "custom", "link", "stone_name", "location", "claim", "media"]

# Allowed link shapes: (from_type, role, to_type)
LINK_ROLES = {
    ("person", "eponym_of", "stone"), ("person", "lifted", "stone"), ("person", "carried", "stone"),
    ("person", "owned", "stone"), ("person", "host_of", "stone"), ("person", "photographed", "stone"),
    ("person", "lived_at", "place"), ("person", "born_at", "place"),
    ("story", "about", "stone"), ("story", "features", "person"), ("story", "set_in", "place"),
    ("story", "variant_of", "story"),
    ("custom", "practised_at", "stone"), ("custom", "practised_in", "place"),
    ("stone", "same_as", "stone"),
}
ID_COL = {"stone": "stone_id", "person": "person_id", "story": "story_id", "custom": "custom_id", "place": "place_id"}


# Rough bounds of Finland and ceded Karelia in ETRS-TM35FIN; catches swapped or mistyped coordinates.
E_RANGE = (40000, 800000)
N_RANGE = (6600000, 7800000)


def is_date(value: str) -> bool:
    try:
        return len(value) == 10 and bool(date.fromisoformat(value))
    except ValueError:
        return False


def main() -> int:
    DB.parent.mkdir(exist_ok=True)
    if DB.exists():
        DB.unlink()
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute("PRAGMA foreign_keys = OFF")  # attestation/stone are mutually referenced; check after load
    errors = []
    for t in TABLES:
        with (CSV_DIR / f"{t}.csv").open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            cols = list(reader.fieldnames or [])
            sql = f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
            # One row at a time, so a bad value is reported with its file and line.
            for r in reader:
                where = f"data/csv/{t}.csv line {reader.line_num}"
                if None in r or None in r.values():
                    errors.append(f"{where}: wrong number of columns")
                    continue
                try:
                    con.execute(sql, [(r[c] if r[c] != "" else None) for c in cols])
                except sqlite3.Error as e:
                    errors.append(f"{where}: {e}")
    con.commit()

    for row in con.execute("PRAGMA foreign_key_check"):
        errors.append(f"broken reference: table {row[0]} rowid {row[1]} -> {row[2]}")

    for link_id, ft, fid, role, tt, tid in con.execute(
            "SELECT link_id, from_type, from_id, role, to_type, to_id FROM link"):
        if (ft, role, tt) not in LINK_ROLES:
            errors.append(f"link {link_id}: '{ft} {role} {tt}' is not an allowed link shape")
        for typ, i in ((ft, fid), (tt, tid)):
            if not con.execute(f"SELECT 1 FROM {typ} WHERE {ID_COL[typ]} = ?", (i,)).fetchone():
                errors.append(f"link {link_id}: no {typ} '{i}'")

    checks = {
        "claim whose stone differs from its passage's stone":
            "SELECT c.claim_id FROM claim c JOIN attestation a USING (attestation_id) WHERE a.stone_id IS NOT c.stone_id",
        "story with no telling":
            "SELECT story_id FROM story WHERE story_id NOT IN (SELECT story_id FROM story_telling)",
        "custom with no sourced link":
            "SELECT custom_id FROM custom WHERE custom_id NOT IN (SELECT from_id FROM link WHERE from_type='custom')",
        "person with no sourced link":
            "SELECT person_id FROM person WHERE person_id NOT IN "
            "(SELECT from_id FROM link WHERE from_type='person' UNION SELECT to_id FROM link WHERE to_type='person')",
        "stone whose only evidence is fiction (fiction shows the custom, not a stone)":
            "SELECT s.stone_id FROM stone s WHERE "
            "(SELECT count(*) FROM claim c WHERE c.stone_id = s.stone_id) + "
            "(SELECT count(*) FROM link k WHERE (k.to_type='stone' AND k.to_id = s.stone_id) "
            " OR (k.from_type='stone' AND k.from_id = s.stone_id)) > 0 "
            "AND NOT EXISTS (SELECT 1 FROM claim c WHERE c.stone_id = s.stone_id AND c.status <> 'fiction') "
            "AND NOT EXISTS (SELECT 1 FROM link k WHERE ((k.to_type='stone' AND k.to_id = s.stone_id) "
            " OR (k.from_type='stone' AND k.from_id = s.stone_id)) AND k.status <> 'fiction')",
        "passage derived from itself or from a passage in the same source":
            "SELECT a.attestation_id FROM attestation a JOIN attestation b ON b.attestation_id = a.derived_from "
            "WHERE a.source_id = b.source_id",
        "stone with more than one current location":
            "SELECT stone_id FROM location WHERE is_current=1 GROUP BY stone_id HAVING count(*) > 1",
        "location with only one of easting and northing":
            "SELECT location_id FROM location WHERE (easting IS NULL) <> (northing IS NULL)",
        "location point outside Finland (ETRS-TM35FIN, easting first)":
            f"SELECT location_id FROM location WHERE easting NOT BETWEEN {E_RANGE[0]} AND {E_RANGE[1]} "
            f"OR northing NOT BETWEEN {N_RANGE[0]} AND {N_RANGE[1]}",
        "exact point in the public data of a stone on private land or with unknown access (move it to "
        "points.csv in finnish-liftingstones-private, empty easting/northing here, set point_withheld = 1)":
            "SELECT l.location_id FROM location l JOIN stone s USING (stone_id) "
            "WHERE " + HIDDEN + " AND (l.easting IS NOT NULL OR l.northing IS NOT NULL)",
        "point_withheld on a stone that is public or in a museum (copy its point back from "
        "finnish-liftingstones-private and clear point_withheld)":
            "SELECT l.location_id FROM location l JOIN stone s USING (stone_id) "
            "WHERE l.point_withheld = 1 AND NOT " + HIDDEN,
        "place centre with only one coordinate or outside Finland":
            "SELECT place_id FROM place WHERE (centre_easting IS NULL) <> (centre_northing IS NULL) "
            f"OR centre_easting NOT BETWEEN {E_RANGE[0]} AND {E_RANGE[1]} "
            f"OR centre_northing NOT BETWEEN {N_RANGE[0]} AND {N_RANGE[1]}",
    }
    for label, sql in checks.items():
        for (bad,) in con.execute(sql):
            errors.append(f"{label}: {bad}")

    for source_id, pub_date, accessed in con.execute("SELECT source_id, pub_date, accessed FROM source"):
        for col, value in (("pub_date", pub_date), ("accessed", accessed)):
            if value is not None and not is_date(value):
                errors.append(f"source {source_id}: {col} '{value}' is not a real YYYY-MM-DD date")

    for stone_id, checked in con.execute("SELECT stone_id, status_checked FROM stone WHERE status_checked IS NOT NULL"):
        if not is_date(checked):
            errors.append(f"stone {stone_id}: status_checked '{checked}' is not a real YYYY-MM-DD date")

    warn_sql = {
        "stones with no access value (shown at their parish centre until set to public, private or museum)":
            "SELECT stone_id FROM stone WHERE access IS NULL",
        "stones with no source passage yet":
            "SELECT stone_id FROM stone WHERE stone_id NOT IN (SELECT stone_id FROM attestation WHERE stone_id IS NOT NULL)",
        "stones with no coordinates":
            "SELECT stone_id FROM stone WHERE stone_id NOT IN "
            "(SELECT stone_id FROM location WHERE easting IS NOT NULL OR point_withheld = 1)",
        "sources with an open date question":
            "SELECT source_id FROM source WHERE date_note IS NOT NULL",
    }

    withheld = load_private_points(con, errors)
    if withheld:
        errors.extend(scan_repo_for_points(withheld))

    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}
    con.close()

    print(f"built {DB.relative_to(ROOT)}: " + ", ".join(f"{t} {n}" for t, n in counts.items()))
    con = sqlite3.connect(DB)
    for label, sql in warn_sql.items():
        ids = [r[0] for r in con.execute(sql)]
        if ids:
            print(f"note: {label}: {', '.join(ids)}")
    con.close()
    if errors:
        print(f"\n{len(errors)} error(s):", file=sys.stderr)
        for e in errors:
            print("  " + e, file=sys.stderr)
        return 1
    print("all checks passed")
    return 0


def load_private_points(con, errors: list[str]) -> list[dict]:
    """Fill the withheld points from finnish-liftingstones-private/points.csv into the database,
    if that repository is here. Returns the points filled."""
    path = PRIVATE_DIR / "points.csv"
    if not path.exists():
        n = con.execute("SELECT count(*) FROM location WHERE point_withheld = 1").fetchone()[0]
        if n:
            print(f"note: {n} withheld point(s) not filled in: no {path} (fine for the public build)")
        return []
    withheld = {r[0] for r in con.execute("SELECT location_id FROM location WHERE point_withheld = 1")}
    points = []
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["location_id"] not in withheld:
                errors.append(f"{path} : {r['location_id']} is not a location with point_withheld = 1 here")
                continue
            con.execute("UPDATE location SET easting = ?, northing = ? WHERE location_id = ?",
                        (int(r["easting"]), int(r["northing"]), r["location_id"]))
            points.append(r)
    con.commit()
    missing = withheld - {p["location_id"] for p in points}
    if missing:
        print("note: point_withheld with no point in points.csv: " + ", ".join(sorted(missing)))
    print(f"filled {len(points)} withheld point(s) from {path}")
    return points


def scan_repo_for_points(points: list[dict]) -> list[str]:
    """Search this repository's files for the withheld points: easting and northing as whole
    numbers (or with decimals) in the same file. Spreadsheets are read as the XML inside them."""
    def texts():
        for d in SCAN_DIRS:
            for path in sorted((ROOT / d).rglob("*")):
                if not path.is_file() or path.suffix not in SCAN_SUFFIXES:
                    continue
                if path.suffix == ".xlsx":
                    with zipfile.ZipFile(path) as z:
                        yield path, "\n".join(z.read(n).decode("utf-8", "replace")
                                               for n in z.namelist() if n.endswith(".xml"))
                else:
                    yield path, path.read_text(encoding="utf-8", errors="replace")

    found = []
    for path, text in texts():
        for p in points:
            if all(re.search(rf"(?<![\d.]){v}(?![\d])", text) for v in (p["easting"], p["northing"])):
                found.append(f"withheld point of {p['location_id']} found in {path.relative_to(ROOT)}")
    return found


if __name__ == "__main__":
    sys.exit(main())
