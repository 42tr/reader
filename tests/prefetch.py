"""Delayed loopback responses, real server counts, no browser interception."""

from fixture import picture, service
from image_cache import counter
from playwright.sync_api import sync_playwright


def check(browser, width, height):
    with (
        service(READER_SCAN_SECONDS="0") as (origin, password, work, _),
        counter(origin, delay=0.035) as (url, events, gate),
    ):
        for i, count in enumerate([12, 12, 90], 1):
            folder = work / f"manga/第{i}话"
            folder.mkdir(exist_ok=True)
            for j in range(1, count + 1):
                picture(folder / f"{j}.jpg", j % 12)

        def start(memory_only=False):
            p = browser.new_page(viewport=dict(width=width, height=height))
            p.set_default_timeout(6000)
            if memory_only:
                p.add_init_script(
                    "Object.defineProperty(window,'indexedDB',{value:undefined})"
                )
            assert p.request.post(url + "/api/login", data={"password": password}).ok
            if not memory_only:
                assert p.request.post(url + "/api/rescan").ok
            p.goto(url)
            return p

        def paths():
            return [e[0] for e in events]

        def wait(count):
            for _ in range(200):
                if len(events) >= count:
                    return
                p.wait_for_timeout(40)
            raise AssertionError(paths())

        def settled(expected):
            wait(len(expected))
            p.wait_for_timeout(300)
            assert paths() == expected, paths()
            assert all(status == 200 and size > 0 for _, status, size in events)
            assert p.locator("#mangaPageFrame img").count() <= 4

        def position(i, j):
            p.wait_for_function(
                """c=>{const n=document.querySelector('#mangaStage .reading');
                return n?.loaded && String(n.coord)===String(c)}""",
                arg=[i, j],
            )
            pos = p.request.get(url + "/api/works").json()["works"][0]["positions"][
                "manga"
            ]
            assert (pos["index"], pos["page"]) == (i, j), pos

        def advance():
            p.wait_for_selector(".reading + .leaf:not(.waiting) img")
            p.eval_on_selector(
                "#mangaStage",
                "e=>e.scrollTop=e.querySelector('.reading+.leaf').offsetTop",
            )
            p.wait_for_timeout(70)

        def pages(i, count):
            return [f"{i}/{j}" for j in range(count)]

        p = start()
        p.click(".work-title")
        p.click("#segManga")
        gate.clear()
        p.click("#chapterList button:first-child")
        wait(1)
        p.wait_for_timeout(180)
        assert paths() == ["0/0"]
        gate.set()
        settled(pages(0, 12) + pages(1, 3))
        position(0, 0)
        assert p.locator("#mangaPageFrame img").count() == 3
        print(
            browser.browser_type.name,
            width,
            "idle 12+3, bytes",
            sum(e[2] for e in events),
        )
        for _ in range(16):
            advance()
        expected = pages(0, 12) + pages(1, 12) + pages(2, 3)
        settled(expected)
        position(1, 4)
        p.reload()
        position(1, 4)
        settled(expected)
        print(
            "PASS crossed and refreshed, 27 unique responses, bytes",
            sum(e[2] for e in events),
        )

        # Hold a distant request and jump without waiting for it.
        p.click("#btnMangaToc")
        p.click("#drawerList button:last-child")
        wait(29)
        gate.clear()
        p.wait_for_timeout(180)
        before = len(events)
        p.click("#btnMangaToc")
        p.click("#drawerList button:first-child")
        position(0, 0)
        gate.set()
        p.wait_for_timeout(300)
        assert len(events) == before, paths()
        p.click("#btnMangaToc")
        p.click("#drawerList button:last-child")
        wait(before + 2)
        p.click("#screen-manga [data-back]")
        before = len(events)
        p.wait_for_timeout(300)
        assert len(events) == before
        p.click("#detailResumeBtn")
        position(2, 0)
        for _ in range(200):
            if "2/64" in paths():
                break
            p.wait_for_timeout(40)
        p.wait_for_timeout(300)
        assert (
            paths()[-1] == "2/64" and p.locator("#mangaPageFrame img").count() == 3
        ), paths()

        # Simulate background visibility at the boundary of a moving window.
        def hidden(value):
            p.evaluate(
                """v=>{
                Object.defineProperty(document,'hidden',{value:v,configurable:true});
                document.dispatchEvent(new Event('visibilitychange'));
            }""",
                value,
            )

        before = len(events)
        hidden(True)
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(220)
        assert len(events) == before
        hidden(False)
        wait(before + 1)
        assert paths()[-1] == "2/65"
        position(2, 1)
        p.context.close()
        events.clear()
        p = start(memory_only=True)
        p.click(".quick-resume")
        settled(pages(2, 10)[1:])
        position(2, 1)
        missing = work / "manga/第3话/11.jpg"
        moved = missing.rename(work / "hold.jpg")
        advance()
        wait(10)
        assert events[-1][:2] == ("2/10", 404), events
        moved.rename(missing)
        advance()
        wait(11)
        assert paths()[-1] == "2/11"
        for _ in range(7):
            p.keyboard.press("ArrowRight")
        p.wait_for_selector(".reading.failed button")
        assert paths().count("2/10") == 1
        p.click(".reading.failed button")
        p.wait_for_selector(".reading img")
        assert [status for key, status, _ in events if key == "2/10"] == [404, 200]
        print(
            "PASS jump, exit, long chapter limit, visibility, memory-only resume and retry"
        )
        p.context.close()


with sync_playwright() as pw:
    for engine in (pw.webkit, pw.chromium):
        b = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
        try:
            for width, height in [(390, 844), (1280, 800)]:
                check(b, width, height)
        finally:
            b.close()
