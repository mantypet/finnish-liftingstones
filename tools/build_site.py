"""Build the public website into _site/ from the stone database.

    pip install -r tools/requirements-site.txt
    python tools/build_site.py            # writes _site/
    python -m http.server -d _site 3000   # view it at http://localhost:3000/

Runs build_db.py first, so only data that passes its checks is published.
GitHub Actions runs this on every push to master and deploys _site/ to
GitHub Pages (.github/workflows/pages.yml). Nothing in _site/ is committed.

What it writes:

    fi/..., en/...          one page per stone, source and person, in Finnish and English
    api/v1/*.json           the same data as JSON (stones.json, stones/<id>.json, sources.json, people.json)
    download/               stones.sqlite and csv.zip, with private locations generalised
    static/                 CSS, JavaScript and Leaflet from site/static/

Privacy: a stone with access = 'private' never has its own point published.
Its point is replaced by the centre point of the nearest village or parish
above it that has one (place.centre_easting/centre_northing), in the pages,
the JSON and the downloads alike.

URLs are built from the database ids only, so they stay the same when the site
moves to its own domain or to a server. All links are relative.
"""
from __future__ import annotations

import csv
import io
import json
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
except ImportError:
    sys.exit("build_site.py needs Jinja2: pip install -r tools/requirements-site.txt")

ROOT = build_db.ROOT
SITE_SRC = ROOT / "site"
OUT = ROOT / "_site"
LANGS = ("fi", "en")
REPO = "https://github.com/mantypet/finnish-liftingstones"
API_VERSION = 1
LICENCE = {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/"}

# Path words per language. Changing one breaks shared links: add a redirect instead.
PATHS = {
    "fi": {"home": "", "stones": "kivet", "stone": "kivi", "sources": "lahteet", "source": "lahde",
           "people": "henkilot", "person": "henkilo", "about": "tietoa"},
    "en": {"home": "", "stones": "stones", "stone": "stone", "sources": "sources", "source": "source",
           "people": "people", "person": "person", "about": "about"},
}
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def page_path(lang: str, kind: str, ident: str | None = None) -> str:
    """Site-relative path of a page, ending in '/' (e.g. 'fi/kivi/perho1/')."""
    parts = [lang, PATHS[lang][kind]] + ([ident] if ident else [])
    return "/".join(p for p in parts if p) + "/"


# --- data -------------------------------------------------------------------

def rows(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args)]


def generalise_private_locations(con) -> None:
    """Replace the points of private stones with their village or parish centre, in place."""
    places = {p["place_id"]: p for p in rows(con, "SELECT * FROM place")}

    def centre(place_id):
        seen = set()
        while place_id and place_id not in seen:
            seen.add(place_id)
            p = places.get(place_id)
            if not p:
                return None
            if p["kind"] in ("village", "parish") and p["centre_easting"] is not None:
                return p
            place_id = p["parent_id"]
        return None

    # Rows with a point lose it and their farm or site name; rows that only describe
    # an earlier place (a museum in 1930, say) stay as they are.
    for loc in rows(con, "SELECT l.* FROM location l JOIN stone s USING (stone_id) "
                         "WHERE s.access = 'private' AND l.easting IS NOT NULL"):
        c = centre(loc["place_id"])
        con.execute(
            "UPDATE location SET easting = ?, northing = ?, point_marks = ?, place_id = ?, precision_m = NULL, "
            "description = NULL WHERE location_id = ?",
            (c and c["centre_easting"], c and c["centre_northing"], c and "place_centre",
             c and c["place_id"], loc["location_id"]))
    con.commit()


def abs_url(url: str | None) -> str | None:
    """Source URLs that point into this repo (data/sources/...) become GitHub links."""
    if url and not url.startswith(("http://", "https://")):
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


def load(con) -> dict:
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
                "url": abs_url((a and a["url"]) or s["url"])}

    def att_view(a):
        s = sources[a["source_id"]]
        return {"id": a["attestation_id"], "source": src_ref(a["source_id"], a["attestation_id"]),
                "source_type": s["source_type"], "stone_id": a["stone_id"],
                "mentioned_name": a["mentioned_name"], "confidence": a["confidence"],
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
        loc = con.execute("SELECT * FROM location WHERE stone_id = ? AND is_current = 1", (sid,)).fetchone()
        point = None
        if loc and loc["easting"] is not None:
            lat, lon = tm35fin_to_wgs84(loc["easting"], loc["northing"])
            point = {"lat": lat, "lon": lon, "easting": int(loc["easting"]), "northing": int(loc["northing"]),
                     "marks": loc["point_marks"], "precision": "place_centre" if private else "point"}
        centre_place = place_name(loc["place_id"]) if private and loc else None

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
        claims = [{"field": c["field"], "value": c["value"], "method": c["method"], "status": c["status"],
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
            "status": s["status"], "condition": s["condition"], "access": s["access"],
            "record_confidence": s["record_confidence"], "note": s["note"],
            "parish": v["parish"], "municipality": v["municipality"],
            "place": place_name(loc["place_id"]) if loc else None,
            "point": point, "private": private, "centre_place": centre_place,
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

    sources_out = []
    for s in sorted(sources.values(), key=lambda s: (s["pub_date"] or "0000", s["source_id"]), reverse=True):
        sa = [att_view(a) for a in atts.values() if a["source_id"] == s["source_id"]]
        sources_out.append({"id": s["source_id"], "label": source_label(s), "type": s["source_type"],
                            "title": s["title"], "author": s["author"], "date": s["pub_date"],
                            "date_precision": s["date_precision"], "date_note": s["date_note"],
                            "url": abs_url(s["url"]), "language": s["language"], "reprint_of": s["reprint_of"],
                            "note": s["note"], "stones": sorted({a["stone_id"] for a in sa if a["stone_id"]}),
                            "attestations": sa})

    return {"stones": stones, "people": persons_out, "sources": sources_out, "stone_names": stone_names}


# --- output -----------------------------------------------------------------

def load_i18n() -> dict:
    data = json.loads((SITE_SRC / "i18n.json").read_text(encoding="utf-8"))
    data.pop("_comment", None)
    missing = [f"{k} ({lang})" for k, v in data.items() for lang in LANGS if lang not in v]
    if missing:
        sys.exit("site/i18n.json is missing translations: " + ", ".join(missing))
    return data


def fmt_date(value, precision, lang):
    if not value:
        return ""
    parts = value.split("-")
    if precision == "year" or len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        y, m = parts
        return f"{int(m)}/{y}" if lang == "fi" else f"{MONTHS_EN[int(m) - 1]} {y}"
    y, m, d = parts
    return f"{int(d)}.{int(m)}.{y}" if lang == "fi" else f"{int(d)} {MONTHS_EN[int(m) - 1]} {y}"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(rel: str, obj, generated: str) -> None:
    body = {"api_version": API_VERSION, "generated_at": generated, "licence": LICENCE, **obj}
    write(OUT / rel, json.dumps(body, ensure_ascii=False, indent=1) + "\n")


def build_pages(data: dict, i18n: dict, generated: str) -> int:
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(SITE_SRC / "templates"),
                             autoescape=True, trim_blocks=True, lstrip_blocks=True,
                             undefined=jinja2.StrictUndefined)
    count = 0
    n_no_point = sum(1 for s in data["stones"] if not s["point"])
    for lang in LANGS:
        other = [l for l in LANGS if l != lang]

        def render(template, kind, ident=None, **ctx):
            nonlocal count
            rel = page_path(lang, kind, ident)
            root = "../" * rel.count("/")

            def t(key, **kw):
                text = i18n[key][lang] if key in i18n else key
                return text.format(**kw) if kw else text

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

            html = env.get_template(template).render(
                lang=lang, root=root, t=t, tv=tv, u=u, d=d, kind=kind, repo=REPO, generated=generated,
                twins=[(l, i18n["lang_name"][l], root + page_path(l, kind, ident)) for l in other],
                stone_names=data["stone_names"], **ctx)
            write(OUT / rel / "index.html", html)
            count += 1

        render("home.html", "home", n_stones=len(data["stones"]), n_sources=len(data["sources"]),
               n_people=len(data["people"]), n_no_point=n_no_point)
        render("stones.html", "stones", stones=data["stones"])
        render("sources.html", "sources", sources=data["sources"])
        render("people.html", "people", people=data["people"])
        render("about.html", "about")
        for s in data["stones"]:
            render("stone.html", "stone", s["id"], s=s)
        for s in data["sources"]:
            render("source.html", "source", s["id"], s=s)
        for p in data["people"]:
            render("person.html", "person", p["id"], p=p)

    # The root sends visitors to the Finnish site first.
    write(OUT / "index.html", env.get_template("root.html").render(target="fi/"))
    write(OUT / "404.html", env.get_template("404.html").render(t_fi=i18n, generated=generated))
    return count


def build_api(data: dict, generated: str) -> None:
    def urls(kind, ident):
        return {lang: page_path(lang, kind, ident) for lang in LANGS}

    summary = [{"id": s["id"], "name": s["name"], "type": s["type"], "status": s["status"],
                "parish": s["parish"], "municipality": s["municipality"], "place": s["place"],
                "point": s["point"], "private": s["private"], "n_sources": s["n_sources"],
                "weights": [c["value"] for c in s["claims"] if c["field"] == "weight"],
                "url": urls("stone", s["id"])} for s in data["stones"]]
    write_json("api/v1/stones.json", {"stones": summary}, generated)
    for s in data["stones"]:
        write_json(f"api/v1/stones/{s['id']}.json", {"stone": {**s, "url": urls("stone", s["id"])}}, generated)
    write_json("api/v1/sources.json", {"sources": [
        {k: v for k, v in s.items() if k != "attestations"} | {"page": urls("source", s["id"])}
        for s in data["sources"]]}, generated)
    write_json("api/v1/people.json", {"people": [
        {k: v for k, v in p.items() if k != "attestations"} | {"page": urls("person", p["id"])}
        for p in data["people"]]}, generated)


def build_downloads(con) -> None:
    out = OUT / "download"
    out.mkdir(parents=True, exist_ok=True)
    con.execute("VACUUM INTO ?", (str(out / "stones.sqlite"),))
    readme = ("Väkikivien juurilla - Suomen väkikivet ja kivennostoperinne\n"
              f"Source: {REPO}\nLicence: CC BY 4.0, {LICENCE['url']}\n"
              "Locations of stones on private land are replaced by the centre of their village or parish.\n")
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
    generalise_private_locations(con)

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = load(con)
    n = build_pages(data, i18n, generated)
    build_api(data, generated)
    con.row_factory = None
    build_downloads(con)
    con.close()
    shutil.copytree(SITE_SRC / "static", OUT / "static")
    write(OUT / ".nojekyll", "")
    print(f"wrote {OUT.relative_to(ROOT)}/: {n} pages, {len(data['stones'])} stones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
