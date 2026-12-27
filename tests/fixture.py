"""Synthetic fixtures only. Never enumerate or copy a configured library."""

import os
import pty
import secrets
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageDraw


def picture(path, i=0):
    im = Image.new("RGB", (240, 320), (24 + i * 15, 105, 163))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 239, 20), fill="yellow")
    d.rectangle((0, 299, 239, 319), fill="orange")
    d.text((50, 150), f"TEST PAGE {i}", fill="white")
    im.save(path)


def sample(lib):
    w = lib / "潮汐邮局"
    n = w / "novel"
    n.mkdir(parents=True)
    text = "静阅测试正文，海风吹过山崖。\n" * 90
    (n / "001-序章.txt").write_text(text)
    (n / "novel.txt").write_text("序言\n第一章 借光\n" + text + "第二章 回信\n" + text)
    (w / "meta.toml").write_text('author="静阅"')
    picture(w / "cover.jpg")
    for i in [1, 2]:
        m = w / "manga" / f"第{i}话"
        m.mkdir(parents=True)
        for j in [1, 2]:
            picture(m / f"{j}.jpg", 2 * (i - 1) + j)
    return w


@contextmanager
def service(**extra):
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        lib = tmp / "library"
        w = sample(lib)
        pw = secrets.token_hex(18)
        env = {
            "PATH": os.defpath,
            "READER_ADDR": "127.0.0.1:0",
            "READER_LIBRARY": str(lib),
            "READER_DATA": str(tmp / "data"),
            **extra,
        }
        exe = str(Path("target/release/jingyue").resolve())
        pid, fd = pty.fork()
        if not pid:
            os.execle(exe, exe, "init", env)
        import time

        buf = b""
        for word in ("至少", "再次"):
            while word.encode() not in buf:
                chunk = os.read(fd, 1024)
                if not chunk:
                    raise RuntimeError("prompt unavailable")
                buf += chunk
            time.sleep(0.12)
            os.write(fd, (pw + "\n").encode())
        try:
            while os.read(fd, 1024):
                pass
        except OSError:
            pass
        assert os.waitpid(pid, 0)[1] == 0
        os.close(fd)
        proc = subprocess.Popen([exe], env=env, stdout=subprocess.PIPE, text=True)
        try:
            url = proc.stdout.readline().split()[-1]
            assert url.startswith("http://127.0.0.1:")
            yield url, pw, w, tmp / "data/app.db"
        finally:
            proc.terminate()
            proc.wait(5)


def close_chrome(browser, page):
    # Chrome can exit while Playwright's Browser.close still waits for its
    # launcher. Request shutdown via CDP and wait for the page to close.
    with page.expect_event("close", timeout=8000):
        browser.new_browser_cdp_session().send("Browser.close")
