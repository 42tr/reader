"""Exercise native Chromium touch gestures and WebKit's touch fallback."""
from fixture import service
from playwright.sync_api import sync_playwright


def scale(p):
    return round(p.evaluate("visualViewport.scale"), 3)


def pinch(p):
    cdp = p.context.new_cdp_session(p)
    x, y = p.viewport_size["width"] // 2, p.viewport_size["height"] // 2
    for i in range(11):
        points = [
            dict(x=x + side * (25 + i * 10), y=y, id=idx)
            for idx, side in enumerate((-1, 1))
        ]
        cdp.send(
            "Input.dispatchTouchEvent",
            dict(type="touchMove" if i else "touchStart", touchPoints=points),
        )
    cdp.send("Input.dispatchTouchEvent", dict(type="touchEnd", touchPoints=[]))
    cdp.detach()
    p.wait_for_timeout(320)
    return scale(p)


def double(p):
    for hidden in (1, 0):
        p.touchscreen.tap(p.viewport_size["width"] // 2, p.viewport_size["height"] // 2)
        p.wait_for_timeout(60)
        assert p.locator(".hud-hidden").count() == hidden
    p.wait_for_timeout(360)
    return scale(p)


def check(browser, width, height):
    chrome = browser.browser_type.name == "chromium"
    size = dict(width=width, height=height)
    with service() as (url, password, _, _):
        p = browser.new_page(is_mobile=True, has_touch=True, viewport=size)
        p.set_default_timeout(5000)
        if chrome:
            p.goto('data:text/html,<meta name="viewport" content="width=device-width,initial-scale=1"><main style="height:3000px">Control</main>')
            assert pinch(p) > 1.5

        def fixed():
            assert scale(p) == 1
            if chrome:
                assert pinch(p) == 1
            # WebKit has no CDP multi-touch. Exercise the DOM fallback explicitly.
            assert p.evaluate("""()=>[1,2].every(n=>{
                const event=new Event('touchstart',{bubbles:true,cancelable:true});
                Object.defineProperty(event,'touches',{value:Array(n)});
                return document.elementFromPoint(innerWidth/2,innerHeight/2)
                  .dispatchEvent(event)===(n===1);
            })""")

        p.goto(url)
        p.wait_for_selector("#u-pass")
        assert "maximum-scale=1" in p.get_attribute("meta[name=viewport]", "content")
        fixed()
        for field in ["#u-pass", "#searchInput"]:
            if field == "#searchInput":
                p.tap("#btnToggleSearch")
            p.tap(field)
            assert p.eval_on_selector(field, "e=>parseFloat(getComputedStyle(e).fontSize)") >= 16
            p.fill(field, "sample")
            p.locator(field).select_text()
            assert p.eval_on_selector(field, "e=>e.selectionEnd-e.selectionStart") == 6
            assert scale(p) == 1
            if field == "#u-pass":
                p.fill(field, password)
                p.tap("#btnLogin")
                p.wait_for_selector(".work-title")
                fixed()
            else:
                p.tap("#btnToggleSearch")
        p.tap(".work-title")
        fixed()
        p.tap("#chapterList button:first-child")
        p.wait_for_selector("#novelText p")
        fixed()
        assert double(p) == 1
        p.tap("#btnNovelSettings")
        fixed()
        size_js = "parseFloat(getComputedStyle(novelArticle).fontSize)"
        old = p.evaluate(size_js)
        p.tap("#fontPlus")
        p.tap("#fontPlus")
        p.wait_for_timeout(250)
        assert p.evaluate(size_js) == old + 2
        p.tap("#btnNovelSettings")
        p.tap("#btnNovelToManga")
        p.wait_for_selector(".reading img")
        fixed()
        assert double(p) == 1
        assert not p.locator(".hud-hidden").count()
        assert p.eval_on_selector(".reading", "e=>e.coord") == [0, 0]
        p.tap("#btnMangaToc")
        fixed()
        p.tap("#btnCloseDrawer")
        assert p.eval_on_selector("#mangaStage", "e=>e.clientWidth") == width
        print(browser.browser_type.name, width, height, "PASS mobile scale, editing, Aa, toolbar and drawer")
        p.context.close()

        desktop = browser.new_page(viewport=size)
        desktop.goto(url)
        assert "maximum-scale" not in desktop.get_attribute("meta[name=viewport]", "content")
        assert desktop.evaluate("""()=>['wheel','keydown'].every(type=>{
            const Constructor=type==='wheel'?WheelEvent:KeyboardEvent;
            return document.dispatchEvent(new Constructor(type,{ctrlKey:true,key:'+',cancelable:true,bubbles:true}));
        })""")
        if chrome:
            cdp = desktop.context.new_cdp_session(desktop)
            cdp.send("Input.synthesizePinchGesture", dict(x=150, y=180, scaleFactor=2, gestureSourceType="mouse"))
            assert scale(desktop) > 1.5
        desktop.context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for engine in (pw.chromium, pw.webkit):
            b = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
            try:
                for dims in [(390, 844), (320, 568), (844, 390), (768, 1024)]:
                    check(b, *dims)
            finally:
                b.close()
