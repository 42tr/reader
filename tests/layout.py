from pathlib import Path

import requests
from fixture import service
from playwright.sync_api import sync_playwright

sizes = [
    (320, 568),
    (390, 844),
    (768, 1024),
    (1280, 800),
    (1440, 900),
    (844, 390),
    (568, 320),
]

def check_toolbar(p, width, height):
    mobile = (width, height) in [(320, 568), (390, 844), (844, 390), (568, 320)]
    assert p.is_visible("#screen-manga footer") == (not mobile)
    assert p.is_visible("#btnMangaToNovel") == (not mobile)
    assert not p.locator("#btnMangaSettings,#mangaSettingsPop,.tap-zone").count()
    for x in (10, width / 2, width - 10):
        top = p.evaluate("mangaStage.scrollTop")
        for hidden in (True, False):
            p.touchscreen.tap(x, height / 2)
            p.wait_for_timeout(100)
            assert p.is_hidden("#screen-manga header") == hidden
            assert abs(p.evaluate("mangaStage.scrollTop") - top) < 1
            if hidden or mobile:
                assert p.evaluate("""()=>Math.abs(mangaStage.getBoundingClientRect().bottom-innerHeight)<0.1 &&
                    mangaStage.contains(document.elementFromPoint(innerWidth*.9,innerHeight-1))""")
    if not mobile:
        assert p.is_visible("#mangaProgress") and p.is_visible("#mangaLtrFill")
        return
    assert p.inner_text("#mangaHeaderTitle") == long_title
    controls = p.locator("#screen-manga header button:visible")
    assert controls.evaluate_all("els=>els.map(e=>e.getAttribute('aria-label'))") == [
        "返回作品", "选话目录"
    ]
    assert p.evaluate("""()=>{
        const header=document.querySelector('#screen-manga header');
        const items=[...header.querySelectorAll('button,span')].filter(e=>e.offsetWidth);
        const rects=items.map(e=>e.getBoundingClientRect());
        return items.every((e,i)=>{
            const r=rects[i];
            return r.left >= (i ? rects[i-1].right : 0) && r.right <= innerWidth &&
                (e.matches('button') ? r.width>=44 && r.height>=44 :
                    r.width>0 && e.scrollWidth>r.width && getComputedStyle(e).textOverflow==='ellipsis');
        });
    }""")
    p.set_viewport_size({"width": 1280, "height": 800})
    p.wait_for_selector("header #btnMangaToNovel")
    p.set_viewport_size({"width": width, "height": height})
    p.wait_for_selector("header #btnMangaToNovel", state="hidden")


with service() as (url, pw, w, db), sync_playwright() as play:
    for resource in ("index.html", "app.js", "cast.js"):
        path = "/" if resource == "index.html" else "/" + resource
        assert requests.get(url + path).content == Path("web", resource).read_bytes()
    long_title = "第1话" + "海边邮局的来信" * 10
    (w / "manga/第1话").rename(w / "manga" / long_title)
    session = requests.Session()
    assert session.post(url + "/api/login", json={"password": pw}).ok
    assert session.post(url + "/api/rescan").ok
    sample = session.get(url + "/api/works").json()["works"][0]
    assert not sample.get("has_cast")
    cast = url + "/api/works/" + sample["id"] + "/cast"
    assert requests.get(cast).status_code == 401
    assert session.get(cast).status_code == 404
    for engine in [play.webkit, play.chromium]:
        b = engine.launch(**({} if engine == play.webkit else {"channel": "chrome"}))
        p = b.new_page(has_touch=True)
        p.set_default_timeout(5000)
        p.goto(url)
        p.fill("#u-pass", pw)
        p.click("#btnLogin")
        p.wait_for_selector(".work-card")
        for width, height in sizes:
            p.set_viewport_size({"width": width, "height": height})

            def measure(sel, p=p):
                p.wait_for_timeout(80)
                return p.evaluate(
                    """s=>{let r=q=>document.querySelector(q).getBoundingClientRect(); return [r('.active.screen').width,r('.active.screen header').width,r(s).width,document.documentElement.scrollWidth]}""",
                    sel,
                )

            shelf = measure(".work-list")
            p.click(".work-title")
            detail = measure(".detail-hero")
            assert p.is_hidden("#castEntry")
            p.click("#segNovel")
            p.click("#chapterList button:first-child")
            p.wait_for_selector("#novelText p")
            novel = measure("#novelArticle")
            p.click("#btnNovelToManga")
            p.wait_for_function(
                "()=>document.querySelector('#screen-manga.active .reading img')?.naturalWidth"
            )
            manga = measure("#mangaStage")
            for a in [shelf, detail, novel, manga]:
                assert a[0] == a[1] == a[3] == width, a
            size = p.evaluate(
                """()=>{const i=document.querySelector('#mangaPageFrame .reading img'),s=document.querySelector('#mangaStage');return [Math.min(i.width,i.height*.75),s.clientHeight,i.width,i.height]}"""
            )
            assert (
                abs(size[0] - width) < 1
                and size[2] == width
                and abs(size[3] - width * 4 / 3) < 1
            )
            assert novel[2] == width - (48 if width >= 720 else 28)
            p.eval_on_selector(
                "#mangaStage",
                "e=>e.scrollTop=e.querySelector('.reading').offsetTop+Math.max(0,e.querySelector('.reading img').height-e.clientHeight)",
            )
            p.wait_for_timeout(180)
            assert p.evaluate(
                """()=>{const s=document.querySelector('#mangaStage').getBoundingClientRect(),i=document.querySelector('.reading img').getBoundingClientRect(); return i.bottom<=s.bottom+1 && mangaStage.contains(document.elementFromPoint(s.width*.9,s.y+s.height/2))}"""
            )
            print(
                engine.name,
                width,
                height,
                "outer+bars",
                width,
                "shelf/detail/text/stage",
                *[a[2] for a in [shelf, detail, novel, manga]],
                "painted width/stage height/img box",
                *size,
                flush=True,
            )
            check_toolbar(p, width, height)
            if (width, height) == sizes[-1]:
                p.tap("#btnMangaToc")
                p.tap("#drawerList button:last-child")
                p.keyboard.press("ArrowRight")
                p.wait_for_function("""()=>document.querySelector('.reading img')?.naturalWidth &&
                    document.querySelector('#btnMangaNext').disabled""")
                p.evaluate("mangaStage.scrollTop=mangaStage.scrollHeight")
                p.wait_for_timeout(250)
                top = p.evaluate("mangaStage.scrollTop")
                # At book end the last pixel stays pinned while the viewport grows.
                for x in (15, width - 15):
                    p.touchscreen.tap(x, height / 2)
                    p.wait_for_timeout(250)
                    assert p.evaluate("""()=>Math.abs(document.querySelector(
                        '.reading img').getBoundingClientRect().bottom-innerHeight)<1""")
                assert p.evaluate("mangaStage.scrollTop") == top
                # Both browser engines share this temporary library.
                p.tap("#btnMangaToc")
                p.tap("#drawerList button:first-child")
                p.wait_for_function("()=>!Object.keys(localStorage).some(k=>k.startsWith('jy.pending.'))")
            p.click("#screen-manga [data-back]")
            p.click("#screen-detail [data-back]")
        b.close()
