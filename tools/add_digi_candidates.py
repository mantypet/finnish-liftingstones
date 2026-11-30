#!/usr/bin/env python3
"""Add reviewed Digi search hits to the database as sources and passages.

Input: the candidate list from tools/digi_search.py (CSV), or the reviewed
spreadsheet made from it (XLSX, sheets "strong" and "phrase"). Only rows whose
`reviewed` column says add / yes / y / x are added.

For each Digi issue or book (binding) it adds one `source` row, and for each
page one `attestation` row of kind `<source_id>:context` holding the search
snippet. Passages are marked confidence=possible with a note, because only the
snippet has been read: someone still has to read the page, link it to a stone,
person or custom, and replace the snippet with the real excerpt.

Bindings already in data/csv/source.csv are skipped. Reprints (same snippet as
an earlier issue) get `reprint_of` when the earlier issue is in the database.

    python tools/add_digi_candidates.py build/digi_candidates.xlsx
    python tools/add_digi_candidates.py build/digi_candidates.xlsx --dry-run
"""

import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path

from digi_search import KIND  # Digi URL path per material type, shared with the search script

ROOT = Path(__file__).resolve().parent.parent
CSV_DIR = ROOT / "data" / "csv"
YES = {"add", "yes", "y", "x"}
TYPE = {"NEWSPAPER": "newspaper", "JOURNAL": "periodical", "BOOK": "book"}
LANG = {"fin": "fi", "swe": "sv"}


def read_rows(path):
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True)
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            header = next(it, None)
            if not header or "binding_id" not in header:
                continue
            for values in it:
                yield {h: ("" if v is None else str(v)) for h, v in zip(header, values)}
    else:
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)


def slug(text):
    text = (text or "").split(" : ")[0].split(" / ")[0]
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.lower())[:40] or "digi"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("candidates", help="CSV from digi_search.py or the reviewed XLSX")
    p.add_argument("--accessed", default="2026-11-29", help="date the search was run (YYYY-MM-DD)")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    src_path, att_path = CSV_DIR / "source.csv", CSV_DIR / "attestation.csv"
    with src_path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        src_fields, sources = reader.fieldnames, list(reader)
    with att_path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        att_fields, attestations = reader.fieldnames, list(reader)

    by_binding = {}
    for s in sources:
        m = re.search(r"/binding/(\d+)", s.get("url") or "")
        if m:
            by_binding.setdefault(m.group(1), s["source_id"])
    used_ids = {s["source_id"] for s in sources}
    used_att = {a["attestation_id"] for a in attestations}

    picked = [r for r in read_rows(args.candidates) if (r.get("reviewed") or "").strip().lower() in YES]
    picked.sort(key=lambda r: (r.get("date") or "", r["binding_id"], int(r.get("page") or 0)))

    new_sources, new_atts, skipped = [], [], 0
    for r in picked:
        bid = r["binding_id"]
        if bid in by_binding and by_binding[bid] not in {s["source_id"] for s in new_sources}:
            skipped += 1
            continue
        date = (r.get("date") or "")[:10]
        if bid not in by_binding:
            yearly = r.get("type") != "NEWSPAPER" and date.endswith("-01-01")
            if r.get("type") == "BOOK":
                base = f"{slug(r.get('title'))}{date[:4]}"
            elif yearly:
                base = f"{slug(r.get('title'))}{date[:4]}"
            else:
                base = f"{slug(r.get('title'))}{date[8:10]}{date[5:7]}{date[:4]}"
            sid, n = base, 2
            while sid in used_ids:
                sid, n = f"{base}-{n}", n + 1
            used_ids.add(sid)
            by_binding[bid] = sid
            orig = (r.get("reprint_of") or "").strip()
            new_sources.append({
                **{k: "" for k in src_fields},
                "source_id": sid,
                "source_type": TYPE.get(r.get("type"), "periodical"),
                "title": (r.get("title") or "").split(" : ")[0].strip(),
                "pub_date": date,
                "date_precision": "year" if yearly or r.get("type") == "BOOK" else "day",
                "url": f"https://digi.kansalliskirjasto.fi/{KIND.get(r.get('type'), 'teos')}/binding/{bid}?page={r.get('page')}",
                "accessed": args.accessed,
                "language": LANG.get((r.get("language") or "").split(",")[0], ""),
                "reprint_of": by_binding.get(orig, "") if orig else "",
                "note": f"Digi search hit {args.accessed} ({r.get('matched_words')}); added from the snippet, not yet read in full.",
            })
        sid = by_binding[bid]
        aid, n = f"{sid}:context", 2
        while aid in used_att:
            aid, n = f"{sid}:context-{n}", n + 1
        used_att.add(aid)
        lang = LANG.get((r.get("language") or "").split(",")[0], "fi")
        snippet = (r.get("snippet") or "").strip()
        new_atts.append({
            **{k: "" for k in att_fields},
            "attestation_id": aid,
            "source_id": sid,
            "page": r.get("page") or "",
            "excerpt_fi": snippet if lang != "sv" else "",
            "excerpt_sv": snippet if lang == "sv" else "",
            "confidence": "possible",
            "note": "Search snippet only (OCR). Read the page, then link it or replace the excerpt.",
        })

    print(f"{len(picked)} rows marked; {len(new_sources)} new sources, {len(new_atts)} passages; "
          f"{skipped} rows skipped (already in the database)", file=sys.stderr)
    if args.dry_run:
        return
    for path, fields, rows, new in ((src_path, src_fields, sources, new_sources),
                                    (att_path, att_fields, attestations, new_atts)):
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(rows + new)


if __name__ == "__main__":
    main()
