"""Exercise the production binary with isolated folders, including the default interval."""

import os
import sqlite3
import time

import requests
from fixture import close_chrome, picture, service
from playwright.sync_api import sync_playwright


def wait(predicate, seconds=7):
    end = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.2)


def login(url, pw):
    s = requests.Session()
    assert s.post(url + "/api/login", json={"password": pw}).status_code == 204
    return s


with service() as (url, pw, work, db):
    s = login(url, pw)
    assert requests.get(url + "/api/version").status_code == 401
    with sync_playwright() as pp:
        b = pp.chromium.launch(channel="chrome")
        p = b.new_page()
        p.goto(url)
        p.fill("#u-pass", pw)
        p.click("#btnLogin")
        p.wait_for_selector(".work-card")
        full = []
        p.on(
            "request",
            lambda r: full.append(1) if r.url.endswith("/api/works") else None,
        )
        p.click("#btnToggleSearch")
        p.fill("#searchInput", "海岛")
        start = time.monotonic()
        new = work.parent / "海岛" / "novel"
        new.mkdir(parents=True)
        (new / "2.txt").write_text("新作品")
        wait(lambda: len(s.get(url + "/api/works").json()["works"]) == 2, 28)
        server = time.monotonic() - start
        p.wait_for_selector(".work-card", timeout=10000)
        shown = time.monotonic() - start
        assert (
            p.evaluate("document.activeElement.id") == "searchInput"
            and p.input_value("#searchInput") == "海岛"
        )
        assert len(full) == 1, full
        print(
            f"PASS default server {server:.1f}s, visible shelf {shown:.1f}s, 1 full refresh, focus/search retained"
        )
        close_chrome(b, p)
with service(READER_SCAN_SECONDS="1") as (url, pw, w, db):
    lib = w.parent

    def info():
        return s.get(url + "/api/works").json()["works"]

    def version():
        return s.get(url + "/api/version").json()

    # No clients at all during discovery.
    new = lib / "新书" / "novel"
    new.mkdir(parents=True)
    text = new / "novel.txt"
    for i in range(6):
        text.write_text("第一章 开始\n" + "文" * (i + 1))
        time.sleep(0.4)
    with sqlite3.connect(db) as conn:
        assert conn.execute("select count(*) from works").fetchone() == (1,)
        time.sleep(2.4)
        assert conn.execute("select count(*) from works").fetchone() == (2,)
    s = login(url, pw)
    old = version()
    stat = db.stat().st_mtime_ns
    (new / ".hidden.txt").write_text("隐藏")
    (new / "tmp.part").write_text("未完成")
    time.sleep(3.1)
    assert old == version() and stat == db.stat().st_mtime_ns
    print(
        "PASS unattended import after 6 staggered writes, 3 idle ticks unchanged DB mtime/version, hidden/temp ignored"
    )
    prev = text.stat().st_mtime_ns
    tmp = text.with_suffix(".part")
    tmp.write_text(text.read_text().replace("开始", "结束"))
    os.utime(tmp, ns=(prev, prev))
    tmp.replace(text)
    wait(lambda: version() != old)
    assert any(v["novel"][0]["title"] == "第一章 结束" for v in info())
    old = version()
    moved = lib.with_name("offline")
    lib.rename(moved)
    time.sleep(2.5)
    assert s.post(url + "/api/rescan").status_code >= 400
    assert version() == old and len(info()) == 2
    lib.mkdir()
    time.sleep(2.5)
    assert version() == old and len(info()) == 2
    lib.rmdir()
    moved.rename(lib)
    (new / "10.txt").write_text("追加")
    wait(lambda: version() != old)
    print(
        "PASS same-path same-size/mtime replacement, missing and empty mount retained, recovered, manual retry"
    )
    with sync_playwright() as pp:
        b = pp.chromium.launch(channel="chrome")
        p = b.new_page()
        p.goto(url)
        p.fill("#u-pass", pw)
        p.click("#btnLogin")
        p.get_by_text("潮汐邮局", exact=True).click()
        p.click("#chapterList button:first-child")
        p.wait_for_selector("#novelText p")
        p.eval_on_selector("#novelBody", "e=>e.scrollTop=350")
        p.wait_for_timeout(400)
        requests_seen = []
        p.on(
            "request",
            lambda r: (
                requests_seen.append(r.url)
                if r.url.endswith(("/progress", "/version", "/works"))
                else None
            ),
        )
        old = version()
        (w / "meta.toml").write_text('title="潮声"')
        picture(w / "cover.jpg", 3)
        picture(w / "manga/第1话/10.jpg", 5)
        (w / "novel/000.txt").write_text("新增正文")
        wait(lambda: version() != old)
        p.wait_for_timeout(5300)
        assert (
            not requests_seen
            and p.eval_on_selector("#novelBody", "e=>e.scrollTop") == 350
        )
        p.click("#btnNextNovel")
        p.wait_for_selector("#novelChTitle")
        assert p.inner_text("#novelChTitle") == "序言"
        p.click("#btnNextNovel")
        p.wait_for_selector("#novelText p")
        assert p.inner_text("#novelChTitle") == "第一章 借光"
        assert "静阅测试正文" in p.inner_text("#novelText")
        p.click("#screen-novel [data-back]")
        p.click("[data-back=library]")
        p.get_by_text("潮声", exact=True).first.wait_for(timeout=7000)
        latest = next(x for x in info() if x["title"] == "潮声")
        assert len(latest["novel"]) == 5 and len(latest["manga"][0]["files"]) == 3
        assert (
            s.get(url + "/api/works/" + latest["id"] + "/cover").content
            == (w / "cover.jpg").read_bytes()
        )
        assert s.post(url + "/api/rescan").status_code == 200
        assert (
            latest["positions"]
            == next(x for x in info() if x["title"] == "潮声")["positions"]
        )
        print(
            "PASS metadata + cover + chapter + manga updates, reader 350px unchanged, no polls/PUTs, stable chapter after insertion, shelf updated on return, manual rescan retains position"
        )
        p.evaluate(
            "()=>{Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))}"
        )
        p.wait_for_timeout(200)
        requests_seen.clear()
        (w / "meta.toml").write_text('title="返航"')
        p.wait_for_timeout(5300)
        assert not requests_seen, requests_seen
        p.evaluate(
            "()=>{delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))}"
        )
        p.locator(".work-title", has_text="返航").wait_for(timeout=3000)
        print(
            "PASS hidden shelf 0 list/version requests, immediate check on foreground"
        )
        close_chrome(b, p)
