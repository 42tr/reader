"""Hold real HTTP responses while moving across the active reading window."""

import requests
from fixture import service
from PIL import Image
from playwright.sync_api import sync_playwright


def check(engine, scenario):
    with service(READER_SCAN_SECONDS="0") as (url, password, work, _):
        manga = scenario.startswith("image")
        (work / "novel/novel.txt").write_text(
            "第一章 新章\n" + "这是较长的第二段正文。\n" * 120 + "第二章 结尾\n完"
        )
        for n in (1, 2):
            Image.new("RGB", (320, 1250), "blue").save(work / f"manga/第1话/{n}.jpg")
        api = requests.Session()
        assert api.post(url + "/api/login", json={"password": password}).ok
        assert api.post(url + "/api/rescan").ok
        p = engine.new_page(viewport={"width": 320, "height": 568}, has_touch=True)
        p.set_default_timeout(5000)
        held, writes, errors = [], [], []
        mode = "manga" if manga else "novel"
        box = "#mangaStage" if manga else "#novelBody"
        field = "page" if manga else "index"
        p.on(
            "request",
            lambda r: (
                writes.append(r.post_data_json[field])
                if r.method == "PUT" and r.post_data_json["mode"] == mode
                else None
            ),
        )
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.route("**/manga/0/1?*" if manga else "**/novel/1?*", lambda r: held.append(r))

        def pos():
            return api.get(url + "/api/works").json()["works"][0]["positions"][mode]

        def top():
            return p.eval_on_selector(box, "e=>e.scrollTop")

        def scroll(expression):
            p.eval_on_selector(box, "e=>e.scrollTop=" + expression)
            p.wait_for_timeout(100)

        def active():
            return p.eval_on_selector(box, "e=>e.querySelector('.reading').coord")

        p.goto(url)
        p.fill("#u-pass", password)
        p.click("#btnLogin")
        p.click(".work-title")
        p.click("#chapterList button:first-child")
        p.wait_for_selector("#novelText p")
        if manga:
            p.click("#btnNovelToManga")
            p.wait_for_selector("#mangaStage .reading:not(.waiting)")
        p.wait_for_timeout(300)
        assert len(held) == 1
        target = "e.querySelector('.reading+.leaf').offsetTop"
        scroll(target)
        assert active() == ([0, 1] if manga else [1, 0])
        if "retry" in scenario:
            held.pop().abort()
            p.click(".reading.failed button")
            p.wait_for_timeout(150)
            assert len(held) == 1
        rollback = "stay" not in scenario
        if rollback:
            scroll("400")
            scroll(target)
            scroll("400")
        else:
            scroll("e.scrollTop+85")
        before = top()
        held.pop().continue_()
        p.wait_for_selector(box + " .leaf:nth-child(2):not(.waiting):not(.failed)")
        p.wait_for_timeout(400)
        after = top()
        saved = pos()
        print(
            engine.browser_type.name,
            scenario,
            before,
            after,
            active(),
            saved[field],
            round(saved["ratio"], 4),
            "writes",
            writes,
        )
        assert abs(after - before) < 2 and not errors, errors
        assert saved[field] == int(not rollback)
        if not rollback and not manga:
            height = p.eval_on_selector("#novelText", "e=>e.parentElement.offsetHeight")
            assert abs(saved["ratio"] * height - 85) < 2
        if rollback:
            assert active() == [0, 0] and before == 400 and 1 not in writes
            if not manga:
                height = p.eval_on_selector(
                    "#novelText", "e=>e.parentElement.offsetHeight"
                )
                assert abs(saved["ratio"] * height - 400) < 2
            if manga:
                p.keyboard.press("ArrowRight")
            else:
                p.click("#btnNextNovel")
            p.wait_for_timeout(300)
            assert pos()[field] == 1
        p.unroute_all()
        p.reload()
        p.wait_for_selector(box + " .reading:not(.waiting)")
        assert active() == ([0, 1] if manga else [1, 0])
        scroll("0")
        p.wait_for_selector(box + " .reading:not(.waiting)")
        p.wait_for_timeout(280)
        assert active() == [0, 0] and pos()[field] == 0
        p.context.close()


with sync_playwright() as pp:
    for kind in [pp.webkit, pp.chromium]:
        b = kind.launch(**({} if kind == pp.webkit else {"channel": "chrome"}))
        try:
            for case in [
                "rollback",
                "stay",
                "retry",
                "image rollback",
                "image stay",
                "image retry",
            ]:
                check(b, case)
        finally:
            b.close()
