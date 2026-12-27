"""Real WebKit and Chrome with a long synthetic library. No live data."""

import shutil
from urllib.parse import urlparse

import requests
from fixture import picture, service
from playwright.sync_api import sync_playwright


def run(browser, engine):
    p = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
    p.set_default_timeout(5000)
    errors = []
    net = []
    p.on("pageerror", lambda e: errors.append(str(e)))

    def record(req):
        path = urlparse(req.url).path
        if "/manga/" in path or "/novel/" in path:
            net.append(path.split("/works/")[1].split("/", 1)[1])

    p.on("request", record)

    def state():
        return p.request.get(url + "/api/works").json()["works"][0]

    def scroll(box, selector, delta=0):
        p.eval_on_selector(
            box,
            "(e,[s,d])=>e.scrollTop=e.querySelector(s).offsetTop+d",
            [selector, delta],
        )
        p.wait_for_timeout(320)

    def img(i, j):
        p.wait_for_function(
            "([i,j])=>{let n=document.querySelector('#mangaStage .reading img');return n?.naturalWidth>0&&new URL(n.src).pathname.endsWith('/'+i+'/'+j)}",
            arg=[i, j],
        )
        assert p.locator("#mangaPageFrame .leaf").count() <= 4

    p.goto(url)
    p.fill("#u-pass", pw)
    p.click("#btnLogin")
    p.click(".work-title")
    p.click("#chapterList button:first-child")
    p.wait_for_selector("#novelText p")
    p.wait_for_timeout(350)
    assert net == ["novel/0", "novel/1"], net
    assert len(state()["visited"]) == 1
    scroll("#novelBody", ".reading+.leaf", 80)
    assert p.inner_text("#novelChTitle") == "002"
    assert state()["positions"]["novel"]["index"] == 1 and net[-1] == "novel/2"
    scroll("#novelBody", ".reading+.leaf", 400)
    p.reload()
    p.wait_for_selector("#novelText p")
    assert p.inner_text("#novelChTitle") == "003"
    assert (
        abs(
            p.eval_on_selector(
                "#novelBody", "e=>e.scrollTop-e.querySelector('.reading').offsetTop"
            )
            - 400
        )
        < 5
    )
    scroll("#novelBody", ".leaf:first-child")
    assert p.inner_text("#novelChTitle") == "002"
    for _ in range(5):
        scroll("#novelBody", ".reading+.leaf")
    assert p.locator("#novelArticle .leaf").count() <= 3
    print(
        "PASS",
        engine,
        "novel 0,1 only on open, scroll + back, chapter 3 restored 400px, <=3 nodes",
    )
    net.clear()
    p.click("#btnNovelToManga")
    img(0, 0)
    p.wait_for_timeout(350)
    assert net == ["manga/0/0", "manga/0/1", "manga/0/2"], net
    assert state()["positions"]["manga"]["page"] == 0
    assert p.is_disabled("#btnMangaPrev")
    assert "右侧" in p.inner_text("#zoneNext")
    assert p.eval_on_selector(
        ".ltr-fill",
        "e=>Math.abs(e.getBoundingClientRect().left-e.parentNode.getBoundingClientRect().left)<1",
    )
    p.touchscreen.tap(340, 320)
    img(0, 1)
    p.touchscreen.tap(32, 320)
    img(0, 0)
    p.touchscreen.tap(195, 320)
    assert p.locator(".hud-hidden").count() == 1
    p.touchscreen.tap(195, 320)
    assert p.locator(".hud-hidden").count() == 0
    for n in range(1, 8):
        scroll("#mangaStage", ".reading+.leaf")
        img(0, n)
    assert "manga/1/0" in net and "manga/1/1" not in net, net
    assert state()["positions"]["manga"]["index"] == 0
    scroll("#mangaStage", ".reading+.leaf")
    img(1, 0)
    assert state()["positions"]["manga"]["index"] == 1
    p.keyboard.press("ArrowLeft")
    img(0, 7)
    p.keyboard.press("ArrowRight")
    img(1, 0)
    p.click("#btnMangaPrev")
    img(0, 7)
    p.click("#btnMangaNext")
    img(1, 0)
    p.reload()
    img(1, 0)
    p.set_viewport_size({"width": 844, "height": 390})
    p.wait_for_timeout(300)
    img(1, 0)
    assert (
        abs(
            p.eval_on_selector(
                "#mangaStage", "e=>e.scrollTop-e.querySelector('.reading').offsetTop"
            )
        )
        < 2
    )
    if engine == "chromium":
        cdp = p.context.new_cdp_session(p)
        for kind, y in [
            ("touchStart", 260),
            ("touchMove", 225),
            ("touchMove", 170),
            ("touchMove", 132),
            ("touchMove", 130),
            ("touchEnd", 0),
        ]:
            cdp.send(
                "Input.dispatchTouchEvent",
                {"type": kind, "touchPoints": [{"x": 755, "y": y}] if y else []},
            )
            p.wait_for_timeout(90)
        assert p.eval_on_selector(
            "#mangaStage", "e=>e.scrollTop-e.querySelector('.reading').offsetTop>30"
        )
        img(1, 0)
        print("PASS Chrome real touch drag scrolls without page turn")
    p.eval_on_selector("#mangaStage", "e=>e.scrollTop+=310")
    p.wait_for_timeout(250)
    assert p.evaluate("document.elementFromPoint(750,180).id") == "zoneNext"
    p.touchscreen.tap(750, 180)
    img(1, 1)
    assert (
        abs(
            p.eval_on_selector(
                "#mangaStage", "e=>e.scrollTop-e.querySelector('.reading').offsetTop"
            )
        )
        < 2
    )
    p.click("#btnMangaSettings")
    p.click("[data-fit=screen]")
    p.click("#btnMangaSettings")
    p.reload()
    img(1, 1)
    assert p.eval_on_selector(
        "#mangaStage",
        "e=>e.classList.contains('fit-screen')&&e.scrollHeight===e.clientHeight",
    )
    p.keyboard.press("ArrowRight")
    img(1, 2)
    p.touchscreen.tap(22, 155)
    img(1, 1)
    p.click("#btnMangaSettings")
    p.click("[data-fit=width]")
    p.click("#btnMangaSettings")
    print(
        "PASS",
        engine,
        "manga open 0,1,2 only, next episode prefetched, scrolling, both directions, sticky taps, rotation and remembered screen fit",
    )
    p.route("**/manga/1/4*", lambda r: r.abort(), times=1)
    p.keyboard.press("ArrowRight")
    img(1, 2)
    p.keyboard.press("ArrowRight")
    img(1, 3)
    p.keyboard.press("ArrowRight")
    p.click(".reading.failed button")
    img(1, 4)
    p.click("#btnMangaToNovel")
    p.wait_for_selector("#novelText p")
    p.route("**/novel/8*", lambda r: r.abort(), times=1)
    p.click("#btnNovelToc")
    p.click("#drawerList button:nth-child(9)")
    p.click(".reading.failed button")
    p.wait_for_selector("#novelText p")
    assert p.inner_text("#novelChTitle") == "009"
    # Hold a prefetched response across navigation, then release the old request.
    p.evaluate("""()=>{
        const original=window.fetch;
        window.fetch=(path,opts)=>{
            if(!path.includes('/novel/12?'))return original(path,opts);
            return new Promise(resolve=>{window.releaseOld=()=>resolve(new Response('obsolete', {headers:{'Content-Type':'text/plain'}}))})
        }
    }""")
    p.click("#btnNovelToc")
    p.click("#drawerList button:nth-child(12)")
    p.wait_for_function("()=>!!window.releaseOld")
    p.click("#btnNovelToManga")
    img(1, 4)
    p.evaluate("()=>window.releaseOld()")
    p.wait_for_timeout(180)
    assert not p.locator(
        "#novelArticle .leaf"
    ).count() and "obsolete" not in p.inner_text("body")
    assert not errors, errors
    print(
        "PASS",
        engine,
        "failed image and text request retry, stale slow prefetch isolated",
    )
    p.context.close()


with service(READER_SCAN_SECONDS="0") as (url, pw, w, db):
    shutil.rmtree(w / "novel")
    shutil.rmtree(w / "manga")
    (w / "novel").mkdir()
    for i in range(1, 41):
        (w / f"novel/{i:03}.txt").write_text(f"第{i}章试读内容。\n" * 120)
    for i in range(1, 11):
        m = w / f"manga/第{i}话"
        m.mkdir(parents=True)
        for j in range(1, 9):
            picture(m / f"{j}.jpg", j)
    s = requests.Session()
    s.post(url + "/api/login", json={"password": pw})
    assert s.post(url + "/api/rescan").ok
    with sync_playwright() as pp:
        for engine in [pp.webkit, pp.chromium]:
            # Separate the two test histories via a fresh work identity.
            if engine == pp.chromium:
                w.rename(w.parent / "第二组")
                assert s.post(url + "/api/rescan").ok
            b = engine.launch(**({} if engine == pp.webkit else {"channel": "chrome"}))
            run(b, engine.name)
            b.close()
