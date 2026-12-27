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
    if not mobile:
        assert p.is_visible("#mangaProgress") and p.is_visible("#mangaLtrFill")
        return
    assert p.inner_text("#mangaHeaderTitle") == long_title
    controls = p.locator("#screen-manga header button")
    assert controls.evaluate_all("els=>els.map(e=>e.getAttribute('aria-label'))") == [
        "返回作品", "选话目录", "更多"
    ]
    assert p.evaluate("""()=>{
        const header=document.querySelector('#screen-manga header');
        const items=[...header.querySelectorAll('button,span')];
        const rects=items.map(e=>e.getBoundingClientRect());
        return items.every((e,i)=>{
            const r=rects[i];
            return r.left >= (i ? rects[i-1].right : 0) && r.right <= innerWidth &&
                (e.matches('button') ? r.width>=44 && r.height>=44 :
                    r.width>0 && e.scrollWidth>r.width && getComputedStyle(e).textOverflow==='ellipsis');
        });
    }""")
    for fit in ("screen", "width"):
        p.tap("#btnMangaSettings")
        assert p.inner_text("#mangaSettingsPop #btnMangaToNovel") == "看小说"
        p.tap(f"[data-fit={fit}]")
        p.tap("#btnMangaSettings")
        for hidden in (False, True):
            p.wait_for_function("""hidden=>{
                const s=document.querySelector('#mangaStage').getBoundingClientRect();
                const h=document.querySelector('#screen-manga header').getBoundingClientRect();
                return s.top===(hidden ? 0 : h.bottom) && Math.abs(s.bottom-innerHeight)<0.1 &&
                    document.elementFromPoint(innerWidth*.9,innerHeight-1).id==='zoneNext';
            }""", arg=hidden)
            assert p.is_hidden("#screen-manga header") == hidden
            p.touchscreen.tap(width / 2, height / 2)
    p.tap("#btnMangaSettings")
    p.set_viewport_size({"width": 1280, "height": 800})
    p.wait_for_selector("header #btnMangaToNovel")
    assert p.is_hidden("#mangaSettingsPop")
    p.tap("#btnMangaSettings")
    p.set_viewport_size({"width": width, "height": height})
    p.wait_for_selector("#mangaSettingsPop #btnMangaToNovel", state="attached")
    assert p.is_hidden("#mangaSettingsPop")


with service() as (url, pw, w, db), sync_playwright() as play:
    for resource in ("index.html", "app.js"):
        path = "/" if resource == "index.html" else "/app.js"
        assert requests.get(url + path).content == Path("web", resource).read_bytes()
    long_title = "第1话" + "海边邮局的来信" * 10
    (w / "manga/第1话").rename(w / "manga" / long_title)
    session = requests.Session()
    assert session.post(url + "/api/login", json={"password": pw}).ok
    assert session.post(url + "/api/rescan").ok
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
            zones = p.evaluate(
                """()=>['zonePrev','zoneMenu','zoneNext'].map(id=>document.getElementById(id).getBoundingClientRect().width)"""
            )
            assert all(
                abs(n - width * k) < 1 for n, k in zip(zones, [0.35, 0.30, 0.35])
            )
            p.eval_on_selector(
                "#mangaStage",
                "e=>e.scrollTop=e.querySelector('.reading').offsetTop+Math.max(0,e.querySelector('.reading img').height-e.clientHeight)",
            )
            p.wait_for_timeout(180)
            assert p.evaluate(
                """()=>{const s=document.querySelector('#mangaStage').getBoundingClientRect(),i=document.querySelector('.reading img').getBoundingClientRect(); return i.bottom<=s.bottom+1 && document.elementFromPoint(s.width*.9,s.y+s.height/2).id==='zoneNext'}"""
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
            p.click("#screen-manga [data-back]")
            p.click("#screen-detail [data-back]")
        b.close()
