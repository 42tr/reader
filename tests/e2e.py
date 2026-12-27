"""Run from the project root after cargo build --release."""

import hashlib
import os
import pty
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

import requests
from cross_device import check_cross_device
from fixture import close_chrome, sample
from playwright.sync_api import sync_playwright

exe = "target/release/jingyue"
password = secrets.token_urlsafe(24)


def generate(cmd="hash"):
    pid, fd = pty.fork()
    if not pid:
        os.execle(exe, exe, cmd, env if cmd == "init" else os.environ)
    buf = b""
    for prompt in ["至少", "再次"]:
        while prompt.encode() not in buf:
            buf += os.read(fd, 2048)
        time.sleep(0.1)
        os.write(fd, (password + "\n").encode())
    while True:
        try:
            b = os.read(fd, 2048)
            if not b:
                break
            buf += b
        except OSError:
            break
    os.close(fd)
    assert os.waitpid(pid, 0)[1] == 0 and password.encode() not in buf
    if cmd == "init":
        return
    return "$argon2id$" + buf.decode().split("$argon2id$")[1].strip()


def snapshot(lib):
    return {
        str(f.relative_to(lib)): (
            f.lstat().st_mtime_ns,
            hashlib.sha256(f.read_bytes()).digest()
            if f.is_file() and not f.is_symlink()
            else None,
        )
        for f in lib.rglob("*")
    }


def start():
    global proc, url
    proc = subprocess.Popen([exe], env=env, stdout=subprocess.PIPE, text=True)
    url = proc.stdout.readline().strip().split()[-1]
    assert url.startswith("http://127.0.0.1:")


def stop():
    proc.terminate()
    proc.wait(5)


def call(path, code=200, method="GET", s=requests, **kw):
    r = s.request(method, url + "/api/" + path, timeout=8, **kw)
    assert r.status_code == code, (path, r.status_code)
    assert "no-store" in r.headers["Cache-Control"]
    return r


def backend():
    for path in [lib, lib / "new" / "sub", tmp, tmp / "alias" / "new", tmp / "bad"]:
        try:
            r = subprocess.run(
                [exe],
                env=dict(env, READER_DATA=str(path)),
                check=False,
                capture_output=True,
                timeout=2,
            )
        except subprocess.TimeoutExpired:
            raise AssertionError("unsafe directory accepted")
        assert r.returncode != 0 and not (lib / "new").exists()
    start()
    call("login", 401, "POST", json={"password": secrets.token_hex(16)})
    s = requests.Session()
    cookie = call("login", 204, "POST", s, json={"password": password}).headers[
        "Set-Cookie"
    ]
    assert "Max-Age" not in cookie and "SameSite=Lax" in cookie and "HttpOnly" in cookie
    call("me", s=s)
    call("logout", 204, "POST", s)
    call("me", 401, s=s)
    cookie = call(
        "login", 204, "POST", s, json={"password": password, "remember": True}
    ).headers["Set-Cookie"]
    assert "Max-Age=2592000" in cookie

    def works():
        return call("works", s=s).json()["works"]

    assert len(works()) == 1
    w = works()[0]
    path = "works/" + w["id"]
    assert len(w["novel"]) == 4 and len(w["manga"]) == 2
    assert "序言" == w["novel"][1]["title"]
    for suffix in ["/cover", "/manga/0/0"]:
        tag = call(path + suffix, s=s).headers["ETag"]
        for session, status in [(s, 304), (requests, 401)]:
            call(path + suffix, status, s=session, headers={"If-None-Match": tag})
    for endpoint in [
        "me",
        "version",
        "works",
        path,
        path + "/novel/0",
        path + "/manga/0/0",
        path + "/cover",
        "rescan",
        "logout",
        "progress",
    ]:
        call(
            endpoint,
            401,
            "PUT"
            if endpoint == "progress"
            else "POST"
            if endpoint in ["logout", "rescan"]
            else "GET",
        )
    for bad in [
        "/library/潮汐邮局/cover.jpg",
        "/data/app.db",
        "/api/works/%2e%2e%2fapp.db",
        "/api/works/%2Fetc%2Fpasswd/cover",
    ]:
        assert s.get(url + bad).status_code == 404
    for mode, i, j in [("novel", 2, 0), ("manga", 1, 1)]:
        item = w[mode][i]
        call(
            "progress",
            204,
            "PUT",
            s,
            json={
                "id": w["id"],
                "mode": mode,
                "index": i,
                "page": j,
                "ratio": 0.42,
                "key": item["key"],
                "file": item["files"][j],
            },
        )
    assert snapshot(lib) == initial
    print("PASS auth, 10 anonymous routes, ETags, paths, initial read-only digest")
    test = lib / "临时"
    n = test / "novel"
    n.mkdir(parents=True)
    (test / "meta.toml").write_text("title = [")
    (n / "10.txt").write_bytes("无标题".encode("utf-8-sig"))
    (n / "2.txt").write_bytes("中文阅读".encode("gbk"))
    (n / "novel.txt").write_bytes(
        "开场𠀀\n第2章 放晴\n正文\n第十章 回信".encode("gb18030")
    )
    (n / "escape.txt").symlink_to(tmp / "outside")
    for i in [10, 2]:
        folder = test / "manga" / f"第{i}话"
        folder.mkdir(parents=True)
        for j in [10, 2]:
            shutil.copy(lib / "潮汐邮局/cover.jpg", folder / f"{j}.jpg")
    (lib / "潮汐邮局/novel/000.txt").write_text("新增")
    call("rescan", 200, "POST", s)
    v = next(x for x in works() if x["folder"] == "临时")
    assert [x["title"] for x in v["novel"]] == [
        "2",
        "10",
        "序言",
        "第2章 放晴",
        "第十章 回信",
    ]
    assert v["manga"][0]["title"] == "第2话" and v["manga"][0]["files"][0].endswith(
        "/2.jpg"
    )
    p = "works/" + v["id"]
    for i, t in enumerate(["中文阅读", "无标题", "开场𠀀"]):
        assert call(p + "/novel/" + str(i), s=s).content.decode() == t
    for f, endpoint in [
        (n / "2.txt", "/novel/0"),
        (test / "manga/第2话/2.jpg", "/manga/0/0"),
    ]:
        f.unlink()
        f.symlink_to(tmp / "outside")
        call(p + endpoint, 404, s=s)
    stop()
    start()
    call("me", s=s)
    saved = call(path, s=s).json()
    assert saved["last"] == "manga" and saved["positions"] == {
        "novel": {"index": 3, "page": 0, "ratio": 0.42},
        "manga": {"index": 1, "page": 1, "ratio": 0.42},
    }
    shutil.rmtree(test)
    (lib / "潮汐邮局/novel/000.txt").unlink()
    call("rescan", 200, "POST", s)
    assert len(works()) == 1
    old = s.cookies.copy()
    call("logout", 204, "POST", s)
    call("me", 401, cookies=old)
    print(
        "PASS encodings, ordering, symlink swaps, rescan, restart, remembered cookie and revocation"
    )
    with sqlite3.connect(tmp / "data/app.db") as db:
        call("login", 204, "POST", s, json={"password": password})
        db.execute("UPDATE sessions SET expiry=0")
    call("me", 401, s=s)
    stop()


def variants(b):
    empty = tmp / "empty"
    empty.mkdir()
    env.update(READER_DATA=str(tmp / "variants"), READER_LIBRARY=str(empty))
    start()
    page = b.new_page(viewport={"width": 1280, "height": 850})
    page.set_default_timeout(4000)
    page.goto(url)
    page.fill("#u-pass", password)
    page.click("#btnLogin")
    page.get_by_text("书库为空", exact=False).wait_for()
    n = empty / "A" / "novel"
    n.mkdir(parents=True)
    injection = "<img src=x onerror=alert(1)>"
    (empty / "A" / "meta.toml").write_text('title="' + injection + '"')
    for i in range(90):
        (n / f"{i}.txt").write_text(injection)
    m = empty / "B" / "manga" / "第1话"
    m.mkdir(parents=True)
    shutil.copy(lib / "潮汐邮局/cover.jpg", m / "1.jpg")
    before = snapshot(empty)
    page.click("#btnLibMore")
    page.click("#btnRescan")
    page.wait_for_selector(".work-card")
    assert page.locator(".work-card").count() == 2
    assert page.locator(".work-card").nth(1).bounding_box()["x"] > 600
    assert page.locator(".work-title").first.inner_text() == injection
    assert page.locator(".work-card img").count() == 1
    page.click(".work-title")
    assert page.is_disabled("#segManga")
    page.locator("#chapterList button").last.click()
    page.wait_for_selector("#novelText p")
    assert (
        page.inner_text("#novelText") == injection
        and page.locator("#novelText img").count() == 0
    )
    assert page.is_hidden("#btnNovelToManga") and page.is_disabled("#btnNextNovel")
    page.click("#btnPrevNovel")
    page.wait_for_selector("#novelText p")
    page.click("#btnNextNovel")
    page.wait_for_selector("#novelText p")
    page.click("#screen-novel [data-back]")
    page.click("#screen-detail [data-back]")
    page.click("[data-filter=manga]")
    page.click(".work-title")
    assert page.is_disabled("#segNovel")
    page.click("#detailResumeBtn")
    page.wait_for_selector("#screen-manga.active #mangaPageFrame .reading img")
    page.wait_for_function(
        "()=>document.querySelector('#mangaPageFrame .reading img').naturalWidth>0"
    )
    assert (
        page.is_hidden("#btnMangaToNovel")
        and page.is_disabled("#btnMangaPrev")
        and page.is_disabled("#btnMangaNext")
    )
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("#btnMangaSettings")
    assert page.is_visible("#btnToggleGuides")
    assert page.is_hidden("#btnMangaToNovel")
    page.context.close()
    stop()
    assert snapshot(empty) == before
    print(
        "PASS expiry, empty library, two columns, 90 chapters, XSS, single modes, fallback covers"
    )


def browser(browser, width, height):
    start()
    page = browser.new_page(viewport={"width": width, "height": height})
    page.set_default_timeout(4000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    click = page.click

    def check(name):
        page.wait_for_selector("#screen-" + name + ".active")
        page.wait_for_timeout(220)
        issues = page.evaluate(
            """()=>[...document.querySelectorAll('.screen.active,.screen.active button,.screen.active main,.screen.active .filter-strip,.screen.active .work-card,.screen.active .detail-hero,.drawer-backdrop.open button')].filter(e=>{const r=e.getBoundingClientRect();return r.width&&(r.x<-.1||r.right>innerWidth+.1||r.height<43.9||r.width<43.9||e.scrollWidth>e.clientWidth+1)}).map(e=>[e.id||e.className,e.clientWidth,e.scrollWidth,e.offsetHeight])"""
        )
        assert not errors, errors
        assert not issues, (name, issues)
        assert page.evaluate(
            "document.querySelector('#appFrame').offsetHeight===innerHeight"
        )
        if os.getenv("SHOTS"):
            kind = (
                "-drawer"
                if page.locator(".drawer-backdrop.open").count()
                else "-settings"
                if page.locator(".popover.open").count()
                else ""
            )
            page.screenshot(path=f"target/{width}-{name}{kind}.png")

    def image(i, j):
        page.wait_for_function(
            f"""()=>{{const img=document.querySelector('#screen-manga.active #mangaPageFrame .reading img');return img&&img.naturalWidth>0&&img.src.split('?')[0].endsWith('/{i}/{j}')}}"""
        )

    page.goto(url)
    check("login")
    page.fill("#u-pass", password)
    click("#remember")
    click("#btnLogin")
    check("library")
    page.wait_for_function(
        "()=>document.querySelector('.work-cover img').naturalWidth>0"
    )
    click("#btnToggleSearch")
    page.fill("#searchInput", "不存在")
    assert page.locator(".work-card").count() == 0
    click("#btnToggleSearch")
    click("[data-filter=both]")
    click("#btnLibMore")
    click("#btnToggleTheme")
    click("#btnToggleTheme")
    click("#btnRescan")
    page.wait_for_selector(".app-toast.show")
    page.wait_for_selector(".app-toast.show", state="detached")
    click(".work-title")
    check("detail")
    click("#btnDetailMore")
    click("#btnSortChapters")
    click("#btnDetailMore")
    click("#btnSortChapters")
    click("#chapterList button")
    page.wait_for_selector("#novelText p")
    check("novel")
    click("#btnNovelSettings")
    click("#fontPlus")
    click("[data-rtheme=sepia]")
    click('[data-lh="2.2"]')
    check("novel")
    click("#btnNovelSettings")
    click("#btnNovelToc")
    check("novel")
    click("#btnCloseDrawer")
    click("#novelBody")
    assert page.locator(".hud-hidden").count()
    click("#novelBody")
    page.evaluate("document.querySelector('#novelBody').scrollTop=360")
    click("#btnNovelToManga")
    image(0, 0)
    check("manga")
    assert page.is_disabled("#btnMangaPrev")
    assert page.locator(".tap-guides").count()
    page.mouse.click(width * 0.85, height * 0.5)
    image(0, 1)
    assert not page.locator(".tap-guides").count()
    page.keyboard.press("ArrowRight")
    image(1, 0)
    page.keyboard.press("ArrowLeft")
    image(0, 1)
    page.mouse.click(width * 0.14, height * 0.5)
    image(0, 0)
    click("#zoneMenu")
    assert page.locator(".hud-hidden").count()
    click("#zoneMenu")
    click("#btnMangaSettings")
    click("[data-mbg=paper]")
    click("#btnToggleGuides")
    click("#zoneNext")
    click("#btnMangaToc")
    check("manga")
    click("#drawerList button:last-child")
    image(1, 0)
    if width >= 720:
        assert page.is_visible("#btnMangaToNovel")
        assert page.is_visible("#btnMangaNext")
        assert page.eval_on_selector(
            ".ltr-fill",
            "e=>Math.abs(e.getBoundingClientRect().left-e.parentNode.getBoundingClientRect().left)<1",
        )
        click("#btnMangaNext")
    else:
        assert page.is_hidden("#screen-manga footer")
        click("#zoneNext")
    image(1, 1)
    assert page.is_disabled("#btnMangaNext")
    if width < 720:
        click("#btnMangaSettings")
    else:
        click("#btnMangaPrev")
        image(1, 0)
        click("#btnMangaNext")
        image(1, 1)
    click("#btnMangaToNovel")
    page.wait_for_selector("#novelText p")
    assert page.eval_on_selector("#novelBody", "e=>e.scrollTop") > 300
    page.wait_for_timeout(300)
    page.reload()
    page.wait_for_selector("#novelText p")
    assert page.eval_on_selector("#novelBody", "e=>e.scrollTop") > 300
    assert page.locator(".theme-sepia").count()
    click("#btnNovelToManga")
    image(1, 1)
    click("#screen-manga [data-back]")
    click("#screen-detail [data-back]")
    click(".quick-resume")
    image(1, 1)
    page.wait_for_timeout(250)
    page.reload()
    image(1, 1)
    check("manga")
    assert page.locator(".bg-paper").count() and not page.locator(".tap-guides").count()
    click("#screen-manga [data-back]")
    click("#screen-detail [data-back]")
    click("#btnLibMore")
    click("#btnLogout")
    check("login")
    page.context.close()
    stop()
    print(
        "PASS Chrome",
        width,
        height,
        "all screens, controls, LTR, chapters, modes, resume and reload",
    )


with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    lib = tmp / "library"
    sample(lib)
    initial = snapshot(lib)
    (tmp / "alias").symlink_to(lib)
    (tmp / "outside").write_text("private")
    (tmp / "bad").mkdir()
    (tmp / "bad/app.db").symlink_to(lib / "new.db")
    env = dict(
        os.environ,
        READER_HASH=generate(),
        READER_LIBRARY=str(lib),
        READER_ADDR="127.0.0.1:0",
        READER_DATA=str(tmp / "data"),
    )
    try:
        backend()
        del env["READER_HASH"]
        env["READER_DATA"] = str(tmp / "startup")
        generate("init")
        config = tmp / "startup/password.argon2"
        assert config.stat().st_mode & 0o777 == 0o600 and config.read_text().startswith(
            "$argon2id$"
        )
        start()
        call("login", 204, "POST", json={"password": password})
        stop()
        print("PASS interactive init, private hash file, startup and login")
        env["READER_HASH"] = generate()
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="chrome")
            print("Chrome", b.version)
            for w, h in [(320, 568), (390, 844), (1280, 850)]:
                env["READER_DATA"] = str(tmp / str(w))
                before = snapshot(lib)
                browser(b, w, h)
                assert before == snapshot(lib)
            env["READER_DATA"] = str(tmp / "cross-device")
            before = snapshot(lib)
            start()
            webkit = pw.webkit.launch()
            check_cross_device(webkit, b, url, password)
            webkit.close()
            stop()
            assert before == snapshot(lib)
            variants(b)
            close_chrome(b, b.new_page())
    finally:
        if "proc" in globals() and proc.poll() is None:
            stop()
