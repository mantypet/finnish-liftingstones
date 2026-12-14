"""Build the public website into _site/ from the stone database.

    pip install -r tools/requirements-site.txt
    python tools/build_site.py            # writes _site/
    python -m http.server -d _site 3000   # view it at http://localhost:3000/

Runs build_db.py first, so only data that passes its checks is published.
GitHub Actions runs this on every push to master and deploys _site/ to
GitHub Pages (.github/workflows/pages.yml). Nothing in _site/ is committed.

What it writes:

    fi/..., en/...          one page per stone, source and person, in Finnish and English
                            (the longer texts on them are the Markdown files in content/)
    api/v1/*.json           the same data as JSON: stones.json, sources.json, people.json and one
                            file per record (stones/<id>.json, sources/<id>.json, people/<id>.json)
    download/               stones.sqlite and csv.zip, with private locations generalised
    static/                 CSS, JavaScript and Leaflet from site/static/
    sitemap.xml, robots.txt

Privacy: a stone with access = 'private' never has its own point published,
and neither does a stone whose access is empty (not yet known). Their exact
points are not in this repository at all (location.point_withheld = 1, the
points are in the private repository finnish-liftingstones-private, see
build_db.py). Its point is replaced by the centre point of the nearest village or parish
above it that has one (place.centre_easting/centre_northing), in the pages,
the JSON and the downloads alike. If no place above it has a centre point, the
stone is published with its parish and no point. After writing _site/ the build
searches every published file for the real points and fails if it finds one
(check_no_private_points).

A stone whose current location has no point at all (the sources name only a
parish, a village or a farm), or whose point is marked imprecise
(location.point_imprecise = 1), is shown at the centre of its village or parish,
with a marker of its own and the API field location_uncertain = true. An imprecise
point is not published either, and the build checks for it like a private one.

URLs are built from the database ids only, so they stay the same when the site
moves to its own domain or to a server. Links inside the site are relative. The
few places that need a full address (canonical links, sitemap, the "site" field
of the JSON) use SITE_URL: set the environment variable SITE_URL when the site
moves, or change the default below.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import build_db
from coords import tm35fin_to_wgs84

try:
    import jinja2
    import markdown
    import markupsafe
except ImportError:
    sys.exit("build_site.py needs Jinja2 and Markdown: pip install -r tools/requirements-site.txt")

ROOT = build_db.ROOT
SITE_SRC = ROOT / "site"
CONTENT = ROOT / "content"
OUT = ROOT / "_site"
LANGS = ("fi", "en")
REPO = "https://github.com/mantypet/finnish-liftingstones"
INSTAGRAM = "https://www.instagram.com/thefinnosophersstones/"
SITE_URL = os.environ.get("SITE_URL", "https://mantypet.github.io/finnish-liftingstones/").rstrip("/") + "/"
API_VERSION = 1
LICENCE = {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/"}

# Path words per language. Changing one breaks shared links: add a redirect instead.
PATHS = {
    "fi": {"home": "", "stones": "kivet", "stone": "kivi", "sources": "lahteet", "source": "lahde",
           "people": "henkilot", "person": "henkilo", "about": "tietoa", "analysis": "lahdeanalyysi",
           "tradition": "perinne"},
    "en": {"home": "", "stones": "stones", "stone": "stone", "sources": "sources", "source": "source",
           "people": "people", "person": "person", "about": "about", "analysis": "source-analysis",
           "tradition": "tradition"},
}
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def page_path(lang: str, kind: str, ident: str | None = None) -> str:
    """Site-relative path of a page, ending in '/' (e.g. 'fi/kivi/perho1/')."""
    parts = [lang, PATHS[lang][kind]] + ([ident] if ident else [])
    return "/".join(p for p in parts if p) + "/"


# --- data -------------------------------------------------------------------

def rows(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args)]


# Stones whose own point is not published: on private land, or not yet known to be public.
HIDDEN = "(s.access IS NULL OR s.access = 'private')"


def private_points(con) -> list[dict]:
    """The real points of private stones, read before they are generalised."""
    return _points(con, HIDDEN + " AND l.easting IS NOT NULL")


def imprecise_points(con) -> list[dict]:
    """The imprecise points of the other stones, which are not published either."""
    return _points(con, "NOT " + HIDDEN + " AND l.is_current = 1 AND l.point_imprecise = 1 AND l.easting IS NOT NULL")


def _points(con, where: str) -> list[dict]:
    out = []
    for r in rows(con, "SELECT l.stone_id, l.location_id, l.easting, l.northing FROM location l "
                       "JOIN stone s USING (stone_id) WHERE " + where):
        lat, lon = tm35fin_to_wgs84(r["easting"], r["northing"])
        out.append({**r, "lat": lat, "lon": lon})
    return out


def public_place(places: dict, place_id):
    """(place to show, whether it has a centre point). Never a farm or site."""
    seen, fallback = set(), None
    while place_id and place_id not in seen:
        seen.add(place_id)
        p = places.get(place_id)
        if not p:
            break
        if p["kind"] in ("village", "parish"):
            if p["centre_easting"] is not None:
                return p, True
            fallback = p  # ends as the topmost village or parish
        place_id = p["parent_id"]
    return fallback, False


def generalise_private_locations(con) -> None:
    """Replace the points of private stones with their village or parish centre, in place."""
    places = {p["place_id"]: p for p in rows(con, "SELECT * FROM place")}

    # Rows with a point (or a withheld one) get the centre instead and lose their farm or site name; rows that only describe
    # an earlier place (a museum in 1930, say) stay as they are.
    no_centre = set()
    for loc in rows(con, "SELECT l.* FROM location l JOIN stone s USING (stone_id) "
                         "WHERE " + HIDDEN + " AND (l.easting IS NOT NULL OR l.point_withheld = 1)"):
        p, has_centre = public_place(places, loc["place_id"])
        if not has_centre:
            no_centre.add(loc["stone_id"])
        con.execute(
            "UPDATE location SET easting = ?, northing = ?, point_marks = ?, place_id = ?, precision_m = NULL, "
            "description = NULL WHERE location_id = ?",
            (p["centre_easting"] if has_centre else None, p["centre_northing"] if has_centre else None,
             "place_centre" if has_centre else None, p and p["place_id"], loc["location_id"]))
    con.commit()
    if no_centre:
        print("note: private or undecided stones published without a point, because no village or parish above them has "
              "centre_easting/centre_northing in place.csv: " + ", ".join(sorted(no_centre)))


# Stands in for a location claim of a hidden stone in the pages, the API and the downloads.
WITHHELD = "(not published: the stone is on private land or its access is not known)"

# Our own words that place a hidden stone more closely than its parish: distances, compass
# directions, farms. The build fails if one turns up in a note or claim about such a stone.
PLACE_WORDS = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:m|km|metres?|meters?|metriä|kilometres?)\b"
    # a compass word, unless it names a side of the stone itself ("75 cm on the east side")
    r"|\b(?:(?:north|south)(?:-?(?:east|west))?|east|west|eastern|western|NE|NW|SE|SW)\b(?!\s+side)"
    r"|\b(?:farms?|farmyards?|homesteads?|crofts?|smallholdings?|gård\w*|hemman\w*|torp\w*)\b", re.IGNORECASE)


def withhold_place_text(con) -> None:
    """For a hidden stone, publish no more of its place in words than on the map: every location
    claim becomes WITHHELD, and every location row (past ones too) loses its description and is
    moved up to its village or parish. Source excerpts are kept as printed."""
    places = {p["place_id"]: p for p in rows(con, "SELECT * FROM place")}
    con.execute("UPDATE claim SET value = ? WHERE field = 'location' AND stone_id IN "
                "(SELECT stone_id FROM stone s WHERE " + HIDDEN + ")", (WITHHELD,))
    for loc in rows(con, "SELECT l.location_id, l.place_id FROM location l JOIN stone s USING (stone_id) "
                         "WHERE " + HIDDEN):
        p, _ = public_place(places, loc["place_id"])
        con.execute("UPDATE location SET description = NULL, place_id = ? WHERE location_id = ?",
                    (p and p["place_id"], loc["location_id"]))
    con.commit()


def check_place_text(con) -> list[str]:
    """Our own notes and claims about hidden stones that still place them (PLACE_WORDS)."""
    hidden = "(SELECT stone_id FROM stone s WHERE " + HIDDEN + ")"
    texts = [
        ("stone note", f"SELECT stone_id, stone_id, note FROM stone WHERE stone_id IN {hidden}"),
        ("claim", f"SELECT stone_id, claim_id, value || ' ' || coalesce(note, '') FROM claim "
                  f"WHERE stone_id IN {hidden}"),
        ("location note", f"SELECT stone_id, location_id, note FROM location WHERE stone_id IN {hidden}"),
        ("passage note", f"SELECT stone_id, attestation_id, note FROM attestation WHERE stone_id IN {hidden}"),
        ("link note", f"SELECT to_id, link_id, note FROM link WHERE to_type = 'stone' AND to_id IN {hidden}"),
        ("media caption or note", f"SELECT stone_id, media_id, coalesce(caption, '') || ' ' || coalesce(note, '') "
                                  f"FROM media WHERE stone_id IN {hidden}"),
    ]
    found = []
    for label, sql in texts:
        for stone_id, rid, text in con.execute(sql):
            for m in PLACE_WORDS.finditer(text or ""):
                found.append(f"{stone_id}: {label} {rid} says '{m.group(0)}'")
    return found


def place_uncertain_locations(con) -> dict[str, str]:
    """Stones whose current location has no point of its own, or a point marked imprecise, get the
    centre of their village or parish, so that they are on the map with a marker of their own. Returns {stone_id: place_id of
    that centre}. The location's own place (a farm or a site) is kept, except for stones whose
    point is hidden, which never show more than a village or parish."""
    places = {p["place_id"]: p for p in rows(con, "SELECT * FROM place")}
    hidden = {r["stone_id"] for r in rows(con, "SELECT stone_id FROM stone s WHERE " + HIDDEN)}
    out, no_centre = {}, set()
    # A hidden stone's point is already a place centre here; an imprecise one still has its own point.
    for loc in rows(con, "SELECT * FROM location WHERE is_current = 1 "
                         "AND (easting IS NULL OR point_imprecise = 1)"):
        p, has_centre = public_place(places, loc["place_id"])
        if not has_centre:
            no_centre.add(loc["stone_id"])
            continue
        out[loc["stone_id"]] = p["place_id"]
        con.execute("UPDATE location SET easting = ?, northing = ?, point_marks = 'place_centre', precision_m = NULL"
                    + (", place_id = ?, description = NULL" if loc["stone_id"] in hidden else "")
                    + " WHERE location_id = ?",
                    (p["centre_easting"], p["centre_northing"])
                    + ((p["place_id"],) if loc["stone_id"] in hidden else ()) + (loc["location_id"],))
    # An imprecise point with no centre above it is dropped, not published.
    con.execute("UPDATE location SET easting = NULL, northing = NULL, point_marks = NULL, precision_m = NULL "
                "WHERE point_imprecise = 1 AND point_marks IS NOT 'place_centre'")
    con.commit()
    if no_centre:
        print("note: stones with no point (or an imprecise one) and no village or parish centre above them, "
              "left off the map: "
              + ", ".join(sorted(no_centre)))
    return out


def check_no_private_points(points: list[dict]) -> list[str]:
    """Search everything in _site/ for the real points of private stones. Returns the leaks found.

    A point counts as found in a file when both of its coordinates are there: easting and
    northing as whole numbers, or latitude and longitude to three decimals (about 100 m).
    """
    def texts():
        for path in sorted(OUT.rglob("*")):
            rel = path.relative_to(OUT).as_posix()
            if not path.is_file() or rel.startswith("static/"):
                continue
            if path.suffix == ".zip":
                with zipfile.ZipFile(path) as z:
                    for name in z.namelist():
                        yield f"{rel}:{name}", z.read(name).decode("utf-8", "replace")
            elif path.suffix == ".sqlite":
                db = sqlite3.connect(path)
                yield rel, "\n".join(db.iterdump())
                bad = db.execute("SELECT l.location_id FROM location l JOIN stone s USING (stone_id) WHERE "
                                 + HIDDEN + " AND l.easting IS NOT NULL "
                                 "AND l.point_marks IS NOT 'place_centre'").fetchall()
                db.close()
                for (location_id,) in bad:
                    yield rel, f"PRIVATE-POINT-NOT-CENTRE {location_id}"
            else:
                yield rel, path.read_text(encoding="utf-8", errors="replace")

    def has(text, a, b):
        return all(re.search(rf"(?<![\d.]){re.escape(v)}", text) for v in (a, b))

    leaks = []
    for rel, text in texts():
        if "PRIVATE-POINT-NOT-CENTRE" in text:
            leaks.append(f"{rel}: {text.split()[-1]} is a private stone's point that is not a place centre")
        for pt in points:
            grid = has(text, f"{pt['easting']}", f"{pt['northing']}")
            geo = has(text, f"{pt['lat']:.6f}"[:-3], f"{pt['lon']:.6f}"[:-3])
            if grid or geo:
                leaks.append(f"{rel}: the unpublished point of stone {pt['stone_id']} ({pt['location_id']})")
    return leaks


def content_page(url: str | None) -> str | None:
    """The kind of page a source URL stands for when it names one of the site's own texts,
    e.g. 'content/en/source-analysis.md' -> 'analysis'. None for every other URL."""
    m = re.fullmatch(r"content/[a-z]{2}/([\w-]+)\.md", url or "")
    return CONTENT_PAGE_KINDS.get(m.group(1)) if m else None


def abs_url(url: str | None) -> str | None:
    """Source URLs that point into this repo become full addresses: a text of the site
    (content/en/source-analysis.md) its page, anything else (data/sources/...) a GitHub link."""
    if url and not url.startswith(("http://", "https://")):
        kind = content_page(url)
        if kind:
            return SITE_URL + page_path(url.split("/")[1], kind)
        return f"{REPO}/blob/master/{url}"
    return url


def source_label(s: dict) -> str:
    return s["title"] or s["author"] or s["source_id"]


def excerpt(a: dict) -> dict:
    """The original text, its language, and the English translation of a passage."""
    if a["excerpt_sv"]:
        orig, lang = a["excerpt_sv"], "sv"
    else:
        orig, lang = a["excerpt_fi"], "fi"
    return {"original": orig, "original_language": lang, "en": a["excerpt_en"]}


def load(con, had_point: set[str], uncertain: dict[str, str]) -> dict:
    """had_point: ids of the private or undecided stones that have a real point.
    uncertain: stones with no point of their own, shown at a place centre {stone_id: place_id}."""
    sources = {s["source_id"]: s for s in rows(con, "SELECT * FROM source")}
    places = {p["place_id"]: p for p in rows(con, "SELECT * FROM place")}
    people = {p["person_id"]: p for p in rows(con, "SELECT * FROM person")}
    stones_raw = rows(con, "SELECT * FROM stone ORDER BY preferred_name")
    vstone = {v["stone_id"]: v for v in rows(con, "SELECT * FROM v_stone")}
    atts = {a["attestation_id"]: a for a in rows(con, "SELECT * FROM attestation")}
    links = rows(con, "SELECT * FROM link")
    stories = {s["story_id"]: s for s in rows(con, "SELECT * FROM story")}
    motifs: dict[str, list] = {}
    for m in rows(con, "SELECT * FROM story_motif ORDER BY motif"):
        motifs.setdefault(m["story_id"], []).append(m["motif"])
    tellings: dict[str, list] = {}
    for t in rows(con, "SELECT * FROM story_telling"):
        tellings.setdefault(t["story_id"], []).append(t["attestation_id"])
    customs = {c["custom_id"]: c for c in rows(con, "SELECT * FROM custom")}

    def src_ref(source_id, attestation_id=None):
        s = sources[source_id]
        a = atts.get(attestation_id) if attestation_id else None
        return {"id": source_id, "label": source_label(s), "date": s["pub_date"],
                "date_precision": s["date_precision"], "page": a and a["page"],
                "url": abs_url((a and a["url"]) or s["url"]),
                "site_page": None if a and a["url"] else content_page(s["url"])}

    def att_view(a):
        s = sources[a["source_id"]]
        return {"id": a["attestation_id"], "source": src_ref(a["source_id"], a["attestation_id"]),
                "source_type": s["source_type"], "stone_id": a["stone_id"],
                "mentioned_name": a["mentioned_name"], "confidence": a["confidence"],
                "derived_from": a["derived_from"] and src_ref(atts[a["derived_from"]]["source_id"], a["derived_from"]),
                "note": a["note"], **excerpt(a)}

    def place_name(place_id):
        p = places.get(place_id)
        return p and p["name"]

    def unique_atts(ids):
        seen, out = set(), []
        for aid in ids:
            if aid not in seen:
                seen.add(aid)
                out.append(att_view(atts[aid]))
        return out

    stones = []
    for s in stones_raw:
        sid = s["stone_id"]
        v = vstone[sid]
        private = s["access"] == "private"
        # hidden: there is a real point that is not published; a place centre is shown instead
        hidden = private or (s["access"] is None and sid in had_point)
        # location_uncertain: no point of its own is known; the map shows its village or parish centre
        location_uncertain = sid in uncertain
        loc = con.execute("SELECT * FROM location WHERE stone_id = ? AND is_current = 1", (sid,)).fetchone()
        point = None
        if loc and loc["easting"] is not None:
            lat, lon = tm35fin_to_wgs84(loc["easting"], loc["northing"])
            point = {"lat": lat, "lon": lon, "easting": int(loc["easting"]), "northing": int(loc["northing"]),
                     "marks": loc["point_marks"],
                     "precision": "place_centre" if hidden or location_uncertain else "point"}
        if location_uncertain:
            centre_place = place_name(uncertain[sid])
        else:
            centre_place = place_name(loc["place_id"]) if hidden and loc else None

        history = []
        for h in rows(con, "SELECT * FROM location WHERE stone_id = ? AND is_current = 0 "
                           "ORDER BY valid_from IS NULL, valid_from", sid):
            if not (h["description"] or h["valid_from"] or h["valid_to"]):
                continue  # an older point for the same place; nothing to show
            history.append({"place": place_name(h["place_id"]), "description": h["description"],
                            "from": h["valid_from"], "to": h["valid_to"], "confidence": h["confidence"],
                            "source": src_ref(h["source_id"]), "note": h["note"]})

        names = rows(con, "SELECT DISTINCT name, language FROM stone_name WHERE stone_id = ? AND name <> ? "
                          "ORDER BY name", sid, s["preferred_name"])
        claim_rows = rows(con, "SELECT * FROM claim WHERE stone_id = ? ORDER BY field, claim_id", sid)
        claims = [{"field": c["field"], "value": c["value"], "withheld": c["value"] == WITHHELD,
                   "value_num": c["value_num"], "value_num_max": c["value_num_max"], "unit": c["unit"],
                   "method": c["method"], "status": c["status"],
                   "confidence": c["confidence"], "note": c["note"],
                   "source": src_ref(atts[c["attestation_id"]]["source_id"], c["attestation_id"])}
                  for c in claim_rows]

        used = [a["attestation_id"] for a in atts.values() if a["stone_id"] == sid]
        persons, stone_stories, stone_customs = [], [], []
        for k in links:
            if not (k["to_type"] == "stone" and k["to_id"] == sid):
                continue
            used.append(k["attestation_id"])
            ref = src_ref(atts[k["attestation_id"]]["source_id"], k["attestation_id"])
            if k["from_type"] == "person":
                persons.append({"id": k["from_id"], "name": people[k["from_id"]]["name"], "role": k["role"],
                                "status": k["status"], "confidence": k["confidence"], "source": ref})
            elif k["from_type"] == "story":
                st = stories[k["from_id"]]
                used += tellings.get(st["story_id"], [])
                featured = [{"id": f["to_id"], "name": people[f["to_id"]]["name"]} for f in links
                            if f["from_type"] == "story" and f["from_id"] == st["story_id"]
                            and f["to_type"] == "person"]
                stone_stories.append({"id": st["story_id"], "title": st["title"], "summary": st["summary"],
                                      "status": st["status"], "motifs": motifs.get(st["story_id"], []),
                                      "people": featured, "note": st["note"],
                                      "sources": [src_ref(atts[t]["source_id"], t)
                                                  for t in tellings.get(st["story_id"], [])]})
            elif k["from_type"] == "custom":
                cu = customs[k["from_id"]]
                stone_customs.append({"id": cu["custom_id"], "tag": cu["tag"], "lift_style": cu["lift_style"],
                                      "description": cu["description"], "status": k["status"],
                                      "confidence": k["confidence"], "source": ref})
        used += [c["attestation_id"] for c in claim_rows]
        stone_atts = sorted(unique_atts(used), key=lambda a: a["source"]["date"] or "9999")

        media = [{"kind": m["kind"], "url": m["url"], "year": m["year"], "photographer": m["photographer"],
                  "licence": m["licence"], "caption": m["caption"], "confidence": m["confidence"],
                  "source": src_ref(m["source_id"])}
                 for m in rows(con, "SELECT * FROM media WHERE stone_id = ? ORDER BY year", sid)]

        stones.append({
            "id": sid, "name": s["preferred_name"], "other_names": names, "type": s["stone_type"],
            "status": s["status"], "status_checked": s["status_checked"],
            "condition": s["condition"], "access": s["access"],
            "record_confidence": s["record_confidence"], "note": s["note"],
            "parish": v["parish"], "municipality": v["municipality"],
            "place": place_name(loc["place_id"]) if loc else None,
            "point": point, "private": private, "point_hidden": hidden and not location_uncertain,
            "location_uncertain": location_uncertain, "centre_place": centre_place,
            "history": history, "claims": claims, "people": persons, "stories": stone_stories,
            "customs": stone_customs, "media": media, "attestations": stone_atts,
            "n_sources": len({a["source"]["id"] for a in stone_atts}),
            "record_source": src_ref(s["source_id"]),
        })

    stone_names = {s["id"]: s["name"] for s in stones}
    labeller = {"stone": stone_names.get, "place": place_name,
                "story": lambda i: stories[i]["title"], "person": lambda i: people[i]["name"],
                "custom": lambda i: customs[i]["tag"]}

    persons_out = []
    for p in sorted(people.values(), key=lambda p: p["name"]):
        pid = p["person_id"]
        rel, p_atts = [], []
        for k in links:
            if k["from_type"] == "person" and k["from_id"] == pid:
                other = (k["to_type"], k["to_id"])
            elif k["to_type"] == "person" and k["to_id"] == pid:
                other = (k["from_type"], k["from_id"])
            else:
                continue
            p_atts.append(k["attestation_id"])
            rel.append({"type": other[0], "id": other[1], "label": labeller[other[0]](other[1]),
                        "role": k["role"], "status": k["status"], "confidence": k["confidence"],
                        "source": src_ref(atts[k["attestation_id"]]["source_id"], k["attestation_id"])})
        persons_out.append({"id": pid, "name": p["name"], "birth_year": p["birth_year"],
                            "death_year": p["death_year"], "years_approx": bool(p["years_approx"]),
                            "note": p["note"], "relations": rel,
                            "stones": sorted({r["id"] for r in rel if r["type"] == "stone"}),
                            "attestations": unique_atts(p_atts)})

    all_media = rows(con, "SELECT * FROM media ORDER BY year, media_id")
    sources_out = []
    for s in sorted(sources.values(), key=lambda s: (s["pub_date"] or "0000", s["source_id"]), reverse=True):
        sa = [att_view(a) for a in atts.values() if a["source_id"] == s["source_id"]]
        sources_out.append({"id": s["source_id"], "label": source_label(s), "type": s["source_type"],
                            "title": s["title"], "author": s["author"], "date": s["pub_date"],
                            "date_precision": s["date_precision"], "date_note": s["date_note"],
                            "url": abs_url(s["url"]), "site_page": content_page(s["url"]),
                            "language": s["language"], "reprint_of": s["reprint_of"],
                            "note": s["note"], "stones": sorted({a["stone_id"] for a in sa if a["stone_id"]}),
                            "media": [{"kind": m["kind"], "url": m["url"], "year": m["year"],
                                       "photographer": m["photographer"], "licence": m["licence"],
                                       "caption": m["caption"], "confidence": m["confidence"],
                                       "stone_id": m["stone_id"]}
                                      for m in all_media if m["source_id"] == s["source_id"]],
                            "attestations": sa})

    return {"stones": stones, "people": persons_out, "sources": sources_out, "stone_names": stone_names}


# --- written content ----------------------------------------------------------
#
# content/<language>/home.md, about.md         text of the front page and the about page
# content/<language>/source-analysis.md        the source analysis page
# content/<language>/tradition.md              the page on the tradition
# content/<language>/stones/<stone_id>.md      a longer text shown on that stone's page (optional)
# content/<language>/people/<person_id>.md     the same for a person (optional)
#
# Finnish is the first language: a text that has no file in another language is shown there
# in Finnish. A text that has no Finnish file is shown in the first language that has it
# (the source analysis exists only in English). content/README.md explains the writing side.

CONTENT_PAGES = ("home", "about")           # must exist in Finnish
CONTENT_PAGE_KINDS = {"source-analysis": "analysis", "tradition": "tradition"}  # other pages: file name -> kind of page
CONTENT_RECORDS = {"stones": "stone", "people": "person"}  # folder -> kind of page
# Words that start a link to a record, in any language: [Tomas](henkilo:tomas_masabacka)
LINK_WORDS = {words[kind]: kind for words in PATHS.values() for kind in ("stone", "source", "person")}
LINK_RE = re.compile(r'\b(href|src)="([^"]*)"')


def load_content(data: dict) -> dict:
    """Read content/ into {language: {"home": html, "stones/<id>": html, ...}} and check it.

    Stops the build on a file that would never be shown (a misspelt name or id, a missing
    Finnish page) and on a link to a record that does not exist.
    """
    ids = {"stones": {s["id"] for s in data["stones"]}, "people": {p["id"] for p in data["people"]},
           "sources": {s["id"] for s in data["sources"]}}
    id_sets = {"stone": ids["stones"], "person": ids["people"], "source": ids["sources"]}
    out: dict[str, dict[str, str]] = {}
    errors = []
    for path in sorted(CONTENT.glob("*/**/*.md")):
        rel = path.relative_to(CONTENT)
        lang, key = rel.parts[0], "/".join(rel.parts[1:])[:-3]
        folder, _, ident = key.rpartition("/")
        where = f"content/{rel.as_posix()}"
        if not re.fullmatch(r"[a-z]{2}", lang):
            errors.append(f"{where}: the first folder must be a language such as fi, en or sv")
        elif not folder and key not in CONTENT_PAGES and key not in CONTENT_PAGE_KINDS:
            errors.append(f"{where}: no page uses this file; the pages are "
                          + ", ".join((*CONTENT_PAGES, *CONTENT_PAGE_KINDS)))
        elif folder and folder not in CONTENT_RECORDS:
            errors.append(f"{where}: unknown folder; the folders are " + ", ".join(CONTENT_RECORDS))
        elif folder and ident not in ids[folder]:
            errors.append(f"{where}: no record with the id '{ident}' in data/csv")
        else:
            html = markdown.markdown(path.read_text(encoding="utf-8-sig"), extensions=["extra", "sane_lists"],
                                     output_format="html")
            for _, target in LINK_RE.findall(html):
                word, _, ident = target.partition(":")
                if word in LINK_WORDS and ident not in id_sets[LINK_WORDS[word]]:
                    errors.append(f"{where}: the link {target} points to an id that is not in data/csv")
            out.setdefault(lang, {})[key] = html
    errors += [f"content/fi/{page}.md is missing" for page in CONTENT_PAGES if page not in out.get("fi", {})]
    errors += [f"content/<language>/{page}.md is missing" for page in CONTENT_PAGE_KINDS
               if not any(page in texts for texts in out.values())]
    if errors:
        sys.exit("content/ has errors:\n  " + "\n  ".join(errors))
    return out


# --- output -----------------------------------------------------------------

def load_i18n() -> dict:
    data = json.loads((SITE_SRC / "i18n.json").read_text(encoding="utf-8"))
    data.pop("_comment", None)
    missing = [f"{k} ({lang})" for k, v in data.items() for lang in LANGS if lang not in v]
    if missing:
        sys.exit("site/i18n.json is missing translations: " + ", ".join(missing))
    return data


def fmt_date(value, precision, lang):
    """A date in the reader's style. Anything that is not YYYY, YYYY-MM or YYYY-MM-DD is shown as written."""
    if not value:
        return ""
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", value)
    if not m or (m.group(2) and not 1 <= int(m.group(2)) <= 12):
        return value
    y, mo, d = m.groups()
    if precision == "year" or not mo:
        return y
    if not d:
        return f"{int(mo)}/{y}" if lang == "fi" else f"{MONTHS_EN[int(mo) - 1]} {y}"
    return f"{int(d)}.{int(mo)}.{y}" if lang == "fi" else f"{int(d)} {MONTHS_EN[int(mo) - 1]} {y}"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(rel: str, obj, generated: str) -> None:
    body = {"api_version": API_VERSION, "generated_at": generated, "licence": LICENCE, "site": SITE_URL, **obj}
    write(OUT / rel, json.dumps(body, ensure_ascii=False, indent=1) + "\n")


def build_pages(data: dict, i18n: dict, content: dict, generated: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Write every page. Returns their site-relative paths, and the links from written
    content into the site as (page, target) for check_content_links."""
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(SITE_SRC / "templates"),
                             autoescape=True, trim_blocks=True, lstrip_blocks=True,
                             undefined=jinja2.StrictUndefined)
    written = []
    site_links = []
    digest = hashlib.sha256()
    for f in sorted((SITE_SRC / "static").rglob("*")):
        if f.is_file():
            digest.update(f.relative_to(SITE_SRC).as_posix().encode() + b"\0" + f.read_bytes())
    static_version = digest.hexdigest()[:10]
    n_no_point = sum(1 for s in data["stones"] if not s["point"])
    for lang in LANGS:
        other = [l for l in LANGS if l != lang]

        def render(template, kind, ident=None, **ctx):
            rel = page_path(lang, kind, ident)
            root = "../" * rel.count("/")

            def t(key, **kw):
                text = i18n[key][lang] if key in i18n else key
                return text.format(**kw) if kw else text

            def tvmap(prefix):
                """All translations of one kind of data value, e.g. stone_type -> {value: label}."""
                return {k.split(".", 1)[1]: v[lang] for k, v in i18n.items() if k.startswith(prefix + ".")}

            def tv(prefix, value):
                """Translate a data value such as status.local_tradition; unknown values pass through."""
                if value is None:
                    return ""
                key = f"{prefix}.{value}"
                return i18n[key][lang] if key in i18n else value

            def u(k, i=None):
                return root + page_path(lang, k, i)

            def d(value, precision="day"):
                return fmt_date(value, precision, lang)

            def asset(path):
                """Address of a file in static/, with a version so a new build is never mixed
                with a stylesheet or script the browser saved from an older one."""
                return f"{root}static/{path}?v={static_version}"

            def icon(name):
                """A pictogram from static/icons.svg. Decorative: it always sits beside its word.
                The width and height keep it small even if the stylesheet has not loaded."""
                return markupsafe.Markup(
                    f'<svg class="ico" width="18" height="18" aria-hidden="true" focusable="false">'
                    f'<use href="{asset("icons.svg")}#{name}"/></svg>')

            def text(key):
                """The written text for this page from content/, or None: {"html", "lang"}.
                Falls back to Finnish, then to any language that has it. Links are made to
                work from this page: '/x' is the site's own file x, 'kivi:perho1' the page
                of that stone in this language."""
                src_lang = next((l for l in (lang, "fi", *sorted(content)) if key in content.get(l, {})), "fi")
                html = content.get(src_lang, {}).get(key)
                if html is None:
                    return None

                def fix(m):
                    target = m.group(2)
                    word, _, record = target.partition(":")
                    if word in LINK_WORDS:
                        target = u(LINK_WORDS[word], record)
                    elif target.startswith("/") and not target.startswith("//"):
                        site_links.append((rel, target))
                        target = root + target[1:]
                    return f'{m.group(1)}="{target}"'

                return {"html": markupsafe.Markup(LINK_RE.sub(fix, html)), "lang": src_lang}

            html = env.get_template(template).render(
                lang=lang, root=root, t=t, tv=tv, tvmap=tvmap, u=u, d=d, icon=icon, asset=asset, kind=kind, repo=REPO, instagram=INSTAGRAM, generated=generated,
                text=text,
                twins=[(l, i18n["lang_name"][l], root + page_path(l, kind, ident)) for l in other],
                canonical=SITE_URL + rel, site_url=SITE_URL,
                alternates=[(l, SITE_URL + page_path(l, kind, ident)) for l in LANGS],
                stone_names=data["stone_names"], **ctx)
            write(OUT / rel / "index.html", html)
            written.append(rel)

        render("home.html", "home", n_stones=len(data["stones"]), n_sources=len(data["sources"]),
               n_people=len(data["people"]), n_no_point=n_no_point)
        render("stones.html", "stones", stones=data["stones"])
        render("sources.html", "sources", sources=data["sources"])
        render("people.html", "people", people=data["people"])
        render("about.html", "about")
        for page, page_kind in CONTENT_PAGE_KINDS.items():
            render("page.html", page_kind, page=page)
        for s in data["stones"]:
            render("stone.html", "stone", s["id"], s=s)
        for s in data["sources"]:
            render("source.html", "source", s["id"], s=s)
        for p in data["people"]:
            render("person.html", "person", p["id"], p=p)

    # The root sends visitors to the Finnish site first.
    write(OUT / "index.html", env.get_template("root.html").render(target="fi/", canonical=SITE_URL + "fi/"))
    write(OUT / "404.html", env.get_template("404.html").render(t_fi=i18n, generated=generated))
    return written, site_links


def check_content_links(site_links: list[tuple[str, str]]) -> list[str]:
    """Links like [x](/download/csv.zip) in content/ must point at something the build wrote."""
    bad = set()
    for page, target in site_links:
        path = OUT / re.split(r"[?#]", target[1:])[0]
        if not (path.is_file() or (path / "index.html").is_file()):
            bad.add(f"{target} (on {page})")
    return sorted(bad)


def build_sitemap(pages: list[str], generated: str) -> None:
    urls = "".join(f"<url><loc>{SITE_URL}{rel}</loc><lastmod>{generated[:10]}</lastmod></url>\n" for rel in pages)
    write(OUT / "sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n'
          '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")
    write(OUT / "robots.txt", f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}sitemap.xml\n")


def build_api(data: dict, generated: str) -> None:
    """Key names shared by every record: "pages" = this record's pages on the site per language
    (relative to "site"), "url" = an outside link such as the scanned newspaper, "page" = a page number."""
    def pages(kind, ident):
        return {lang: page_path(lang, kind, ident) for lang in LANGS}

    def brief(record, kind):
        return {k: v for k, v in record.items() if k != "attestations"} | {"pages": pages(kind, record["id"])}

    summary = [{"id": s["id"], "name": s["name"], "type": s["type"], "status": s["status"],
                "parish": s["parish"], "municipality": s["municipality"], "place": s["place"],
                "point": s["point"], "private": s["private"], "point_hidden": s["point_hidden"],
                "location_uncertain": s["location_uncertain"], "centre_place": s["centre_place"],
                "n_sources": s["n_sources"],
                "weights": [c["value"] for c in s["claims"] if c["field"] == "weight"],
                "weight_kg": weight_range([c for c in s["claims"] if c["field"] == "weight"]),
                "pages": pages("stone", s["id"])} for s in data["stones"]]
    write_json("api/v1/stones.json", {"stones": summary}, generated)
    write_json("api/v1/sources.json", {"sources": [brief(s, "source") for s in data["sources"]]}, generated)
    write_json("api/v1/people.json", {"people": [brief(p, "person") for p in data["people"]]}, generated)
    for key, folder, kind in (("stones", "stone", "stone"), ("sources", "source", "source"),
                              ("people", "person", "person")):
        for r in data[key]:
            write_json(f"api/v1/{key}/{r['id']}.json", {folder: {**r, "pages": pages(kind, r["id"])}}, generated)


# A weight claim that is a plain value in kilograms: "116.6 kg", "about 92 kg", "between 150 and 200 kg".
PLAIN_WEIGHT = re.compile(r"(?:about )?\d+(?:\.\d+)? kg|between \d+(?:\.\d+)? and \d+(?:\.\d+)? kg")


def weight_range(claims: list[dict]) -> dict | None:
    """The span of the weights the sources give, for the map popup: {"min", "max", "approx"} in kg.
    None when there is no weight, or when one is not a plain value in kilograms (a pair of stones,
    an old unit, a phrase), so that the popup shows the sources' own words instead."""
    if not claims or not all(c["unit"] == "kg" and PLAIN_WEIGHT.fullmatch(c["value"] or "") for c in claims):
        return None
    return {"min": min(c["value_num"] for c in claims),
            "max": max(c["value_num_max"] or c["value_num"] for c in claims),
            "approx": any(c["value"].startswith("about") or c["method"] == "estimated" for c in claims)}


def build_downloads(con) -> None:
    out = OUT / "download"
    out.mkdir(parents=True, exist_ok=True)
    con.execute("VACUUM INTO ?", (str(out / "stones.sqlite"),))
    readme = ("Väkikivien juurilla - Suomen väkikivet ja kivennostoperinne\n"
              f"Source: {REPO}\nLicence: CC BY 4.0, {LICENCE['url']}\n"
              "Locations of stones on private land, and of stones whose access is not yet known, are replaced\n"
              "by the centre of their village or parish. So are the locations of stones whose exact place is\n"
              "not known (location.point_marks = 'place_centre').\n")
    with zipfile.ZipFile(out / "csv.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", readme)
        for table in build_db.TABLES:
            cur = con.execute(f"SELECT * FROM {table}")
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow([c[0] for c in cur.description])
            w.writerows(["" if v is None else v for v in r] for r in cur)
            z.writestr(f"{table}.csv", buf.getvalue())


def main() -> int:
    if build_db.main() != 0:
        print("not building the site: fix the errors above first", file=sys.stderr)
        return 1
    i18n = load_i18n()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()

    # Work on a copy so build/stones.sqlite keeps the exact points.
    con = sqlite3.connect(":memory:")
    src = sqlite3.connect(build_db.DB)
    src.backup(con)
    src.close()
    con.row_factory = sqlite3.Row
    real_points = private_points(con)
    # Hidden stones that have a point, here or (point_withheld) in the private repository.
    had_point = {p["stone_id"] for p in real_points} | {r["stone_id"] for r in rows(
        con, "SELECT l.stone_id FROM location l JOIN stone s USING (stone_id) WHERE " + HIDDEN + " AND l.point_withheld = 1")}
    imprecise = imprecise_points(con)
    generalise_private_locations(con)
    uncertain = place_uncertain_locations(con)
    withhold_place_text(con)
    place_text = check_place_text(con)
    if place_text:
        print("\nnotes or claims that place a private or undecided stone more closely than its parish "
              "(reword them in data/csv/, keep the detail in finnish-liftingstones-private):", file=sys.stderr)
        for f in place_text:
            print("  " + f, file=sys.stderr)
        return 1

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = load(con, had_point, uncertain)
    content = load_content(data)
    pages, site_links = build_pages(data, i18n, content, generated)
    build_sitemap(pages, generated)
    build_api(data, generated)
    con.row_factory = None
    build_downloads(con)
    con.close()
    shutil.copytree(SITE_SRC / "static", OUT / "static")
    write(OUT / ".nojekyll", "")

    broken = check_content_links(site_links)
    if broken:
        shutil.rmtree(OUT)
        print("\ncontent/ links to pages or files that are not on the site:", file=sys.stderr)
        for b in broken:
            print("  " + b, file=sys.stderr)
        return 1

    leaks = check_no_private_points(real_points + imprecise)
    if leaks:
        shutil.rmtree(OUT)  # nothing half-safe is left to deploy
        print(f"\n{len(leaks)} privacy error(s), _site/ removed:", file=sys.stderr)
        for leak in leaks:
            print("  " + leak, file=sys.stderr)
        return 1
    print(f"wrote {OUT.relative_to(ROOT)}/: {len(pages)} pages, {len(data['stones'])} stones; "
          + (f"no real point of the {len({p['stone_id'] for p in real_points})} private or undecided stones and "
             if real_points else
             f"the points of the {len(had_point)} private or undecided stones are not in this repository, "
             "so not searched for; ")
          + f"no imprecise point of the {len({p['stone_id'] for p in imprecise})} other stones found in it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
