"""Isolated launcher, version ordering, browser lifecycle and expiry regressions."""

import os
import pty
import re
import secrets
import select
import shutil
import signal
import sqlite3
import tempfile
import time
from pathlib import Path

import requests
from fixture import picture
from playwright.sync_api import sync_playwright

secret = secrets.token_urlsafe(24)


def launch(first):
    pid, fd = pty.fork()
    if not pid:
        os.chdir(tmp)
        os.execve(script, [str(script)], env)
    buf = b""

    def until(pattern):
        nonlocal buf
        while not (m := re.search(pattern, buf)):
            assert select.select([fd], [], [], 6)[0], "launcher timed out"
            buf += os.read(fd, 2048)
        return m

    try:
        if first:
            for word in ["至少", "再次"]:
                until(word.encode())
                time.sleep(0.1)
                os.write(fd, (secret + "\n").encode())
        base = until(rb"http://127\.0\.0\.1:\d+").group().decode()
        assert secret.encode() not in buf
        assert first or "设置访问密码".encode() not in buf
        return pid, fd, base
    except BaseException:
        stop(pid, fd)
        raise


def stop(pid, fd):
    os.kill(pid, signal.SIGTERM)
    os.waitpid(pid, 0)
    os.close(fd)


def check_browser(engine):
    ctx = engine.new_context(viewport={"width": 320, "height": 568}, has_touch=True)
    ctx.set_default_timeout(5000)

    def new(login=False):
        p = ctx.new_page()
        p.goto(url)
        if login:
            p.fill("#u-pass", secret)
            p.check("#remember")
            p.click("#btnLogin")
        p.wait_for_selector(".work-card")
        return p

    def state():
        return ctx.request.get(url + "/api/works").json()["works"][0]

    def position(mode):
        return state()["positions"][mode]

    def manga(p):
        p.click(".work-title")
        p.click("#segManga")
        p.click("#chapterList button:first-child")
        p.wait_for_selector("#mangaPageFrame .reading img")

    def verify_last(p):
        p.wait_for_function(
            "()=>document.querySelector('#mangaPageFrame .reading img')?.dataset.source.split('?')[0].endsWith('/1/1')"
        )
        assert (position("manga")["index"], position("manga")["page"]) == (1, 1)

    def read(p, n):
        p.click(".work-title")
        p.click("#segNovel")
        p.click(f"#chapterList button:nth-child({n})")
        p.wait_for_selector("#novelText p")

    a = new(True)
    read(a, 1)
    b = new()
    read(b, 2)
    b.eval_on_selector(
        "#novelBody",
        "e=>e.scrollTop=e.querySelector('.reading').offsetTop+.73*(e.querySelector('.reading').offsetHeight-e.clientHeight)",
    )
    b.wait_for_timeout(400)
    assert abs(position("novel")["ratio"] - 0.73) < 0.002
    a.evaluate("document.querySelector('#screen-novel [data-back]').click()")
    a.close()
    b.wait_for_timeout(250)
    assert (
        position("novel")["index"] == 1
        and abs(position("novel")["ratio"] - 0.73) < 0.002
    )
    b.click("#btnPrevNovel")
    b.wait_for_selector("#novelText p")
    b.wait_for_timeout(200)
    assert position("novel")["index"] == 0
    b.evaluate(
        "()=>{let e=document.querySelector('#novelBody');e.scrollTop=e.querySelector('.reading').offsetTop+.37*e.querySelector('.reading').offsetHeight;document.querySelector('#btnNovelToManga').click()}"
    )
    b.wait_for_timeout(200)
    assert abs(position("novel")["ratio"] - 0.37) < 0.002 and state()["last"] == "manga"
    b.close()
    for i in range(4):
        p = new()
        manga(p)
        assert p.eval_on_selector(
            "#mangaPageFrame .reading img",
            "img=>img.dataset.source.split('?')[0].endsWith('/0/0')",
        )
        if i == 3:
            # Simulate losing all in-flight PUTs on unload. The new page must replay them.
            p.evaluate(
                """()=>{const original=window.fetch;window.fetch=(url,opts)=>url==='/api/progress'?new Promise(()=>{}):original(url,opts)}"""
            )
        with p.expect_navigation(wait_until="load"):
            p.evaluate(
                """()=>{for(let i=0;i<3;i++)window.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight'}));location.reload()}"""
            )
        verify_last(p)
        p.close()
        # Return to the first page as an intentional new action.
        p = new()
        manga(p)
        p.evaluate(
            "()=>{for(let i=0;i<3;i++)window.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft'}))}"
        )
        p.wait_for_timeout(200)
        p.close()
    p = new()
    manga(p)
    p.evaluate(
        "()=>{for(let i=0;i<3;i++)window.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight'}))}"
    )
    p.close()
    p = new()
    p.click(".quick-resume")
    verify_last(p)
    p.click("#screen-manga [data-back]")
    p.click("#segNovel")
    p.click("#detailResumeBtn")
    p.wait_for_selector("#novelText p")
    assert (
        abs(
            p.eval_on_selector(
                "#novelBody",
                "e=>(e.scrollTop-e.querySelector('.reading').offsetTop)/e.querySelector('.reading').offsetHeight",
            )
            - 0.37
        )
        < 0.002
    )
    print(
        "PASS",
        engine.browser_type.name,
        "stale tab 73%, deliberate back, 37% switch, 4/4 reloads (one all PUTs dropped) + keyboard close = episode 10 page 2",
    )
    p.wait_for_timeout(300)
    me = ctx.request.get(url + "/api/me").json()
    w = state()

    def write(seq, mode, index):
        it = w[mode][index]
        payload = {
            "id": w["id"],
            "mode": mode,
            "index": index,
            "page": 0,
            "ratio": 0.42,
            "key": it["key"],
            "page_key": it["pages"][0] if mode == "manga" else it["key"],
            "scope": me["scope"],
            "seq": me["seq"] + seq,
        }
        assert ctx.request.put(url + "/api/progress", data=payload).status == 204

    write(3, "novel", 1)
    write(1, "novel", 0)
    write(2, "manga", 0)
    assert (
        state()["last"] == "novel"
        and position("novel")["index"] == 1
        and position("manga")["index"] == 0
    )
    q = new()
    q.click("#btnLibMore")
    q.click("#btnLogout")
    p.wait_for_selector("#login")
    p.reload()
    p.wait_for_selector("#login")
    assert not p.inner_text("#novelText")
    q.close()
    p.close()
    p = new(True)
    read(p, 1)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE sessions SET expiry=unixepoch()+3")
    p.reload()
    p.wait_for_selector("#novelText p")
    p.wait_for_selector("#login", timeout=5000)
    assert not p.inner_text("#novelText")
    p.close()
    p = new(True)
    read(p, 1)
    p.evaluate(
        "()=>{Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))}"
    )
    assert p.is_hidden("#novelText")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE sessions SET expiry=0")
    p.evaluate(
        "()=>{delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))}"
    )
    p.wait_for_selector("#login")
    print(
        "PASS",
        engine.browser_type.name,
        "out-of-order 3/1/2, cross-tab lock + reload, idle expiry <=3s, simulated background + wake",
    )
    ctx.close()


with tempfile.TemporaryDirectory() as folder:
    tmp = Path(folder)
    root = tmp / "静阅 测试"
    script = root / "启动静阅.command"
    (root / "target/release").mkdir(parents=True)
    shutil.copy2("target/release/jingyue", root / "target/release/jingyue")
    shutil.copy2(script.name, script)
    book = root / "library/测试"
    (book / "novel").mkdir(parents=True)
    for n in [2, 10]:
        (book / f"novel/{n}.txt").write_text("长篇正文。" * 2000)
        m = book / f"manga/第{n}话"
        m.mkdir(parents=True)
        for j in (2, 10):
            picture(m / f"{j}.jpg", j)
    env = {k: v for k, v in os.environ.items() if not k.startswith("READER_")}
    env.update(READER_ADDR="127.0.0.1:0", JINGYUE_OPEN="0")
    db = root / "data/app.db"
    cfg = db.with_name("password.argon2")
    pid, fd, url = launch(True)
    try:
        saved = cfg.read_bytes(), cfg.stat().st_mtime_ns
        assert (
            requests.post(
                url + "/api/login", json={"password": secret}, timeout=4
            ).status_code
            == 204
        )
    finally:
        stop(pid, fd)
    pid, fd, url = launch(False)
    try:
        assert saved == (cfg.read_bytes(), cfg.stat().st_mtime_ns)
        print(
            "PASS double-click launcher from unrelated cwd, first setup and restart unchanged"
        )
        with sync_playwright() as pw:
            for engine in [pw.webkit, pw.chromium]:
                browser = engine.launch(
                    **({} if engine == pw.webkit else {"channel": "chrome"})
                )
                check_browser(browser)
                browser.close()
        shutil.rmtree(book / "manga")
        # Replace only the non-current text, leaving one visited chapter and one new chapter.
        with sqlite3.connect(db) as conn:
            current = conn.execute(
                "SELECT page FROM progress WHERE mode='novel'"
            ).fetchone()[0]
        other = next(
            f for f in (book / "novel").glob("*.txt") if f.name != Path(current).name
        )
        other.rename(book / "novel/11.txt")
        s = requests.Session()
        assert s.post(url + "/api/login", json={"password": secret}).ok
        assert s.post(url + "/api/rescan").ok
        work = s.get(url + "/api/works").json()["works"][0]
        assert (
            len(work["visited"]) == 1 and len(work["novel"]) == 2 and not work["manga"]
        )
        with sync_playwright() as pw:
            browser = pw.webkit.launch()
            p = browser.new_page(viewport={"width": 320, "height": 568})
            p.goto(url)
            p.fill("#u-pass", secret)
            p.click("#btnLogin")
            p.wait_for_selector(".work-card .unread-dot", timeout=4000)
            p.click(".work-title")
            assert p.locator("#chapterList .unread-dot").count() == 1
            browser.close()
        print(
            "PASS removed episodes ignored: 1 visited / 2 current, shelf dot and 1 detail dot"
        )
    finally:
        stop(pid, fd)
    env.update(
        READER_HASH=cfg.read_text(),
        READER_LIBRARY=str(root / "library"),
        READER_DATA=str(tmp / "other data"),
    )
    pid, fd, url = launch(False)
    try:
        assert (
            requests.post(
                url + "/api/login", json={"password": secret}, timeout=4
            ).status_code
            == 204
        )
        assert (tmp / "other data/app.db").is_file()
        assert not (tmp / "other data/password.argon2").exists()
        assert saved == (cfg.read_bytes(), cfg.stat().st_mtime_ns)
        print(
            "PASS launcher environment hash, custom data/library, no new password file or overwrite"
        )
    finally:
        stop(pid, fd)
    pid, fd, url = launch(False)
    try:
        plain = requests.post(url + "/api/login", json={"password": secret}, timeout=4)
        assert plain.status_code == 204 and "Secure" not in plain.headers["Set-Cookie"]
        proxied = requests.post(
            url + "/api/login",
            json={"password": secret},
            headers={"X-Forwarded-Proto": "https"},
            timeout=4,
        )
        assert proxied.status_code == 204 and "Secure" in proxied.headers["Set-Cookie"]
    finally:
        stop(pid, fd)
    env["READER_SECURE"] = "1"
    pid, fd, url = launch(False)
    try:
        forced = requests.post(url + "/api/login", json={"password": secret}, timeout=4)
        assert forced.status_code == 204 and "Secure" in forced.headers["Set-Cookie"]
    finally:
        stop(pid, fd)
    del env["READER_SECURE"]
    print(
        "PASS cookie Secure flag: off on plain HTTP, on behind https proxy, on with READER_SECURE"
    )
