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
with service() as (url, pw, w, db), sync_playwright() as play:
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
            p.click("#screen-manga [data-back]")
            p.click("#screen-detail [data-back]")
        b.close()
