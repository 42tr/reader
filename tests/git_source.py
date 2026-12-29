"""Synthetic Smart HTTP Git + authenticated LFS batch/download, no external network."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import zipfile

import requests
from PIL import Image
from playwright.sync_api import sync_playwright
from fixture import service, picture

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else None
PREFIX = "/reader/book.git"
LFS = PREFIX + "/info/lfs/objects/"
objects = {}
bad = False
token = secrets.token_hex(18)
auth = "Basic " + base64.b64encode(("reader:" + token).encode()).decode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, mime):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path)
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.startswith(LFS) and self.path != LFS + "batch":
            assert self.headers["Authorization"] == "Bearer test"
            raw = objects[path.path.split("/")[-1]]
            self.send(b"x" * len(raw) if bad else raw, "application/octet-stream")
            return
        expected = auth2 if path.path.startswith("/reader/another.git/") else auth
        assert self.headers["Authorization"] == expected
        if path.path == LFS + "batch":
            body = json.loads(data)
            assert body["operation"] == "download"
            item, = body["objects"]
            item["actions"] = {"download": {
                "href": origin + LFS + item["oid"],
                "header": {"Authorization": "Bearer test"}}}
            if bad == "redirect":
                item["actions"]["download"]["href"] = origin + "/other/repo.git/info/lfs/objects/" + item["oid"]
            self.send(json.dumps(body).encode(), "application/vnd.git-lfs+json")
            return
        env = dict(PATH=os.defpath, GIT_PROJECT_ROOT=str(tmp), GIT_HTTP_EXPORT_ALL="1",
                   PATH_INFO=path.path, QUERY_STRING=path.query,
                   REQUEST_METHOD=self.command, CONTENT_LENGTH=str(len(data)),
                   CONTENT_TYPE=self.headers.get("Content-Type", ""))
        result = subprocess.check_output(["git", "http-backend"], env=env, input=data)
        headers, raw = result.split(b"\r\n\r\n", 1)
        self.send_response(200)
        for line in headers.decode().splitlines():
            self.send_header(*line.split(": ", 1))
        self.end_headers()
        self.wfile.write(raw)

    do_POST = do_GET


def git(*args):
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
        "-c", "user.email=test@example.invalid", "-c", "user.name=test", *args],
        env=dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull),
        cwd=repo, text=True).strip()


def commit(color, unsafe=False):
    raw = io.BytesIO()
    Image.new("RGB", (80, 100), color).save(raw, "JPEG")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as cbz:
        cbz.writestr("../bad.jpg" if unsafe else "001-01.jpg", raw.getvalue())
        cbz.writestr("001-02.jpg", raw.getvalue())
    data = archive.getvalue()
    oid = hashlib.sha256(data).hexdigest()
    objects[oid] = data
    target.write_text(f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(data)}\n")
    git("add", ".")
    git("commit", "-qm", "test")
    return git("rev-parse", "HEAD"), raw.getvalue()


def wait(check, seconds=15):
    until = time.time() + seconds
    while time.time() < until:
        result = check()
        if result:
            return result
        time.sleep(.2)
    raise AssertionError(status())


def source_id(name):
    return hashlib.sha256(name.encode()).hexdigest()


def endpoint(name):
    return api + "sources/" + source_id(name)


def status(name=None):
    r = session.get(api + "sources")
    assert token not in r.text
    r.raise_for_status()
    return next((v for v in r.json()["books"] if v["id"]==source_id(name or title)),
                {"busy":False, "config":None})


def idle():
    return not status()["busy"]


def book():
    books = session.get(api + "works").json()["works"]
    assert len(books) == 2
    return next(w for w in books if w["title"] == title)


def screenshot(page, name):
    if OUT:
        page.screenshot(path=OUT / (name + ".png"))


def configure(engine, width):
    browser = engine.launch(**({"channel": "chrome"} if engine.name == "chromium" else {}))
    page = browser.new_page(viewport={"width": width, "height": 780},
                            is_mobile=width < 500, has_touch=width < 500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(9000)
    page.goto(url)
    page.fill("#u-pass", password)
    page.click("#btnLogin")
    page.click("#btnLibMore")
    page.click("#btnSource")
    page.wait_for_selector("#sourceSave:enabled")
    assert page.input_value("#sourceRepo") == repo_url
    if width >= 500:
        page.fill("#sourceTitle", title)
    else:
        assert page.input_value("#sourceTitle")==title
    page.fill("#sourceMinutes", "1")
    screenshot(page, f"form-{width}")
    page.click("#sourceSave")
    page.wait_for_selector("#sourceSync:enabled")
    assert status()["error"] is None, status()
    page.wait_for_selector("#sourceStatus:text('上次成功')")
    screenshot(page, f"saved-{width}")
    if width < 500:
        page.click("#sourceSync")
        page.wait_for_selector("#sourceSync:enabled")
        page.once("dialog", lambda dialog: dialog.accept())
        page.click("#sourceDisable")
        page.wait_for_selector("#sourceStatus:text('未启用')")
        screenshot(page, "disabled")
    assert not errors, errors
    browser.close()


def exercise():
    global bad
    for method, route in [("get", "sources"), ("post", "sources"), ("put", "sources/a"), ("delete", "sources/a"),
                          ("post", "sources/a/sync")]:
        assert requests.request(method, api + route, json={}).status_code == 401
    assert session.post(api + "login", json={"password": password}).ok
    session.post(api + "rescan", json={}).raise_for_status()
    before = book()
    path = api + "works/" + before["id"]
    manga = path + "/manga/0/0"
    old_page = before["manga"][0]
    for mode, page in [("manga", 1), ("novel", 0)]:
        item = before[mode][0]
        session.put(api + "progress", json=dict(id=before["id"], mode=mode,
            index=0, key=item["key"], page=page, file=item["files"][page], ratio=.5)).raise_for_status()
    config = dict(repo=repo_url, title=title, branch="main", directory=".", minutes=1)
    for field, value in [("repo", "https://evil.invalid/x/y.git"), ("title", "../foo"),
                         ("directory", "/abs"), ("branch", "--bad"), ("minutes", 0)]:
        assert session.post(api + "sources", json={**config, field:value}).status_code == 400
    print("anonymous, URL and path checks passed")
    with sync_playwright() as pw:
        configure(pw.chromium, 1280)
    assert status()["revision"] == first
    after = book()
    assert after["id"] == before["id"] and after["author"] == "local"
    assert after["positions"]["manga"]["page"] == 1
    assert after["positions"]["novel"]["ratio"] == .5
    assert after["manga"][0]["pages"] == old_page["pages"]
    assert len(after["novel"]) == 2 and len(after["manga"]) == 1
    assert session.get(path + "/cover").content == (local / "cover.jpg").read_bytes()
    assert session.get(path + "/novel/0").text == "第一章\n\n正文"
    assert session.get(manga).content == img1
    assert session.get(path + "/cast").status_code == 404
    version = session.get(api + "version").json()
    session.post(endpoint(title) + "/sync", json={}).raise_for_status()
    assert session.delete(endpoint(title)).status_code == 409
    assert session.put(endpoint(title), json=config).status_code == 409
    wait(idle)
    assert session.get(api + "version").json() == version
    print("desktop, initial LFS, local overlay, progress, concurrent and unchanged checks passed")
    # A text-only commit must not fetch the unchanged LFS archive again.
    bad = True
    (repo / "001-test.md").write_text("正文修订")
    git("commit", "-qam", "text only")
    session.post(endpoint(title) + "/sync", json={}).raise_for_status()
    wait(idle)
    assert not status()["error"] and session.get(path + "/novel/0").text == "正文修订"
    bad = False
    print("unchanged LFS archive reused")
    (repo / "002-new.md").write_text("new")
    second, img2 = commit("blue")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.goto(url)
        page.fill("#u-pass", password)
        page.click("#btnLogin")
        page.locator(".work-title", has_text=title).click()
        page.click("#segManga")
        page.click("#detailResumeBtn")

        def check_image(channel):
            page.wait_for_function("""() => document.querySelector(
                '#mangaStage .reading img')?.naturalWidth""")
            rgb = page.evaluate("""() => {
                const canvas = document.createElement('canvas');
                const ctx = canvas.getContext('2d');
                ctx.drawImage(document.querySelector('#mangaStage .reading img'),0,0);
                return Array.from(ctx.getImageData(5,5,1,1).data);
            }""")
            assert rgb[channel] > 245 and rgb[2-channel] < 10, rgb
        check_image(0)
        page.wait_for_timeout(800)
        page.reload()
        check_image(0)
        wait(lambda: status()["revision"] == second and idle(), 85)
        page.reload()
        check_image(2)
        print("browser cached red page replaced with blue")
        browser.close()
    new = book()
    assert len(new["novel"]) == 3
    assert session.get(manga).content == img2
    v = after["manga"][0]["image_versions"][0]
    assert session.get(manga + "?v=" + v).status_code == 409
    assert new["manga"][0]["image_versions"][0] != v
    assert new["positions"]["manga"]["page"] == 1
    print("automatic new chapter and replacement page, stale URL rejected")
    bad = True
    commit("green")
    for case in ["sha", "redirect", "zip", "link", "oversize"]:
        if case == "redirect":
            bad = "redirect"
        if case == "oversize":
            (repo / "evil").unlink()
            target.write_text("version https://git-lfs.github.com/spec/v1\noid sha256:" + "0"*64 + "\nsize 200000000\n")
            git("commit", "-qam", "too large")
        if case == "zip":
            bad = False
            commit("purple", True)
        if case == "link":
            (repo / "evil").symlink_to("/etc/passwd")
            commit("red")
        session.post(endpoint(title) + "/sync", json={}).raise_for_status()
        wait(idle)
        assert status()["error"] and status()["revision"] == second
        assert session.get(manga).content == img2
    third, img3 = commit("yellow")
    session.post(endpoint(title) + "/sync", json={}).raise_for_status()
    wait(idle)
    assert status()["revision"] == third and not status()["error"]
    print("LFS hash, foreign path, Zip Slip, symlink and excessive size rejected, last good retained, recovery passed")
    with sync_playwright() as pw:
        configure(pw.webkit, 390)
    wait(idle)
    assert not status()["config"]
    assert session.get(manga).content == (local / old_page["files"][0].split("/",1)[1]).read_bytes()
    assert book()["positions"]["manga"]["page"] == 1
    session.post(api + "sources", json=config).raise_for_status()
    wait(idle)
    assert session.get(manga).content == img3
    print("mobile, disable, local fallback and re-enable passed")


with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    repo = tmp / "reader/book.git"
    target = repo / "漫画/手绘版/逐话分镜与成稿/001-test/a.cbz"
    target.parent.mkdir(parents=True)
    git("init", "-q", "-b", "main")
    (repo / "000-index.md").write_text("ignore")
    (repo / "001-test.md").write_text("# 第一章\n\n 正文  \n")
    (repo / ".gitattributes").write_text("*.cbz filter=never")
    (target.parents[1] / "bundle.cbz").write_bytes(b"ignore")
    first, img1 = commit("red")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    origin = f"http://127.0.0.1:{server.server_port}"
    repo_url = origin + PREFIX
    threading.Thread(target=server.serve_forever, daemon=True).start()
    secret = tmp / "secret"
    secret.write_text(json.dumps(dict(repo=repo_url, user="reader", token=token)))
    secret.chmod(0o600)
    title = "春日手记"
    env = dict(READER_GIT_SECRET=str(secret), READER_GIT_PYTHON=sys.executable)
    with service(**env) as (url, password, sample, db):
        api = url + "/api/"
        session = requests.Session()
        local = sample.parent / title
        pages = local / "manga/001-test"
        pages.mkdir(parents=True)
        (local / "novel").mkdir()
        (local / "novel/001-test.txt").write_text("local")
        (local / "novel/003-local.txt").write_text("extra")
        (local / "meta.toml").write_text('author="local"')
        picture(local / "cover.jpg")
        for i in (1, 2):
            picture(pages / f"001-0{i}.jpg", i)
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in sample.parent.rglob("*") if p.is_file()}
        original = snapshot()
        exercise()
        assert original == snapshot()
        # Copy the isolated, idle database and snapshots to simulate restarting.
        import shutil
        shutil.copytree(db.parent, tmp / "data")
        shutil.copytree(sample.parent, tmp / "lib")
    proc = subprocess.Popen(["target/release/jingyue"], env=dict(env, PATH=os.defpath,
        READER_DATA=str(tmp / "data"), READER_LIBRARY=str(tmp / "lib"),
        READER_ADDR="127.0.0.1:0"), stdout=subprocess.PIPE, text=True)
    try:
        api = proc.stdout.readline().split()[-1] + "/api/"
        assert status()["revision"] == git("rev-parse", "HEAD")
        assert book()["positions"]["manga"]["page"] == 1
        assert session.get(api + "works/" + book()["id"] + "/manga/0/0").content != img1
        print("restart and byte-for-byte unchanged library passed")
        assert session.post(api+"sources",json=status()["config"]).status_code == 409
        cfg = status()["config"]
        cfg.update(title="新书", directory="serial")
        assert session.put(endpoint(title),json=cfg).status_code==400
        session.post(api+"sources",json=cfg).raise_for_status()
        wait(lambda: not status("新书")["busy"])
        assert status("新书")["error"] and not status()["error"] and status()["active"]["title"] == title
        assert book()["positions"]["manga"]["page"] == 1
        (repo / "serial").mkdir()
        (repo / "serial/001-test.md").write_text("standalone")
        git("add", ".")
        git("commit", "-qm", "subtree")
        session.post(endpoint(title) + "/sync", json={}).raise_for_status()
        session.post(endpoint("新书")+"/sync",json={}).raise_for_status()
        wait(lambda: idle() and not status("新书")["busy"])
        books = session.get(api + "works").json()["works"]
        assert len(books) == 3
        standalone = next(w for w in books if w["title"] == "新书")
        assert len(standalone["novel"]) == 1 and not standalone["manga"]
        assert session.get(api + "works/" + standalone["id"] + "/novel/0").text == "standalone"
        assert session.get(api+"works/"+source_id(title)+"/novel/0").text=="正文修订"
        assert session.get(api+"works/"+source_id(title)+"/manga/0/0").content!=img1
        cfg.update(branch="missing")
        session.put(endpoint("新书"),json=cfg).raise_for_status()
        wait(lambda:not status("新书")["busy"])
        assert status("新书")["error"] and status("新书")["active"]["branch"]=="main"
        assert not status()["error"] and status()["active"]["branch"]=="main"
        assert session.get(api+"works/"+standalone["id"]+"/novel/0").text=="standalone"
        session.delete(endpoint("新书")).raise_for_status()
        assert book()["positions"]["manga"]["page"]==1
        assert session.get(api+"works/"+source_id(title)+"/manga/0/0").ok
        assert len(session.get(api+"sources").json()["books"])==1
        # A second credential must be scoped to its own repository and never sent to the UI.
        repo2=tmp/"reader/another.git"
        subprocess.run(["git","clone","-q","--bare",str(repo),str(repo2)],check=True)
        token2=secrets.token_hex(18)
        auth2="Basic "+base64.b64encode(("guest:"+token2).encode()).decode()
        url2=origin+"/reader/another.git"
        secret.write_text(json.dumps([json.loads(secret.read_text()),dict(repo=url2,user="guest",token=token2)]))
        assert token2 not in session.get(api+"sources").text
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="chrome")
            page=browser.new_page(viewport={"width":390,"height":844})
            page.set_default_timeout(9500)
            page.goto(api[:-5])
            page.fill("#u-pass",password)
            page.click("#btnLogin")
            page.click("#btnLibMore")
            page.click("#btnSource")
            page.click("#sourceAdd")
            page.fill("#sourceTitle","另一部书")
            page.select_option("#sourceRepo",url2)
            page.fill("#sourceDir","serial")
            page.click("#sourceSave")
            page.wait_for_selector("#sourceStatus:text('上次成功')")
            assert page.input_value("#sourceTitle")=="另一部书"
            assert len(session.get(api+"sources").json()["books"])==2
            page.select_option("#sourceBook",source_id(title))
            assert page.input_value("#sourceRepo")==repo_url
            page.click("#sourceClose")
            page.locator(".work-title",has_text="另一部书").click()
            page.click("#btnDetailMore")
            page.click("#btnDetailSource")
            page.wait_for_selector("#sourceSync:enabled")
            assert page.input_value("#sourceRepo")==url2
            assert page.input_value("#sourceTitle")=="另一部书"
            assert not page.is_visible("#sourceChooser")
            screenshot(page,"second-source")
            page.once("dialog",lambda d:d.accept())
            page.click("#sourceDisable")
            page.wait_for_selector("#sourceStatus:text('未启用')")
            page.click("#sourceClose")
            page.locator(".work-title",has_text=title).wait_for()
            assert len(session.get(api+"sources").json()["books"])==1
            browser.close()
        print("two repositories, credential selection, add/switch/detail/remove UI passed")
        print("two books, concurrent sync, duplicate rejection, failure isolation and independent removal passed")
    finally:
        proc.terminate()
        proc.wait()
        server.shutdown()
