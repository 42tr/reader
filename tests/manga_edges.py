"""Check the actual pixels under the phone safe area and the reader drawer."""
import os
from io import BytesIO
from pathlib import Path

from fixture import service
from PIL import Image
from playwright.sync_api import sync_playwright


def check(browser, url, password, desktop):
    name = browser.browser_type.name
    p = browser.new_page(
        is_mobile=not desktop,
        has_touch=not desktop,
        viewport=dict(width=1280, height=800) if desktop else dict(width=390, height=844),
    )
    p.set_default_timeout(5000)
    assert p.request.post(url + "/api/login", data={"password": password}).ok
    assert p.request.post(url + "/api/rescan").ok
    # Replace only the env() values. Keep the production cascade and viewport sizing.
    html = Path("web/index.html").read_text()
    html = html.replace("env(safe-area-inset-top)", "47px")
    html = html.replace("env(safe-area-inset-bottom)", "34px")
    p.route(url + "/", lambda r: r.fulfill(content_type="text/html", body=html))
    p.goto(url)
    p.click(".work-title")
    p.click("#segManga")
    p.click("#chapterList button:first-child")
    p.wait_for_selector(".reading:not(.waiting) img")

    def shot(label):
        p.wait_for_timeout(230)
        img = Image.open(BytesIO(p.screenshot())).convert("RGB")
        if os.getenv("EDGE_SHOTS"):
            img.save(Path(os.environ["EDGE_SHOTS"]) / f"{name}-{label}.png")
        return img

    def bottom(label):
        img = shot(label)
        w, h = img.size
        point = p.evaluate("""()=>[mangaStage.getBoundingClientRect().bottom,
            document.elementFromPoint(innerWidth/2,innerHeight-1).tagName,
            scrollY,appFrame.scrollTop]""")
        pixel = img.getpixel((w // 2, h - 1))
        print(name, label, point, pixel, flush=True)
        assert abs(point[0] - h) < 0.1
        assert point[1:] == ["IMG", 0, 0] and pixel == (24, 134, 176)

    if desktop:
        assert p.is_visible("#screen-manga footer")
        assert abs(p.eval_on_selector("#screen-manga footer", "e=>e.getBoundingClientRect().bottom") - 766) < 0.1
    else:
        bottom("reader")
    p.click("#btnMangaToc")
    img = shot("desktop-drawer" if desktop else "drawer")
    print(name, p.locator("#btnCloseDrawer").bounding_box(), flush=True)
    close_y = p.locator("#btnCloseDrawer").bounding_box()["y"]
    assert close_y < 47 if desktop else close_y >= 47
    x = int(p.locator("#tocDrawer").bounding_box()["x"])
    assert img.getpixel((x - 2, 200)) == img.getpixel((10, 200))
    p.click("#btnCloseDrawer")
    if not desktop:
        for w, h in [(320, 568), (568, 320), (844, 390), (390, 760), (390, 844)]:
            p.set_viewport_size(dict(width=w, height=h))
            p.evaluate("mangaStage.scrollBy(0,20)")
            bottom(f"{w}x{h}")
            p.touchscreen.tap(150, 200)
            bottom(f"{w}x{h}-hidden")
            p.touchscreen.tap(150, 200)
        p.set_viewport_size(dict(width=844, height=390))
        p.tap("#btnMangaToc")
        p.click("#drawerList button:last-child")
        p.wait_for_selector(".reading+.leaf:not(.waiting)")
        p.evaluate("mangaStage.scrollTop=mangaStage.scrollHeight")
        bottom("end")
        p.touchscreen.tap(150, 200)
        bottom("end-hidden")
        p.set_viewport_size(dict(width=390, height=844))
        p.wait_for_timeout(250)
        p.evaluate("mangaStage.scrollTop=mangaStage.scrollHeight")
        bottom("short-end")
        assert p.evaluate("""()=>{const n=mangaPageFrame.lastElementChild;
            return n.classList.contains("reading") && n.querySelector("img").height===600 &&
                Math.abs(n.previousElementSibling.getBoundingClientRect().bottom-
                    n.getBoundingClientRect().top)<1}""")
        p.reload()
        p.wait_for_selector(".reading[data-book-end]:not(.waiting) img")
        bottom("resumed")
        p.tap("#screen-manga [data-back]")
        p.tap("#segNovel")
        p.tap("#chapterList button:first-child")
        p.wait_for_selector("#novelText p")
        assert p.evaluate("getComputedStyle(appFrame).paddingBottom") == "34px"
        p.tap("#btnNovelToc")
        assert p.locator("#btnCloseDrawer").bounding_box()["y"] >= 47
        p.touchscreen.tap(20, 200)
        assert p.is_hidden("#drawerBackdrop")
    p.context.close()


with service(READER_SCAN_SECONDS="0") as (url, password, work, _), sync_playwright() as pw:
    for i in range(1, 21):
        folder = work / f"manga/第{i}话"
        folder.mkdir(exist_ok=True)
        for f in folder.glob("*.jpg"):
            f.unlink()
        for j in (1, 2):
            height = 600 if (i, j) == (20, 2) else 1520
            Image.new("RGB", (390, height), (24, 134, 176)).save(folder / f"{j}.png")
    for engine in (pw.webkit, pw.chromium):
        browser = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
        try:
            for desktop in (False, True):
                check(browser, url, password, desktop)
        finally:
            browser.close()
