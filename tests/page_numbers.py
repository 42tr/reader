"""Hold individual manga requests to check waiting, retry and restoration."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from fixture import service
from playwright.sync_api import sync_playwright


def check(browser, width, height):
    with service() as (url, password, _, _):
        page = browser.new_page(viewport=dict(width=width, height=height), has_touch=True)
        page.set_default_timeout(5000)
        held = {}
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def hold(route):
            key = urlsplit(route.request.url).path.split("/manga/")[1]
            assert key not in held
            held[key] = route

        def pending(key):
            for _ in range(100):
                if key in held:
                    return held.pop(key)
                page.wait_for_timeout(40)
            raise AssertionError((key, held))

        def shot(name):
            if width == 390 and os.getenv("PAGE_SHOTS"):
                path = Path(os.environ["PAGE_SHOTS"]) / f"{browser.browser_type.name}-{name}.png"
                page.screenshot(path=path)

        def labels(expected):
            actual = page.locator(".page-placeholder").evaluate_all(
                "els=>els.map(e=>e.firstChild.textContent)"
            )
            assert actual == [f"第 {n} 页" for n in expected], actual

        def anchor():
            return page.eval_on_selector(
                "#mangaStage .reading", "e=>e.getBoundingClientRect().top"
            )

        def loaded(key):
            page.wait_for_function(
                """key=>{const n=document.querySelector('#mangaStage .reading');
                const img=n?.querySelector('img');
                return img?.naturalWidth && img.offsetWidth===innerWidth &&
                    new URL(img.dataset.source,location.href).pathname.endsWith('/manga/'+key) &&
                    !n.querySelector('.page-placeholder,button')}""", arg=key
            )

        def progress():
            page.wait_for_function("()=>!Object.keys(localStorage).some(k=>k.startsWith('jy.pending.'))")
            pos = page.request.get(url + "/api/works").json()["works"][0]["positions"]["manga"]
            return pos["index"], pos["page"]

        def advance():
            page.eval_on_selector(
                "#mangaStage", "e=>e.scrollTop=e.querySelector('.reading+.leaf').offsetTop"
            )
            page.wait_for_selector("#mangaStage .reading.waiting")

        # Force a cold reload for delayed restoration and exercise memory-only fallback.
        page.add_init_script("Object.defineProperty(window, 'indexedDB', {value: undefined})")
        page.route("**/manga/*/*?*", hold)
        page.goto(url)
        page.fill("#u-pass", password)
        page.click("#btnLogin")
        page.click(".work-title")
        page.click("#segManga")
        page.click("#chapterList button:first-child")
        first = pending("0/0")
        labels([1, 2, 1])
        assert not held
        assert page.eval_on_selector(".reading .page-placeholder", """e=>{
            const r=e.getBoundingClientRect(), s=getComputedStyle(e);
            return s.color==='rgb(170, 170, 170)' && s.pointerEvents==='none' &&
                r.top>=0 && r.bottom<=innerHeight+0.1 &&
                getComputedStyle(mangaStage).backgroundColor==='rgb(0, 0, 0)';
        }""")
        start = anchor()
        shot("waiting")
        for x in (15, width - 15):
            page.touchscreen.tap(x, height / 2)
            labels([1, 2, 1])
            assert progress() == (0, 0)
        page.wait_for_timeout(250)
        first.continue_()
        loaded("0/0")
        assert anchor() == start
        second = pending("0/1")
        labels([2, 1])
        shot("loaded")
        advance()
        labels([2, 1])
        top = anchor()
        second.abort()
        page.wait_for_selector(".reading.failed button")
        labels([2, 1])
        assert not page.locator(".failed img").count() and anchor() == top
        shot("failed")
        page.tap(".reading.failed button")
        retry = pending("0/1")
        labels([2, 1])
        assert anchor() == top and page.is_visible("#screen-manga header")
        retry.continue_()
        loaded("0/1")
        assert anchor() == top and progress() == (0, 1)
        next_episode = pending("1/0")
        labels([1])
        next_episode.continue_()
        page.wait_for_selector(".reading + .leaf:not(.waiting) img")
        labels([])
        page.reload()
        restored = pending("0/1")
        labels([1, 2, 1])
        assert page.inner_text(".reading .page-placeholder") == "第 2 页"
        restored.continue_()
        loaded("0/1")
        following = pending("1/0")
        assert progress() == (0, 1)
        advance()
        labels([1, 2])
        top = anchor()
        following.continue_()
        loaded("1/0")
        assert anchor() == top and progress() == (1, 0)
        pending("1/1").continue_()
        page.wait_for_selector(".reading + .leaf:not(.waiting) img")
        labels([])
        # Revisit without request interception so the browser can reuse images.
        page.unroute_all()
        page.tap("#btnMangaToc")
        page.tap("#drawerList button:first-child")
        loaded("0/0")
        page.wait_for_selector(".reading + .leaf:not(.waiting) img")
        assert not page.locator("#mangaPageFrame .leaf:not(.waiting) .page-placeholder").count()
        if width == 1280:
            # The third leaf lies outside the two-viewport prefetch window.
            labels([1])
        else:
            page.wait_for_selector("#mangaPageFrame .page-placeholder", state="detached")
        assert anchor() == start
        shot("complete")
        assert not errors, errors
        print(browser.browser_type.name, width, "PASS placeholder, retry, resume, next episode")
        page.context.close()


with sync_playwright() as play:
    for engine in (play.webkit, play.chromium):
        browser = engine.launch(**({} if engine == play.webkit else {"channel": "chrome"}))
        try:
            check(browser, 390, 844)
            check(browser, 1280, 800)
        finally:
            browser.close()
