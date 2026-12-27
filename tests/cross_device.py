"""Run by e2e.py against an isolated copy of the sample and a fresh database."""


def check_cross_device(webkit, chrome, url, password):
    def login(browser):
        p = browser.new_page(viewport={"width": 320, "height": 568}, has_touch=True)
        p.set_default_timeout(5000)
        p.goto(url)
        p.fill("#u-pass", password)
        p.click("#btnLogin")
        p.wait_for_selector(".work-card")
        return p

    def state():
        return b.request.get(url + "/api/works").json()["works"][0]

    def wait_saved(p):
        p.wait_for_function(
            "()=>!Object.keys(localStorage).some(k=>k.startsWith('jy.pending.'))"
        )

    def scroll(p, r):
        p.eval_on_selector(
            "#novelBody",
            "(e,r)=>e.scrollTop=e.querySelector('.reading').offsetTop+r*e.querySelector('.reading').offsetHeight",
            r,
        )
        p.wait_for_timeout(320)
        wait_saved(p)

    def novel(p, i, r):
        p.wait_for_selector("#screen-novel.active #novelText p")
        assert p.inner_text("#novelChTitle") == state()["novel"][i]["title"]
        assert (
            abs(
                p.eval_on_selector(
                    "#novelBody",
                    "e=>(e.scrollTop-e.querySelector('.reading').offsetTop)/e.querySelector('.reading').offsetHeight",
                )
                - r
            )
            < 0.003
        )
        wait_saved(p)
        pos = state()["positions"]["novel"]
        assert (
            pos["index"] == i
            and abs(pos["ratio"] - r) < 0.003
            and state()["last"] == "novel"
        )

    def manga(p, i, j):
        p.wait_for_function(
            "([i,j])=>{const img=document.querySelector('#screen-manga.active .reading img');return img?.naturalWidth>0&&img.dataset.source.split('?')[0].endsWith('/'+i+'/'+j)}",
            arg=[i, j],
        )
        wait_saved(p)
        pos = state()["positions"]["manga"]
        assert (pos["index"], pos["page"]) == (i, j) and state()["last"] == "manga"

    def shelf(p):
        p.click(".screen.active [data-back=detail]")
        p.click("[data-back=library]")

    a = login(webkit)
    a.click(".work-title")
    a.click("#chapterList button:first-child")
    a.wait_for_selector("#novelText p")
    scroll(a, 0.42)
    b = login(chrome)
    assert (
        a.request.get(url + "/api/me").json()["scope"]
        != b.request.get(url + "/api/me").json()["scope"]
    )
    b.click(".quick-resume")
    novel(b, 0, 0.42)
    b.click("#btnNovelToc")
    b.click("#drawerList button:nth-child(3)")
    b.wait_for_selector("#novelText p")
    scroll(b, 0.73)
    novel(b, 2, 0.73)
    shelf(a)
    writes = []
    a.on("request", lambda req: writes.append(1) if req.method == "PUT" else None)
    a.click(".quick-resume")
    novel(a, 2, 0.73)
    assert not writes
    print(
        "PASS WebKit A prologue 42% -> Chromium B chapter 1 73% -> A stale shelf resumes chapter 1 73%, zero PUTs"
    )
    a.click("#screen-novel [data-back]")
    b.click("#btnNovelToManga")
    manga(b, 0, 0)
    for _ in range(3):
        b.keyboard.press("ArrowRight")
    manga(b, 1, 1)
    a.click("#detailResumeBtn")
    manga(a, 1, 1)
    assert not writes
    a.click("#screen-manga [data-back]")
    a.click("#segNovel")
    a.click("#detailResumeBtn")
    novel(a, 2, 0.73)
    b.keyboard.press("ArrowLeft")
    manga(b, 1, 0)
    a.click("#btnNovelToManga")
    manga(a, 1, 0)
    shelf(a)
    b.keyboard.press("ArrowRight")
    manga(b, 1, 1)
    a.click(".quick-resume")
    manga(a, 1, 1)
    a.keyboard.press("ArrowLeft")
    manga(a, 1, 0)
    a.click("#screen-manga [data-back]")
    a.click("#segNovel")
    a.click("#detailResumeBtn")
    novel(a, 2, 0.73)
    a.click("#btnNovelToc")
    a.click("#drawerList button:first-child")
    a.wait_for_selector("#novelText p")
    wait_saved(a)
    assert state()["positions"]["novel"]["index"] == 0
    print(
        "PASS stale detail -> manga 2/2, cross-mode -> 2/1, stale shelf -> 2/2, manual prior page and prologue"
    )
    # Hold the final scroll PUT. Resume must not read the old committed value.
    a.evaluate("""()=>{
      const send=window.fetch;
      window.detailCalls=0;
      window.fetch=(path,opts)=>{
        if(path==='/api/progress')return new Promise(resolve=>window.finishPut=()=>resolve(send(path,opts)));
        if(path.startsWith('/api/works/'))window.detailCalls++;
        return send(path,opts)
      };
      const body=document.querySelector('#novelBody');
      body.scrollTop=body.querySelector('.reading').offsetTop+.51*body.querySelector('.reading').offsetHeight;
    }""")
    shelf(a)
    a.wait_for_function("()=>!!window.finishPut")
    a.click(".quick-resume")
    a.wait_for_timeout(150)
    assert a.is_visible("#screen-library") and a.evaluate("window.detailCalls") == 0
    a.evaluate("()=>window.finishPut()")
    novel(a, 0, 0.51)
    print("PASS held final scroll PUT blocks resume GET until 51% acknowledged")
    shelf(a)
    writes.clear()
    a.evaluate("""()=>{
        const send=window.fetch;
        window.calls=0;
        window.fetch=(path,opts)=>{
            if(!/^\\/api\\/works\\/[^/]+$/.test(path))return send(path,opts);
            window.calls++;
            return new Promise(resolve=>window.release=()=>resolve(send(path,opts)))
        };
        const btn=document.querySelector('.quick-resume');btn.click();btn.click();
    }""")
    a.wait_for_function("()=>window.calls===1")
    a.click(".work-title")
    a.evaluate("()=>window.release()")
    a.wait_for_timeout(200)
    assert a.is_visible("#screen-detail") and a.evaluate("window.calls") == 1
    a.evaluate("()=>window.fetch=async()=>new Response('',{status:503})")
    a.click("#detailResumeBtn")
    a.wait_for_selector(".app-toast.show")
    assert a.is_visible("#screen-detail") and not writes
    a.reload()
    a.wait_for_selector("#detailResumeBtn")
    assert a.request.post(url + "/api/logout").status == 204
    a.click("#detailResumeBtn")
    a.wait_for_selector("#login")
    assert not a.inner_text("#novelText") and not writes
    print(
        "PASS duplicate click 1 GET, navigation wins delayed GET, HTTP 503 stays in detail, revoked session returns to empty login, zero PUTs"
    )
    a.context.close()
    b.context.close()
