"""Delayed loopback responses, real server counts, no browser interception."""

from fixture import picture, service
from image_cache import counter
from playwright.sync_api import sync_playwright


def check(browser, width, height):
    with (
        service(READER_SCAN_SECONDS="0") as (origin, password, work, _),
        counter(origin, delay=0.035) as (url, events, gate),
    ):
        for i, count in enumerate([12, 12, 12, 90, 1, 1, 1], 1):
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
        settled(pages(0, 12) + pages(1, 12))
        position(0, 0)
        assert p.locator("#mangaPageFrame img").count() == 3
        print(
            browser.browser_type.name,
            width,
            "idle 12+12, bytes",
            sum(e[2] for e in events),
        )
        for _ in range(16):
            advance()
        expected = pages(0, 12) + pages(1, 12) + pages(2, 12)
        settled(expected)
        position(1, 4)
        p.reload()
        position(1, 4)
        settled(expected)
        print(
            "PASS crossed and refreshed, 36 unique responses, bytes",
            sum(e[2] for e in events),
        )

        # Hold a distant request and jump without waiting for it.
        p.click("#btnMangaToc")
        p.click("#drawerList button:nth-child(4)")
        wait(38)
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
        p.click("#drawerList button:nth-child(4)")
        wait(before + 2)
        p.click("#screen-manga [data-back]")
        before = len(events)
        p.wait_for_timeout(300)
        assert len(events) == before
        p.click("#detailResumeBtn")
        position(3, 0)
        for _ in range(250):
            if "4/0" in paths():
                break
            p.wait_for_timeout(40)
        p.wait_for_timeout(300)
        assert paths()[-1] == "4/0" and set(pages(3, 90)) <= set(paths())
        assert p.locator("#mangaPageFrame img").count() == 3
        p.click("#btnMangaToc")
        p.click("#drawerList button:nth-child(5)")
        wait(len(events) + int("5/0" not in paths()))
        p.wait_for_timeout(300)
        assert paths()[-1] == "5/0" and "6/0" not in paths()
        position(4, 0)

        # A single-page episode cannot decode through to the third episode.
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
        assert paths()[-1] == "6/0"
        position(5, 0)
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(200)
        position(6, 0)
        assert len(events) == before + 1
        p.click("#btnMangaToc")
        p.click("#drawerList button:nth-child(4)")
        p.wait_for_selector(".reading img")
        advance()
        position(3, 1)
        assert len(events) == before + 1
        p.context.close()
        events.clear()
        p = start(memory_only=True)
        p.click(".quick-resume")
        settled(pages(3, 10)[1:])
        position(3, 1)
        missing = work / "manga/第4话/11.jpg"
        moved = missing.rename(work / "hold.jpg")
        advance()
        wait(10)
        assert events[-1][:2] == ("3/10", 404), events
        moved.rename(missing)
        advance()
        wait(11)
        assert paths()[-1] == "3/11"
        for _ in range(7):
            p.keyboard.press("ArrowRight")
        p.wait_for_selector(".reading.failed button")
        assert paths().count("3/10") == 1
        p.click(".reading.failed button")
        p.wait_for_selector(".reading img")
        assert [status for key, status, _ in events if key == "3/10"] == [404, 200]
        print(
            "PASS jump, exit, long chapter limit, visibility, memory-only resume and retry"
        )
        position(3, 10)
        p.click("#screen-manga [data-back]")
        p.wait_for_timeout(200)
        p.context.close()
        events.clear()
        p = start()
        p.click(".quick-resume")
        settled(pages(3, 90)[10:] + ["4/0"])
        position(3, 10)
        p.context.close()


def large_pair(browser):
    # Pad real JPEGs after EOI to exercise byte limits without huge pixel buffers.
    with (
        service(READER_SCAN_SECONDS="0") as (origin, password, work, _),
        counter(origin) as (url, events, _gate),
    ):
        expected = []
        for i, count in enumerate([12, 135, 1]):
            folder = work / f"manga/第{i + 1}话"
            folder.mkdir(exist_ok=True)
            for j in range(count):
                path = folder / f"{j + 1}.jpg"
                picture(path, j % 12)
                if i == 1 and j < 11:
                    with path.open("ab") as f:
                        f.truncate(9 * 1024 * 1024)
                expected.append((f"{i}/{j}", 200, path.stat().st_size))
        p = browser.new_page(viewport=dict(width=390, height=844))
        assert p.request.post(url + "/api/login", data={"password": password}).ok
        assert p.request.post(url + "/api/rescan").ok
        p.goto(url)
        p.click(".work-title")
        p.click("#segManga")
        p.click("#chapterList button:first-child")

        def complete(count):
            for _ in range(450):
                if len(events) >= count and p.evaluate(
                    """async n=>{
                const db=await new Promise(ok=>indexedDB.open('jy-images').onsuccess=e=>ok(e.target.result));
                const rows=await new Promise(ok=>db.transaction('images').objectStore('images').count().onsuccess=e=>ok(e.target.result));
                db.close();
                return rows===n;
            }""",
                    count,
                ):
                    break
                p.wait_for_timeout(100)
            else:
                raise AssertionError((len(events), events[-3:]))
            p.wait_for_timeout(300)
            assert events == expected[:count], (len(events), events[-4:])
            assert p.locator("#mangaPageFrame img").count() <= 4

        complete(147)
        p.reload()
        p.wait_for_selector(".reading img")
        complete(147)
        p.click("#btnMangaToc")
        p.click("#drawerList button:nth-child(2)")
        p.wait_for_selector(".reading:not(.waiting) img")
        complete(148)
        for j in range(1, 135):
            p.keyboard.press("ArrowRight")
            p.wait_for_function(
                "j=>{const n=document.querySelector('.reading');return n.loaded&&n.coord[1]===j}",
                arg=j,
            )
        p.reload()
        p.wait_for_selector(".reading:not(.waiting) img")
        p.click("#btnMangaToc")
        p.click("#drawerList button:first-child")
        p.wait_for_selector(".reading:not(.waiting) img")
        complete(148)
        print(
            browser.browser_type.name,
            "PASS 12+135 bytes",
            sum(e[2] for e in events[:147]),
            "11 large pages, full read, reload and return",
        )
        p.context.close()


with sync_playwright() as pw:
    for engine in (pw.webkit, pw.chromium):
        b = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
        try:
            large_pair(b)
            for width, height in [(390, 844), (1280, 800)]:
                check(b, width, height)
        finally:
            b.close()
