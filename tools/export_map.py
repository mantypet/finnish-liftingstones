"""Write docs/stones.json, the map's data, from the stone database.

    python tools/export_map.py

Builds build/stones.sqlite with build_db.py (so the export only runs on data
that passes its checks), then writes one entry per stone that has a current
location with coordinates. TM35FIN (EPSG:3067) coordinates are converted to
WGS84 for the map. Python standard library only.

docs/stones.json is generated: edit data/csv/ and re-run this script.
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from pathlib import Path

import build_db

ROOT = build_db.ROOT
OUT = ROOT / "docs/stones.json"


def tm35fin_to_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """ETRS-TM35FIN (UTM zone 35N on GRS80) to latitude, longitude in degrees (JHS 154)."""
    a, f = 6378137.0, 1 / 298.257222101
    k0, lon0, e0 = 0.9996, math.radians(27.0), 500000.0
    n = f / (2 - f)
    a1 = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    e2 = 2 * f - f ** 2
    e = math.sqrt(e2)
    h1 = n / 2 - 2 / 3 * n ** 2 + 37 / 96 * n ** 3 - n ** 4 / 360
    h2 = n ** 2 / 48 + n ** 3 / 15 - 437 / 1440 * n ** 4
    h3 = 17 / 480 * n ** 3 - 37 / 840 * n ** 4
    h4 = 4397 / 161280 * n ** 4
    xi = northing / (a1 * k0)
    eta = (easting - e0) / (a1 * k0)
    xi1 = (xi - h1 * math.sin(2 * xi) * math.cosh(2 * eta) - h2 * math.sin(4 * xi) * math.cosh(4 * eta)
           - h3 * math.sin(6 * xi) * math.cosh(6 * eta) - h4 * math.sin(8 * xi) * math.cosh(8 * eta))
    eta1 = (eta - h1 * math.cos(2 * xi) * math.sinh(2 * eta) - h2 * math.cos(4 * xi) * math.sinh(4 * eta)
            - h3 * math.cos(6 * xi) * math.sinh(6 * eta) - h4 * math.cos(8 * xi) * math.sinh(8 * eta))
    beta = math.asin(math.sin(xi1) / math.cosh(eta1))
    lon = lon0 + math.asin(math.tanh(eta1) / math.cos(beta))
    q = math.asinh(math.tan(beta))
    q1 = q + e * math.atanh(e * math.tanh(q))
    for _ in range(10):
        q1 = q + e * math.atanh(e * math.tanh(q1))
    return round(math.degrees(math.atan(math.sinh(q1))), 6), round(math.degrees(lon), 6)


def main() -> int:
    if build_db.main() != 0:
        print("not exporting: fix the errors above first", file=sys.stderr)
        return 1
    con = sqlite3.connect(build_db.DB)
    con.row_factory = sqlite3.Row

    stones = []
    for s in con.execute("SELECT * FROM v_stone WHERE easting IS NOT NULL ORDER BY stone_id"):
        sid = s["stone_id"]
        lat, lon = tm35fin_to_wgs84(s["easting"], s["northing"])
        names = [r[0] for r in con.execute(
            "SELECT DISTINCT name FROM stone_name WHERE stone_id = ? AND name <> ? ORDER BY name",
            (sid, s["preferred_name"]))]
        weights = [dict(value=r["value"], status=r["status"], confidence=r["confidence"],
                        source=r["source_title"], date=r["pub_date"], url=r["url"])
                   for r in con.execute("SELECT * FROM v_claim WHERE stone_id = ? AND field = 'weight'", (sid,))]
        stories = [r[0] for r in con.execute(
            "SELECT st.title FROM link k JOIN story st ON st.story_id = k.from_id "
            "WHERE k.from_type = 'story' AND k.role = 'about' AND k.to_type = 'stone' AND k.to_id = ? "
            "ORDER BY st.title", (sid,))]
        stones.append(dict(
            id=sid, name=s["preferred_name"], other_names=names, type=s["stone_type"], status=s["status"],
            parish=s["parish"], municipality=s["municipality"],
            lat=lat, lon=lon, easting=int(s["easting"]), northing=int(s["northing"]),
            weights=weights, stories=stories, n_sources=s["n_sources"]))
    con.close()

    OUT.write_text(json.dumps(dict(stones=stones), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(stones)} stones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
