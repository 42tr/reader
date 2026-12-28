"""Drop/defer reader writes, never the browser's own scroll updates."""

from fixture import service
from PIL import Image
from playwright.sync_api import sync_playwright


def check(browser, width, height):
    with service(READER_SCAN_SECONDS="0") as (url, password, work, _):
        for i, heights in enumerate([
            [585] * 5,
            [1060, 2350, 590, 150, 120, 160, 135, 180, 195, 1740],
        ], 1):
            for j, h in enumerate(heights, 1):
                Image.new("RGB", (390, h), (30 * i, j * 20, 75)).save(
                    work / f"manga/第{i}话/{j}.jpg"
                )

        p = browser.new_page(
            is_mobile=True, has_touch=True, viewport=dict(width=width, height=height)
        )
        p.set_default_timeout(6000)
        chrome = browser.browser_type.name == "chromium"
        cdp = p.context.new_cdp_session(p) if chrome else None
        assert p.request.post(url + "/api/login", data={"password": password}).ok
        assert p.request.post(url + "/api/rescan").ok
        writes, errors = [], []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("request", lambda r: writes.append(r.post_data_json["index"])
             if r.method == "PUT" else None)
        p.goto(url)
        p.tap(".work-title")
        p.tap("#segManga")
        p.tap("#chapterList button:first-child")

        def verify(i, j):
            p.wait_for_function("""c=>{
                const n=mangaPageFrame.querySelector('.reading');
                return n?.loaded && String(n.coord)===String(c)
            }""", arg=[i, j])
            p.wait_for_function("()=>!Object.keys(localStorage).some(k=>k.startsWith('jy.pending.'))")
            pos = p.request.get(url + "/api/works").json()["works"][0]["positions"]["manga"]
            assert (pos["index"], pos["page"]) == (i, j), pos
            assert p.evaluate("""()=>{
                const s=mangaStage, a=mangaPageFrame.querySelector('.reading');
                const y=s.getBoundingClientRect().top;
                return a.contains(document.elementFromPoint(150,y+1)) &&
                    mangaPageFrame.childElementCount<=14 && a.querySelector('img').width===innerWidth
            }""")
            assert not errors, errors

        def drag(distance, delay=65):
            # Mobile Playwright WebKit has taps but no native swipe or wheel.
            # Replay deltas there. Chrome receives a real touch sequence.
            for k in range(12):
                if cdp:
                    kind = "touchStart" if not k else "touchEnd" if k == 11 else "touchMove"
                    points = [] if k == 11 else [dict(x=150, y=400-k*distance/10)]
                    cdp.send("Input.dispatchTouchEvent", dict(type=kind, touchPoints=points))
                elif 0 < k <= 10:
                    p.evaluate("d=>mangaStage.scrollBy(0,d/10)", distance)
                p.wait_for_timeout(delay)
            p.wait_for_timeout(650)

        def go(y):
            p.evaluate("y=>mangaStage.scrollTo(0,y)", y)
            p.wait_for_timeout(250)

        verify(0, 0)
        drag(100)
        verify(0, 0)
        p.wait_for_selector(".reading+.leaf+.leaf:not(.waiting)")
        boundary = width * 3
        go(boundary - 25)
        verify(0, 1)
        p.evaluate("""()=>{
            window.adjustments=[];
            const d=Object.getOwnPropertyDescriptor(Element.prototype,'scrollTop');
            Object.defineProperty(mangaStage,'scrollTop',{
                get(){return window.bounce ?? d.get.call(this)},
                set(y){
                    adjustments.push(y);
                    if(window.delayWrites)setTimeout(()=>d.set.call(this,y),160);
                },configurable:true
            })
        }""")
        for delayed in [False, True]:
            p.evaluate("value=>window.delayWrites=value", delayed)
            drag(100)
            top = p.evaluate("mangaStage.scrollTop")
            corrections = p.evaluate("adjustments")
            print(browser.browser_type.name, width, "defer" if delayed else "drop",
                  top, "writes", corrections, "episodes", writes)
            assert not corrections and 0 < top - boundary <= 90 and 1 not in writes
            verify(0, 2)
            p.tap("#mangaStage")
            p.wait_for_timeout(250)
            assert p.evaluate("mangaStage.scrollTop") == top
            drag(-100)
            verify(0, 1)
            go(boundary - 25)

        # Jump back into evicted content, then cross the real seam.
        for j in (2, 3, 4):
            go(j * width * 1.5 + 10)
            verify(0, j)
        go(0)
        verify(0, 0)
        p.evaluate("""()=>{
            window.bounce=-85;
            mangaStage.dispatchEvent(new Event('scroll'));
            delete window.bounce;
            mangaStage.dispatchEvent(new Event('scroll'));
        }""")
        verify(0, 0)
        for j in (1, 2, 3, 4):
            go(j * width * 1.5 + 10)
            verify(0, j)
        go(7.5 * width - 25)
        drag(100)
        verify(1, 0)
        drag(-100)
        verify(0, 4)
        assert not p.evaluate("adjustments")
        p.reload()
        verify(0, 4)
        drag(100)
        verify(0, 4)
        p.tap("#btnMangaToc")
        p.tap("#drawerList button:nth-child(2)")
        verify(1, 0)
        go(p.eval_on_selector(".reading", "e=>e.offsetTop") + width * 3)
        verify(1, 1)
        drag(180, 12)
        verify(1, 1)
        # An entire viewport of short horizontal strips must be materialized.
        for j in (2, 3):
            p.wait_for_selector(".reading+.leaf:not(.waiting)")
            p.evaluate("mangaStage.scrollTo(0,mangaPageFrame.querySelector('.reading+.leaf').offsetTop)")
            verify(1, j)
        p.wait_for_function("""()=>{
            const s=mangaStage;
            return document.elementFromPoint(150,s.getBoundingClientRect().bottom-2)?.tagName==='IMG'
        }""")
        p.evaluate("mangaStage.scrollBy(0,470)")
        verify(1, 6)
        p.wait_for_selector(".reading+.leaf+.leaf+.leaf:not(.waiting)")
        go(100000)
        verify(1, 9)
        p.evaluate("""()=>{
            const s=mangaStage, d=Object.getOwnPropertyDescriptor(Element.prototype,'scrollTop');
            window.adjustments=[];
            Object.defineProperty(s,'scrollTop',{
                get(){return d.get.call(this)+100},
                set(y){adjustments.push(y)},configurable:true
            });
            s.dispatchEvent(new Event('scroll'));
            delete s.scrollTop;
            s.dispatchEvent(new Event('scroll'));
        }""")
        verify(1, 9)
        assert not p.evaluate("adjustments")
        p.context.close()


with sync_playwright() as pw:
    for engine in (pw.webkit, pw.chromium):
        b = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
        try:
            for size in [(390, 844), (360, 740)]:
                check(b, *size)
        finally:
            b.close()
