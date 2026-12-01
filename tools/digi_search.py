#!/usr/bin/env python3
"""Search digi.kansalliskirjasto.fi for lifting-stone pages and list new candidates.

Uses the same JSON search endpoint as the Digi website
(POST /rest/binding-search/search/binding). It is not a documented public API,
so the request body mirrors what the site sends and may need updating if the
site changes.

What the search does (tested 2026-11-29):
  - Plain words are lemmatised: `väkikivi` also finds väkikiven, väkikiveä,
    väkikivenkin. Old spelling is folded too: `wäkikivi` == `väkikivi`.
  - A trailing * turns lemmatising off and matches surface forms only. Cut
    the stem short enough: `väkikive*` finds 10 pages, `väkikiv*` 173 (it adds
    compounds such as wäkikiwennoston, plus noise such as väkikivääri).
  - word~1 allows one wrong letter (good for OCR noise). "quoted phrases"
    and OR work. The site's own fuzzy=true switch is far too loose (11 000+).
  - Swedish words are stemmed hard (lyftsten -> lyft), so use lyftsten* etc.
  - By default only freely readable material is searched. --all also counts
    hits you can only read at a legal deposit library.
  - The server answers 429 "Too many requests" when queried quickly, so this
    script waits between requests and backs off on 429.

Run it on a machine that can reach digi.kansalliskirjasto.fi (Python 3, no
extra packages):

    python tools/digi_search.py                       # default term list
    python tools/digi_search.py -t "väkikivi" -t "lyftsten*" --end 1939-12-31
    python tools/digi_search.py --text-dir build/digi_text   # also save page OCR text

Output: build/digi_candidates.csv, one row per (binding, page), with the terms
that hit it, a snippet, a strong/weak rating, and whether data/csv/source.csv
already cites that binding. --text-dir saves OCR text for strong hits only.
"""

import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://digi.kansalliskirjasto.fi"
ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "finnish-liftingstones research script (+https://github.com/mantypet/finnish-liftingstones)"

# Hit counts are freely-readable pages / all pages, tested 2026-11-29.
# Each Finnish word is asked three ways because each catches pages the others
# miss: the plain word (lemmatised), a stem with * (surface forms, including
# compounds such as väkikivennosto), and ~1 (one-letter OCR errors such as
# "nontokivi"). The ~1 and * forms also bring in unrelated words (värikivi,
# välikivi, väkikivääri), so every hit is rated strong/weak by STRONG below.
DEFAULT_TERMS = [
    # Finnish
    "väkikivi",            # 146 / 406  the main word in the existing sources
    "väkikiv*",            # 173
    "väkikivi~1",          # 676, mostly noise, but catches OCR errors
    "nostokivi",           # 18 / 45
    "nostokiv*",           # 24
    "nostokivi~1",         # 30
    "kivennosto",          # 148 / 436  mostly sport news after ~1920
    '"kiven nosto"',       # 214 / 807
    "voimakivi",           # 3 / 157
    "rippikoulukivi",       # not yet run (added 2026-12-01)
    "koetuskivi",           # not yet run
    "väkikivennosto",       # not yet run; the form Pyrkijä 1914 uses
    # Swedish: plain Swedish words are cut to a short stem (lyftsten -> lyft),
    # so after the first few relevant pages they are noise; * forms are exact.
    "lyftsten",            # 802, only the top hits are relevant
    "lyftsten*",           # 3
    "lyftesten",           # 807, top hits include Budkavlen 1929, which * misses
    "lyftesten*",          # 1
    "lyftån",              # 2 / 4
    "kraftsten*",          # 27, mostly the old remedy "kraftstenar" (crab's eyes): weak
    "skriftskolsten*",
    "ungkarlssten*",
    "junttansten*",         # not yet run
    "karlaprov*",           # not yet run; the wider set of confirmation-time tests
]

# A hit is "strong" when a word the search matched looks like a lifting-stone
# word; everything else is kept but marked "weak" for a quick skim.
STRONG = re.compile(
    r"^(?:v|w)äki[kc]i(?:v|w)(?!ää)|^nosto[kc]i(?:v|w)|^ki(?:v|w)en+osto|^voimaki(?:v|w)"
    r"|^lyft\w*st[ea]n|^skriftskolst|^ungkarlsst|^lyftån",
    re.IGNORECASE,
)

KIND = {"NEWSPAPER": "sanomalehti", "JOURNAL": "aikakausi"}  # URL path; books etc. use "teos"
SNIPPET_TAGS = re.compile(r"</?em>")


def search_body(query, args):
    return {
        "archiveCollections": [], "authors": [], "collections": [], "districts": [],
        "startDate": args.start, "endDate": args.end,
        "exactCollectionMaterialType": False,
        "formats": args.format or [],
        "fuzzy": False, "hasIllustrations": False,
        "importStartDate": None, "importTime": "ANY",
        "includeUnauthorizedResults": args.all,
        "languages": [], "orderBy": "DATE", "pages": "",
        "publicationPlaces": [], "publications": [], "publishers": [],
        "query": query,
        "queryTargetsMetadata": False, "queryTargetsOcrText": True,
        "requireAllKeywords": True, "searchForBindings": False,
        "showLastPage": False, "tags": [],
    }


class Client:
    def __init__(self, delay):
        self.delay = delay
        self.last = 0.0

    def request(self, url, data=None, accept="application/json"):
        headers = {"User-Agent": USER_AGENT, "Accept": accept}
        if data is not None:
            data = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        for attempt in range(6):
            wait = self.delay - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            req = urllib.request.Request(url, data=data, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    backoff = 10 * (attempt + 1)
                    print(f"  HTTP {e.code}, waiting {backoff}s", file=sys.stderr)
                    time.sleep(backoff)
                    continue
                raise
        raise RuntimeError(f"gave up on {url}")

    def search(self, query, args, page_size=50):
        offset = 0
        while True:
            url = f"{BASE}/rest/binding-search/search/binding?offset={offset}&count={page_size}"
            res = json.loads(self.request(url, search_body(query, args)))
            rows = res.get("rows", [])
            if offset == 0:
                print(f"{query!r}: {res.get('totalResults')} pages", file=sys.stderr)
            yield from rows
            offset += len(rows)
            if not rows or offset >= res.get("totalResults", 0) or (args.limit and offset >= args.limit):
                return


def known_bindings():
    """Binding ids already cited in data/csv/source.csv."""
    ids = set()
    path = ROOT / "data" / "csv" / "source.csv"
    if path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                m = re.search(r"/binding/(\d+)", row.get("url") or "")
                if m:
                    ids.add(m.group(1))
    return ids


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-t", "--term", action="append", help="search term (repeatable); default: built-in list")
    p.add_argument("--start", help="earliest date, YYYY-MM-DD")
    p.add_argument("--end", help="latest date, YYYY-MM-DD")
    p.add_argument("--format", action="append", choices=["NEWSPAPER", "JOURNAL", "BOOK", "PRINTING", "MANUSCRIPT"],
                   help="limit to material type (repeatable)")
    p.add_argument("--all", action="store_true", help="include pages readable only at legal deposit libraries")
    p.add_argument("--limit", type=int, default=0, help="max pages per term (0 = all)")
    p.add_argument("--delay", type=float, default=2.0, help="seconds between requests (default 2)")
    p.add_argument("--out", default=str(ROOT / "build" / "digi_candidates.csv"))
    p.add_argument("--text-dir", help="also save each hit page's OCR text here")
    args = p.parse_args()

    client = Client(args.delay)
    known = known_bindings()
    hits = {}
    for term in args.term or DEFAULT_TERMS:
        for row in client.search(term, args):
            key = (str(row["bindingId"]), row.get("pageNumber"))
            hit = hits.get(key)
            if hit is None:
                snippets = (row.get("textHighlights") or {}).get("text") or []
                hit = hits[key] = {
                    "binding_id": key[0],
                    "page": key[1],
                    "date": row.get("date"),
                    "type": row.get("generalType"),
                    "title": row.get("bindingTitle"),
                    "issue": row.get("issue"),
                    "place": row.get("placeOfPublication"),
                    "language": ",".join(row.get("language") or []),
                    "readable": row.get("authorized"),
                    "already_cited": key[0] in known,
                    "search_terms": set(),
                    "matched_words": set(),
                    "url": f"{BASE}/{KIND.get(row.get('generalType'), 'teos')}/binding/{key[0]}?page={key[1]}",
                    "snippet": " … ".join(html.unescape(SNIPPET_TAGS.sub("", s)).replace("\n", " ") for s in snippets),
                }
            hit["search_terms"].add(term)
            hit["matched_words"].update(row.get("terms") or [])

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for h in hits.values():
        h["strength"] = "strong" if any(STRONG.search(w) for w in h["matched_words"]) else "weak"
    fields = ["strength", "binding_id", "page", "date", "type", "title", "issue", "place", "language", "readable",
              "already_cited", "search_terms", "matched_words", "url", "snippet"]
    rows = sorted(hits.values(), key=lambda h: (h["strength"] != "strong", h["date"] or "", h["binding_id"], h["page"] or 0))
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for h in rows:
            w.writerow({**h, "search_terms": "; ".join(sorted(h["search_terms"])),
                        "matched_words": "; ".join(sorted(h["matched_words"]))})
    strong = [h for h in rows if h["strength"] == "strong"]
    new = sum(1 for h in strong if not h["already_cited"])
    print(f"{len(rows)} pages, {len(strong)} strong, {new} strong and not yet cited -> {out}", file=sys.stderr)

    if args.text_dir:
        tdir = Path(args.text_dir)
        tdir.mkdir(parents=True, exist_ok=True)
        for h in strong:
            if not h["readable"]:
                continue
            target = tdir / f"{h['binding_id']}_p{h['page']}.txt"
            if target.exists():
                continue
            kind = KIND.get(h["type"], "teos")
            url = f"{BASE}/{kind}/binding/{h['binding_id']}/page-{h['page']}.txt"
            try:
                target.write_bytes(client.request(url, accept="text/plain"))
            except Exception as e:  # keep going; report at the end
                print(f"  no text for {url}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
