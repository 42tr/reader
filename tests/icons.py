"""Verify the embedded site icons and the rendered navigation glyphs."""

from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image
from playwright.sync_api import sync_playwright

from fixture import service

icons = {
    "/favicon.ico": "image/x-icon",
    "/favicon.svg": "image/svg+xml",
    "/apple-touch-icon.png": "image/png",
}


def check_files(client, url):
    for path, mime in icons.items():
        response = client.get(url + path)
        assert response.status_code == 200
        assert response.headers["Content-Type"] == mime
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Cache-Control"] == "public, max-age=86400"
        assert response.content == (Path("web") / path[1:]).read_bytes()
        if path.endswith(".ico"):
            ico = Image.open(BytesIO(response.content))
            assert ico.ico.sizes() >= {(16, 16), (32, 32), (48, 48)}
            for n in (16, 32, 48):
                bitmap = ico.ico.getimage((n, n))
                assert bitmap.size == (n, n)
                assert bitmap.getpixel((n // 4, n // 2)) == (255, 255, 255, 255)
        elif path.endswith(".png"):
            png = Image.open(BytesIO(response.content))
            assert png.size == (180, 180) and png.mode == "RGB"
            png.load()
    assert client.get(url + "/web/favicon.svg").status_code == 404


def check_glyphs(page, screen, count):
    buttons = page.locator(f"#screen-{screen}.active header .icon-btn")
    buttons.first.wait_for()
    assert buttons.count() == count
    for button in buttons.all():
        assert button.get_attribute("aria-label")
        svg = button.locator("svg")
        assert svg.is_visible()
        # Check actual pixels in the glyph box, not just an empty SVG element.
        lo, hi = Image.open(BytesIO(svg.screenshot())).convert("L").getextrema()
        assert hi - lo > 80, (screen, button.get_attribute("aria-label"))


def check_browser(browser, url, password, width, height):
    page = browser.new_page(viewport={"width": width, "height": height}, has_touch=True)
    page.set_default_timeout(5000)
    page.goto(url)
    page.wait_for_selector(".brand-mark")
    assert page.evaluate("""async () => {
        const mark = document.querySelector('.brand-mark');
        await mark.decode();
        const rect = mark.getBoundingClientRect();
        return mark.src === document.querySelector('link[type="image/svg+xml"]').href &&
            mark.alt === '' && mark.naturalWidth && rect.width === 42 && rect.height === 42 &&
            !document.querySelector('.login-brand').innerText.startsWith('书');
    }""")
    links = page.evaluate("""async () => Promise.all(
        [...document.querySelectorAll('link[rel=icon], link[rel=apple-touch-icon]')]
        .map(async link => {
            const img = new Image();
            img.src = link.href;
            await img.decode();
            return [link.rel, link.href, img.naturalWidth, img.naturalHeight];
        })
    )""")
    assert len(links) == 3
    assert {urlsplit(href).path for _, href, _, _ in links} == set(icons)
    for rel, href, w, h in links:
        assert href.startswith(url + "/") and urlsplit(href).query
        assert w == h and w >= 16
        assert rel == ("apple-touch-icon" if href.startswith(url + "/apple") else "icon")
    page.fill("#u-pass", password)
    page.tap("#btnLogin")
    check_glyphs(page, "library", 2)
    page.tap("#btnToggleSearch")
    page.wait_for_selector(".search-input")
    page.tap("#btnToggleSearch")
    page.tap(".work-title")
    check_glyphs(page, "detail", 2)
    page.tap("#segNovel")
    page.tap("#chapterList button:first-child")
    page.wait_for_selector("#novelText p")
    check_glyphs(page, "novel", 3)
    page.tap("#btnNovelToManga")
    page.wait_for_selector(".reading img")
    check_glyphs(page, "manga", 2)
    page.tap("#btnMangaToc")
    page.wait_for_selector("#drawerList .current")
    page.tap("#btnCloseDrawer")
    assert page.is_visible("#screen-manga footer") == (width >= 720)
    if width < 720:
        page.tap("#screen-manga [data-back]")
        page.tap("#segNovel")
        page.tap("#detailResumeBtn")
    else:
        page.tap("#btnMangaToNovel")
    page.wait_for_selector("#novelText p")
    page.tap("#screen-novel [data-back]")
    page.wait_for_selector("#screen-detail.active")
    print(browser.browser_type.name, width, height, "PASS", [(w, h) for _, _, w, h in links])
    page.context.close()


with service() as (url, password, _, _), sync_playwright() as play:
    with requests.Session() as client:
        check_files(client, url)
        for path in ("/api/works", "/api/version"):
            response = client.get(url + path)
            assert response.status_code == 401
            assert response.headers["Cache-Control"] == "private, no-store"
        assert client.post(url + "/api/login", json={"password": password}).ok
        check_files(client, url)
    for engine in (play.webkit, play.chromium):
        browser = engine.launch(**({} if engine == play.webkit else {"channel": "chrome"}))
        try:
            for size in ((390, 844), (1280, 800)):
                check_browser(browser, url, password, *size)
        finally:
            browser.close()
