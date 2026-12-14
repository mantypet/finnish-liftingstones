"""Browser smoke tests for the built site in _site/.

    pip install -r tests/requirements.txt && python -m playwright install --with-deps chromium
    python tools/build_site.py
    pytest tests/

The site is served from _site/ on a local port. Map tiles are not fetched, so the tests
do not depend on OpenStreetMap; the map still draws its markers on a blank background.
CHROMIUM_PATH can point at a Chromium binary to use instead of Playwright's own.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import threading
from html import unescape
from pathlib import Path
from urllib.parse import urljoin

import pytest
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "_site"
LANGS = ("fi", "en")


@pytest.fixture(scope="session")
def base_url():
    if not (SITE / "index.html").exists():
        pytest.exit("No _site/: run python tools/build_site.py first", returncode=2)
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    handler = functools.partial(Quiet, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(scope="session")
def stones():
    return json.loads((SITE / "api/v1/stones.json").read_text(encoding="utf-8"))["stones"]


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        yield b
        b.close()


def _page(browser, **opts) -> Page:
    page = browser.new_page(**opts)
    page.route("**/tile.openstreetmap.org/**", lambda route: route.abort())
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and "tile.openstreetmap.org" not in m.text
            and "ERR_FAILED" not in m.text and errors.append(m.text))
    page.errors = errors
    return page


@pytest.fixture
def page(browser):
    p = _page(browser, viewport={"width": 1280, "height": 900})
    yield p
    assert p.errors == [], f"errors in the browser console: {p.errors}"
    p.close()


@pytest.fixture
def phone(browser):
    p = _page(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    yield p
    assert p.errors == [], f"errors in the browser console: {p.errors}"
    p.close()


@pytest.mark.parametrize("lang", LANGS)
def test_front_page_map_shows_every_placed_stone(page, base_url, stones, lang):
    page.goto(base_url + lang + "/")
    on_map = [s for s in stones if s["point"]]
    expect(page.locator("#map .leaflet-marker-icon")).to_have_count(len(on_map))
    # Hidden and uncertain stones keep their own marker styles.
    expect(page.locator("#map .stone-dot.private")).to_have_count(
        sum(1 for s in on_map if s["point_hidden"] and not s["location_uncertain"]))
    expect(page.locator("#map .stone-dot.uncertain")).to_have_count(sum(1 for s in on_map if s["location_uncertain"]))


@pytest.mark.parametrize("lang", LANGS)
def test_marker_popup_leads_to_the_stone_page(page, base_url, stones, lang):
    stone = next(s for s in stones if s["point"] and not s["point_hidden"] and not s["location_uncertain"])
    page.goto(base_url + lang + "/")
    marker = page.locator(f'#map .leaflet-marker-icon[title="{stone["name"]}"]')
    marker.dispatch_event("click")  # markers can sit under others; a dispatched click still reaches Leaflet
    popup = page.locator(".leaflet-popup-content")
    expect(popup).to_contain_text(stone["name"])
    popup.locator("h3 a").click()
    expect(page).to_have_url(base_url + stone["pages"][lang])
    expect(page.locator("h1")).to_have_text(stone["name"])


@pytest.mark.parametrize("lang", LANGS)
def test_hidden_stone_popup_says_the_point_is_not_published(page, base_url, stones, lang):
    hidden = [s for s in stones if s["point"] and s["point_hidden"] and not s["location_uncertain"]]
    if not hidden:
        pytest.skip("no hidden stone on the map")
    page.goto(base_url + lang + "/")
    page.locator(f'#map .leaflet-marker-icon[title="{hidden[0]["name"]}"]').dispatch_event("click")
    expect(page.locator(".leaflet-popup-content em")).to_be_visible()


def test_stone_list_search(page, base_url, stones):
    page.goto(base_url + "fi/kivet/")
    rows = page.locator("#list tbody tr")
    expect(rows).to_have_count(len(stones))
    page.fill("#filter", "Hyrynsalmi")
    expect(page.locator("#list tbody tr:visible")).to_have_count(
        sum(1 for s in stones if "Hyrynsalmi" in (s["parish"] or "") + (s["municipality"] or "") + s["name"]))
    page.fill("#filter", "zzzznotfound")
    expect(page.locator("#list tbody tr:visible")).to_have_count(0)
    page.fill("#filter", "")
    expect(page.locator("#list tbody tr:visible")).to_have_count(len(stones))


def test_stone_list_sorts_by_column(page, base_url):
    page.goto(base_url + "en/stones/")
    first = page.locator("#list tbody tr").first.locator("td").first
    page.locator("#list thead th").first.click()
    a = first.inner_text()
    page.locator("#list thead th").first.click()
    assert first.inner_text() != a


@pytest.mark.parametrize("lang,other", [("fi", "en"), ("en", "fi")])
def test_language_switch_keeps_the_stone(page, base_url, stones, lang, other):
    stone = stones[0]
    page.goto(base_url + stone["pages"][lang])
    page.locator(f'nav a.lang[hreflang="{other}"]').click()
    expect(page).to_have_url(base_url + stone["pages"][other])
    expect(page.locator("html")).to_have_attribute("lang", other)


def test_every_stone_page_exists_in_both_languages(stones):
    for s in stones:
        for lang in LANGS:
            assert (SITE / s["pages"][lang] / "index.html").exists(), f"{s['id']}: no {lang} page"


def test_downloads_and_api_links_work(page, base_url):
    page.goto(base_url + "fi/")
    links = page.locator("footer a[href*='download/'], footer a[href*='api/']").all()
    assert len(links) >= 3, "the footer should link the SQLite and CSV downloads and the JSON API"
    for a in links:
        href = a.get_attribute("href")
        r = page.request.get(urljoin(page.url, href))
        assert r.ok, f"{href}: HTTP {r.status}"


@pytest.mark.parametrize("path", ["fi/", "en/stones/", "fi/kivi/hyrynsalmi1/"])
def test_phone_layout_has_no_sideways_scroll(phone, base_url, path):
    phone.goto(base_url + path)
    width = phone.evaluate("document.documentElement.scrollWidth")
    assert width <= 390, f"{path}: the page is {width} px wide on a 390 px phone"


# --- Features from the December 2026 user test (PRs #49-#54) ---

I18N = json.loads((ROOT / "site/i18n.json").read_text(encoding="utf-8"))


def t(key, lang, **values):
    text = I18N[key][lang]
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def kg(x, lang):
    """A weight as the popup writes it: at most one decimal, a decimal comma in Finnish."""
    text = f"{x:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if lang == "fi" else text


@pytest.mark.parametrize("lang,path,kind", [("fi", "fi/kivet/", "stones"), ("en", "en/sources/", "sources")])
def test_list_search_shows_count_and_empty_message(page, base_url, lang, path, kind):
    page.goto(base_url + path)
    rows = page.locator("#list tbody tr")
    total = rows.count()
    status, clear = page.locator("#filter-status"), page.locator("#filter-clear")
    expect(status).to_have_text(t(kind + "_count", lang, shown=total, total=total))
    expect(clear).to_be_hidden()
    first = rows.first.locator("td").first.inner_text().strip()
    page.fill("#filter", first)
    shown = page.locator("#list tbody tr:visible").count()
    assert 1 <= shown < total or total == 1
    expect(status).to_have_text(t(kind + "_count", lang, shown=shown, total=total))
    expect(clear).to_be_visible()
    page.fill("#filter", "zzzznotfound")
    expect(status).to_have_text(t(kind + "_none", lang))
    clear.click()
    expect(page.locator("#filter")).to_have_value("")
    expect(page.locator("#list tbody tr:visible")).to_have_count(total)
    expect(status).to_have_text(t(kind + "_count", lang, shown=total, total=total))


def test_stone_list_shows_translated_types(page, base_url, stones):
    page.goto(base_url + "en/stones/")
    cells = [c.strip() for c in page.locator("#list tbody tr td:nth-child(3)").all_inner_texts()]
    expected = {I18N.get("stone_type." + s["type"], {}).get("en", s["type"]) for s in stones if s["type"]}
    assert set(cells) - {""} == expected


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("which", ["span", "about"])
def test_popup_weight_is_a_span_in_kilograms(page, base_url, stones, lang, which):
    def fits(s):
        w = s.get("weight_kg")
        return s["point"] and w and (w["max"] > w["min"] if which == "span" else w["approx"])
    stone = next((s for s in stones if fits(s)), None)
    if not stone:
        pytest.skip(f"no stone on the map with a weight {which}")
    w = stone["weight_kg"]
    expected = t("map_weight", lang) + " " + (t("map_weight_about", lang) + " " if w["approx"] else "") \
        + kg(w["min"], lang) + ("–" + kg(w["max"], lang) if w["max"] != w["min"] else "") + " kg"
    page.goto(base_url + lang + "/")
    page.locator(f'#map .leaflet-marker-icon[title="{stone["name"]}"]').dispatch_event("click")
    expect(page.locator(".leaflet-popup-content")).to_contain_text(expected)


@pytest.mark.parametrize("lang", LANGS)
def test_map_says_so_when_the_stone_list_does_not_load(page, base_url, stones, lang):
    page.route("**/api/v1/stones.json*", lambda route: route.fulfill(status=500, body="error"))
    page.goto(base_url + lang + "/")
    box = page.locator("#map .map-error")
    expect(box).to_be_visible()
    expect(box).to_contain_text(t("map_error", lang))
    expect(box.locator("a")).to_have_attribute("href", re.compile(r"(kivet|stones)/$"))
    expect(page.locator("#map .leaflet-marker-icon")).to_have_count(0)
    # The failed request and the script's own message are the errors this test expects.
    assert page.errors and all("500" in e or "Could not load the stone list" in e for e in page.errors), page.errors
    page.errors.clear()
    # Try again once the list loads.
    page.unroute("**/api/v1/stones.json*")
    box.locator("button").click()
    expect(page.locator("#map .leaflet-marker-icon")).to_have_count(sum(1 for s in stones if s["point"]))
    expect(page.locator("#map .map-error")).to_have_count(0)


@pytest.mark.parametrize("lang", LANGS)
def test_front_page_has_one_main_heading(page, base_url, lang):
    page.goto(base_url + lang + "/")
    expect(page.locator("h1")).to_have_count(1)
    expect(page.locator("h1")).to_have_text(t("site_subtitle", lang))


@pytest.mark.parametrize("path", ["fi/", "en/", "fi/kivi/hyrynsalmi1/", "en/about/"])
def test_share_tags_and_image(page, base_url, path):
    page.goto(base_url + path)
    lang = path[:2]
    og = lambda prop: page.locator(f'meta[property="og:{prop}"]').get_attribute("content")
    assert og("title") == page.title()
    assert og("description")
    canonical = page.locator('link[rel="canonical"]').get_attribute("href")
    assert og("url") == canonical and canonical.endswith(path)
    assert og("locale") == ("fi_FI" if lang == "fi" else "en_GB")
    image = og("image")
    assert image.endswith(f"static/share-{lang}.png")
    # The tag holds the public address; the file itself is checked on the local copy.
    r = page.request.get(base_url + f"static/share-{lang}.png")
    assert r.ok and r.headers["content-type"] == "image/png"
    assert page.locator('meta[name="twitter:card"]').get_attribute("content") == "summary_large_image"


def test_place_text_is_withheld_only_for_hidden_stones(stones):
    """A hidden stone's location claims say they are not published; a stone with a public point
    never shows that text."""
    shown = {lang: [] for lang in LANGS}
    for s in stones:
        for lang in LANGS:
            html = unescape((SITE / s["pages"][lang] / "index.html").read_text(encoding="utf-8"))
            if t("claim_withheld", lang) in html:
                shown[lang].append(s["id"])
                assert s["point_hidden"] or s["location_uncertain"], \
                    f"{s['id']}: place text withheld although the stone's point is public"
    assert shown["fi"] and shown["fi"] == shown["en"], shown
