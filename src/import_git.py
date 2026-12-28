"""Embedded in jingyue. Runs in a new private staging directory under python -I."""
import base64
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import resource
import stat
import struct
import subprocess
import sys
import unicodedata
from urllib.parse import urlsplit
import warnings
import zipfile

from PIL import Image

MB = 1024**2
COMICS = "漫画/手绘版/逐话分镜与成稿/"
POINTER = rb"version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize ([0-9]{1,10})\n?"
CHAPTER = r"(?!0+-)[0-9]{3,6}-[^/\\\x00-\x1f:]{1,72}"
warnings.simplefilter("error", Image.DecompressionBombWarning)
Image.MAX_IMAGE_PIXELS = 24000000


def check(ok):
    if not ok:
        raise ValueError("invalid data")


def git(*args, limit=8 * MB):
    # Never check out a worktree or invoke attribute drivers.
    with subprocess.Popen(["git", *args], stdout=subprocess.PIPE,
                          stdin=subprocess.DEVNULL) as child:
        data = child.stdout.read(limit + 1)
        if len(data) > limit:
            child.kill()
        check(child.wait() == 0 and len(data) <= limit)
        return data


def request(origin, path, auth, limit, body=None):
    client = (http.client.HTTPSConnection if origin.scheme == "https"
              else http.client.HTTPConnection)(origin.netloc, timeout=60)
    try:
        headers = {"Authorization": auth, "Accept": "application/octet-stream"}
        if body is not None:
            headers["Content-Type"] = headers["Accept"] = "application/vnd.git-lfs+json"
        client.request("GET" if body is None else "POST", path, body, headers)
        response = client.getresponse()
        check(response.status == 200)
        data = response.read(limit + 1)
        check(len(data) <= limit)
        return data
    finally:
        client.close()


def lfs(origin, auth, oid, size):
    prefix = origin.path + "/info/lfs/objects/"
    body = json.dumps({"operation": "download", "transfers": ["basic"],
                       "objects": [{"oid": oid, "size": size}]})
    result = json.loads(request(origin, prefix + "batch", auth, 65536, body))
    obj, = result["objects"]
    check(obj["oid"] == oid and obj["size"] == size)
    action = obj["actions"]["download"]
    # No redirects, credentials from the URL, alternate hosts or repo-controlled endpoints.
    target = urlsplit(action["href"])
    check((target.scheme, target.netloc) == (origin.scheme, origin.netloc))
    check(target.path in (prefix + oid, prefix + oid + "/" + str(size)))
    token = next((v for k, v in action.get("header", {}).items()
                  if k.lower() == "authorization"), auth)
    check(re.fullmatch(r"[ -~]{1,8192}", token))
    data = request(origin, target.path + ("?" + target.query if target.query else ""),
                   token, size)
    check(len(data) == size and hashlib.sha256(data).hexdigest() == oid)
    return data


class Budget:
    pages = total = downloads = texts = 0

    def page(self, length):
        self.pages += 1
        self.total += length
        check(0 < length <= 16 * MB and self.total <= 1536 * MB and self.pages <= 4000)


def reuse(prior, directory, oid, budget):
    """Only copy verified bytes from the last published episode with this OID."""
    if not prior:
        return False
    old = Path(prior) / directory.relative_to("books")
    manifest = old / ".pages.json"
    if not manifest.is_file() or manifest.resolve() != manifest:
        return False
    info = json.loads(manifest.read_bytes())
    if info["oid"] != oid:
        return False
    directory.mkdir(parents=True)
    check(1 <= len(info["pages"]) <= 300)
    for name, expected in info["pages"].items():
        check(re.fullmatch(PAGE, name))
        path = old / name
        check(path.resolve() == path and path.is_file())
        budget.page(path.stat().st_size)
        raw = path.read_bytes()
        check(hashlib.sha256(raw).hexdigest() == expected)
        with (directory / name).open("xb") as f:
            f.write(raw)
    (directory / ".pages.json").write_text(json.dumps(info))
    return True


PAGE = r"[0-9]{1,8}(?:-[0-9]{1,8})?\.jpg"


def extract(data, directory, budget, oid):
    # Bound central-directory allocation before ZipFile builds its entry list.
    # Single-volume, ordinary ZIP only. No ZIP64 or prepended executable.
    end = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    check(end >= 0 and data.startswith(b"PK\x03\x04"))
    disk, start, count, total, length, offset, comment = struct.unpack_from(
        "<4H2LH", data, end + 4)
    check(disk == start == 0 and 1 <= count == total <= 300)
    check(length <= MB and offset + length == end and end + 22 + comment == len(data))
    check(data[max(0, end - 20):end - 16] != b"PK\x06\x07")
    pages = {}
    directory.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        check(len(entries) == total)
        for entry in entries:
            name = entry.orig_filename
            check(re.fullmatch(PAGE, name))
            check(stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG))
            check(entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
            check(not entry.flag_bits & 1 and entry.file_size <= entry.compress_size * 100)
            budget.page(entry.file_size)
            with archive.open(entry) as member:
                raw = member.read(entry.file_size + 1)
            check(len(raw) == entry.file_size and raw.endswith(b"\xff\xd9"))
            with Image.open(io.BytesIO(raw), formats=["JPEG"]) as image:
                image.load()
            with (directory / name).open("xb") as f:
                f.write(raw)
            pages[name] = hashlib.sha256(raw).hexdigest()
    if oid:
        (directory / ".pages.json").write_text(json.dumps(dict(oid=oid, pages=pages)))


def main():
    resource.setrlimit(resource.RLIMIT_FSIZE, (128 * MB,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (300, 300))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768 * MB,) * 2)
    job = json.load(sys.stdin)
    cfg, secret = job["config"], job["secret"]
    repo = cfg["repo"]
    check(repo == secret["repo"])
    origin = urlsplit(repo)
    check(origin.scheme == "https" or origin.hostname == "127.0.0.1")
    auth = "Basic " + base64.b64encode(
        (secret["user"] + ":" + secret["token"]).encode()).decode()
    os.environ.update(HOME=os.getcwd(), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                      GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL=origin.scheme,
                      GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="http.extraHeader",
                      GIT_CONFIG_VALUE_0="Authorization: " + auth,
                      GIT_CONFIG_KEY_1="http.followRedirects", GIT_CONFIG_VALUE_1="false")
    git("init", "--bare", "--template=", "objects.git")
    gitdir = "--git-dir=objects.git"
    ref = "refs/heads/" + cfg["branch"]
    git("check-ref-format", ref)
    head, remote = git(gitdir, "ls-remote", "--refs", repo, ref).decode().strip().split()
    check(remote == ref and re.fullmatch("[0-9a-f]{40}", head))
    if job["previous"] == head:
        print(head)
        return
    git(gitdir, "-c", "fetch.fsckObjects=true", "-c", "gc.auto=0", "-c", "fetch.unpackLimit=1", "fetch",
        "--no-recurse-submodules", "--no-tags", "--depth=1", repo, ref)
    check(git(gitdir, "rev-parse", "FETCH_HEAD").decode().strip() == head)
    tree = git(gitdir, "ls-tree", "-rzl", head).split(b"\0")
    check(len(tree) <= 30001)
    prefix = cfg["directory"]
    prefix = "" if prefix == "." else prefix + "/"
    dest = Path("books") / cfg["title"]
    novels = dest / "novel"
    novels.mkdir(parents=True)
    budget = Budget()
    for line in tree[:-1]:
        meta, path = line.decode().split("\t", 1)
        if not path.startswith(prefix):
            continue
        mode, kind, blob, length = meta.split()
        check(mode in ("100644", "100755") and kind == "blob")
        path = unicodedata.normalize("NFC", path[len(prefix):])
        novel = re.fullmatch(f"({CHAPTER})\\.md", path)
        comic = re.fullmatch(COMICS + f"({CHAPTER})/[^/]+\\.cbz", path)
        if not novel and not comic:
            continue
        check(int(length) <= (2 * MB if novel else 96 * MB))
        raw = git(gitdir, "cat-file", "blob", blob, limit=int(length))
        if novel:
            budget.texts += len(raw)
            check(budget.texts <= 32 * MB)
            text = raw.decode("utf-8-sig").strip()
            check(text and "\0" not in text and not text.startswith("version https://git-lfs"))
            with (novels / (novel[1] + ".txt")).open("x", encoding="utf-8") as f:
                f.write("\n\n".join(line.strip().lstrip("# ") for line in text.splitlines() if line.strip()) + "\n")
        else:
            pointer = re.fullmatch(POINTER, raw)
            size = int(pointer[2]) if pointer else len(raw)
            budget.downloads += size
            check(0 < size <= 96 * MB and budget.downloads <= 1536 * MB)
            directory = dest / "manga" / comic[1]
            oid = pointer[1].decode() if pointer else None
            if oid:
                if reuse(job["prior"], directory, oid, budget):
                    continue
                raw = lfs(origin, auth, oid, size)
            extract(raw, directory, budget, oid)
    check(budget.texts or budget.pages)
    print(head)


if __name__ == "__main__":
    main()
