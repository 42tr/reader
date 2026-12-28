"""Keep small drags local and preserve the reader anchor on height changes."""

from fixture import service
from PIL import Image
from playwright.sync_api import sync_playwright


def check(browser):
    with service(READER_SCAN_SECONDS="0") as (url, password, work, _):
        novel = work / "novel"
        for f in novel.glob("*.txt"):
            f.unlink()
        for i, lines in enumerate([1, 16, 100, 100]):
            (novel / f"{i}.txt").write_text("这是一行正文\n" * lines)
        manga = work / "manga"
        (manga / "第1话/2.jpg").unlink()
        for path in ["第1话/1.jpg", "第2话/1.jpg", "第2话/2.jpg"]:
            Image.new("RGB", (1200, 200), "red").save(manga / path)
        Image.new("RGB", (320, 1800), "blue").save(manga / "第2话/3.jpg")

        p = browser.new_page(is_mobile=True, has_touch=True, viewport=dict(width=390, height=844))
        p.set_default_timeout(6000)
        assert p.request.post(url + "/api/login", data={"password": password}).ok
        assert p.request.post(url + "/api/rescan").ok
        p.goto(url)
        p.tap(".work-title")
        chrome = browser.browser_type.name == "chromium"
        cdp = p.context.new_cdp_session(p) if chrome else None

        def drag(delta, delay=65):
            if chrome:
                for i in range(7):
                    kind = "touchStart" if not i else "touchEnd" if i == 6 else "touchMove"
                    points = [dict(x=190, y=550-i*delta/5)] if i < 6 else []
                    cdp.send("Input.dispatchTouchEvent", dict(type=kind, touchPoints=points))
                    p.wait_for_timeout(delay)
            else:
                p.eval_on_selector(box, "(e,d)=>e.scrollTop+=d", delta)
            p.wait_for_timeout(600)

        def offset():
            return p.eval_on_selector(box, "e=>e.scrollTop-e.querySelector('.reading').offsetTop")

        def scroll(expr):
            p.eval_on_selector(box, "e=>e.scrollTop=" + expr)
            p.wait_for_timeout(350)

        def verify(i, j=0):
            p.wait_for_selector(".reading:not(.waiting)")
            assert p.eval_on_selector(".reading", "e=>e.coord") == [i, j]
            pos = p.request.get(url + "/api/works").json()["works"][0]["positions"][mode]
            assert (pos["index"], pos["page"]) == (i, j), pos
            assert p.is_visible(f"#screen-{mode} header")

        def resize():
            start = offset()
            for h in (760, 925, 844):
                p.set_viewport_size(dict(width=390, height=h))
                p.wait_for_timeout(220)
                assert abs(offset()-start) <= 2, (start, offset(), h)

        for mode, box in [("novel", "#novelBody"), ("manga", "#mangaStage")]:
            p.tap("#seg" + mode.title())
            p.tap("#chapterList button:first-child")
            p.wait_for_selector(".reading+.leaf:not(.waiting)")
            assert p.eval_on_selector(".reading", "e=>e.offsetHeight") == 320
            for delta in (20, 80, 100):
                scroll("0")
                drag(delta, 20 if delta == 100 else 65)
                verify(0)
                print(browser.browser_type.name, mode, delta, "offset", offset())
            p.tap("#btn" + mode.title() + "Toc")
            assert p.is_visible("#drawerList .current:first-child")
            assert p.is_visible("#drawerList .unread:nth-child(2)")
            p.tap("#btnCloseDrawer")
            scroll("e.querySelector('.reading+.leaf').offsetTop")
            verify(1)
            if mode == "novel":
                drag(80)
                verify(1)
                scroll("e.querySelector('.reading+.leaf').offsetTop+1250")
                verify(2)
                resize()
                saved = offset()
                p.reload()
                p.wait_for_selector("#novelText p")
                p.wait_for_timeout(350)
                assert abs(offset()-saved) <= 2
                drag(80)
                verify(2)
                assert saved < offset() < saved+120
                resize()
            else:
                p.wait_for_selector(".reading+.leaf:not(.waiting)")
                assert p.eval_on_selector(".reading", "e=>e.nextElementSibling.offsetTop-e.offsetTop") == 65
                scroll("e.querySelector('.reading+.leaf+.leaf').offsetTop+35")
                verify(1, 2)
                p.reload()
                p.wait_for_selector(".reading:not(.waiting) img")
                scroll("e.querySelector('.reading').offsetTop+35")
                resize()
                drag(80)
                verify(1, 2)
                assert 35 < offset() < 155
            p.tap(f"#screen-{mode} [data-back]")
        p.context.close()


with sync_playwright() as pw:
    for engine in (pw.chromium, pw.webkit):
        browser = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
        try:
            check(browser)
        finally:
            browser.close()
