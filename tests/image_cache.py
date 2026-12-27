"""Count actual HTTP responses without disabling browser caching via routing."""

import sqlite3
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from urllib.parse import urlsplit

import requests
from fixture import service
from PIL import Image
from playwright.sync_api import sync_playwright


@contextmanager
def counter(origin, delay=0):
    events = []
    gate = Event()
    gate.set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def forward(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            r = requests.request(
                self.command,
                origin + self.path,
                headers=dict(self.headers),
                data=body,
                timeout=10,
                allow_redirects=False,
            )
            path = urlsplit(self.path).path
            if "/manga/" in path:
                events.append((path.split("/manga/")[1], r.status_code, len(r.content)))
                gate.wait(5)
                time.sleep(delay)
            self.send_response(r.status_code)
            for k, v in r.headers.items():
                if k.lower() not in (
                    "connection",
                    "transfer-encoding",
                    "content-length",
                ):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            try:
                self.wfile.write(r.content)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The reader cancelled a speculative request.

        do_GET = do_POST = do_PUT = forward

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", events, gate
        finally:
            server.shutdown()
            thread.join()


def run(browser):
    with (
        service(READER_SCAN_SECONDS="0") as (origin, password, work, db),
        counter(origin) as (url, events, gate),
    ):
        p = browser.new_page(viewport=dict(width=390, height=844))
        p.set_default_timeout(6000)

        def ready(i, j):
            p.wait_for_function(
                """c=>{const n=document.querySelector('#mangaStage .reading');
                return n?.loaded && String(n.coord)===String(c) && n.querySelector('img').naturalWidth}""",
                arg=[i, j],
            )
            p.wait_for_timeout(350)

        p.goto(url)
        p.fill("#u-pass", password)
        p.click("#btnLogin")
        p.click(".work-title")
        p.click("#segManga")
        p.click("#chapterList button:first-child")
        ready(0, 0)
        for k, (i, j) in enumerate([(0, 1), (1, 0), (0, 1), (0, 0)]):
            p.keyboard.press("ArrowRight" if k < 2 else "ArrowLeft")
            ready(i, j)
        p.click("#btnMangaToc")
        p.click("#drawerList button:first-child")
        ready(0, 0)
        p.click("#screen-manga [data-back]")
        p.click("#detailResumeBtn")
        ready(0, 0)
        p.reload()
        ready(0, 0)
        print(
            browser.browser_type.name,
            "HTTP status and payload bytes",
            events,
            flush=True,
        )
        assert sorted(events) == sorted(
            (f"{i}/{j}", 200, (work / f"manga/第{i + 1}话/{j + 1}.jpg").stat().st_size)
            for i in range(2)
            for j in range(2)
        )
        assert p.evaluate("""async () => {
            const db = await new Promise(ok => indexedDB.open('jy-images').onsuccess =
                e => ok(e.target.result));
            const rows = await new Promise(ok => db.transaction('images')
                .objectStore('images').getAll().onsuccess = e => ok(e.target.result));
            db.close();
            return rows.length===4 && rows.every(r=>r.iv.length===12 &&
                r.data.byteLength > 16 && !('key' in r) && !('blob' in r));
        }""")

        # Replace one file in place. Rebuild the same view before its response arrives.
        folder = work / "manga/第1话"
        Image.new("RGB", (300, 400), "red").save(folder / "1.jpg")
        assert p.request.post(url + "/api/rescan").ok
        events.clear()
        gate.clear()
        p.reload(wait_until="domcontentloaded")
        p.wait_for_selector("#screen-manga.active .reading.waiting")
        for _ in range(100):
            if events:
                break
            p.wait_for_timeout(30)
        assert events
        p.click("#btnMangaToc")
        p.click("#drawerList button:first-child")
        p.wait_for_timeout(150)
        gate.set()
        ready(0, 0)
        assert len(events) == 1 and events[0][:2] == ("0/0", 200), events
        assert p.eval_on_selector(".reading img", "e=>e.naturalWidth") == 300

        # Inserting before page 1 changes its index but not its identity.
        Image.new("RGB", (150, 200), "green").save(folder / "0.jpg")
        assert p.request.post(url + "/api/rescan").ok
        events.clear()
        p.reload()
        ready(0, 1)
        assert p.eval_on_selector(".reading img", "e=>e.naturalWidth") == 300
        assert not events, events
        p.keyboard.press("ArrowLeft")
        ready(0, 0)
        assert p.eval_on_selector(".reading img", "e=>e.naturalWidth") == 150

        source = p.eval_on_selector(".reading img", "e=>e.dataset.source")
        assert requests.get(url + source).status_code == 401
        p.click("#screen-manga [data-back]")
        p.click("#screen-detail [data-back]")
        p.click("#btnLibMore")
        p.click("#btnLogout")
        p.wait_for_selector("#login")
        assert p.request.get(url + source).status == 401
        events.clear()
        p.fill("#u-pass", password)
        p.click("#btnLogin")
        p.click(".quick-resume")
        ready(0, 0)
        assert events[0][:2] == ("0/0", 200)
        # A 28-page episode exceeds the memory limit but fits in IndexedDB.
        for number in range(3, 28):
            Image.new("RGB", (240, 320), "blue").save(folder / f"{number}.jpg")
        assert p.request.post(url + "/api/rescan").ok
        p.reload()
        ready(0, 0)
        for j in range(1, 28):
            p.keyboard.press("ArrowRight")
            p.wait_for_function(
                """j=>{
                const n=document.querySelector('#mangaStage .reading');
                return n.loaded && n.coord[1]===j;
            }""",
                arg=j,
            )
        p.wait_for_timeout(350)
        assert (
            p.evaluate("""async () => {
            const db = await new Promise(ok => indexedDB.open('jy-images').onsuccess =
                e => ok(e.target.result));
            const count = await new Promise(ok => db.transaction('images')
                .objectStore('images').count().onsuccess = e => ok(e.target.result));
            db.close();
            return count;
        }""")
            >= 28
        )
        events.clear()
        p.click("#btnMangaToc")
        p.click("#drawerList button:first-child")
        # Selecting the current episode resumes its saved page. Go back via
        # the keyboard instead, without leaving this document.
        for _ in range(27):
            p.keyboard.press("ArrowLeft")
        ready(0, 0)
        assert not events, events
        p.reload()
        ready(0, 0)
        assert not events, events
        print("PASS 28 pages, back to first and reload: zero image requests")
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE sessions SET expiry=0")
        p.reload()
        p.wait_for_selector("#login")
        assert not p.locator("#mangaStage img").count()
        assert p.request.get(url + source).status == 401
        print(
            "PASS in-flight reuse, replacement, reorder, logout, new login and expiry"
        )
        # Use a separate synthetic key after expiry. Each encrypted record
        # costs 28 bytes beyond the original blob size.
        assert p.evaluate("""async () => {
            const cache = await openImageStore('01'.repeat(32), 2, 100);
            cache.clear();
            const put = (id, size) => cache.put(id, new Blob([new Uint8Array(size)]));
            await put('a', 1);
            await put('b', 1);
            await put('c', 1);
            if (await cache.get('a') || !(await cache.get('b'))) return false;
            await put('d', 50);
            if (await cache.get('b') || await cache.get('c')) return false;
            await put('large', 101);
            if (await cache.get('large') || (await cache.get('d')).size!==50) return false;
            cache.clear();
            await put('active',1);
            await put('old',1);
            await cache.put('next',new Blob(['x']),new Set(['active','next']));
            return !(await cache.get('old')) && (await cache.get('active')).size===1
                && (await cache.get('next')).size===1;
        }""")
        print("PASS small entry and ciphertext byte quotas")
        p.add_init_script("""for (const name of ['indexedDB','localStorage','sessionStorage'])
            Object.defineProperty(window, name, {get(){throw new Error('storage denied')}})""")
        p.reload()
        p.fill("#u-pass", password)
        p.click("#btnLogin")
        p.click(".quick-resume")
        ready(0, 0)
        events.clear()
        p.click("#btnMangaToc")
        p.click("#drawerList button:first-child")
        ready(0, 0)
        assert not events, events
        p.reload()
        p.click(".quick-resume")
        ready(0, 0)
        assert events[0][:2] == ("0/0", 200)
        print("PASS storage denied: memory hit, fresh download on reload")
        p.context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for engine in (pw.webkit, pw.chromium):
            b = engine.launch(**({} if engine == pw.webkit else {"channel": "chrome"}))
            try:
                run(b)
            finally:
                b.close()
